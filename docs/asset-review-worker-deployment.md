# Asset Review durable worker deployment

## Runtime composition

The application composes the Asset Review worker after the OCTOP control-plane
runtime is fully booted and the live `UserManager` is available. The current
composition registers the chapter-generation handler in an in-process
`AgentRegistry`, then attaches a supervised `WorkflowWorkerService` to
`OctopServer`. Server teardown stops the worker before closing shared database
services.

The workflow API remains server-owned: clients submit only report/section and
model authorization inputs. They cannot select handler import paths or provide
executable workflow definitions.

## Configuration

| Environment variable | Default | Meaning |
|---|---:|---|
| `OCTOP_ASSET_REVIEW_WORKER_ENABLED` | `1` | Enable worker composition on background-serving server instances. Set to `0`, `false`, `no` or `off` for web-only replicas. |
| `OCTOP_ASSET_REVIEW_WORKER_ID` | generated per server instance | Stable operator-supplied worker identity; use distinct values for independently supervised processes. |
| `OCTOP_ASSET_REVIEW_WORKER_LEASE_SECONDS` | `60` | Node lease duration, range 5–3600 seconds. |
| `OCTOP_ASSET_REVIEW_WORKER_POLL_SECONDS` | `1.0` | Idle polling interval, range 0.05–60 seconds. |

For multi-instance deployments, enable workers only on designated worker
instances if web and worker roles are separated. The database claim protocol
provides cross-process lease coordination; each process must have a distinct
worker ID. Do not run two independent processes with the same configured worker
ID.

## Current handler coverage

The production registry currently includes the durable chapter-generation
handler. It delegates to the existing chapter-generation operation and repeats
user-active, project-role, report-state, evidence and model authorization checks
at execution time. Model invocation audit events inherit the durable workflow
run and node execution identifiers through a context-local scope.

Other workflow agent types must be explicitly registered by application
composition before their queued nodes can be claimed. The worker does not
dynamically import handlers from workflow payloads.

## Retry and idempotency boundary

Chapter-generation nodes are intentionally configured for one attempt. The
chapter write and durable node acknowledgement are separate database
operations; if a worker loses its lease after writing a draft but before
acknowledging success, an automatic retry could create a duplicate draft.
Increase attempts only after generation has a repository-enforced idempotency
key or an equivalent atomic business-write/acknowledgement design.

## Operational verification

After deployment, verify:

1. The server log records the worker start and configured worker identity.
2. A submitted background chapter-generation task changes from queued to
   running and then succeeded/failed.
3. The chapter draft exists only once for the accepted execution.
4. Model invocation audit rows include the workflow run and node execution IDs.
5. Server shutdown stops the worker before database pool teardown.

A queued task remaining queued generally indicates that no worker process is
enabled, the process has not completed runtime boot, or the node's handler type
is not registered. Do not interpret API acceptance (HTTP 202) as proof that a
draft has been generated.


## Durable execution regression coverage

`tests/unit/asset_review/test_durable_worker_execution.py` exercises the
repository-backed worker path against a migrated SQLite database:

- A queued node is claimed, the registered handler receives the persisted
  workflow/node identifiers and input, and the output plus terminal workflow
  state and success event are persisted.
- A one-attempt node whose worker lease expires is marked failed and is not
  reclaimed for a second execution. This protects chapter generation's current
  no-automatic-replay policy from silently duplicating a business write.

These are regression tests committed with the implementation. They must still
be run in the project's supported test environment and supplemented by a
real application-startup test before declaring end-to-end acceptance.


## Server worker-composition regression coverage

`tests/unit/asset_review/test_server_worker_composition.py` adds focused
coverage for the `OctopServer.start_asset_review_worker()` ownership boundary:

- Confirms the active shared database is wrapped by the Asset Review repository
  and passed to the lifecycle service.
- Confirms worker identity, lease and poll settings are read from environment
  configuration, while explicit method arguments take precedence.
- Confirms a failed service start does not leave a partially attached worker.
- Confirms startup is rejected before shared services are ready and repeated
  starts are idempotent while the attached service is running.

This is a server composition unit test, not a full `OctopServer.start()`
boot-and-shutdown test. The full application startup path and real worker
execution still require supported-environment integration verification.


## Chapter-generation business-write idempotency

Durable chapter generation now passes the workflow node execution ID into the
existing chapter-generation operation as its business-write idempotency key.
The repository checks the report/section draft history inside the same
transaction that serializes the write, and persists the key in the draft's
existing provenance snapshot. If the same node execution reaches the draft
write again after a lost acknowledgement, the repository returns the original
draft rather than allocating another version.

This closes the duplicate-draft window after a successful business write. It
does not prevent a repeated model invocation if a worker fails before the
draft transaction commits; provider invocation deduplication and billing
idempotency remain separate concerns. The key is scoped to the report section
and is derived from the server-created durable node execution ID, never from
client input.


Regression coverage for the business-write boundary is in
`tests/unit/db/test_asset_review_repo.py`: the same execution key is submitted
twice with deliberately different generated content, and the repository must
return the original draft ID, version, content and persisted provenance key.
The chapter Agent adapter test also verifies that the server-created node
execution ID is forwarded as the generation idempotency key.


## Workflow task-list pagination

The project workflow-run list endpoint supports stable newest-first pagination
through `limit` and `offset` query parameters. The API accepts page sizes from
1 to 100 and non-negative offsets; invalid bounds return HTTP 422. Responses
include `has_more`, `limit` and `offset` so the Dashboard can request the
next page without loading the entire task history.

The repository applies a deterministic secondary key when timestamps match
and bounds direct repository reads independently. Each list entry currently
retains the established run representation for backward compatibility; the
detail endpoint remains the canonical way to refresh a single task's latest
node and event state. Pagination limits result count, but it does not yet
replace the per-run detail hydration with a dedicated summary projection.


## Workflow task-center summary projection

The project workflow-run list now uses a dedicated summary query rather than
calling the full run-detail loader for every row. It returns task identity,
workflow/project/report references, creator, status and lifecycle timestamps,
node counts by execution state, and the latest event timestamp. It deliberately
omits workflow input/configuration, node output payloads and event payloads.
This reduces per-page database round trips and avoids placing potentially
sensitive task input or output data in list responses.

The Dashboard report workspace now includes an Agent background-task panel
with status filtering, bounded previous/next page navigation and expandable
task details. Detail expansion calls the authorized single-run endpoint and
shows node state/attempts/failure text plus event type, actor and timestamp;
it does not render raw node outputs or event payloads. Project membership
authorization remains enforced by the API for both list and detail requests.


## Workflow cancellation audit trail

Cancelling a queued or running workflow now records an append-only
`node_cancelled` event for each node that was pending, waiting for retry, or
running when the cancellation transaction read the node set. Each event records
the node identifier, its prior state, attempt count, requesting actor and the
user-requested cancellation reason. The final `workflow_cancelled` event records
the number of affected nodes. This preserves per-node cancellation history
instead of relying only on the aggregate run status.

Cancellation revokes persisted node leases and prevents a stale worker from
acknowledging completion with its former lease token. It remains a cooperative
cancellation boundary: an external provider call or business side effect that
has already committed cannot be rolled back by changing the workflow state.
Consumers must therefore continue to use business-level idempotency and must
not interpret a cancelled run as proof that no external side effect occurred.
The regression test verifies node-level events and actor attribution; it has
not yet been executed in this development session.


## Structured workflow failure categories

Durable node failure events now include a bounded `error_category` field in
the event payload. The current taxonomy is:

- `timeout`: handler exceeded its persisted execution timeout.
- `validation_error`: handler raised a value/type validation exception.
- `handler_unavailable`: no application-registered handler exists for the node's agent type.
- `provider_error`: exception type/module identifies a model/provider integration failure.
- `execution_error`: other handler failures that cannot yet be classified more precisely.
- `worker_error`: reserved for explicit worker infrastructure failure reporting; generic handler exceptions are not mislabeled as worker failures.

The original bounded error text remains available for authorized task detail;
the category is intended for filtering, dashboards and operational triage. The
category is generated by server code and validated against the allow-list at
the repository boundary. It is not accepted as client-supplied workflow input.
This is an initial taxonomy: provider-specific adapters should eventually map
vendor error codes into stable categories without persisting credentials,
request bodies or sensitive provider responses. Regression tests cover timeout
classification and rejection of unsupported categories; tests have not yet
been executed for this increment.


## Worker cancellation and task cleanup

When a worker execution is cancelled by server shutdown or loses its lease,
the worker now cancels both the handler task and its lease-heartbeat task, then
awaits both task outcomes with exception collection. This ensures asynchronous
handler cleanup blocks (for example, closing provider streams or releasing
client resources) are given an opportunity to finish before the worker returns
or propagates cancellation. Cleanup exceptions are retrieved rather than left
as unobserved background-task failures.

Cancellation of the worker coroutine does not mark the durable node as
succeeded or failed. The persisted lease/state protocol remains authoritative:
a later lease-expiry recovery determines whether the abandoned execution can
be retried, and business handlers must retain idempotent side-effect boundaries.
A regression test models a handler with asynchronous cancellation cleanup and
asserts that cleanup has completed before worker cancellation is propagated.
The test has been committed but has not yet been executed in this development
session.


## Guarded manual workflow recovery

The API now exposes `POST /asset-review/workflow-runs/{run_id}/retry` for
manual recovery. It is intentionally conservative in this increment:

- The run must be in terminal `failed` state and contain exactly one node.
- That node must itself be `failed`; cancelled, running, pending, skipped,
  and successful nodes are not reset.
- The operation resets that node's attempt counter for a new retry cycle,
  clears its previous error/output and lease fields, and returns the run to
  `queued` atomically.
- The original node execution identity is retained and append-only
  `node_manual_retry_requested` and `workflow_manual_retry_requested`
  events record the operator and retry scope.
- Only an administrator, the run creator, or the owning project user may
  request the retry. Other project members cannot trigger it merely by being
  able to view the task.

