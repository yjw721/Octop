"""Read-only reconciliation assessment and provider lookup contracts.

Provider adapters are explicitly registered by application composition;
ambiguous external operations are never considered safe to replay.
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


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
                "can_claim_submission": status == "prepared",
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
            "A provider lookup result of not-found is not sufficient for replay unless "
            "the provider guarantees authoritative absence.",
        ],
    }


@dataclass(frozen=True)
class ProviderReconciliationResult:
    """Minimal, payload-free outcome returned by a provider lookup adapter."""

    status: str
    external_reference: str = ""
    response_sha256: str = ""
    error_category: str = ""


class ProviderReconciliationAdapter(Protocol):
    async def lookup(
        self,
        *,
        idempotency_key: str,
        external_reference: str,
    ) -> ProviderReconciliationResult:
        """Look up an operation without creating or replaying it."""


class ProviderReconciliationRegistry:
    """Explicit allow-list of provider lookup adapters, keyed by config reference."""

    def __init__(self) -> None:
        self._adapters: dict[str, ProviderReconciliationAdapter] = {}

    def register(
        self,
        provider_ref: str,
        adapter: ProviderReconciliationAdapter,
        *,
        replace: bool = False,
    ) -> None:
        key = str(provider_ref or "").strip()
        if not key or len(key) > 256:
            raise ValueError("provider_ref must contain 1 to 256 characters")
        if not callable(getattr(adapter, "lookup", None)):
            raise ValueError("provider reconciliation adapter must implement lookup")
        if key in self._adapters and not replace:
            raise ValueError("provider reconciliation adapter is already registered")
        self._adapters[key] = adapter

    def get(self, provider_ref: str) -> ProviderReconciliationAdapter | None:
        return self._adapters.get(provider_ref)


async def reconcile_workflow_side_effect(
    *,
    repository: Any,
    side_effect: Mapping[str, Any],
    registry: ProviderReconciliationRegistry,
    actor: str = "system",
    lookup_timeout_seconds: float = 15.0,
) -> dict[str, Any]:
    """Query a provider and record only confirmed terminal outcomes.

    A not_found result is deliberately non-authoritative: provider APIs may be
    eventually consistent, so it never grants permission to submit again.
    """
    status = str(side_effect.get("status") or "")
    if status not in {"submitted", "unknown"}:
        raise ValueError("only submitted or unknown side effects can be reconciled")
    effect_id = str(side_effect.get("effect_id") or "").strip()
    provider_ref = str(side_effect.get("provider_ref") or "").strip()
    idempotency_key = str(side_effect.get("provider_idempotency_key") or "").strip()
    if not effect_id or not provider_ref or not idempotency_key:
        return {
            "status": "invalid_lookup_contract",
            "effect_id": effect_id or None,
            "state_changed": False,
            "automatic_replay_permitted": False,
        }
    if (
        isinstance(lookup_timeout_seconds, bool)
        or not isinstance(lookup_timeout_seconds, (int, float))
        or not 0.1 <= float(lookup_timeout_seconds) <= 300
    ):
        raise ValueError("lookup_timeout_seconds must be between 0.1 and 300 seconds")
    adapter = registry.get(provider_ref)
    if adapter is None:
        return {
            "status": "adapter_unavailable",
            "effect_id": side_effect.get("effect_id"),
            "state_changed": False,
            "automatic_replay_permitted": False,
        }
    try:
        result = await asyncio.wait_for(
            adapter.lookup(
                idempotency_key=idempotency_key,
                external_reference=str(side_effect.get("external_reference") or ""),
            ),
            timeout=float(lookup_timeout_seconds),
        )
    except TimeoutError:
        return {
            "status": "lookup_timed_out",
            "effect_id": effect_id,
            "state_changed": False,
            "automatic_replay_permitted": False,
        }
    if not isinstance(result, ProviderReconciliationResult):
        raise ValueError("provider adapter returned an invalid reconciliation result")
    if result.status in {"pending", "not_found", "unknown"}:
        return {
            "status": result.status,
            "effect_id": side_effect.get("effect_id"),
            "state_changed": False,
            "automatic_replay_permitted": False,
        }
    if result.status not in {"succeeded", "failed"}:
        raise ValueError("provider adapter returned an unsupported reconciliation status")
    updated = repository.finish_workflow_side_effect(
        effect_id=effect_id,
        status=result.status,
        actor=actor,
        external_reference=result.external_reference,
        response_sha256=result.response_sha256,
        error_category=result.error_category,
    )
    return {
        "status": result.status,
        "effect_id": side_effect.get("effect_id"),
        "state_changed": True,
        "side_effect": updated,
        "automatic_replay_permitted": False,
    }
