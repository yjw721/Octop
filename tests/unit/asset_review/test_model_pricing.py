from __future__ import annotations

from decimal import Decimal

import pytest

from octop.infra.asset_review.model_pricing import (
    ModelPricing,
    ModelPricingRegistry,
    estimate_model_cost,
)


def _pricing(**overrides):
    values = {
        "model_ref": "configured-provider/configured-model",
        "pricing_version": "contract-2026-01",
        "currency": "USD",
        "input_per_million": "2.5",
        "output_per_million": "10",
        "cached_input_per_million": "0.5",
        "effective_from": 100,
        "effective_until": 200,
    }
    values.update(overrides)
    return ModelPricing.from_mapping(values)


def test_registry_resolves_versioned_model_pricing() -> None:
    old = _pricing(effective_from=100, effective_until=200)
    new = _pricing(pricing_version="contract-2026-02", input_per_million="3", effective_from=200, effective_until=None)
    registry = ModelPricingRegistry([old, new])
    assert registry.resolve(old.model_ref, at=199).pricing_version == "contract-2026-01"
    assert registry.resolve(old.model_ref, at=200).pricing_version == "contract-2026-02"


def test_registry_rejects_overlapping_periods_and_duplicate_versions() -> None:
    registry = ModelPricingRegistry([_pricing()])
    with pytest.raises(ValueError, match="must not overlap"):
        registry.register(_pricing(pricing_version="overlap", effective_from=150, effective_until=250))
    with pytest.raises(ValueError, match="already registered"):
        registry.register(_pricing())


def test_cost_estimate_separates_standard_cached_and_output_tokens() -> None:
    pricing = _pricing()
    estimate = estimate_model_cost(
        pricing,
        input_tokens=1_000_000,
        output_tokens=500_000,
        cached_input_tokens=200_000,
    )
    assert estimate.usage_complete is True
    assert estimate.currency == "USD"
    assert estimate.input_cost == Decimal("2.00000000")
    assert estimate.cached_input_cost == Decimal("0.10000000")
    assert estimate.output_cost == Decimal("5.00000000")
    assert estimate.total_cost == Decimal("7.10000000")


def test_cost_is_not_estimated_when_usage_is_incomplete() -> None:
    estimate = estimate_model_cost(
        _pricing(), input_tokens=None, output_tokens=100
    )
    assert estimate.usage_complete is False
    assert estimate.total_cost is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"input_tokens": -1, "output_tokens": 1},
        {"input_tokens": 1, "output_tokens": True},
        {"input_tokens": None, "output_tokens": 1, "cached_input_tokens": 0},
        {"input_tokens": 1, "output_tokens": 1, "cached_input_tokens": 2},
    ],
)
def test_cost_estimate_rejects_invalid_token_counts(kwargs) -> None:
    with pytest.raises(ValueError):
        estimate_model_cost(_pricing(), **kwargs)


def test_cached_tokens_require_explicit_price() -> None:
    pricing = _pricing(cached_input_per_million=None)
    with pytest.raises(ValueError, match="explicit cached-token price"):
        estimate_model_cost(
            pricing, input_tokens=100, output_tokens=10, cached_input_tokens=10
        )


def test_pricing_config_rejects_invalid_rates_and_currency() -> None:
    with pytest.raises(ValueError, match="finite non-negative decimal"):
        _pricing(input_per_million="NaN")
    with pytest.raises(ValueError, match="currency"):
        _pricing(currency="usd")


def test_pricing_registry_requires_an_effective_version() -> None:
    registry = ModelPricingRegistry([_pricing()])
    with pytest.raises(LookupError, match="no unique effective"):
        registry.resolve("unknown/model", at=150)
    with pytest.raises(LookupError, match="no unique effective"):
        registry.resolve("configured-provider/configured-model", at=99)


def test_deployment_pricing_loader_reads_configured_file(tmp_path) -> None:
    import json

    from octop.infra.asset_review.model_pricing_config import (
        MODEL_PRICING_FILE_ENV,
        load_model_pricing_registry,
    )

    path = tmp_path / "model-pricing.json"
    path.write_text(json.dumps({"entries": [{
        "model_ref": "provider/model", "pricing_version": "v1",
        "currency": "USD", "input_per_million": "1",
        "output_per_million": "2", "effective_from": 100,
    }]}), encoding="utf-8")
    registry = load_model_pricing_registry({MODEL_PRICING_FILE_ENV: str(path)})
    assert registry is not None
    assert registry.resolve("provider/model", at=100).pricing_version == "v1"