Multi-node DAG recovery is rejected with HTTP 409. Replaying a failed node in a
DAG safely requires dependency-aware descendant analysis, side-effect policies
and explicit handling for already-succeeded downstream nodes. The endpoint
does not claim to provide those semantics yet. A manual retry is also not a
guarantee that an external model/provider call is deduplicated; business writes
must continue to use execution-scoped idempotency keys.

Regression coverage verifies authorization, event attribution, reset behavior
and rejection of multi-node runs. The test has been committed but has not yet
been executed in this development session.


The Dashboard task center exposes the retry action only for failed runs with
exactly one node. The API remains authoritative for authorization and state
validation. The repository uses a transactional compare-and-set on the failed
run and failed node; concurrent retry requests cannot both reset the same
execution. If either state update loses the race, the transaction rolls back
and the caller receives a conflict instead of duplicate retry audit events.

A concurrency regression test in `tests/unit/db/test_asset_review_repo.py`
submits two retry requests concurrently against the same failed run. It
expects exactly one successful requeue, one conflict, and exactly one pair
of manual-retry audit events. This test exercises the SQLite shared-connection
transaction serialization; PostgreSQL multi-connection contention should also
be covered by the integration test matrix before release.

## Read-only DAG recovery impact analysis

The workflow orchestration module now provides
`analyze_workflow_recovery(workflow_run)` for recovery planning. It validates
that the persisted runtime node set matches the configured DAG, computes the
transitive downstream closure of failed nodes, and returns:

- failed nodes and all affected downstream nodes in topological order;
- unaffected nodes that must not be replayed as part of the failed branch;
- downstream nodes still in pristine `pending` state with zero attempts;
- downstream nodes that are not pristine pending (for example succeeded,
  running, retry-wait, cancelled, failed, or pending with prior attempts);
- explicit operator-review and operator-approval flags.

The function is read-only. It does not change run/node state, clear leases,
rewrite outputs, or enqueue work. Every recovery plan requires explicit
operator approval, and automatic replay remains disabled even when all
downstream nodes are pristine. A succeeded downstream node is treated as a
blocker because replaying its ancestors could invalidate its output or repeat
external side effects. A node with prior attempts is also a blocker even if
its current state is pending.

Regression tests cover transitive dependency closure (including a diamond
DAG), preservation of unrelated/succeeded nodes, blockers for succeeded and
running descendants, and fail-closed handling of config/runtime node-set
mismatches and duplicate runtime IDs. These tests are committed but have not
been executed in this development session. The analysis API and Dashboard entry
point are now implemented; the separate human approval workflow is documented
below.


## 多节点失败恢复影响分析 API

- `GET /api/asset-review/workflow-runs/{run_id}/recovery-analysis` 对已持久化的 DAG 执行只读影响分析。
- 项目任务仅向项目成员开放；无项目归属的任务仅向创建者和系统管理员开放。未授权访问统一返回 404。
- 返回失败节点、传递下游影响节点、尚未执行的候选节点、阻断节点及不受影响节点。
- 响应不包含工作流原始输入、节点 output、错误详情或事件 payload，避免分析接口扩大敏感数据暴露面。
- 配置损坏或配置节点与持久化运行节点不一致时返回 409，不尝试修复或重放。
- `automatic_replay_permitted` 固定为 false，`requires_operator_approval` 固定为 true。此接口不修改任务状态、不清理租约、不重置尝试次数，也不入队。
- Dashboard 仅在失败的多节点任务详情中展示分析入口；分析结果用于人工判断，不提供自动恢复操作。


## 多节点工作流人工恢复审批（migration 047）

本能力只建立审批申请、独立审批和审计闭环；**审批通过不等于恢复执行授权，也不会自动重放节点**。

- SQLite/PostgreSQL migration 047 新增 `asset_review_workflow_recovery_approvals` 与 append-only `asset_review_workflow_recovery_approval_events`。
- 每个 workflow run 同时最多存在一条待处理申请；数据库部分唯一索引负责并发约束。
- 申请仅允许任务创建者、项目所有者或系统管理员发起；必须提供人工核查理由，且任务必须处于 failed 状态并存在失败节点。
- 审批仅允许项目所有者、专业审核人、独立审核人或系统管理员执行；申请人不得审批自己的申请。
- 驳回必须填写意见；审批人、决策时间、理由、分析快照和申请/审批/驳回事件均持久化。
- 审批时重新计算恢复分析，并与申请时快照比对；工作流状态或节点影响发生变化时返回 409，要求重新发起申请。
- 申请与审批接口均明确返回 `replay_enqueued: false`。审批结论不会清理租约、重置 attempts、改变节点状态或向 Worker 入队。
- 即使审批通过，当前 `automatic_replay_permitted` 仍为 false。后续若实现恢复执行，仍须先建立 Agent 节点副作用策略、幂等能力和恢复执行专用授权流程。


## Agent 节点业务副作用与幂等策略（migration 048）

工作流节点可在配置中声明 `recovery_policy`，不再依赖程序内按 Agent 类型写死恢复判断：

```json
{
  "side_effect_class": "idempotent_write",
  "idempotency_strategy": "node-execution-id",
  "idempotency_scope": "report-section"
}
```

支持的 `side_effect_class`：

- `read_only`：只读节点；仍需人工审批。
- `idempotent_write`：写入节点；必须同时声明 `idempotency_strategy` 与 `idempotency_scope`。
- `non_idempotent_write`：非幂等写入；恢复分析将其标记为策略阻断。
- `unknown`：默认值；缺少可靠声明时按未知副作用处理并阻断恢复候选资格。

Migration 048 将策略快照持久化到每个节点的 `recovery_policy_json`。恢复分析会校验工作流配置与持久化节点策略一致性；不一致时失败关闭。分析结果会列出受影响节点的副作用分类、策略评估和策略阻断节点。

当前章节生成 Agent 被保守标记为 `non_idempotent_write`：虽然章节草稿写入使用 node execution ID 做业务幂等保护，但模型供应商调用可能在业务写入前失败后再次发生，不能据此声称模型调用 exactly-once。

这些字段目前是审计与风险评估元数据，不会自动证明外部系统具备幂等能力，也不代表审批通过后可以重放。当前所有策略均不启用自动重放；后续必须增加可验证的幂等执行契约、外部副作用核对及恢复执行专用授权，才可考虑开放人工触发的恢复执行。


## 工作流外部副作用账本（migration 049）

Migration 049 新增持久化副作用账本与事件表：

- `asset_review_workflow_side_effects`：记录 run/node、业务 effect key、effect type、provider 配置引用、provider idempotency key、请求摘要、状态和外部结果引用。
- `asset_review_workflow_side_effect_events`：追加记录 prepared、submitted、succeeded、failed、unknown 生命周期事件。
- 数据库唯一约束同时保证同一节点的 effect key 不重复、同一 provider 配置下的 provider idempotency key 不被不同副作用复用。
- `prepare_workflow_side_effect` 仅接受声明完整 `idempotent_write` 策略的节点；同一 effect key 的请求摘要或 provider 契约发生变化时拒绝复用。
- `mark_workflow_side_effect_submitted` 使用状态 compare-and-set 消费一次性提交权；并发调用仅有一个调用方能取得 `dispatch_permitted=true`。
- `finish_workflow_side_effect` 记录成功、明确失败或结果不确定。超时等无法判断 provider 是否已执行的情况必须记录为 `unknown`。
- 已提交、已完成或 unknown 的副作用不会由账本自动重新提交；必须先通过 provider 查询接口或人工核对外部结果。
- 账本仅保存请求/响应 SHA-256 摘要、外部引用和错误分类，不保存原始请求、响应、提示词或业务敏感内容。

**调用方约束：** 必须先调用 prepare，再通过 submitted 的原子状态转换取得一次性 dispatch 权限，然后才允许向 provider 发请求；provider 调用必须传递同一稳定 idempotency key。若进程在 submitted 后崩溃，账本状态不能证明请求是否到达 provider，应进入人工/对账流程，不可自动重发。

本轮仅完成通用账本和 Repository 状态机，尚未把所有模型网关、文件存储或外部业务 API 适配器接入该账本，也未实现自动副作用对账。不得据此宣称端到端 exactly-once。


## Provider 对账适配器与只读核查 API

当前增量增加 `side_effect_reconciliation.py`，提供可显式注册的 Provider 查询适配器契约：

- `ProviderReconciliationAdapter` 定义异步只读查询契约：按 provider 幂等键及可选外部引用查询既有操作，不得创建或重放操作。
- `ProviderReconciliationRegistry` 通过显式 provider 配置引用注册适配器；重复注册默认拒绝。
- `ProviderReconciliationResult` 只允许携带状态、外部引用、响应摘要和错误分类，不承载原始 provider 响应。
- `reconcile_workflow_side_effect` 只对 provider 明确确认的 succeeded/failed 结果写入账本；pending、not_found、unknown 均不改变账本状态、不授予重放权限。
- provider 返回 not_found 不能直接证明请求未被处理，因为查询接口可能存在最终一致性延迟。必须保持待核查状态。
- 对账确认可将 submitted 或 unknown 状态推进为 succeeded/failed，并追加账本事件；不允许由对账服务发起新的 provider 写操作。

新增只读接口：

`GET /api/asset-review/workflow-runs/{run_id}/side-effects`

支持可选 `node_execution_id` 过滤，按项目权限隔离。响应剔除 provider 幂等键、请求/响应摘要及事件元数据，只展示必要状态和事件索引。

**部署边界：** 当前提供适配器协议、注册中心和对账服务，但尚未绑定具体模型供应商、文档存储或外部业务 API，也尚未把注册中心注入生产 Server composition。没有已注册适配器时服务 fail-closed；不得把本地只读评估称为 provider 对账已完成。


## Provider reconciliation lookup timeout and identity guard

Provider reconciliation lookups are bounded by a configurable per-call timeout
(default 15 seconds; accepted range 0.1–300 seconds). A timed-out lookup returns
`lookup_timed_out` without changing the side-effect ledger and without granting
submission or replay permission. The adapter call is cancelled by the async
timeout boundary; adapters should still use bounded HTTP/client timeouts and
close their own resources correctly.

