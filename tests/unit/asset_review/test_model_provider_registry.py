from __future__ import annotations

from types import SimpleNamespace

import pytest

from octop.infra.asset_review.model_provider_registry import (
    ModelProviderCapabilities,
    ModelProviderRegistry,
)


def _provider(name: str, models: list[dict], *, enabled: bool = True):
    return SimpleNamespace(
        name=name, kind="configurable-protocol", enabled=enabled,
        get_models=lambda: models,
    )


def test_registry_builds_configured_model_without_vendor_specific_branches() -> None:
    calls = []
    provider = _provider(
        "institution-private",
        [{"id": "chat-model-a", "capabilities": {"structured_output": True}}],
    )
    registry = ModelProviderRegistry.from_configured_providers(
        [provider],
        locality_resolver=lambda _row: "local",
        model_factory=lambda row, *, model_id: calls.append((row.name, model_id)) or "model",
    )
    registration = registry.get("INSTITUTION-PRIVATE/CHAT-MODEL-A")
    assert registration is not None
    assert registration.provider_kind == "configurable-protocol"
    assert registration.capabilities.locality == "local"
    assert registration.capabilities.structured_output is True
    assert registration.capabilities.provider_idempotency_keys is False
    assert registry.build("institution-private/chat-model-a") == "model"
    assert calls == [("institution-private", "chat-model-a")]


def test_registry_skips_disabled_provider_and_invalid_model_rows() -> None:
    enabled = _provider("enabled", [{"id": "chat"}])
    disabled = _provider("disabled", [{"id": "chat"}], enabled=False)
    malformed = _provider("malformed", [{"name": "missing-id"}])
    registry = ModelProviderRegistry.from_configured_providers(
        [enabled, disabled, malformed],
        locality_resolver=lambda _row: "unknown",
        model_factory=lambda *_args, **_kwargs: object(),
    )
    assert len(registry) == 1
    assert registry.get("disabled/chat") is None
    assert registry.get("malformed/") is None


def test_registry_rejects_duplicate_refs_unless_explicitly_replaced() -> None:
    registry = ModelProviderRegistry.from_configured_providers(
        [_provider("provider", [{"id": "model"}])],
        locality_resolver=lambda _row: "remote",
        model_factory=lambda *_args, **_kwargs: "first",
    )
    first = registry.get("provider/model")
    assert first is not None
    with pytest.raises(ValueError, match="already registered"):
        registry.register(first)
    registry.register(first, replace=True)
    assert registry.build("provider/model") == "first"


def test_capabilities_fail_closed_on_invalid_or_inconsistent_declarations() -> None:
    with pytest.raises(ValueError, match="must be boolean"):
        ModelProviderCapabilities.from_mapping({"tool_calling": "yes"}, locality="local")
    with pytest.raises(ValueError, match="requires provider_idempotency_keys"):
        ModelProviderCapabilities.from_mapping(
            {"lookup_by_idempotency_key": True}, locality="remote"
        )
    with pytest.raises(ValueError, match="unsupported provider locality"):
        ModelProviderCapabilities.from_mapping({}, locality="nearby")


def test_registry_does_not_build_unregistered_or_non_chat_models() -> None:
    registry = ModelProviderRegistry()
    with pytest.raises(KeyError):
        registry.build("unknown/model")
    registry = ModelProviderRegistry.from_configured_providers(
        [_provider("provider", [{"id": "embed", "capabilities": {"chat": False}}])],
        locality_resolver=lambda _row: "local",
        model_factory=lambda *_args, **_kwargs: "should-not-build",
    )
    with pytest.raises(ValueError, match="does not support chat"):
        registry.build("provider/embed")


def test_registry_can_scope_construction_to_the_authorized_model_ref() -> None:
    calls = []
    provider = _provider(
        "provider",
        [
            {"id": "selected"},
            {"id": "unselected", "capabilities": {"tool_calling": "invalid"}},
        ],
    )
    registry = ModelProviderRegistry.from_configured_providers(
        [provider],
        locality_resolver=lambda _row: "local",
        model_factory=lambda _row, *, model_id: calls.append(model_id) or model_id,
        model_refs={"PROVIDER/SELECTED"},
    )
    assert len(registry) == 1
    assert registry.build("provider/selected") == "selected"
    assert calls == ["selected"]