def test_deployment_pricing_loader_returns_none_when_not_configured() -> None:
    from octop.infra.asset_review.model_pricing_config import load_model_pricing_registry

    assert load_model_pricing_registry({}) is None


def test_deployment_pricing_loader_rejects_invalid_config(tmp_path) -> None:
    from octop.infra.asset_review.model_pricing_config import (
        MODEL_PRICING_FILE_ENV,
        load_model_pricing_registry,
    )

    path = tmp_path / "invalid-pricing.json"
    path.write_text('{"entries": "not-an-array"}', encoding="utf-8")
    with pytest.raises(ValueError, match="entries array"):
        load_model_pricing_registry({MODEL_PRICING_FILE_ENV: str(path)})


def test_live_invocation_cost_fields_snapshot_price_and_decimal_amount(monkeypatch) -> None:
    from types import SimpleNamespace

    import octop.api.routers.asset_review as api
    from octop.infra.asset_review.model_pricing import ModelPricingRegistry

    registry = ModelPricingRegistry.from_config([{
        "model_ref": "provider/model", "pricing_version": "contract-v1",
        "currency": "USD", "input_per_million": "2",
        "output_per_million": "4", "effective_from": 100,
    }])
    monkeypatch.setattr(api, "load_model_pricing_registry", lambda: registry)
    result = api._model_cost_audit_fields(
        "provider/model",
        SimpleNamespace(input_tokens=1000, output_tokens=500, cached_input_tokens=None),
        invoked_at=150,
    )
    assert result["pricing_status"] == "estimated"
    assert result["pricing_version"] == "contract-v1"
    assert result["pricing_effective_at"] == 150
    assert result["input_cost"] == "0.00200000"
    assert result["output_cost"] == "0.00200000"
    assert result["total_cost"] == "0.00400000"
    assert result["pricing_snapshot"]["input_per_million"] == "2"


def test_live_invocation_cost_fields_fail_closed_for_invalid_cached_usage(monkeypatch) -> None:
    from types import SimpleNamespace

    import octop.api.routers.asset_review as api
    from octop.infra.asset_review.model_pricing import ModelPricingRegistry

    registry = ModelPricingRegistry.from_config([{
        "model_ref": "provider/model", "pricing_version": "contract-v1",
        "currency": "USD", "input_per_million": "2",
        "output_per_million": "4", "effective_from": 100,
    }])
    monkeypatch.setattr(api, "load_model_pricing_registry", lambda: registry)
    result = api._model_cost_audit_fields(
        "provider/model",
        SimpleNamespace(input_tokens=100, output_tokens=50, cached_input_tokens=120),
        invoked_at=150,
    )
    assert result["pricing_status"] == "usage_incomplete"
    assert result["cached_input_tokens"] is None
    assert result.get("total_cost") is None


def test_live_invocation_cost_fields_do_not_estimate_without_registry(monkeypatch) -> None:
    from types import SimpleNamespace

    import octop.api.routers.asset_review as api

    monkeypatch.setattr(api, "load_model_pricing_registry", lambda: None)
    result = api._model_cost_audit_fields(
        "provider/model",
        SimpleNamespace(input_tokens=100, output_tokens=50, cached_input_tokens=None),
        invoked_at=150,
    )
    assert result["pricing_status"] == "not_estimated"
    assert result.get("total_cost") is None


def test_live_invocation_cost_fields_do_not_assume_zero_cached_tokens(monkeypatch) -> None:
    from types import SimpleNamespace

    import octop.api.routers.asset_review as api
    from octop.infra.asset_review.model_pricing import ModelPricingRegistry

    registry = ModelPricingRegistry.from_config([{
        "model_ref": "provider/model", "pricing_version": "cached-contract-v1",
        "currency": "USD", "input_per_million": "2",
        "output_per_million": "4", "cached_input_per_million": "0.5",
        "effective_from": 100,
    }])
    monkeypatch.setattr(api, "load_model_pricing_registry", lambda: registry)
    result = api._model_cost_audit_fields(
        "provider/model",
        SimpleNamespace(input_tokens=100, output_tokens=50, cached_input_tokens=None),
        invoked_at=150,
    )
    assert result["pricing_status"] == "usage_incomplete"
    assert result.get("total_cost") is None
    assert result["pricing_snapshot"]["cached_input_per_million"] == "0.5"
