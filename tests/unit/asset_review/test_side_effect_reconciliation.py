from __future__ import annotations

import asyncio
import pytest

from octop.infra.asset_review.side_effect_reconciliation import (
    ProviderReconciliationRegistry,
    ProviderReconciliationResult,
    assess_side_effect_reconciliation,
    reconcile_workflow_side_effect,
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
    assert result["items"][0]["can_claim_submission"] is True
    assert result["items"][1]["can_dispatch"] is False


def test_assessment_rejects_unknown_ledger_status() -> None:
    with pytest.raises(ValueError, match="unsupported status"):
        assess_side_effect_reconciliation([{"status": "replaying"}])


def test_empty_assessment_does_not_require_provider_adapter() -> None:
    result = assess_side_effect_reconciliation([])
    assert result["items"] == []
    assert result["requires_provider_adapter"] is False
    assert result["automatic_replay_permitted"] is False


class _FakeProviderAdapter:
    def __init__(self, result: ProviderReconciliationResult) -> None:
        self.result = result
        self.lookups: list[dict[str, str]] = []

    async def lookup(
        self, *, idempotency_key: str, external_reference: str
    ) -> ProviderReconciliationResult:
        self.lookups.append(
            {
                "idempotency_key": idempotency_key,
                "external_reference": external_reference,
            }
        )
        return self.result


class _FakeRepository:
    def __init__(self) -> None:
        self.finished: list[dict[str, str]] = []

    def finish_workflow_side_effect(self, **kwargs: str) -> dict[str, str]:
        self.finished.append(kwargs)
        return {"effect_id": kwargs["effect_id"], "status": kwargs["status"]}


@pytest.mark.asyncio
async def test_provider_reconciliation_records_only_confirmed_terminal_results() -> None:
    adapter = _FakeProviderAdapter(
        ProviderReconciliationResult(
            status="succeeded",
            external_reference="provider-operation-123",
            response_sha256="a" * 64,
        )
    )
    registry = ProviderReconciliationRegistry()
    registry.register("valuation-provider", adapter)
    repository = _FakeRepository()
    result = await reconcile_workflow_side_effect(
        repository=repository,
        side_effect={
            "effect_id": "effect-1",
            "status": "unknown",
            "provider_ref": "valuation-provider",
            "provider_idempotency_key": "stable-key",
            "external_reference": "",
        },
        registry=registry,
        actor="reviewer-1",
    )
    assert result["status"] == "succeeded"
    assert result["state_changed"] is True
    assert result["automatic_replay_permitted"] is False
    assert adapter.lookups == [
        {"idempotency_key": "stable-key", "external_reference": ""}
    ]
    assert repository.finished == [
        {
            "effect_id": "effect-1",
            "status": "succeeded",
            "actor": "reviewer-1",
            "external_reference": "provider-operation-123",
            "response_sha256": "a" * 64,
            "error_category": "",
        }
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_status", ["pending", "not_found", "unknown"])
async def test_nonterminal_provider_lookup_never_changes_ledger_or_allows_replay(
    provider_status: str,
) -> None:
    registry = ProviderReconciliationRegistry()
    registry.register(
        "provider",
        _FakeProviderAdapter(ProviderReconciliationResult(status=provider_status)),
    )
    repository = _FakeRepository()
    result = await reconcile_workflow_side_effect(
        repository=repository,
        side_effect={
            "effect_id": "effect-2",
            "status": "submitted",
            "provider_ref": "provider",
            "provider_idempotency_key": "key",
        },
        registry=registry,
    )
    assert result["status"] == provider_status
    assert result["state_changed"] is False
    assert result["automatic_replay_permitted"] is False
    assert repository.finished == []


@pytest.mark.asyncio
async def test_missing_provider_adapter_is_fail_closed() -> None:
    repository = _FakeRepository()
    result = await reconcile_workflow_side_effect(
        repository=repository,
        side_effect={
            "effect_id": "effect-3",
            "status": "unknown",
            "provider_ref": "not-configured",
            "provider_idempotency_key": "key",
        },
        registry=ProviderReconciliationRegistry(),
    )
    assert result["status"] == "adapter_unavailable"
    assert result["state_changed"] is False
    assert result["automatic_replay_permitted"] is False
    assert repository.finished == []


def test_provider_registry_rejects_duplicate_configuration_references() -> None:
    registry = ProviderReconciliationRegistry()
    adapter = _FakeProviderAdapter(ProviderReconciliationResult(status="pending"))
    registry.register("provider", adapter)
    with pytest.raises(ValueError, match="already registered"):
        registry.register("provider", adapter)



@pytest.mark.asyncio
async def test_provider_lookup_timeout_does_not_change_ledger_or_allow_replay() -> None:
    class _HangingAdapter:
        async def lookup(
            self, *, idempotency_key: str, external_reference: str
        ) -> ProviderReconciliationResult:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

    registry = ProviderReconciliationRegistry()
    registry.register("provider", _HangingAdapter())
    repository = _FakeRepository()
    result = await reconcile_workflow_side_effect(
        repository=repository,
        side_effect={
            "effect_id": "effect-timeout",
            "status": "submitted",
            "provider_ref": "provider",
            "provider_idempotency_key": "stable-key",
        },
        registry=registry,
        lookup_timeout_seconds=0.1,
    )
    assert result == {
        "status": "lookup_timed_out",
        "effect_id": "effect-timeout",
        "state_changed": False,
        "automatic_replay_permitted": False,
    }
    assert repository.finished == []


@pytest.mark.asyncio
async def test_provider_lookup_requires_complete_identity_contract() -> None:
    adapter = _FakeProviderAdapter(ProviderReconciliationResult(status="succeeded"))
    registry = ProviderReconciliationRegistry()
    registry.register("provider", adapter)
    repository = _FakeRepository()
    result = await reconcile_workflow_side_effect(
        repository=repository,
        side_effect={
            "effect_id": "effect-missing-key",
            "status": "unknown",
            "provider_ref": "provider",
            "provider_idempotency_key": "",
        },
        registry=registry,
    )
    assert result["status"] == "invalid_lookup_contract"
    assert result["state_changed"] is False
    assert result["automatic_replay_permitted"] is False
    assert adapter.lookups == []
    assert repository.finished == []


@pytest.mark.asyncio
async def test_provider_lookup_rejects_out_of_range_timeout() -> None:
    registry = ProviderReconciliationRegistry()
    registry.register(
        "provider",
        _FakeProviderAdapter(ProviderReconciliationResult(status="pending")),
    )
    with pytest.raises(ValueError, match="lookup_timeout_seconds"):
        await reconcile_workflow_side_effect(
            repository=_FakeRepository(),
            side_effect={
                "effect_id": "effect-invalid-timeout",
                "status": "submitted",
                "provider_ref": "provider",
                "provider_idempotency_key": "stable-key",
            },
            registry=registry,
            lookup_timeout_seconds=0,
        )
