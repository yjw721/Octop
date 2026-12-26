"""Configuration-driven DAG orchestration primitives for asset-review agents.

This module deliberately contains no appraisal business steps. Workflow nodes,
dependencies, retry limits, timeouts and concurrency are supplied by validated
configuration; concrete agents are registered by the application at runtime.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Mapping, Sequence


JsonMapping = Mapping[str, Any]
NodeHandler = Callable[[Mapping[str, Any]], Awaitable[Mapping[str, Any]]]


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 1
    delay_seconds: float = 0.0

    @classmethod
    def from_mapping(cls, value: JsonMapping | None) -> "RetryPolicy":
        raw = value or {}
        attempts = int(raw.get("max_attempts", 1))
        delay = float(raw.get("delay_seconds", 0.0))
        if attempts < 1 or attempts > 20:
            raise ValueError("retry max_attempts must be between 1 and 20")
        if delay < 0 or delay > 300:
            raise ValueError("retry delay_seconds must be between 0 and 300")
        return cls(max_attempts=attempts, delay_seconds=delay)


@dataclass(frozen=True)
class WorkflowNode:
    node_id: str
    agent_type: str
    depends_on: tuple[str, ...] = ()
    input_mapping: Mapping[str, str] = field(default_factory=dict)
    timeout_seconds: float = 300.0
    retry: RetryPolicy = field(default_factory=RetryPolicy)

    @classmethod
    def from_mapping(cls, value: JsonMapping) -> "WorkflowNode":
        node_id = str(value.get("node_id") or "").strip()
        agent_type = str(value.get("agent_type") or "").strip()
        if not node_id or not agent_type:
            raise ValueError("workflow node requires node_id and agent_type")
        timeout = float(value.get("timeout_seconds", 300.0))
        if timeout <= 0 or timeout > 86400:
            raise ValueError("node timeout_seconds must be between 0 and 86400")
        dependencies = tuple(
            str(item).strip() for item in (value.get("depends_on") or []) if str(item).strip()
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

    def __init__(self, handlers: Mapping[str, NodeHandler]) -> None:
        self._handlers = dict(handlers)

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
