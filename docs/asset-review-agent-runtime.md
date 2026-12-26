# Durable Asset Review Agent Runtime

## Scope and design constraints

The durable runtime turns the configuration-driven DAG into persisted work. It deliberately does not hard-code asset classes, appraisal chapters, field codes, institutions, prompt text, or model vendors. The workflow configuration defines node IDs, handler registry keys, dependency edges, input mappings, timeouts, retry attempts/delay, and concurrency. The application supplies the handler registry.

## Persistence model (migration 045)

- `asset_review_workflow_runs`: workflow identity, project/report scope, creator, idempotency key, immutable workflow configuration and input snapshot, run status and timestamps.
- `asset_review_workflow_nodes`: one row per configured node, agent type, dependency/input mappings, execution status, attempt limits, persisted retry delay, timeout, output/error, lease owner/token/expiry and heartbeat.
- `asset_review_workflow_events`: append-only workflow/node execution events.

SQLite and PostgreSQL schemas are maintained separately. The schema version advances to 45. Foreign keys retain run/event history and prevent referenced project/report records from being deleted while execution history exists.

## Repository lifecycle

1. `create_workflow_run` validates the DAG before writing any rows and creates the run and all pending nodes in one transaction.
2. An optional `idempotency_key` is scoped to the creator. Reuse with the same workflow/input/scope returns the original run; reuse with a different payload is rejected.
3. `claim_workflow_node` atomically leases one ready node. A node is ready only after every declared dependency succeeded. PostgreSQL locks both the workflow run and selected node with `FOR UPDATE ... SKIP LOCKED`; locking the run row serializes competing claims so the configured per-run `max_concurrency` cannot be exceeded. SQLite relies on transaction serialization and a conditional row update. The cap is read from the persisted workflow configuration, not a business-specific constant.
4. Claim increments the attempt counter and records worker ID, lease token, expiry and heartbeat time.
5. Heartbeats and completion/failure require the current unexpired lease token. A stale worker cannot overwrite the result after another worker has reclaimed the node.
6. An expired lease is reclaimable while attempts remain. Once attempts are exhausted, the node becomes failed; descendants become skipped. Independent branches remain eligible to run.
7. `finish_workflow_node` stores JSON output and an audit event. `fail_workflow_node` schedules the configured retry delay or marks the node terminal.
8. A run is terminal only after no pending/running/retry-wait nodes remain. Any terminal failed/skipped branch makes the final run failed; otherwise all-succeeded runs become succeeded.
9. Cancellation atomically cancels pending, retrying and running nodes and records an event.

## Worker execution

`WorkflowWorker` claims one persisted node, resolves its configured input mapping against the persisted workflow input and dependency outputs, then invokes the registered handler. It applies the node timeout and renews the lease while the handler is active. The handler must return a mapping that can be JSON-serialized.

Handlers must be idempotent. A process can lose its lease after performing an external side effect but before persisting completion; the runtime prevents stale completion but cannot roll back arbitrary external effects. Side-effecting handlers should use the node execution ID or a domain-specific idempotency key with the downstream service.

The project workspace now includes an Agent task center for run status, node progress, attempt counts, errors, event history and authorized cancellation. `WorkflowWorker.run_forever` provides a polling loop with an `asyncio.Event` graceful-stop signal. Each process handles one node at a time; horizontal scale comes from multiple processes with distinct worker IDs, while the repository enforces each workflow's concurrency cap. The host service manager/container orchestrator must supervise and restart worker processes. Metrics, dead-letter handling and backpressure remain separate rollout tasks.

## APIs

- `POST /asset-review/projects/{project_id}/workflow-runs`: create a run (project owner/preparer).
- `GET /asset-review/projects/{project_id}/workflow-runs`: list runs visible to project members.
- `GET /asset-review/workflow-runs/{run_id}`: read a run after project membership validation.
- `POST /asset-review/workflow-runs/{run_id}/cancel`: creator or project owner (or admin) may cancel.

The workflow config is validated before persistence. Worker handler registration is server-side; API clients cannot register executable code or choose arbitrary Python callables.

## Data and security boundaries

Workflow input/output snapshots can contain confidential appraisal data. Apply project membership checks, database encryption-at-rest and backup controls at deployment, and avoid logging raw input/output values. Event payloads should contain operational metadata rather than full source documents or secrets. The current API returns run snapshots to project members; production deployments should align this with the project's data classification and least-privilege policy.

## Test coverage added

- SQLite migration creates the three runtime tables and upgrades/replays schema version 45.
- Repository tests cover idempotency, node dependency gating, configured per-workflow concurrency, lease claim/heartbeat, retry, lease reclaim, stale worker rejection, cancellation and independent branch continuation.
- Worker tests cover graceful stop of the polling service loop.
- Worker tests cover dependency output handoff and configured timeout/retry.
- API tests cover project membership visibility, creator/owner cancellation and cross-project 404 behavior.

The new tests have been committed but still require execution in CI and the supported PostgreSQL integration environment. SQLite migration replay assertions now expect schema version 45.
