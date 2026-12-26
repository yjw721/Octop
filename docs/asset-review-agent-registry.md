# Asset Review Agent Registry

## Design

The Agent Registry is a runtime composition boundary between workflow configuration and executable handlers. A workflow stores an agent type identifier; the registry resolves that identifier to an application-supplied asynchronous handler.

The registry does not contain institution names, valuation business types, report chapter identifiers, field codes, provider credentials, or model-specific pricing. Those values belong to project data, approved configuration, model gateway configuration, or secret management.

## Registration contract

Each AgentDefinition contains:
- agent_type: stable lowercase runtime identifier.
- handler: asynchronous callable receiving worker context and returning a mapping.
- version: implementation version recorded by application composition.
- optional display metadata and input/output schema descriptors.
- enabled: disabled definitions are not admitted to the executable registry.

Duplicate registrations fail by default. Replacement requires an explicit replace=True at application startup or controlled reload. Unregistration is explicit and fails for unknown identifiers.

## Workflow integration

AgentRegistry implements the read-only Mapping interface, so it can be passed to both WorkflowOrchestrator and WorkflowWorker without coupling the scheduler to concrete agents. Workflow node configuration remains data-driven:

```yaml
workflow_id: configurable-report-flow
max_concurrency: 2
nodes:
  - node_id: source_stage
    agent_type: custom.document-analysis
  - node_id: writing_stage
    agent_type: custom.chapter-writer
    depends_on: [source_stage]
```

The identifiers above are illustrative; deployments register only the handler types they actually install.

## Current boundary and next integration

This increment supplies the registry abstraction and orchestrator compatibility. It does not yet register the production chapter-writing implementation, start a supervised worker process, or change the existing synchronous chapter-generation endpoint. Those require application lifecycle composition, provider/model permission context, and durable task result handling. They are the next integration increment, not capabilities claimed as complete here.

## Security and operations

- Never load executable Python code or import paths from user-editable workflow configuration.
- Only server-side composition may register handlers.
- Workflow configuration may select a registered agent type, but cannot supply callable code.
- Secrets are resolved by the model gateway/provider layer and must not be stored in workflow input or node output.
- Registry metadata is descriptive; API authorization and project membership remain enforced by existing service/repository layers.


## Runtime replacement semantics

When an AgentRegistry is supplied to WorkflowOrchestrator or WorkflowWorker, the runtime keeps the registry reference rather than copying its current entries. Explicit registration replacement therefore affects subsequent node resolutions without reconstructing the orchestrator/worker. A plain Mapping is still copied at construction to avoid surprising mutation of caller-owned dictionaries.

This is a process-local runtime capability, not a distributed hot-deployment mechanism. In a multi-worker deployment, each process must receive the same approved registry version through controlled application startup/reload. A running node retains the handler it resolved at the beginning of that execution; replacement affects later node claims/executions only.

## Durable worker registry semantics

- `WorkflowWorker` now retains the live `AgentRegistry` reference, matching `WorkflowOrchestrator`; a controlled handler replacement is visible to nodes claimed after the replacement.
- When callers provide a plain `Mapping`, the worker still takes an isolated dictionary snapshot. This avoids unexpected mutation through arbitrary mapping implementations.
- A handler already resolved for an executing node is not swapped mid-execution. Registry replacement affects subsequent handler resolution only.
- This is an in-process registry behavior, not cross-process hot deployment. Multi-worker deployments still require a coordinated release/reload policy.

## Worker service lifecycle

`WorkflowWorkerService` wraps the durable `WorkflowWorker` with async `start()` and `stop()` hooks. Startup is idempotent while running, shutdown signals the polling loop and awaits completion, and the service can be restarted after a graceful stop. It also supports `async with` ownership.

Example application integration:

```python
worker_service = WorkflowWorkerService(
    repository=asset_review_repo,
    handlers=agent_registry,
    worker_id=instance_worker_id,
    lease_seconds=configured_lease_seconds,
    idle_poll_seconds=configured_poll_seconds,
)
await worker_service.start()
# During application shutdown:
await worker_service.stop()
```

The service intentionally does not install default business handlers. The application must register the supported handler set before starting it; otherwise a worker could claim nodes that it cannot execute. This class is a lifecycle primitive and is not yet wired into `OctopServer` startup/shutdown or the chapter-generation endpoint.


### Empty-registry startup guard

`WorkflowWorkerService.start()` now refuses to start when its handler mapping is empty. The check is performed at start time (rather than construction time), so an `AgentRegistry` may be populated after service construction and before startup. This prevents an incompletely composed worker from claiming durable nodes and marking them failed solely because no handler was registered. The guard does not replace application-level handler/version validation.


## OctopServer worker ownership hook

`OctopServer.start_asset_review_worker(...)` now provides the application lifecycle ownership boundary for the durable Asset Review worker:

- It requires initialized shared database services and constructs the repository from the active database pool.
- It accepts only a server-composed handler mapping/registry; the worker service still rejects an empty registry.
- It is idempotent while the attached worker is running.
- Runtime teardown stops the attached worker before closing the shared database.
- Worker identity and lease/poll settings can be supplied explicitly or configured with `OCTOP_ASSET_REVIEW_WORKER_ID`, `OCTOP_ASSET_REVIEW_WORKER_LEASE_SECONDS`, and `OCTOP_ASSET_REVIEW_WORKER_POLL_SECONDS`. Values are range-validated.

This hook deliberately does not auto-start a worker or register a placeholder handler. The application must compose the chapter-generation handler and its permission/model revalidation contract before calling this hook. The dedicated asynchronous submission endpoint is now implemented, but deployments must still register the handler and start the worker explicitly; synchronous generation remains available as a separate execution path.


## Durable chapter-generation Agent adapter

The `chapter_generation_agent` module adds an application-composable adapter for durable chapter writing:

- `register_chapter_generation_agent(registry, server, ...)` registers a configurable Agent type and version. The default type is a module constant and can be overridden by deployment/application composition.
- The handler stores only report ID, section code, actor user ID, model reference and the explicit remote-model permission flag in task input. It does not persist report facts, prompt text, model credentials or generated report content in workflow input.
- At execution time it resolves the actor again through the live `OctopServer.app_runtime.user_manager`, checks the current user row's disabled flag, then delegates to the existing `generate_report_section` operation. That preserves the existing report/project role checks, report-state checks, confirmed-fact filtering, model authorization, response parsing and draft provenance logic.
- The durable Worker now supplies `workflow_run_id` and `node_execution_id` in handler context in addition to workflow/node identifiers.

The adapter is deliberately not auto-registered or auto-started. The application must compose the registry and call `OctopServer.start_asset_review_worker` only after the required handlers are registered. The dedicated `POST /reports/{report_id}/sections/{section_code}/generate-async` endpoint now queues a server-defined single-node workflow; clients cannot submit arbitrary workflow definitions or Agent types. It validates current project/report/section state and model authorization before enqueue, uses the existing creator-scoped idempotency key, and stores only report/section/actor identifiers plus model selection and explicit remote-model permission. The handler repeats actor, report, section and model checks at execution. The generic workflow run detail/list/cancel APIs provide task progress and cancellation. Manual retry remains a follow-up; current chapter-generation jobs use one attempt to avoid duplicate draft creation after an ambiguous worker lease loss.

A context-local execution scope now carries `workflow_run_id` and `node_execution_id` into all three model-invocation audit outcomes (success, failure and timeout). The scope is reset after handler completion and is empty for synchronous calls. This avoids exposing workflow identifiers as client-controlled request fields. The Dashboard's generic workflow task center can display these persisted runs; a dedicated chapter-generation submission control remains a frontend follow-up.
