from __future__ import annotations

import pytest

from octop.infra.asset_review.side_effect_reconciliation import (
    assess_side_effect_reconciliation,
)


def test_assessment_classifies_all_ledger_states_without_replay() -> None:
    effects = [
        {"effect_id": "a", "status": "prepared"},
        {"effect_id": "b", "status": "submitted"},
        {"effect_id": "c", "status": "succeeded"},
        {"effect_id": "d", "status": "failed"},
        {"effect_id": "e", "status": "unknown"},
    ]
    result = assess_side_effect_reconciliation(effects)
    assert result["counts"] == {
        "ready_for_submission": 1,
        "provider_outcome_must_be_verified": 1,
        "confirmed_succeeded": 1,
        "confirmed_failed": 1,
        "manual_reconciliation_required": 1,
    }
    assert result["provider_lookup_performed"] is False
    assert result["automatic_replay_permitted"] is False
    assert result["requires_provider_adapter"] is True
    assert all(not item["automatic_replay_permitted"] for item in result["items"])
    assert result["items"][0]["can_dispatch"] is True
    assert result["items"][1]["can_dispatch"] is False


def test_assessment_rejects_unknown_ledger_status() -> None:
    with pytest.raises(ValueError, match="unsupported status"):
        assess_side_effect_reconciliation([{"status": "replaying"}])


def test_empty_assessment_does_not_require_provider_adapter() -> None:
    result = assess_side_effect_reconciliation([])
    assert result["items"] == []
    assert result["requires_provider_adapter"] is False
    assert result["automatic_replay_permitted"] is False