A reconciliation request must include the persisted effect ID, provider
configuration reference and non-empty provider idempotency key. Incomplete
identity returns `invalid_lookup_contract` without calling the adapter. This
prevents a provider adapter from accidentally performing a broad or ambiguous
lookup. Neither timeout nor missing identity proves that the provider did not
execute the original operation; the effect remains pending external verification.


## Chapter-generation cancellation and ambiguous provider outcomes

A local coroutine cancellation (including Worker shutdown or lease-loss
cancellation) does not establish that a remote model provider stopped processing
the request. Chapter generation now writes a model-invocation audit record before
propagating cancellation, using the existing `timed_out` storage status and the
explicit error category `cancelled_outcome_unknown`. Provider timeout is
similarly tagged `timeout_outcome_unknown`. These labels mean the remote outcome
is ambiguous; they are not proof of provider-side cancellation or failure.

The cancellation path does not retry the model call, does not create a chapter
draft, and does not mark an external side effect as failed. The invocation audit
contains only prompt/response digests and metadata, never raw prompt or response
content.


## Model invocation timeout configuration

Chapter-generation model calls use the validated environment variable
`OCTOP_ASSET_REVIEW_MODEL_TIMEOUT_SECONDS`. The default is 150 seconds and the
accepted range is 1–1800 seconds. The value is read for each invocation so
deployments can tune provider latency without changing application code. Invalid,
non-finite or out-of-range values fail closed with a service-configuration error;
they are not silently clamped. The timeout only bounds the local await and does
not prove that a provider stopped processing a timed-out request.


## Configuration-driven model provider registry

Asset Review chapter generation resolves the selected `provider/model`
reference through an in-process `ModelProviderRegistry` instead of constructing
the chat model directly in the business route. The registry is populated from
enabled provider/model configuration rows and delegates construction to OCTOP's
existing model factory adapter. It contains no vendor-name conditionals.

Optional per-model `capabilities` declarations support the boolean fields
`chat`, `streaming`, `structured_output`, `tool_calling`,
`provider_idempotency_keys`, and `lookup_by_idempotency_key`. Missing advanced
capabilities default to false. Idempotency-key lookup cannot be declared unless
provider idempotency-key support is also explicitly declared. No capability is
inferred from a provider name, protocol, or successful model construction.

Local/remote classification continues to use OCTOP's existing endpoint
classification and existing project sensitivity / explicit remote opt-in checks.
The registry is process-local and rebuilt from current provider configuration
for each chapter model selection. Persistent capability administration,
health-based routing, and cross-process registry synchronization remain future
work.


## Provider-agnostic model invocation service

Chapter generation now executes the selected model through
`ModelInvocationService` using a typed `ModelInvocationRequest` and
`ModelInvocationResult`. The request carries the configured model reference,
operation name, message sequence and validated timeout; the result carries the
provider response and measured latency. Timeout and cancellation exceptions
propagate unchanged to the API boundary, where existing audit behavior records
ambiguous provider outcomes. The service deliberately does not make
authorization, remote-data decisions, or idempotency claims; those remain
separate application/provider contracts.

The service is independent of Asset Review report entities and can be reused by
future review and quality-control Agents. Token usage and response digests
continue to be extracted at the application audit boundary in this increment;
the next integration step is to centralize those audit fields without losing
project/report/workflow attribution.


## Model invocation telemetry summary

The project API exposes an aggregate view at
`GET /api/asset-review/projects/{project_id}/model-invocation-summary`.
It is available only to project members (or administrators) and supports an
optional `report_id` plus Unix-second time bounds:

- `created_after`: inclusive lower bound on invocation creation time.
- `created_before`: exclusive upper bound on invocation creation time.

The response aggregates invocation counts by outcome, observed input/output/
total token counts, average latency, and breakdowns by configured model
reference and operation. `usage_reported_count` indicates how many invocations
included a provider-reported total-token value; a zero token sum must not be
interpreted as proof that no tokens were consumed when providers omit usage
metadata.

These metrics are operational telemetry, not a billing ledger. No currency
amount is estimated because model prices, currency, cached-token treatment,
discounts and provider billing adjustments are deployment-specific and are not
yet represented by a versioned pricing configuration. Raw prompts and model
responses are never included in the summary.


## Versioned model pricing configuration and cost estimation

The optional pricing module `octop.infra.asset_review.model_pricing` provides a
provider-neutral `ModelPricingRegistry`. Deployments supply explicit entries
for `provider/model`, pricing version, uppercase ISO-style currency code,
input/output price per million tokens, optional cached-input price, and
effective Unix-second interval. The code contains no vendor/model price defaults.
Overlapping effective intervals and duplicate versions for the same model
reference are rejected.

`estimate_model_cost` uses decimal arithmetic and returns the applied pricing
version and currency. It estimates only when both input and output token counts
are known. Missing usage produces a non-estimated result rather than a zero-cost
claim. Cached input tokens require a configured cached-token rate and must not
exceed total input tokens. The estimator does not account for provider-specific
discounts, taxes, currency conversion, batch pricing, image/audio units, or
billing adjustments; these require explicit future pricing dimensions and
provider billing reconciliation before the result can be treated as an invoice.
This increment is a configuration/estimation foundation and is not yet wired
into the model invocation write path or dashboard.


## Versioned model cost persistence (migration 050)

Model invocation rows can retain the exact pricing context used for an estimate:
pricing version, currency, effective timestamp, immutable rate snapshot, cached
input token count, per-category cost strings, total cost and pricing status.
Amounts are stored as decimal text to avoid SQLite floating-point aggregation
and preserve decimal representation across SQLite/PostgreSQL. The snapshot
contains pricing metadata only, never prompts or model responses.

The repository accepts explicit pricing results; it does not invent vendor
prices or infer rates from provider names. Existing invocations and calls
without an applicable configured price remain not_estimated. Calls with
incomplete usage can be marked usage_incomplete; missing effective pricing can
be marked pricing_unavailable. These states are not treated as zero cost.

The project cost-summary API returns estimates grouped by currency, then model
and pricing version. It never adds USD to EUR or other currencies. Totals use
decimal arithmetic and are application estimates only, not provider invoices,
taxes, discounts, foreign-exchange conversion or settled charges.

The live chapter-generation invocation path is not yet wired to a
deployment-provided ModelPricingRegistry. This increment establishes the
storage and reporting contract first; live calls may remain unpriced until
explicit registry injection and usage-metadata normalization are implemented.


## Deployment pricing registry and live invocation cost capture

The live chapter-generation audit path now optionally loads a deployment-owned
JSON pricing file from `OCTOP_ASSET_REVIEW_MODEL_PRICING_FILE`. The file may
contain either an array of pricing entries or an object with an `entries`
array. It is bounded to 1 MiB and validated by the same version/overlap/rate
rules as the in-process registry. No vendor or model rates are shipped as
defaults. An unset path means calls remain `not_estimated`.

Example deployment file:

```json
{
  "entries": [
    {
      "model_ref": "provider/model",
      "pricing_version": "contract-2026-01",
      "currency": "USD",
      "input_per_million": "2.5",
      "output_per_million": "10",
      "cached_input_per_million": "0.5",
      "effective_from": 1798761600
    }
  ]
}
```

The invocation service normalizes the canonical `cached_input_tokens` usage
field in addition to input/output/total tokens. The chapter-generation audit
resolves the price effective at invocation start, estimates using Decimal
arithmetic, and persists the immutable rate snapshot and cost components in
the same audit row. Missing or malformed usage produces `usage_incomplete`;
no matching price produces `pricing_unavailable`; no configured pricing file
produces `not_estimated`. Pricing load/estimate errors do not block report
generation. The price snapshot contains only rate metadata, never prompt or
response content.

Only the canonical cached-token field is normalized in this increment.
Provider-specific cached-token aliases require explicit adapter normalization
and are not guessed. The estimate remains an application estimate, not an
invoice or settled provider charge.


When a configured price distinguishes cached input tokens but the provider
does not report the canonical cached-token count, the invocation is marked
`usage_incomplete` and no total is estimated. The system does not assume that
all input tokens were uncached. Invalid cached-token counts are likewise
excluded from estimation rather than being silently clamped.


## Project model cost dashboard

- The project workspace exposes a cost summary panel backed by `GET /api/asset-review/projects/{project_id}/model-invocation-cost-summary`.
- The panel displays pricing-status counts, currency-separated estimated totals, and model/pricing-version breakdowns.
- Currency totals are never combined. No exchange-rate conversion is implied.
- Amounts are application-side estimates based on captured token usage and the effective deployment pricing configuration; they are not provider invoices or settled charges.
- The dashboard does not expose prompt or response content. Project membership checks remain enforced by the summary API.
- Optional API filters support report ID and an exclusive time window (`created_after`, `created_before`); invalid time windows return validation errors.
- Pricing administration remains deployment-owned through the versioned JSON configuration file. The dashboard is read-only and does not mutate pricing files or historical invocation snapshots.


### Workflow-level model cost attribution

- The project cost summary additionally groups estimated calls by workflow run and operation, and by operation alone.
- Workflow-linked calls retain the persisted `workflow_run_id`; calls made outside a durable workflow are represented with a null workflow ID and labeled as direct calls in the Dashboard.
- Grouping remains currency-specific. A workflow that used more than one currency produces separate rows; no cross-currency total is calculated.
- Only invocations with `pricing_status=estimated` and a persisted total cost contribute to amount totals. Incomplete usage, unavailable pricing and unestimated calls remain visible in the pricing-status counters but are not treated as zero-cost estimates.
- The grouping uses existing invocation attribution columns from migration 046; no schema migration or prompt/response retention was introduced.


## Project model budgets and threshold status

