"""Configuration-driven DAG orchestration primitives for asset-review agents.

This module deliberately contains no appraisal business steps. Workflow nodes,
dependencies, retry limits, timeouts and concurrency are supplied by validated
configuration; concrete agents are registered by the application at runtime.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Mapping, Sequence

from octop.infra.asset_review.agent_registry import AgentRegistry


JsonMapping = Mapping[str, Any]
NodeHandler = Callable[[Mapping[str, Any]], Awaitable[Mapping[str, Any]]]


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 1
    delay_seconds: float = 0.0

    @classmethod
    def from_mapping(cls, value: JsonMapping | None) -> "RetryPolicy":
        raw = value or {}
        if not isinstance(raw, Mapping):
            raise ValueError("retry policy must be an object")
        attempts = int(raw.get("max_attempts", 1))
        delay = float(raw.get("delay_seconds", 0.0))
        if attempts < 1 or attempts > 20:
            raise ValueError("retry max_attempts must be between 1 and 20")
        if delay < 0 or delay > 300:
            raise ValueError("retry delay_seconds must be between 0 and 300")
        return cls(max_attempts=attempts, delay_seconds=delay)


@dataclass(frozen=True)
class NodeRecoveryPolicy:
    """Declarative side-effect and idempotency metadata; never grants replay."""

    side_effect_class: str = "unknown"
    idempotency_strategy: str | None = None
    idempotency_scope: str | None = None

    @classmethod
    def from_mapping(cls, value: JsonMapping | None) -> "NodeRecoveryPolicy":
        raw = {} if value is None else value
        if not isinstance(raw, Mapping):
            raise ValueError("node recovery_policy must be an object")
        side_effect_class = str(raw.get("side_effect_class") or "unknown").strip()
        allowed = {
            "read_only",
            "idempotent_write",
            "non_idempotent_write",
            "unknown",
        }
        if side_effect_class not in allowed:
            raise ValueError("unsupported node recovery side_effect_class")
        strategy_value = raw.get("idempotency_strategy")
        scope_value = raw.get("idempotency_scope")
        if strategy_value is not None and not isinstance(strategy_value, str):
            raise ValueError("idempotency_strategy must be a string")
        if scope_value is not None and not isinstance(scope_value, str):
            raise ValueError("idempotency_scope must be a string")
        strategy = strategy_value.strip() if strategy_value is not None else None
        scope = scope_value.strip() if scope_value is not None else None
        if strategy == "":
            strategy = None
        if scope == "":
            scope = None
        if strategy is not None and len(strategy) > 128:
            raise ValueError("idempotency_strategy must not exceed 128 characters")
        if scope is not None and len(scope) > 128:
            raise ValueError("idempotency_scope must not exceed 128 characters")
        if side_effect_class == "idempotent_write":
            if strategy is None or scope is None:
                raise ValueError(
                    "idempotent_write requires idempotency_strategy and idempotency_scope"
                )
        elif strategy is not None or scope is not None:
            raise ValueError(
                "idempotency metadata is only valid for idempotent_write nodes"
            )
        return cls(
            side_effect_class=side_effect_class,
            idempotency_strategy=strategy,
            idempotency_scope=scope,
        )

    def as_dict(self) -> dict[str, str | None]:
        return {
            "side_effect_class": self.side_effect_class,
            "idempotency_strategy": self.idempotency_strategy,
            "idempotency_scope": self.idempotency_scope,
        }

    @property
    def replay_assessment(self) -> str:
        if self.side_effect_class == "read_only":
            return "manual_review_required"
        if self.side_effect_class == "idempotent_write":
            return "idempotency_contract_requires_manual_review"
        if self.side_effect_class == "non_idempotent_write":
            return "blocked_non_idempotent_side_effect"
        return "blocked_unknown_side_effect"


@dataclass(frozen=True)
class WorkflowNode:
    node_id: str
    agent_type: str
    depends_on: tuple[str, ...] = ()
    input_mapping: Mapping[str, str] = field(default_factory=dict)
    timeout_seconds: float = 300.0
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    recovery_policy: NodeRecoveryPolicy = field(default_factory=NodeRecoveryPolicy)

    @classmethod
    def from_mapping(cls, value: JsonMapping) -> "WorkflowNode":
        node_id = str(value.get("node_id") or "").strip()
        agent_type = str(value.get("agent_type") or "").strip()
        if not node_id or not agent_type:
            raise ValueError("workflow node requires node_id and agent_type")
        timeout = float(value.get("timeout_seconds", 300.0))
        if timeout <= 0 or timeout > 86400:
            raise ValueError("node timeout_seconds must be between 0 and 86400")
        raw_dependencies = value.get("depends_on") or []
        if not isinstance(raw_dependencies, Sequence) or isinstance(raw_dependencies, (str, bytes)):
            raise ValueError(f"node {node_id!r} depends_on must be an array")
        dependencies = tuple(
            str(item).strip() for item in raw_dependencies if str(item).strip()
        )
        if node_id in dependencies:
            raise ValueError(f"node {node_id!r} cannot depend on itself")
        mapping = value.get("input_mapping") or {}
        if not isinstance(mapping, Mapping):
            raise ValueError("node input_mapping must be an object")
        return cls(
            node_id=node_id,
            agent_type=agent_type,
            depends_on=dependencies,
            input_mapping={str(key): str(source) for key, source in mapping.items()},
            timeout_seconds=timeout,
            retry=RetryPolicy.from_mapping(value.get("retry")),
            recovery_policy=NodeRecoveryPolicy.from_mapping(value.get("recovery_policy")),
        )


@dataclass(frozen=True)
class WorkflowSpec:
    workflow_id: str
    max_concurrency: int
    nodes: tuple[WorkflowNode, ...]

    @classmethod
    def from_mapping(cls, value: JsonMapping) -> "WorkflowSpec":
        workflow_id = str(value.get("workflow_id") or "").strip()
        if not workflow_id:
            raise ValueError("workflow_id is required")
        concurrency = int(value.get("max_concurrency", 4))
        if concurrency < 1 or concurrency > 64:
            raise ValueError("max_concurrency must be between 1 and 64")
        raw_nodes = value.get("nodes")
        if not isinstance(raw_nodes, Sequence) or isinstance(raw_nodes, (str, bytes)) or not raw_nodes:
            raise ValueError("workflow nodes must be a non-empty array")
        if any(not isinstance(item, Mapping) for item in raw_nodes):
            raise ValueError("each workflow node must be an object")
        nodes = tuple(WorkflowNode.from_mapping(item) for item in raw_nodes)
        node_ids = [node.node_id for node in nodes]
        if len(node_ids) != len(set(node_ids)):
            raise ValueError("workflow node_id values must be unique")
        known = set(node_ids)
        for node in nodes:
            missing = set(node.depends_on) - known
            if missing:
                raise ValueError(
                    f"node {node.node_id!r} references unknown dependencies: {sorted(missing)}"
                )
            for source in node.input_mapping.values():
                if source.startswith("$nodes."):
                    parts = source.split(".")
                    if len(parts) < 3 or not parts[1] or not all(parts[2:]):
                        raise ValueError(
                            f"node {node.node_id!r} has invalid node-output mapping {source!r}"
                        )
                    if parts[1] not in node.depends_on:
                        raise ValueError(
                            f"node {node.node_id!r} maps output from non-dependency {parts[1]!r}"
                        )
                elif source.startswith("$") and source != "$input":
                    raise ValueError(
                        f"node {node.node_id!r} has unsupported input mapping {source!r}"
                    )
        spec = cls(workflow_id=workflow_id, max_concurrency=concurrency, nodes=nodes)
        spec.topological_layers()
        return spec

    def topological_layers(self) -> tuple[tuple[str, ...], ...]:
        remaining = {node.node_id: set(node.depends_on) for node in self.nodes}
        layers: list[tuple[str, ...]] = []
        completed: set[str] = set()
        while remaining:
            ready = tuple(
                node.node_id
                for node in self.nodes
                if node.node_id in remaining and remaining[node.node_id] <= completed
            )
            if not ready:
                raise ValueError("workflow dependencies contain a cycle")
            layers.append(ready)
            completed.update(ready)
            for node_id in ready:
                remaining.pop(node_id)
        return tuple(layers)


def analyze_workflow_recovery(workflow_run: JsonMapping) -> dict[str, Any]:
    """Return a read-only DAG recovery impact assessment.

    The analysis never mutates persisted state and never authorizes replay by
    itself. Any downstream node that has left its pristine pending state is
    treated as a manual-review blocker because it may have produced effects.
    """
    run_id = str(workflow_run.get("run_id") or "")
    config = workflow_run.get("config")
    runtime_nodes = workflow_run.get("nodes")
    if not isinstance(config, Mapping):
        raise ValueError("workflow run config is missing or invalid")
    if not isinstance(runtime_nodes, Sequence) or isinstance(runtime_nodes, (str, bytes)):
        raise ValueError("workflow run nodes are missing or invalid")

    spec = WorkflowSpec.from_mapping(config)
    runtime_by_id: dict[str, Mapping[str, Any]] = {}
    for item in runtime_nodes:
        if not isinstance(item, Mapping):
            raise ValueError("workflow runtime node entry must be an object")
        node_id = str(item.get("node_id") or "")
        if not node_id or node_id in runtime_by_id:
            raise ValueError("workflow runtime node identifiers must be unique and non-empty")
        runtime_by_id[node_id] = item

    configured_ids = {node.node_id for node in spec.nodes}
    if set(runtime_by_id) != configured_ids:
        raise ValueError("workflow config and persisted runtime nodes do not match")

    recovery_policies: dict[str, NodeRecoveryPolicy] = {}
    for node in spec.nodes:
        raw_policy = runtime_by_id[node.node_id].get("recovery_policy") or {}
        runtime_policy = NodeRecoveryPolicy.from_mapping(raw_policy)
        if runtime_policy != node.recovery_policy:
            raise ValueError(
                f"workflow node {node.node_id!r} recovery policy differs from persisted config"
            )
        recovery_policies[node.node_id] = runtime_policy

    dependents: dict[str, set[str]] = {node_id: set() for node_id in configured_ids}
    for node in spec.nodes:
        for dependency in node.depends_on:
            dependents[dependency].add(node.node_id)

    failed_ids = sorted(
        node_id for node_id, item in runtime_by_id.items()
        if str(item.get("status") or "") == "failed"
    )
    affected: set[str] = set()
    frontier = list(failed_ids)
    while frontier:
        current = frontier.pop()
        if current in affected:
            continue
        affected.add(current)
        frontier.extend(dependents[current] - affected)

    ordered_affected = [
        node_id
        for layer in spec.topological_layers()
        for node_id in layer
        if node_id in affected
    ]
    blockers: list[dict[str, str]] = []
    candidate_ids: list[str] = []
    for node_id in ordered_affected:
        if node_id in failed_ids:
            continue
        item = runtime_by_id[node_id]
        status = str(item.get("status") or "unknown")
        try:
            attempts = int(item.get("attempts") or 0)
        except (TypeError, ValueError):
            attempts = -1
        if status != "pending" or attempts != 0:
            blockers.append({
                "node_id": node_id,
                "status": status,
                "reason": "downstream_node_not_pristine_pending",
            })
        else:
            candidate_ids.append(node_id)

    policy_summaries = [
        {
            "node_id": node_id,
            "side_effect_class": recovery_policies[node_id].side_effect_class,
            "replay_assessment": recovery_policies[node_id].replay_assessment,
        }
        for node_id in ordered_affected
    ]
    policy_blocked_ids = [
        item["node_id"]
        for item in policy_summaries
        if item["replay_assessment"].startswith("blocked_")
    ]

    return {
        "run_id": run_id,
        "run_status": str(workflow_run.get("status") or "unknown"),
        "failed_node_ids": failed_ids,
        "affected_node_ids": ordered_affected,
        "candidate_pending_node_ids": candidate_ids,
        "blocked_downstream_nodes": blockers,
        "unaffected_node_ids": sorted(configured_ids - affected),
        "node_recovery_policies": policy_summaries,
        "policy_blocked_node_ids": policy_blocked_ids,
        "requires_operator_review": bool(blockers) or not failed_ids or bool(policy_blocked_ids),
        "requires_operator_approval": True,
        "automatic_replay_permitted": False,
        "automatic_replay_reason": (
            "replay requires an explicit business side-effect policy and "
            "operator approval; this endpoint is analysis-only"
        ),
    }


@dataclass
class NodeExecution:
    node_id: str
    agent_type: str
    status: str
    attempts: int = 0
    output: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


@dataclass
class WorkflowExecution:
    workflow_id: str
    status: str
    nodes: dict[str, NodeExecution]

    def as_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "status": self.status,
            "nodes": {
                node_id: {
                    "agent_type": item.agent_type,
                    "status": item.status,
                    "attempts": item.attempts,
                    "output": item.output,
                    "error": item.error,
                }
                for node_id, item in self.nodes.items()
            },
        }


class WorkflowOrchestrator:
    """Execute a validated, configuration-defined DAG using registered handlers."""

    def __init__(self, handlers: Mapping[str, NodeHandler] | AgentRegistry) -> None:
        self._handlers = handlers if isinstance(handlers, AgentRegistry) else dict(handlers)

    async def execute(
        self,
        spec: WorkflowSpec,
        input_data: JsonMapping,
    ) -> WorkflowExecution:
        missing_handlers = sorted(
            {node.agent_type for node in spec.nodes} - set(self._handlers)
        )
        if missing_handlers:
            raise ValueError(f"no handler registered for agent types: {missing_handlers}")

        executions = {
            node.node_id: NodeExecution(
                node_id=node.node_id, agent_type=node.agent_type, status="pending"
            )
            for node in spec.nodes
        }
        outputs: dict[str, dict[str, Any]] = {}
        semaphore = asyncio.Semaphore(spec.max_concurrency)
        node_map = {node.node_id: node for node in spec.nodes}

        async def run_node(node: WorkflowNode) -> None:
            execution = executions[node.node_id]
            if any(executions[dependency].status != "succeeded" for dependency in node.depends_on):
                execution.status = "skipped"
                execution.error = "one or more dependencies did not succeed"
                return
            handler = self._handlers[node.agent_type]
            mapped: dict[str, Any] = {}
            for target, source in node.input_mapping.items():
                if source == "$input":
                    mapped[target] = dict(input_data)
                elif source.startswith("$nodes."):
                    _, _, dependency_id, *path = source.split(".")
                    value: Any = outputs.get(dependency_id)
                    for segment in path:
                        if not isinstance(value, Mapping) or segment not in value:
                            value = None
                            break
                        value = value[segment]
                    mapped[target] = value
                else:
                    mapped[target] = input_data.get(source)
            context = {
                "workflow_id": spec.workflow_id,
                "node_id": node.node_id,
                "agent_type": node.agent_type,
                "input": mapped if node.input_mapping else dict(input_data),
                "dependency_outputs": {
                    dependency: outputs.get(dependency, {}) for dependency in node.depends_on
                },
            }
            execution.status = "running"
            async with semaphore:
                for attempt in range(1, node.retry.max_attempts + 1):
                    execution.attempts = attempt
                    try:
                        result = await asyncio.wait_for(
                            handler(context), timeout=node.timeout_seconds
                        )
                        if not isinstance(result, Mapping):
                            raise TypeError("agent handler must return a mapping")
                        execution.output = dict(result)
                        outputs[node.node_id] = execution.output
                        execution.status = "succeeded"
                        execution.error = None
                        return
                    except Exception as exc:  # handler boundary: retain failure for audit
                        execution.error = f"{type(exc).__name__}: {exc}"
                        if attempt < node.retry.max_attempts and node.retry.delay_seconds:
                            await asyncio.sleep(node.retry.delay_seconds)
                execution.status = "failed"

        for layer in spec.topological_layers():
            await asyncio.gather(*(run_node(node_map[node_id]) for node_id in layer))

        failed = any(item.status == "failed" for item in executions.values())
        skipped = any(item.status == "skipped" for item in executions.values())
        status = "failed" if failed or skipped else "succeeded"
        return WorkflowExecution(workflow_id=spec.workflow_id, status=status, nodes=executions)

class WorkflowWorker:
    """Claim and execute one durable node using an application-supplied handler registry."""

    def __init__(
        self,
        *,
        repository: Any,
        handlers: Mapping[str, NodeHandler] | AgentRegistry,
        worker_id: str,
        lease_seconds: int = 60,
    ) -> None:
        if not worker_id.strip():
            raise ValueError("worker_id is required")
        self._repository = repository
        # Keep the registry live so explicitly approved replacements are visible
        # to subsequently claimed nodes. Plain mappings remain isolated snapshots.
        self._handlers = handlers if isinstance(handlers, AgentRegistry) else dict(handlers)
        self._worker_id = worker_id
        self._lease_seconds = max(5, min(int(lease_seconds), 3600))

    @staticmethod
    def _classify_workflow_error(error: BaseException) -> str:
        """Map execution failures to a bounded, non-sensitive audit taxonomy."""
        if isinstance(error, TimeoutError):
            return "timeout"
        if isinstance(error, (ValueError, TypeError)):
            return "validation_error"
        module = type(error).__module__.lower()
        name = type(error).__name__.lower()
        if "provider" in module or "model" in module or "provider" in name:
            return "provider_error"
        return "execution_error"

    @staticmethod
    def _resolve_input_mapping(
        mapping: Mapping[str, str],
        workflow_input: Mapping[str, Any],
        dependency_outputs: Mapping[str, Mapping[str, Any]],
    ) -> dict[str, Any]:
        resolved: dict[str, Any] = {}
        for target, source in mapping.items():
            if source == "$input":
                resolved[target] = dict(workflow_input)
            elif source.startswith("$nodes."):
                _, _, dependency_id, *path = source.split(".")
                value: Any = dependency_outputs.get(dependency_id)
                for segment in path:
                    if not isinstance(value, Mapping) or segment not in value:
                        value = None
                        break
                    value = value[segment]
                resolved[target] = value
            else:
                resolved[target] = workflow_input.get(source)
        return resolved

    async def run_forever(
        self,
        *,
        stop_event: asyncio.Event,
        idle_poll_seconds: float = 1.0,
    ) -> None:
        """Run one node at a time until shutdown is requested.

        Horizontal scale is achieved by starting multiple worker processes with
        distinct worker IDs. Per-run concurrency is enforced transactionally by
        the repository, not by this polling loop.
        """
        poll_seconds = max(0.05, min(float(idle_poll_seconds), 60.0))
        while not stop_event.is_set():
            result = await self.run_once()
            if result is not None:
                continue
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=poll_seconds)
            except TimeoutError:
                continue

    async def run_once(self) -> dict[str, Any] | None:
        claimed = self._repository.claim_workflow_node(
            worker_id=self._worker_id, lease_seconds=self._lease_seconds
        )
        if claimed is None:
            return None
        node_execution_id = str(claimed["node_execution_id"])
        lease_token = str(claimed["lease_token"])
        run = self._repository.get_workflow_run(str(claimed["run_id"]))
        if run is None:
            return {"status": "orphaned", "node_execution_id": node_execution_id}
        handler = self._handlers.get(str(claimed["agent_type"]))
        if handler is None:
            error = f"no handler registered for agent type {claimed['agent_type']!r}"
            try:
                self._repository.fail_workflow_node(
                    node_execution_id=node_execution_id,
                    lease_token=lease_token,
                    error=error,
                    worker_id=self._worker_id,
                    retry_delay_seconds=int(claimed.get("retry_delay_seconds") or 0),
                    error_category="handler_unavailable",
                )
            except ValueError:
                return {"status": "lease_lost", "node_execution_id": node_execution_id}
            return {"status": "failed", "node_execution_id": node_execution_id, "error": error}

        nodes = {str(item["node_id"]): item for item in run["nodes"]}
        dependencies = {
            dependency: nodes.get(dependency, {}).get("output", {})
            for dependency in claimed.get("depends_on", [])
        }
        input_mapping = claimed.get("input_mapping", {})
        mapped_input = self._resolve_input_mapping(
            input_mapping, run.get("input", {}), dependencies
        ) if input_mapping else dict(run.get("input", {}))
        context = {
            "workflow_id": run["workflow_id"],
            "workflow_run_id": run["run_id"],
            "node_execution_id": node_execution_id,
            "node_id": claimed["node_id"],
            "agent_type": claimed["agent_type"],
            "input": mapped_input,
            "dependency_outputs": dependencies,
        }

        async def renew_lease(execution_task: asyncio.Task[Any]) -> None:
            interval = max(1.0, self._lease_seconds / 3)
            while not execution_task.done():
                await asyncio.sleep(interval)
                if execution_task.done():
                    return
                renewed = self._repository.heartbeat_workflow_node(
                    node_execution_id=node_execution_id,
                    lease_token=lease_token,
                    lease_seconds=self._lease_seconds,
                )
                if not renewed:
                    execution_task.cancel()
                    return

        execution_task = asyncio.create_task(
            asyncio.wait_for(handler(context), timeout=float(claimed["timeout_seconds"]))
        )
        heartbeat_task = asyncio.create_task(renew_lease(execution_task))
        try:
            done, _ = await asyncio.wait(
                {execution_task, heartbeat_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if heartbeat_task in done:
                if execution_task.cancelled():
                    return {"status": "lease_lost", "node_execution_id": node_execution_id}
                if not execution_task.done():
                    execution_task.cancel()
                    return {"status": "lease_lost", "node_execution_id": node_execution_id}
            result = await execution_task
            if not isinstance(result, Mapping):
                raise TypeError("agent handler must return a mapping")
            self._repository.finish_workflow_node(
                node_execution_id=node_execution_id,
                lease_token=lease_token,
                output=dict(result),
                worker_id=self._worker_id,
            )
            return {"status": "succeeded", "node_execution_id": node_execution_id}
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            try:
                self._repository.fail_workflow_node(
                    node_execution_id=node_execution_id,
                    lease_token=lease_token,
                    error=f"{type(exc).__name__}: {exc}",
                    worker_id=self._worker_id,
                    retry_delay_seconds=int(claimed.get("retry_delay_seconds") or 0),
                    error_category=self._classify_workflow_error(exc),
                )
            except ValueError:
                return {"status": "lease_lost", "node_execution_id": node_execution_id}
            return {
                "status": "failed",
                "node_execution_id": node_execution_id,
                "error": f"{type(exc).__name__}: {exc}",
            }
        finally:
            heartbeat_task.cancel()
            if not execution_task.done():
                execution_task.cancel()
            # Retrieve both task outcomes before returning or propagating
            # cancellation. This lets handler finally-blocks release resources
            # and prevents unobserved task exceptions during lease loss/shutdown.
            await asyncio.gather(
                heartbeat_task,
                execution_task,
                return_exceptions=True,
            )

