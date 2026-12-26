from __future__ import annotations

import asyncio

import pytest

from octop.infra.asset_review.workflow_orchestrator import (
    WorkflowOrchestrator,
    WorkflowSpec,
)


def _spec(nodes, **overrides):
    value = {
        "workflow_id": "test-workflow",
        "max_concurrency": 2,
        "nodes": nodes,
    }
    value.update(overrides)
    return WorkflowSpec.from_mapping(value)


@pytest.mark.asyncio
async def test_workflow_executes_configured_dependencies_and_input_mapping() -> None:
    seen = {}

    async def extract(context):
        seen["extract"] = context
        return {"fact_count": 3, "manifest": {"sha": "abc"}}

    async def write(context):
        seen["write"] = context
        return {"draft_id": "draft-1"}

    spec = _spec(
        [
            {"node_id": "extract", "agent_type": "document_extract", "input_mapping": {"source": "$input"}},
            {
                "node_id": "write",
                "agent_type": "chapter_writer",
                "depends_on": ["extract"],
                "input_mapping": {"evidence_hash": "$nodes.extract.manifest.sha"},
            },
        ]
    )
    result = await WorkflowOrchestrator(
        {"document_extract": extract, "chapter_writer": write}
    ).execute(spec, {"document_id": "doc-1"})

    assert result.status == "succeeded"
    assert result.nodes["extract"].status == "succeeded"
    assert seen["extract"]["input"]["source"] == {"document_id": "doc-1"}
    assert seen["write"]["input"]["evidence_hash"] == "abc"
    assert result.nodes["write"].output["draft_id"] == "draft-1"


@pytest.mark.asyncio
async def test_workflow_retries_failed_node_and_preserves_attempt_count() -> None:
    attempts = 0

    async def flaky(_context):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise RuntimeError("temporary model gateway error")
        return {"ok": True}

    spec = _spec(
        [
            {
                "node_id": "write",
                "agent_type": "chapter_writer",
                "retry": {"max_attempts": 3, "delay_seconds": 0},
            }
        ]
    )
    result = await WorkflowOrchestrator({"chapter_writer": flaky}).execute(spec, {})
    assert result.status == "succeeded"
    assert attempts == 3
    assert result.nodes["write"].attempts == 3


@pytest.mark.asyncio
async def test_workflow_skips_only_nodes_depending_on_failed_node() -> None:
    async def fail(_context):
        raise RuntimeError("upstream failure")

    async def succeed(_context):
        return {"ok": True}

    spec = _spec(
        [
            {"node_id": "failed", "agent_type": "bad"},
            {"node_id": "blocked", "agent_type": "good", "depends_on": ["failed"]},
            {"node_id": "independent", "agent_type": "good"},
        ]
    )
    result = await WorkflowOrchestrator({"bad": fail, "good": succeed}).execute(spec, {})
    assert result.status == "failed"
    assert result.nodes["failed"].status == "failed"
    assert result.nodes["blocked"].status == "skipped"
    assert result.nodes["independent"].status == "succeeded"


@pytest.mark.asyncio
async def test_workflow_enforces_configured_max_concurrency() -> None:
    active = 0
    peak = 0

    async def worker(_context):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return {"ok": True}

    spec = _spec(
        [{"node_id": f"node-{index}", "agent_type": "worker"} for index in range(5)],
        max_concurrency=2,
    )
    result = await WorkflowOrchestrator({"worker": worker}).execute(spec, {})
    assert result.status == "succeeded"
    assert peak == 2


def test_workflow_rejects_duplicate_missing_and_cyclic_dependencies() -> None:
    with pytest.raises(ValueError, match="unique"):
        _spec(
            [
                {"node_id": "same", "agent_type": "a"},
                {"node_id": "same", "agent_type": "b"},
            ]
        )
    with pytest.raises(ValueError, match="unknown dependencies"):
        _spec([{"node_id": "a", "agent_type": "a", "depends_on": ["missing"]}])
    with pytest.raises(ValueError, match="cycle"):
        _spec(
            [
                {"node_id": "a", "agent_type": "a", "depends_on": ["b"]},
                {"node_id": "b", "agent_type": "b", "depends_on": ["a"]},
            ]
        )
    with pytest.raises(ValueError, match="non-dependency"):
        _spec(
            [
                {"node_id": "a", "agent_type": "a"},
                {
                    "node_id": "b",
                    "agent_type": "b",
                    "input_mapping": {"evidence": "$nodes.a.result"},
                },
            ]
        )
    with pytest.raises(ValueError, match="invalid node-output mapping"):
        _spec(
            [
                {"node_id": "a", "agent_type": "a"},
                {
                    "node_id": "b",
                    "agent_type": "b",
                    "depends_on": ["a"],
                    "input_mapping": {"evidence": "$nodes.a"},
                },
            ]
        )


def test_workflow_rejects_malformed_node_and_retry_configuration() -> None:
    with pytest.raises(ValueError, match="each workflow node must be an object"):
        _spec([None])
    with pytest.raises(ValueError, match="depends_on must be an array"):
        _spec([{"node_id": "a", "agent_type": "a", "depends_on": "b"}])
    with pytest.raises(ValueError, match="retry policy must be an object"):
        _spec([{"node_id": "a", "agent_type": "a", "retry": []}])


def test_workflow_rejects_out_of_range_execution_controls() -> None:
    with pytest.raises(ValueError, match="max_concurrency"):
        _spec([{"node_id": "a", "agent_type": "a"}], max_concurrency=0)
    with pytest.raises(ValueError, match="max_attempts"):
        _spec(
            [
                {
                    "node_id": "a",
                    "agent_type": "a",
                    "retry": {"max_attempts": 0},
                }
            ]
        )