- Migration 051 introduces project-scoped model budgets for both SQLite and PostgreSQL deployments.
- A budget defines a three-letter currency code, a positive decimal amount, a half-open Unix timestamp period `[period_start, period_end)`, an enabled flag, and a configurable list of percentage thresholds.
- Enabled budget periods for the same project and currency cannot overlap. Different currencies have independent budget periods. Project-row locking serializes concurrent budget writes before the overlap check.
- Budget writes are restricted to project owners and administrators. Project members can read budget status subject to the existing project visibility checks.
- Consumption includes only model invocations with `pricing_status=estimated`, a persisted total cost, matching currency, and a call timestamp inside the configured period. Other pricing statuses are not interpreted as zero-cost estimates.
- Thresholds are currently informational state in the API and Dashboard. Reached thresholds are calculated from estimated consumption; this increment does not send email/webhook notifications, block model calls, or enforce hard spending limits.
- No default currency, amount, period length, or threshold policy is imposed by the backend. The Dashboard supplies an editable threshold list as a user-selected configuration value.
- Amounts are stored as decimal strings and aggregated with Decimal arithmetic. Different currencies are never converted or combined.


## Model budget revision history and audit

- Migration 052 adds an append-only `asset_review_model_budget_revisions` table for budget configuration snapshots.
- Every successful budget create/update records the actor, action, timestamp and a normalized snapshot in the same database transaction as the budget write. Failed writes do not create revision rows.
- Revision actions distinguish `created`, `updated`, `enabled` and `disabled`. Snapshots include currency, amount, half-open period, configured thresholds and enabled state; no model prompts, outputs, provider credentials or raw invocation payloads are stored.
- The project-scoped history endpoint is `GET /projects/{project_id}/model-budgets/{budget_id}/revisions`, with bounded pagination (`limit` 1–200 and non-negative `offset`). Existing project membership visibility checks apply.
- The Dashboard exposes the immutable revision list from each budget row. It currently displays the acting user ID; resolving user display names can be added through a separately permission-checked identity join.
- Revision history is audit evidence, not a financial ledger. Historical consumption is still recalculated from immutable model invocation pricing snapshots; budget edits do not rewrite prior invocation costs.


## Model cost attribution by durable Agent node

Project cost aggregation now uses the existing invocation-to-workflow-node
foreign key to expose an additional `estimated_by_agent_node` projection.
Each group is scoped by currency, workflow run, node execution, persisted node
identifier, registered agent type, model reference, pricing version and
operation. The node metadata is joined from the durable workflow-node record;
no second copy of the agent identity is accepted from model-provider payloads.

Direct model calls without a durable workflow/node remain visible with null
workflow and node identifiers. They are not assigned to a synthetic Agent
node. Only rows with `pricing_status=estimated` and a non-null cost contribute
to amounts; incomplete or unavailable pricing remains visible only in the
existing pricing-status counts. Currency groups remain separate.

This projection reuses migration 045 workflow-node metadata and migration 046
invocation attribution. No new migration or hard-coded Agent catalogue is
introduced. Agent version is not presented because the durable node schema
does not currently persist a normalized Agent version; adding that dimension
requires a separately versioned registry/runtime contract rather than
inferring it from arbitrary workflow JSON.

The Dashboard cost panel includes a paginated Agent-node breakdown. Repository
regression coverage verifies that a model invocation linked to a durable node
is attributed to its persisted node ID and agent type, while a direct call
remains explicitly unassigned. Tests are committed but must be run in the
supported development/CI environment before this increment is accepted.


## Model budget alert event lifecycle

Migration 053 adds project-scoped budget alert event records and an append-only
status history. The event evaluator is an explicit manager-authorized command;
ordinary budget list and cost-summary reads remain read-only.

The evaluator considers enabled budgets and only estimated model invocations
with a non-null cost in the budget's half-open period and matching currency.
It creates `threshold_reached` events for each configured threshold already
reached, and a separate `over_budget` event when consumption exceeds the
budget. Each event key includes the budget identity, period bounds and
threshold discriminator. A unique project/event-key constraint makes repeated
and concurrent evaluations idempotent.

Events retain the observed budget, consumed amount, consumption percentage,
currency and period as a point-in-time snapshot. Re-evaluation does not rewrite
an existing event snapshot or create another event for the same key. A changed
budget period or newly configured threshold has a distinct key. Events are
not automatically resolved when usage or budget configuration later changes;
the immutable observation and operator disposition remain separately visible.

Project members can list events with status filtering and pagination.
Project managers can run evaluation and change event status among
`open`, `acknowledged` and `closed`. Every actual status transition writes
an append-only history row with actor, action, comment and timestamp; repeating
the current status is a no-op. The Dashboard exposes evaluation, filtering,
acknowledgement, closure, reopening and status history.

This increment does not send external notifications and does not block model
calls when a threshold or budget is exceeded. Automated scheduling, notification
delivery and any enforcement policy remain separate operational/business
decisions. Regression tests cover SQLite migration, threshold and over-budget
event creation, currency isolation, repeated-evaluation idempotency, status
history, project isolation, API authorization and Dashboard request contracts;
they have been committed but must run in the supported CI environment before
acceptance.


## Model invocation detail query and cost traceability

The project model invocation endpoint supports bounded server-side pagination
(`limit` 1–200 and non-negative `offset`) and optional filters for report,
workflow run, node execution, invocation status, pricing status, model reference
and the half-open creation-time interval. The response includes the matching
total count so clients can page without loading the complete audit history.

Returned fields are invocation telemetry and pricing metadata only: invocation
and project/report/workflow/node identifiers, actor, model and operation,
status, latency, token usage, pricing version/currency/snapshot, estimated cost
components, error category and timestamps. Prompt and response bodies are not
stored or returned; prompt/response hashes and version identifiers remain
metadata, not content.

The Dashboard model cost view uses the same report and date filters as the
summary, adds invocation and pricing status filters, and renders server-paged
detail rows. Estimated costs are displayed only when a recorded total and
currency exist. Usage-incomplete, unavailable and not-estimated calls remain
visible without being coerced to zero cost. Workflow and node identifiers
provide drill-through correlation keys for the existing workflow task center;
this increment does not expose or infer node details from untrusted model
payloads.


## Provider billing import staging (migration 054)

Provider billing exports are staged through a provider-neutral mapping profile.
Each profile is scoped to a project and identified by a provider key plus an
immutable mapping version. The profile maps normalized fields to source field
paths; nested paths use dot notation. Required normalized fields are the
external record key, model reference, operation, occurrence timestamp, currency
and amount. Optional fields include provider request ID and input/output tokens.
Changing a mapping requires publishing a new version; an existing version cannot
silently change its interpretation.

The initial import API accepts a JSON array of provider records and stores:
- the provider-neutral normalized fields used by reconciliation;
- the original row and normalized row for traceability;
- row-level validation errors and an initial match status;
- the import filename, mapping version, counts and a server-computed SHA-256
  fingerprint of the canonical JSON payload.

The payload is bounded by the deployment's configured upload-size limit and
the import endpoint caps each request at 10,000 rows. Duplicate external record
keys are quarantined as invalid rows rather than causing the entire import to
fail. Repeated imports with the same project, provider, payload fingerprint and
mapping version return the existing import batch.

Only project owners (or administrators) can create mapping profiles or stage
imports. Project members can view the staged imports and their line details.
Original provider rows may contain commercially sensitive billing metadata and
remain protected by project membership checks. Do not place prompt text,
model responses, API keys or other credentials in provider billing exports.

This increment intentionally stops at staging and structural validation.
It does not yet parse uploaded CSV/XLSX files, reconcile provider request IDs or
usage against model invocation records, calculate financial variances, or accept
a batch as an accounting result. The Dashboard currently provides a generic
JSON-record entry surface; provider-specific file parsers and matching rules
must be introduced as separately configured adapters rather than inferred from
provider names.


Billing-to-model-provider association

Each billing mapping profile may specify `model_provider_name`, which must exactly identify the configured OCTOP model-provider name used in model references. This is deliberately separate from the billing `provider_key`: the former identifies the platform model integration, while the latter identifies the billing export source. The association is versioned with the mapping profile and is immutable within a mapping version. Leave it unset only for legacy staging workflows; reconciliation must not infer a provider association from an arbitrary billing key.


Provider billing reconciliation (migration 056)

Reconciliation is explicitly triggered by a project manager. The first matching strategy is exact provider request ID within the same project. A mapping profile must declare the OCTOP model provider name; the invocation model reference must begin with that exact configured provider name followed by a slash. Model reference and operation are checked exactly, and token counts are compared when both sides provide them. Multiple invocations with the same request ID are marked ambiguous. Missing request IDs are unmatched; no time-window or model-name-only fallback is used.

A unique identity match stores the linked invocation and compares estimated cost only when the invocation has an estimated total and the currency codes match. A currency mismatch or unavailable estimate is recorded as a comparison state, not converted or treated as zero. A compared variance is informational and does not automatically reject the line, accept the import as an accounting result, change model cost records, or block report generation. An invocation already linked to another billing line is not linked again.

Every evaluated line receives an append-only reconciliation event with the strategy, candidate count, result, metadata mismatch list and cost-comparison detail. Reconciliation is idempotent for rows no longer pending; PostgreSQL locks the import row while processing. Manual confirmation, rejection, rematching and configurable fallback tolerances remain later work.


Human billing-line review

Project owners and authorized project administrators can submit a manual decision for a reconciled billing line. A confirmation must identify one model invocation in the same project; the selected invocation cannot already be confirmed against another billing line. A rejection moves the line to ignored and clears its invocation link. Both decisions require a non-empty rationale and append a manual decision event containing the previous status, prior discrepancy evidence, selected invocation (when confirming), actor and timestamp. Pending lines must first pass through reconciliation. The review operation does not accept or post a billing batch to an accounting ledger.


## SLA billing notification delivery worker

The billing notification outbox has a separate lifecycle-managed worker. It is
independent of the report-generation workflow worker and claims only channel
keys registered in the process-local
`BillingNotificationProviderRegistry`. A channel with no registered provider
remains pending; it is never claimed and converted into a delivery failure.

