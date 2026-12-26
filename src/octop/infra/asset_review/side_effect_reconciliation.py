"""Read-only reconciliation assessment for workflow side effects.

Provider adapters may be added by application composition in a later increment.
This module never infers that an ambiguous external operation is safe to replay.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


_RECONCILIATION_STATES = {
    "prepared": "ready_for_submission",
    "submitted": "provider_outcome_must_be_verified",
    "succeeded": "confirmed_succeeded",
    "failed": "confirmed_failed",
    "unknown": "manual_reconciliation_required",
}


def assess_side_effect_reconciliation(
    side_effects: list[Mapping[str, Any]],
) -> dict[str, Any]:
    """Classify ledger entries without contacting providers or mutating state."""
    items: list[dict[str, Any]] = []
    counts = {
        "ready_for_submission": 0,
        "provider_outcome_must_be_verified": 0,
        "confirmed_succeeded": 0,
        "confirmed_failed": 0,
        "manual_reconciliation_required": 0,
    }
    for effect in side_effects:
        status = str(effect.get("status") or "")
        reconciliation_state = _RECONCILIATION_STATES.get(status)
        if reconciliation_state is None:
            raise ValueError("side-effect ledger contains an unsupported status")
        counts[reconciliation_state] += 1
        items.append(
            {
                "effect_id": str(effect.get("effect_id") or ""),
                "node_execution_id": str(effect.get("node_execution_id") or ""),
                "effect_key": str(effect.get("effect_key") or ""),
                "effect_type": str(effect.get("effect_type") or ""),
                "provider_ref": str(effect.get("provider_ref") or ""),
                "status": status,
                "reconciliation_state": reconciliation_state,
                "external_reference": str(effect.get("external_reference") or ""),
                "error_category": str(effect.get("error_category") or ""),
                "can_dispatch": status == "prepared",
                "automatic_replay_permitted": False,
            }
        )
    return {
        "items": items,
        "counts": counts,
        "provider_lookup_performed": False,
        "automatic_replay_permitted": False,
        "requires_provider_adapter": any(
            item["status"] in {"submitted", "unknown"} for item in items
        ),
        "limitations": [
            "This assessment reads only the local side-effect ledger.",
            "Submitted and unknown effects require provider-side lookup or operator verification.",
            "A provider lookup result of not-found is not sufficient for replay unless the provider guarantees authoritative absence.",
        ],
    }
