from __future__ import annotations

import pytest

from octop.infra.asset_review.workflow_orchestrator import (
    NodeRecoveryPolicy,
    WorkflowSpec,
    analyze_workflow_recovery,
)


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
    assert result["requires_operator_review"] is True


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


def test_recovery_analysis_surfaces_side_effect_and_idempotency_policy() -> None:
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
    policies = {
        "source": {"side_effect_class": "read_only"},
        "normalize": {"side_effect_class": "read_only"},
        "calculate": {"side_effect_class": "non_idempotent_write"},
        "narrative": {
            "side_effect_class": "idempotent_write",
            "idempotency_strategy": "chapter-draft-execution-key",
            "idempotency_scope": "report-section",
        },
        "assemble": {"side_effect_class": "unknown"},
        "independent": {"side_effect_class": "read_only"},
    }
    for node in run["config"]["nodes"]:
        node["recovery_policy"] = policies[node["node_id"]]
    for node in run["nodes"]:
        node["recovery_policy"] = policies[node["node_id"]]

    result = analyze_workflow_recovery(run)
    summaries = {item["node_id"]: item for item in result["node_recovery_policies"]}

    assert summaries["calculate"]["replay_assessment"] == (
        "blocked_non_idempotent_side_effect"
    )
    assert summaries["narrative"]["replay_assessment"] == (
        "idempotency_contract_requires_manual_review"
    )
    assert summaries["assemble"]["replay_assessment"] == "blocked_unknown_side_effect"
    assert result["policy_blocked_node_ids"] == ["calculate", "assemble"]
    assert result["requires_operator_review"] is True
    assert result["automatic_replay_permitted"] is False


def test_idempotent_write_policy_requires_strategy_and_scope() -> None:
    with pytest.raises(ValueError, match="requires idempotency_strategy"):
        NodeRecoveryPolicy.from_mapping({"side_effect_class": "idempotent_write"})

    policy = NodeRecoveryPolicy.from_mapping(
        {
            "side_effect_class": "idempotent_write",
            "idempotency_strategy": "stable-execution-id",
            "idempotency_scope": "report-section",
        }
    )
    assert policy.replay_assessment == "idempotency_contract_requires_manual_review"


def test_recovery_analysis_fails_closed_on_runtime_policy_mismatch() -> None:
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
    run["config"]["nodes"][1]["recovery_policy"] = {
        "side_effect_class": "read_only"
    }
    run["nodes"][1]["recovery_policy"] = {
        "side_effect_class": "non_idempotent_write"
    }

    with pytest.raises(ValueError, match="differs from persisted config"):
        analyze_workflow_recovery(run)


def test_workflow_spec_rejects_malformed_recovery_policy_values() -> None:
    for policy in ([], "read_only"):
        with pytest.raises(ValueError, match="recovery_policy must be an object"):
            WorkflowSpec.from_mapping(
                {
                    "workflow_id": "malformed-recovery-policy",
                    "nodes": [
                        {
                            "node_id": "node",
                            "agent_type": "agent",
                            "recovery_policy": policy,
                        }
                    ],
                }
            )
    with pytest.raises(ValueError, match="idempotency_strategy must be a string"):
        NodeRecoveryPolicy.from_mapping(
            {
                "side_effect_class": "idempotent_write",
                "idempotency_strategy": 123,
                "idempotency_scope": "report-section",
            }
        )


def test_workflow_spec_rejects_unsupported_side_effect_class() -> None:
    with pytest.raises(ValueError, match="unsupported node recovery side_effect_class"):
        WorkflowSpec.from_mapping(
            {
                "workflow_id": "invalid-recovery-policy",
                "nodes": [
                    {
                        "node_id": "node",
                        "agent_type": "agent",
                        "recovery_policy": {"side_effect_class": "maybe_safe"},
                    }
                ],
            }
        )