External delivery is disabled by default. The worker starts only when
`OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ENABLED=1` is explicitly configured
and at least one provider has been registered by application startup
composition (for example, an approved extension startup hook). If the flag is
enabled without a provider, startup fails fast rather than silently consuming
outbox rows.

### Runtime configuration

| Environment variable | Default | Allowed range / purpose |
|---|---:|---|
| `OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ENABLED` | `0` | Explicit opt-in; web-only instances leave disabled |
| `OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ID` | Instance-derived | Stable operator-supplied worker identity is recommended |
| `OCTOP_ASSET_REVIEW_NOTIFICATION_LEASE_SECONDS` | `60` | 5–3600 seconds |
| `OCTOP_ASSET_REVIEW_NOTIFICATION_POLL_SECONDS` | `2.0` | 0.05–60 seconds |
| `OCTOP_ASSET_REVIEW_NOTIFICATION_BATCH_SIZE` | `20` | 1–200 records |
| `OCTOP_ASSET_REVIEW_NOTIFICATION_SEND_TIMEOUT_SECONDS` | `30.0` | 0.1–3600 seconds and strictly shorter than the lease |
| `OCTOP_ASSET_REVIEW_NOTIFICATION_RETRY_BASE_SECONDS` | `60` | Exponential retry base |
| `OCTOP_ASSET_REVIEW_NOTIFICATION_RETRY_MAX_SECONDS` | `3600` | Retry delay ceiling; must be no less than the base |
| `OCTOP_ASSET_REVIEW_NOTIFICATION_MAX_ATTEMPTS` | `5` | 1–100 attempts before dead-letter state |
| `OCTOP_ASSET_REVIEW_NOTIFICATION_EVALUATION_INTERVAL_SECONDS` | `60` | 5–86400 seconds between automatic rule scans |
| `OCTOP_ASSET_REVIEW_NOTIFICATION_EVALUATION_BATCH_SIZE` | `500` | 1–5000 candidate notifications per scan |

All settings are environment-driven and validated at startup. No channel name,
credential, recipient, template, reminder count or organization-specific rule
is embedded in the worker.

### Provider contract and registration

A provider implements an asynchronous `send(notification)` method and is
registered against an explicit channel key through
`OctopServer.register_asset_review_notification_provider(channel_key, provider)`.
Startup composition must register the provider before the notification worker
is started. No email, SMS, enterprise-chat or other external provider ships
enabled by default.

The notification passed to a provider contains a stable `notification_id`
and `dedupe_key`. Provider implementations must use one of these as their
remote idempotency key where the destination supports it. Delivery is
**at-least-once**, not exactly-once: if a remote system accepts a message but
the process exits before the database records success, a later lease recovery
may retry it.

The worker periodically evaluates enabled project rules across projects
using the configured scan interval and batch size, then claims only registered
channel keys. Manual API scans and scheduled scans share the same deduplication
key, so concurrent evaluation is idempotent. The worker uses database leases
and PostgreSQL `SKIP LOCKED` claims for competing workers, and writes every
claim, failure, retry, delivery and dead-letter transition to the append-only
event history. Provider exceptions and timeouts are retried with bounded
exponential backoff. The send timeout must remain shorter than the lease to
reduce duplicate concurrent sends. A provider should still enforce idempotency
because remote acceptance cannot be made atomic with the local database
transaction.

A project-scoped delivery summary API reports queued/processing/sent/retryable
failure/dead-letter/cancelled counts, terminal delivery success and failure
rates, average delivery time, and channel/task-type breakdowns. It does not
expose notification payloads or credentials. The Dashboard displays these
aggregates alongside the rule and outbox controls.

### Deployment topology and safety

The worker is hosted by `OctopServer` and is stopped before shared database
teardown. A deployment may run a dedicated background-enabled OCTOP instance
or enable the worker on selected application replicas; web-only replicas should
set the flag to `0`. Multiple enabled replicas can compete safely through
database leases, but they must share the same database and register compatible
provider implementations and credentials.

The default remains disabled. Do not enable the flag until a real provider,
secret management, consent/recipient policy, network egress policy and
operational monitoring have been reviewed. Notification delivery is best-effort
and must never block report writing, review decisions or report issuance.

### Pre-send task and lease revalidation

After claiming an outbox row and immediately before calling a provider, the
worker rechecks the notification lease owner/expiry and the current review-task
state and deadline in a database transaction. If the task is no longer active
or its deadline differs from the deadline captured by the notification, the
processing notification is cancelled, its lease is released and an immutable
cancellation event is recorded. A worker whose lease has expired or been
reassigned does not send the notification.

This is a best-effort guard against changes committed between claim and send.
The task can still change after the validation transaction commits and before
the remote provider accepts the message; local database state and a remote
notification API cannot be committed atomically. Providers should therefore
keep messages concise and include a link to the live task state where supported.


### Manual dead-letter replay

A dead-letter notification can be requeued through the project-scoped
`POST /api/asset-review/projects/{project_id}/billing-notifications/{notification_id}/replay` endpoint.
Only a project owner or OCTOP administrator may perform this operation, and a
1–4000 character rationale is required. The repository rechecks that the task
is still active and that its current deadline matches the deadline captured by
the notification; stale notifications cannot be replayed. The operation resets
the current retry counter and makes the notification immediately eligible.
It also rotates the provider-facing deduplication key for the new delivery cycle,
while retaining all prior delivery events; retries within that cycle keep the
new key stable. An immutable `retried` event records the actor, rationale,
previous attempt count and old/new deduplication keys. A notification that is no
longer in `dead` state cannot be replayed again.


### Provider failure classification and worker metrics

Provider adapters may raise `BillingNotificationDeliveryError` with a stable
category, retryability and optional retry-after delay. The convenience errors
`BillingNotificationRateLimited` and `BillingNotificationPermanentError` cover
rate limiting and non-retryable rejections. Exponential backoff is bounded by the configured maximum; an explicit
provider `Retry-After` value is treated as a minimum and may exceed that cap. Non-retryable failures go directly to the dead
letter state and require the audited manual replay procedure after remediation.
Unclassified exceptions remain retryable and use exponential backoff.

The worker exposes a process-local `metrics` snapshot with iteration/claim/
success/failure/dead-letter/cancel-before-send counters, last success/error
timestamps, last error category and failure counts by category. These counters
reset when the worker process restarts; they are operational health signals, not
a durable financial or delivery audit ledger. Durable per-attempt outcomes
remain in the notification event history.


### Worker health endpoint

OCTOP administrators can query the process-local notification worker snapshot through `GET /api/asset-review/notification-worker/health`. The response reports whether the worker is disabled, running or stopped; the worker identity; registered channel identifiers; and the worker's in-memory counters and recent error/success timestamps. The endpoint is administrator-only because it reports process-level operational information rather than project-scoped business data. It does not expose provider credentials, notification payloads or recipient addresses. A disabled worker is a valid state when the deployment has not explicitly enabled external delivery. Metrics reset when the process restarts; use the append-only notification event history for durable delivery evidence.


### Per-channel concurrency and send pacing

Each registered channel may receive a policy through
`OCTOP_ASSET_REVIEW_NOTIFICATION_CHANNEL_POLICIES_JSON`, a JSON object keyed
by the exact registered channel identifier. Each value supports
`max_concurrency` (1 through the configured batch size) and
`min_interval_seconds` (0 through 3600). Unspecified channels default to one
in-flight delivery and no additional pacing. The worker claims no more rows
for a channel than its configured concurrency permits; when pacing is enabled,
it also bounds the claimed count so the last scheduled send can start before
the original lease has insufficient time remaining for the configured send
timeout. This avoids building an unleased in-memory backlog behind a per-channel concurrency cap.

These limits are process-local. With multiple worker replicas, each replica
applies its own policy independently; the aggregate concurrency and rate can
therefore multiply by the number of enabled replicas. This configuration is
not a cluster-wide quota. A provider with a strict account-wide quota must
also enforce it at the provider adapter or use a shared distributed limiter;
no Redis dependency or global quota guarantee is implied by this setting.

Example (replace the channel identifier and values with deployment-approved
settings):

```json
{
  "internal.chat": {
    "max_concurrency": 3,
    "min_interval_seconds": 0.2
  },
  "internal.email": {
    "max_concurrency": 2,
    "min_interval_seconds": 0
  }
}
```


### Active delivery lease renewal

While a provider request is in flight, the worker renews its outbox lease at a
fraction of the configured lease duration. Renewal is conditional on the same
worker still owning an unexpired processing row and the underlying review task
remaining active with the same captured deadline. If ownership or task
eligibility is lost, the worker cancels the local provider coroutine and does
not record a successful delivery. Provider adapters must still use the stable
notification idempotency key: cancellation of a local coroutine cannot prove
that a remote service did not already accept a request. Lease renewal is a
coordination safeguard, not an exactly-once guarantee.


## Durable notification worker health

Migration 066 adds a process registry for notification workers. Each worker
persists its worker identifier, host, process ID, lifecycle state, start time,
heartbeat timestamp, last operational metrics snapshot and most recent
iteration error category. A graceful stop records a terminal stopped state.
If a process exits unexpectedly, its last row remains running; operators and
read APIs can classify it as stale by comparing the heartbeat timestamp with
a deployment-selected stale threshold. The threshold is deliberately not a
schema constant and is supplied by the caller of the repository query.

The registry is an operational snapshot, not an immutable audit log and not a
leader-election mechanism. Migration 067 adds a per-process `instance_token`
that fences stale processes. Only the process holding the current token may
refresh or stop that worker row. A second process using the same logical
`worker_id` is rejected while the current heartbeat is fresh; a new process
may take over after the configured stale threshold or after a graceful stop.
Use distinct stable worker IDs per replica in normal deployments so each
replica remains independently attributable. Heartbeats are
refreshed after each worker iteration and during long provider deliveries when
the delivery lease is renewed, so a healthy long-running send is not reported
stale merely because the provider call has not returned yet.


### Operations API

