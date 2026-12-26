from __future__ import annotations

import pytest

from octop.infra.asset_review.workflow_orchestrator import analyze_workflow_recovery


def _workflow_run(*, states: dict[str, tuple[str, int]]) -> dict:
    definitions = [
        {"node_id": "source", "agent_type": "extract"},
        {"node_id": "normalize", "agent_type": "normalize", "depends_on": ["source"]},
        {"node_id": "calculate", "agent_type": "calculate", "depends_on": ["normalize"]},
        {"node_id": "narrative", "agent_type": "write", "depends_on": ["normalize"]},
        {
            "node_id": "assemble",
            "agent_type": "assemble",
            "depends_on": ["calculate", "narrative"],
        },
        {"node_id": "independent", "agent_type": "independent"},
    ]
    return {
        "run_id": "run-recovery-analysis",
        "status": "failed",
        "config": {"workflow_id": "valuation-report", "nodes": definitions},
        "nodes": [
            {
                "node_id": node["node_id"],
                "status": states[node["node_id"]][0],
                "attempts": states[node["node_id"]][1],
            }
            for node in definitions
        ],
    }


def test_recovery_analysis_finds_transitive_downstream_and_preserves_unrelated_nodes() -> None:
    run = _workflow_run(
        states={
            "source": ("succeeded", 1),
            "normalize": ("failed", 1),
            "calculate": ("pending", 0),
            "narrative": ("pending", 0),
            "assemble": ("pending", 0),
            "independent": ("succeeded", 1),
        }
    )

    result = analyze_workflow_recovery(run)

    assert result["run_id"] == "run-recovery-analysis"
    assert result["failed_node_ids"] == ["normalize"]
    assert result["affected_node_ids"] == [
        "normalize",
        "calculate",
        "narrative",
        "assemble",
    ]
    assert result["candidate_pending_node_ids"] == [
        "calculate",
        "narrative",
        "assemble",
    ]
    assert result["blocked_downstream_nodes"] == []
    assert result["unaffected_node_ids"] == ["independent", "source"]
    assert result["automatic_replay_permitted"] is False
    assert result["requires_operator_approval"] is True
    assert result["requires_operator_review"] is False


def test_recovery_analysis_blocks_replay_when_downstream_has_execution_history() -> None:
    run = _workflow_run(
        states={
            "source": ("succeeded", 1),
            "normalize": ("failed", 2),
            "calculate": ("succeeded", 1),
            "narrative": ("pending", 0),
            "assemble": ("running", 1),
            "independent": ("pending", 0),
        }
    )

    result = analyze_workflow_recovery(run)

    assert result["candidate_pending_node_ids"] == ["narrative"]
    assert result["blocked_downstream_nodes"] == [
        {
            "node_id": "calculate",
            "status": "succeeded",
            "reason": "downstream_node_not_pristine_pending",
        },
        {
            "node_id": "assemble",
            "status": "running",
            "reason": "downstream_node_not_pristine_pending",
        },
    ]
    assert result["requires_operator_review"] is True
    assert result["requires_operator_approval"] is True
    assert result["automatic_replay_permitted"] is False


def test_recovery_analysis_rejects_config_runtime_node_mismatch() -> None:
    run = _workflow_run(
        states={
            "source": ("succeeded", 1),
            "normalize": ("failed", 1),
            "calculate": ("pending", 0),
            "narrative": ("pending", 0),
            "assemble": ("pending", 0),
            "independent": ("pending", 0),
        }
    )
    run["nodes"].pop()

    with pytest.raises(ValueError, match="do not match"):
        analyze_workflow_recovery(run)


def test_recovery_analysis_rejects_duplicate_runtime_node_ids() -> None:
    run = _workflow_run(
        states={
            "source": ("succeeded", 1),
            "normalize": ("failed", 1),
            "calculate": ("pending", 0),
            "narrative": ("pending", 0),
            "assemble": ("pending", 0),
            "independent": ("pending", 0),
        }
    )
    run["nodes"][-1]["node_id"] = "source"

    with pytest.raises(ValueError, match="identifiers must be unique"):
        analyze_workflow_recovery(run)
