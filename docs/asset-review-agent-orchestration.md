# Asset Review Agent Workflow Orchestration

## Design boundary

The orchestration engine is a generic execution primitive. It does not embed appraisal-specific chapters, institution names, field codes, model vendors, or report types. The application supplies a workflow definition and registers handlers by configurable `agent_type`.

Implementation: `src/octop/infra/asset_review/workflow_orchestrator.py`.

## Configuration contract

A workflow definition contains:

- `workflow_id`: configuration-owned workflow identifier.
- `max_concurrency`: upper bound for simultaneously executing nodes.
- `nodes`: a non-empty array of node definitions.
- `node_id`: unique node identifier within this workflow.
- `agent_type`: handler registry key, not a hard-coded business operation.
- `depends_on`: predecessor node IDs.
- `input_mapping`: maps handler input names to workflow input (`$input`), a top-level workflow input key, or a prior node output path (`$nodes.<node_id>.<path>`).
- `timeout_seconds`: per-attempt execution timeout.
- `retry.max_attempts` and `retry.delay_seconds`: bounded retry policy.

Example only (names are illustrative configuration values, not built-in agent types):

```yaml
workflow_id: report-production-v1
max_concurrency: 3
nodes:
  - node_id: source_analysis
    agent_type: document_analysis
    input_mapping:
      source_bundle: $input
    timeout_seconds: 900
    retry:
      max_attempts: 2
      delay_seconds: 1
  - node_id: fact_validation
    agent_type: fact_validation
    depends_on: [source_analysis]
    input_mapping:
      extracted_items: $nodes.source_analysis.items
    timeout_seconds: 300
  - node_id: section_composition
    agent_type: chapter_composition
    depends_on: [fact_validation]
    input_mapping:
      validated_facts: $nodes.fact_validation.confirmed
    timeout_seconds: 600
```

## Execution semantics

1. Parse and validate unique node IDs, dependency references, retry limits, timeouts and concurrency bounds.
2. Reject cycles before execution.
3. Execute independent nodes in the same topological layer concurrently, bounded by `max_concurrency`.
4. Pass each handler a read-only-by-contract context containing workflow/node identity, mapped input and dependency outputs.
5. Retry a failed handler up to its configured attempt limit.
6. Mark descendants of failed nodes as skipped; independent branches can still complete.
7. Return a structured execution result with node status, attempt count, output and error.

The current implementation is an in-process orchestration primitive. It is not yet a durable queue: process restarts do not recover running work, and task state is not yet persisted. The next infrastructure increment must add persistent task/run/event records, lease/heartbeat recovery, idempotency keys, cancellation and worker dispatch before production workloads rely on it.

## Extension rules

- Add a handler by registering an implementation under a configuration-selected `agent_type`; do not add appraisal business branches to the orchestrator.
- Put model provider, model identifier, prompt profile, tool allowlist, token budget and data-classification policy in model/agent configuration, not in node IDs or workflow code.
- Keep report template section codes and field mappings in template/standard-package data.
- Store generated artifacts and evidence references outside transient handler memory; return stable IDs and hashes in node outputs.
- Treat agent outputs as untrusted until schema validation, evidence validation and the required human/professional review gates complete.
- Never allow an orchestration result alone to approve, finalize or issue a valuation report.

## Verification

Unit coverage is provided in `tests/unit/asset_review/test_workflow_orchestrator.py` for dependency mapping, retry, bounded concurrency, independent branch execution, failure propagation and configuration validation.