OCTOP administrators can query the persisted worker registry at
`GET /api/asset-review/notification-workers/health`. The response includes
worker identity, host/process attribution, lifecycle state, last heartbeat,
metrics snapshot and a derived `health_status`. A running worker whose last
heartbeat is older than the configured threshold is reported as `stale`.
The threshold is controlled by
`OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_STALE_AFTER_SECONDS` (default 180,
range 5–86400 seconds). Non-administrator users receive HTTP 403. The existing
`GET /api/asset-review/notification-worker/health` endpoint remains the
current OCTOP process-local view; the plural `notification-workers` endpoint
is the persisted cross-process registry view.


### Worker instance fencing

Migration 067 adds `instance_token` to the worker registry. Each process
incarnation creates a fresh random token at startup. The database performs a
conditional upsert: the same token may refresh its heartbeat, while a different
token may claim the logical worker ID only when the previous row is terminal
or its heartbeat is older than the configured stale threshold. If another
active process owns the ID, startup fails with an explicit identity-conflict
error. A process that has been fenced out stops its delivery loop and cannot
overwrite the new owner's health row during a late heartbeat or shutdown.
The token is internal and is intentionally omitted from the admin health API.
This is a database-backed ownership fence, not a distributed lease for all
worker operations; notification delivery still relies on its separate
per-notification outbox lease and provider idempotency contract.


### Dedicated foreground process

OCTOP provides a dedicated CLI entry point for notification delivery:

```bash
octop asset-review-notification-worker --worker-id ${OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ID}
```

The command boots the normal OCTOP control-plane runtime so configured
extension startup hooks can register notification providers, but it does not
start the HTTP listener. It uses explicit server-start role overrides to enable
the notification worker and disable the report-generation workflow worker, so
these choices take precedence over values loaded from the persisted OCTOP env
file without mutating the process environment. The command waits in the
foreground for SIGINT/SIGTERM and invokes the normal server shutdown sequence,
which stops the worker before closing the shared database.

Use a stable, unique `OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ID` for each
replica (or pass `--worker-id`). Do not reuse one logical ID across concurrently
running replicas: the database-backed instance fencing intentionally rejects
a second active process with the same ID. Distinct IDs let the database
outbox's notification lease and provider idempotency contract coordinate
parallel replicas. Configure database connectivity, provider credentials,
channel policies and retry settings through the same OCTOP environment/config
mechanisms used by the web service. Provider credentials must be supplied via
secret-backed deployment configuration, not persisted in notification rows.

Example container command (adapt the image, service name and secret injection
to the deployment environment):

```yaml
services:
  asset-review-notification-worker:
    image: ${OCTOP_IMAGE}
    command:
      - octop
      - asset-review-notification-worker
      - --worker-id
      - ${OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ID}
    environment:
      OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ID: ${OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ID}
      OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_STALE_AFTER_SECONDS: ${OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_STALE_AFTER_SECONDS}
      OCTOP_ASSET_REVIEW_NOTIFICATION_CHANNEL_POLICIES_JSON: ${OCTOP_ASSET_REVIEW_NOTIFICATION_CHANNEL_POLICIES_JSON}
    restart: unless-stopped
```

The standalone command still initializes the OCTOP runtime and its configured
extensions; it is not a minimal database-only process. A future deployment
optimization may extract provider registration and the worker's database
composition into a lighter runtime once extension dependencies are separated
from the web application lifecycle.


## Three-service Docker Compose deployment

The repository includes an optional Compose overlay at
`deploy/docker/docker-compose.asset-review-workers.yml`. It separates the
Asset Review runtime into three processes:

- `octop`: HTTP/API and Dashboard only; both Asset Review worker roles are
  explicitly disabled.
- `asset-review-workflow-worker`: durable report-generation workflow nodes.
- `asset-review-notification-worker`: notification outbox delivery; opt-in
  through the Compose profile `notification-delivery`.

The overlay requires a shared PostgreSQL database. Set
`OCTOP_DATABASE_URL` to a PostgreSQL DSN before starting it; separate
containers must not silently fall back to independent SQLite databases. The
web service is started first and must pass its HTTP health check before either
worker starts. The worker containers bypass the first-run web entrypoint and
invoke the dedicated CLI directly, so they do not race to initialize the
administrator account.

Run from the repository root:

```bash
export OCTOP_DATABASE_URL='postgresql://<user>:<password>@<db-host>:5432/<database>'
docker compose \
  -f deploy/docker/docker-compose.yml \
  -f deploy/docker/docker-compose.asset-review-workers.yml \
  up -d --build
```

The workflow worker starts with a distinct `OCTOP_ASSET_REVIEW_WORKER_ID`.
To enable notification delivery after a concrete Provider adapter has been
registered by the OCTOP extension startup hooks, configure its credentials via
secret-backed environment injection and start the optional profile:

```bash
docker compose \
  -f deploy/docker/docker-compose.yml \
  -f deploy/docker/docker-compose.asset-review-workers.yml \
  --profile notification-delivery up -d
```

The notification worker intentionally remains opt-in: the base repository
currently defines the Provider contract and registry, but does not ship a
production email/SMS/IM Provider adapter. Enabling the profile before a
Provider is registered causes startup to fail rather than silently consuming
notifications.

The overlay gives each process its own `/data/.octop` state volume to avoid
concurrent writes to process-local workspace, plugin and connector state. The
Asset Review document storage directory is mounted as a separate shared named
volume at `/data/asset-review-documents`, while relational business state is
shared through PostgreSQL. Ensure every process receives the same required
model/provider/database settings through environment configuration; do not
assume a worker can read settings stored only in the web container's local
state volume.

The overlay uses Compose's `!reset` merge tag to remove inherited HTTP port
mappings from worker services and disables the image's HTTP health check for
those services. Use a Docker Compose release that supports `!reset` merge
semantics. The web service retains the image health check. Worker health should
be monitored through the persisted Asset Review worker registry and container
process state, not by probing an HTTP endpoint inside a worker container.


## 离线安装包生成与内网部署

仓库提供 `deploy/docker/export_asset_review_offline.sh`，用于将目标架构的
OCTOP 应用镜像和 PostgreSQL/pgvector 镜像、三份 Compose 配置、数据库
vector 初始化脚本、安装说明及 SHA-256 校验清单打包为单个归档文件。
导出脚本只使用本机 Docker 镜像缓存，不会在导出时联网拉取镜像，也不会
把部署密码写入归档。

连接外网的构建机先准备镜像：

```bash
OCTOP_IMAGE_REF=octop:asset-review \
  bash deploy/docker/docker_build.sh octop:asset-review
docker pull pgvector/pgvector:pg16
OCTOP_IMAGE_REF=octop:asset-review \
OCTOP_POSTGRES_IMAGE_REF=pgvector/pgvector:pg16 \
  bash deploy/docker/export_asset_review_offline.sh
```

默认归档输出到 `dist/offline/`，并生成可跨主机校验的 `.sha256` sidecar。
将归档和 sidecar 传入企业内网服务器，先校验归档，再解压并按照包内
`INSTALL.md` 校验包内 SHA-256、加载 Docker 镜像、复制并编辑 `.env`，
然后使用基础 Compose、Asset Review Worker overlay 和 offline overlay
启动服务。离线 overlay 自带 PostgreSQL/pgvector 服务；若企业已提供受管
PostgreSQL，则使用前述外部数据库部署方式，不启用 offline overlay。升级时
必须保持 Compose project name 为 `asset-review`，并保持 `OCTOP_DATA` 指向
同一个稳定的绝对路径，避免切换交付包目录后创建新的命名卷或宿主机数据目录。

离线包是目标 CPU 架构专用的镜像集合。应用镜像和数据库镜像必须同时与
目标服务器架构一致。导出成功只证明本机镜像和归档文件已打包，不代表
目标内网服务器的安装、迁移、模型连接、备份恢复或验收测试已经通过。
正式交付前必须在与客户环境等价的隔离环境完成安装和恢复演练。


## PostgreSQL backup and restore for offline deployments

The offline Compose stack includes a PostgreSQL service named `postgres`.
The offline export script includes both operator scripts in the delivered package under `deploy/docker/`, so recovery tooling is available without the source repository. The repository provides two operator scripts:

- `deploy/docker/backup_asset_review_postgres.sh`: creates a PostgreSQL
  custom-format dump, validates its archive directory listing, and writes a
  SHA-256 sidecar. Existing backup names are never overwritten.
- `deploy/docker/restore_asset_review_postgres.sh`: verifies the sidecar and
  PostgreSQL archive format before it makes any database changes. Restore is
  deliberately destructive and requires both
  `OCTOP_RESTORE_ALLOW_DESTRUCTIVE=YES` and an exact
  `OCTOP_RESTORE_CONFIRM_DB` match.

Set `OCTOP_COMPOSE_ENV_FILE` to the deployment Compose environment file when
it is not the repository-root `.env`. The scripts use the same three Compose
files and project name (`asset-review`) as the offline installation. Database
name and user are configurable through `OCTOP_PG_DB` and `OCTOP_PG_USER`;
backup output can be changed with `OCTOP_BACKUP_DIR`.

Create a backup:

```bash
OCTOP_COMPOSE_ENV_FILE=/opt/asset-review/.env \
  bash deploy/docker/backup_asset_review_postgres.sh
```

Restore procedure (perform only during a maintenance window):

1. Stop the Web/API service and every report/notification Worker so no process
   writes to the database.
2. Take and retain a separate fresh backup of the current database.
3. Verify the target database name and the backup file plus its
   `.sha256` sidecar.
4. Run the restore with explicit destructive confirmation:

```bash
OCTOP_COMPOSE_ENV_FILE=/opt/asset-review/.env \
OCTOP_PG_DB=octop \
OCTOP_RESTORE_ALLOW_DESTRUCTIVE=YES \
OCTOP_RESTORE_CONFIRM_DB=octop \
  bash deploy/docker/restore_asset_review_postgres.sh \
  /opt/asset-review/backups/asset-review-octop-20261226T120000Z.dump
```

5. The restore script runs the deployed OCTOP image's read-only
   `octop database-migrate --require-up-to-date --json` check after
   `pg_restore`. The check must confirm that the restored schema exactly
   matches the migration set bundled in that image. If it fails, the database
   has already been restored but Web/Worker services must remain stopped until
   an application image/schema compatibility issue is resolved. The check
   never applies migrations.
6. Verify application startup, report documents in the shared document
   volume, and representative report/review workflows before restoring
   business traffic.

Before archive preflight or database recreation, the restore script queries
the running Compose services and refuses to continue if any configured
application writer is active. The default writer-service list covers the Web
service and both Asset Review Worker services. Deployments that rename or add
writer services must set `OCTOP_RESTORE_WRITER_SERVICES` to a
space-separated list of their Compose service names. The script verifies that
every configured writer name exists in the resolved Compose project and
rejects an empty list, so a stale or misspelled service configuration cannot
silently disable the check. The PostgreSQL service is
not treated as an application writer and is expected to remain running.
Compose status-query failures are fatal under the script's fail-closed shell
settings; operators must stop writers and retry rather than bypass the check.
This is a point-in-time preflight, not a distributed maintenance lock: keep the
deployment in a controlled maintenance window and prevent services from being
restarted until restore verification is complete.

The restore utility recreates the configured database and therefore removes
its current contents. It does not restore the separate Asset Review document
volume, local OCTOP state volumes, model weights, or external object storage.
Those storage systems require their own coordinated backup and restore policy.
A successful `pg_restore` is not a complete disaster-recovery acceptance test;
perform periodic isolated restore drills and record their results.


## Database migration concurrency control

Application processes may initialize against the same PostgreSQL database at
the same time (for example Web/API and independently deployed Workers).
`run_migrations` now acquires a PostgreSQL session-level advisory lock before
discovering or applying schema migrations. The lock is held on a dedicated
database connection while migration work uses its normal connections, and is
released in a `finally` block. If the process exits unexpectedly, PostgreSQL
releases the session lock when the connection closes.

The lock wait is configurable through
`OCTOP_DATABASE_MIGRATION_LOCK_TIMEOUT_SECONDS` (default 300 seconds;
accepted range 1–86400). A process that cannot acquire the lock before the
deadline exits with a timeout instead of racing another migration process.
Set the same value consistently across Web and Worker services.

This advisory lock coordinates OCTOP migration runners that use this lock
key; it does not coordinate manual DDL or unrelated migration tools. SQLite
uses a stable OS-managed lock file beside the database and holds it across
the complete migration batch. POSIX lock files are opened with symlink
protection, verified as regular files, and restricted to owner-only access;
Windows uses a CRT byte-range lock. Both dialects honor the same bounded lock
timeout configuration.

For production upgrades, still run one controlled migration/upgrade window:
take and verify a database backup, stop business workers where required,
upgrade the application image, inspect migration logs, then verify application
health and representative report/review workflows before reopening traffic.


## Operator-controlled database migration CLI

The standalone `octop database-migrate` command separates schema inspection
from schema mutation:

- `octop database-migrate` (or `--json`) reads the installed schema
  watermark and lists discovered pending migration versions. It does not run
  DDL or create the migration watermark table.
- `octop database-migrate --apply` explicitly applies pending migrations
  using the same `run_migrations()` entry point and PostgreSQL advisory lock
  as application startup. It verifies that no pending versions remain.
- Each apply attempt appends `started` and terminal `succeeded` / `failed`
  records to `$OCTOP_HOME/logs/database-migrations.jsonl` (or the default
  Octop home). Records contain versions, dialect, timestamps, duration and
  exception type only; database URLs, credentials and exception messages are
  excluded. On POSIX the log is opened without following symlinks, verified as
  a regular file and restricted to owner-only permissions. A process crash
  leaves a `started` record for diagnosis.
- The CLI redacts exception messages from terminal output because database-driver
  errors may embed connection details. It reports only the exception class and
  directs operators to the protected migration log and database-server logs.
- Database-pool shutdown failures are sanitized in the same way; cleanup errors
  cannot expose driver exception messages or connection credentials in the CLI.
- The command closes its database pool and returns a non-zero exit on failure.
  It does not create a backup automatically; operators must take and verify a
  database backup before applying production upgrades.

This is an operator entry point, not a release-acceptance substitute. The
migration lock coordinates cooperating OCTOP processes, not manual DDL or
external migration tools that do not acquire the application migration lock.
SQLite uses a separate OS-managed lock file as described below.


### Read-only exact schema gate for recovery

The operator CLI supports `octop database-migrate --require-up-to-date` as a
read-only gate for recovery and release verification. It exits unsuccessfully
when the database has pending migrations or when the database schema is newer
than the migration set bundled with the running application. It cannot be
combined with `--apply`; it does not create migration audit events or mutate
the schema. The PostgreSQL restore script invokes this gate in a one-off
container using the same deployed OCTOP image and service environment after
restoring the archive. A failed gate is a post-restore stop condition, not an
automatic rollback: keep writers stopped and resolve the version mismatch
before restarting traffic.

### Application/database schema compatibility check

The migration status command also compares the installed schema watermark with
the newest migration bundled in the running application. If the database
watermark is ahead of the application migration set, status reports
`code_behind_database=true` and `up_to_date=false`. The operator CLI refuses
to apply migrations in this state. This prevents an older offline package from
silently treating a newer database as current; deploy the matching or newer
application release instead. A database watermark that cannot be read because
of a real SQL/connection error is surfaced as an error rather than being
silently interpreted as version zero.


### SQLite multi-process migration serialization

SQLite migration batches are serialized with an operating-system file lock
next to the configured database file (`<database-file>.migration.lock`). The
lock is held across the full migration/repair sequence, not just an individual
SQL transaction. POSIX uses `flock`; Windows uses the CRT byte-range lock.
The lock is automatically released by the operating system when the process
exits or its file handle closes. The lock file is retained as a stable lock
target and is not a migration artifact; on POSIX it is opened without following
symlinks, verified to be a regular file, and restricted to owner-only
permissions. SQLite and PostgreSQL use the same bounded
`OCTOP_DATABASE_MIGRATION_LOCK_TIMEOUT_SECONDS` setting. This coordinates
OCTOP migration processes that use the same database file; it does not
coordinate external tools that ignore the lock file.

## Latest development increment — database migration CLI cleanup-error redaction
- Hardened database-pool cleanup so exceptions raised by `db.close()` are converted to a sanitized CLI error containing only the exception class; driver messages and embedded connection credentials are not printed.
- Added a regression test using a synthetic pool-close exception containing a secret value and asserting the secret is absent from terminal output.
- Existing migration execution and logging semantics are unchanged. The test is committed but has not been executed in this session; no test-pass claim is made.
- Latest change is on the `asset-review/v1.0.3` branch. PR #1 remains Draft, Open and unmerged.

## Latest development increment — migration log no-follow capability regression
- Added a POSIX regression test proving migration logging fails closed when the platform does not expose O_NOFOLLOW; it must not create or open the log through an unprotected path.
- This preserves the existing security contract rather than silently weakening symlink protection on unsupported POSIX environments.
- The new test is committed but has not been executed in this session; no test-pass claim is made.
- PR #1 remains Draft, Open and unmerged.

## Latest development increment — migration log directory hardening
- POSIX migration-log writes now open the configured log directory with directory and no-follow flags, then open the log filename relative to that pinned directory descriptor. This rejects a symlink substituted for the log directory and avoids resolving the log filename through a changed parent path after the directory is opened.
- The implementation fails closed when the required POSIX directory/no-follow or directory-relative open capability is unavailable; the existing regular-file and owner-only permission checks remain in place.
- Added a regression test proving a symlinked log directory is rejected without creating a file in its target directory.
- Tests are committed but have not been executed in this session; no test-pass claim is made.

## Latest development increment — migration log inode ownership and link-count checks
- POSIX migration-log writes now verify the opened file is owned by the effective user running OCTOP and has exactly one hard link before changing permissions or appending data. This prevents the privileged migration process from appending to a different user's file or modifying an unrelated file through a hard-link alias.
- Added regression coverage for hard-linked targets and mismatched file ownership. Existing symlink, regular-file, and owner-only mode protections remain in force.
- Tests are committed but have not been executed in this session; no test-pass claim is made.

## Latest development increment — PostgreSQL backup publication hardening
- Backup creation now uses unpredictable temporary files created inside the destination directory, applies owner-only file permissions, and validates the custom-format archive before publication.
- The final archive and checksum sidecar are published with same-filesystem hard links, which atomically refuse an already-existing destination instead of relying on a check-then-rename sequence that could overwrite a file created concurrently.
- Added static regression assertions for secure temporary-file creation, restrictive permissions, and no-overwrite publication. The test is committed but has not been executed in this session.
- A failure between archive publication and checksum publication can leave an archive without its sidecar; the backup command reports failure and does not treat that incomplete pair as a verified backup. Operators should remove or quarantine the orphan only after confirming its identity.

## Latest development increment — PostgreSQL restore input binding and serialization
- Restore now rejects symlinked/non-regular backup and checksum inputs and restricts backup basenames to the same safe character set used by backup creation.
- The checksum sidecar is parsed strictly: its digest must be 64 hexadecimal characters, its separator must match the generated SHA-256 format, and its embedded filename must exactly match the requested backup basename. The script computes SHA-256 over the exact requested backup path rather than allowing the sidecar to select another file.
- Restore attempts for the same Compose project/database on the same host are serialized with an atomic lock-directory creation. The lock identifier is a fixed-length digest of the configured project/database pair, avoiding path injection from configuration values. The lock is released on normal shell exit; after an unclean host/process failure, operators must verify no restore remains active before removing a stale lock directory.
- Added static regression assertions for exact checksum binding and restore serialization. Tests are committed but have not been executed in this session.

## Latest development increment — PostgreSQL restore writer-service preflight
- The restore script now resolves the Compose service inventory and verifies that every configured application-writer service exists before checking runtime state.
- The default writer set covers the Web/API service and the Workflow and Notification Workers. Deployments can override the space-separated service list through `OCTOP_RESTORE_WRITER_SERVICES`; an empty list or unknown service fails closed.
- The script queries running Compose services and refuses to proceed while any configured writer is active. PostgreSQL remains running as the restore target. A failed Compose status query also aborts under strict shell error handling.
- Added static regression assertions for service inventory validation, runtime-state inspection and preflight ordering. Tests are committed but have not been executed in this session.
- This is a point-in-time guard, not a distributed maintenance lock. Operators must keep writers stopped until post-restore verification is complete.
- PR #1 remains Draft, Open and unmerged.

## Latest development increment — post-restore schema compatibility gate
- Added `octop database-migrate --require-up-to-date`, a read-only CLI check that succeeds only when the restored database schema exactly matches the migration set bundled with the running OCTOP image. It rejects pending migrations and databases newer than the application; it cannot be combined with `--apply`.
- PostgreSQL restore now runs this check in a one-off container using the same Compose service environment and deployed image after `pg_restore`. It does not apply migrations. If the check fails, restore reports that the database contents were restored but requires Web/Worker services to remain stopped.
- Added CLI regression coverage for matching, behind and ahead schemas, plus static restore-script ordering assertions. Tests are committed but have not been executed in this session.
- This check validates schema compatibility only; document-volume integrity and business workflow verification remain required before traffic is reopened.


## PostgreSQL restore audit trail

The PostgreSQL restore operator now appends a correlated start and terminal
event to a protected JSON Lines audit file. Configure
`OCTOP_RESTORE_AUDIT_LOG` with an absolute path when the default location is
not suitable. By default, the file is
`$OCTOP_HOME/logs/asset-review-restores.jsonl`, or
`$HOME/.octop/logs/asset-review-restores.jsonl` when `OCTOP_HOME` is unset.

The audit writer creates the log directory with owner-only permissions and
opens the directory and file without following a final-component symlink. It
requires POSIX directory-relative no-follow support, verifies that the
directory and regular log file are owned by the effective OCTOP process user,
rejects hard-linked log files, and enforces mode 0700 on the directory and
0600 on the file. If the start event cannot be written, the restore refuses to
begin database changes. If terminal audit finalization fails after a successful
restore, the command exits non-zero and operators must inspect the audit log
before restarting application services.

Events share an operation ID and include UTC timestamp, backup SHA-256,
outcome, elapsed seconds, exit code and the last restore stage reached. They do
not include the database name, Compose project name, backup path, credentials,
SQL, or exception messages. The stage identifies the last operation attempted;
a failed restore can have already dropped or partially restored the database.
The audit log is local to the host and is not a tamper-proof remote audit
service. Protect, retain and export it according to the deployment's
operational audit policy.

The helper is included in the offline deployment package alongside the
restore script. Python 3 is therefore required on the operator host. Unit
coverage includes correlated events, restrictive permissions, symlink and
hard-link rejection, input validation, and the shell-level start-before-drop
ordering. These tests must be run in the supported deployment test environment
before release acceptance.


## Coordinated PostgreSQL and report-document backup batches

For disaster-recovery backups, use
`deploy/docker/backup_asset_review_bundle.sh` rather than treating a
PostgreSQL-only dump as a complete Asset Review backup. The bundle operator
creates one batch directory containing:

- `database.dump`: PostgreSQL custom-format archive, validated with
  `pg_restore --list`.
- `documents.tar.gz`: archive of the configured report-document volume,
  validated by listing its tar entries.
- `manifest.json`: batch ID, UTC creation time, both component filenames,
  SHA-256 digests and byte sizes, document-volume alias/mount target, database
  dialect and schema watermark, plus application/PostgreSQL image references
  and image IDs.
- `manifest.json.sha256`: checksum of the manifest and the final completion
  marker for the batch.

The operator resolves the document mount from the merged Compose model using
`OCTOP_DOCUMENTS_SERVICE` and
`OCTOP_DOCUMENTS_MOUNT_TARGET`; it does not guess the Docker volume name.
The backup operator reads these non-secret settings, as well as `OCTOP_PG_USER`,
`OCTOP_PG_DB` and `OCTOP_BACKUP_WRITER_SERVICES`, from the configured Compose
`.env` file when they are not explicitly exported in the invoking shell. It
parses those values as data and never sources the `.env` file as shell code.
The current bundle format requires a named Docker volume (not a bind mount)
and resolves its actual name using Compose volume labels. The PostgreSQL image
is used as an isolated archive utility container, so that image must provide
GNU/POSIX-compatible `tar`; the script checks for the utility before reading
the volume. The host also requires Docker, Docker Compose, Python 3, tar and
sha256sum.

Before backup, the script verifies that all configured writer services exist
and are stopped. Configure the space-separated list with
`OCTOP_BACKUP_WRITER_SERVICES`; the default includes Web/API and both
Asset Review Workers. It also runs the deployed OCTOP image's read-only
`octop database-migrate --json` command and refuses to snapshot a schema
that is not current. Keep all writer services stopped throughout the complete
database and document-volume snapshot. This is a point-in-time preflight, not
a distributed maintenance lock; prevent service restarts during the operation.
The backup and restore operators share a same-host database lock so they do
not run concurrently for the same Compose project/database.

Example:

```bash
OCTOP_COMPOSE_ENV_FILE=/opt/asset-review/.env \
OCTOP_BACKUP_DIR=/opt/asset-review/backups \
  bash deploy/docker/backup_asset_review_bundle.sh
```

A batch is published under one uniquely named directory. The operator first
stages and validates both payloads and the manifest, then creates the final
batch directory and links the components into it. The manifest checksum is
published last. Consumers and restore tooling must treat a batch as complete
only when `manifest.json.sha256` exists and validates. A crash or publication
failure must never be interpreted as a complete backup merely because one
component file is present. Existing batch IDs are never overwritten.

The bundle records the database schema watermark and image identities to bind
the database and document archives to the same operational snapshot.


### Coordinated restore operator

Use `deploy/docker/restore_asset_review_bundle.sh <batch-directory>` for a
joint recovery. Do not use the PostgreSQL-only restore command as a substitute
for a coordinated recovery. The coordinated operator:

- Requires three explicit confirmations:
  `OCTOP_RESTORE_ALLOW_DESTRUCTIVE=YES`,
  `OCTOP_RESTORE_CONFIRM_DB=<configured database>`, and
  `OCTOP_RESTORE_CONFIRM_BATCH_ID=<exact batch directory name>`.
- Requires all configured Web/Worker writer services to exist in Compose and
  be stopped. The configured set defaults to the Web/API service and both
  Asset Review Workers; override it with `OCTOP_RESTORE_WRITER_SERVICES`.
- Validates the manifest sidecar, manifest version and batch ID, exact
  component filenames, component SHA-256 digests and byte sizes before
  touching the target database or document volume. Symlinks, hard-linked
  recovery files, malformed manifest entries and duplicate JSON keys are
  rejected.
- Uses `restore_asset_review_bundle.py` to inspect the document tar archive.
  It rejects absolute paths, traversal paths, duplicate entries, symlinks,
  hard links, devices, FIFOs and other special members. Extraction is staged
  in a private temporary directory; configurable limits
  `OCTOP_RESTORE_MAX_DOCUMENT_FILES` and
  `OCTOP_RESTORE_MAX_DOCUMENT_BYTES` bound entry count and uncompressed
  bytes. Both limits must be positive; defaults are 100,000 archive entries
  and 107,374,182,400 uncompressed bytes (100 GiB), respectively.
- Resolves the current named document volume from the merged Compose model and
  Compose volume labels. The configured service, mount target and volume alias
  must match the backup manifest; bind mounts are not supported.
- Validates the PostgreSQL custom-format archive with `pg_restore --list`
  before creating the safety snapshot or changing either recovery component.
- Captures a separate pre-restore PostgreSQL dump and document-volume archive
  under `OCTOP_RESTORE_SAFETY_DIR` (default: `restore-safety` beneath the
  deployment package) before destructive changes. The snapshot directory is
  retained after success or failure as a standard, independently verifiable
  backup bundle (`database.dump`, `documents.tar.gz`, `manifest.json` and its
  SHA-256 sidecar). The operator seals and verifies this bundle before any
  destructive operation. It can be supplied as the batch directory to the
  same coordinated restore command to recover the pre-restore state; that
  recovery invocation creates its own additional safety bundle.
- Appends a protected restore audit start event keyed to the manifest digest
  before dropping the target database. Both the selected source-bundle digest
  and the independently sealed pre-restore safety-bundle digest are recorded
  in the start/finish events. It restores PostgreSQL, replaces the document
  volume from the validated staging tree, then runs the read-only
  `database-migrate --require-up-to-date --json` schema gate.
- Shares the same host-local database lock with the PostgreSQL-only backup,
  restore and coordinated backup commands.

Example:

```bash
OCTOP_COMPOSE_ENV_FILE=/opt/asset-review/.env \
OCTOP_RESTORE_ALLOW_DESTRUCTIVE=YES \
OCTOP_RESTORE_CONFIRM_DB=octop \
OCTOP_RESTORE_CONFIRM_BATCH_ID=asset-review-20261226T120000Z-ab12cd34ef56 \
  bash deploy/docker/restore_asset_review_bundle.sh \
  /opt/asset-review/backups/asset-review-20261226T120000Z-ab12cd34ef56
```

Database restoration and document-volume replacement are not an atomic
transaction. A failure after either component has changed can leave a mixed
state. The operator reports the last attempted stage, retains the pre-restore
safety snapshot, and requires all Web/Worker services to remain stopped.
Operators must inspect the audit record, restore both components from the
retained pre-restore snapshot when appropriate, verify schema compatibility,
and run representative report/document workflows before reopening traffic.
A successful schema check alone is not business-level disaster-recovery
acceptance. This restore path has not yet been exercised against a live
Docker/PostgreSQL deployment.
