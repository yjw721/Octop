"""Configuration-driven registry for Asset Review chat model providers.

Capabilities are declarations, not assumptions inferred from vendor names.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ModelProviderCapabilities:
    locality: str = "unknown"
    chat: bool = True
    streaming: bool = False
    structured_output: bool = False
    tool_calling: bool = False
    provider_idempotency_keys: bool = False
    lookup_by_idempotency_key: bool = False

    @classmethod
    def from_mapping(
        cls, value: Mapping[str, Any] | None, *, locality: str
    ) -> "ModelProviderCapabilities":
        if locality not in {"local", "remote", "unknown"}:
            raise ValueError("unsupported provider locality")
        source = value or {}
        if not isinstance(source, Mapping):
            raise ValueError("model capabilities must be an object")
        names = (
            "chat", "streaming", "structured_output", "tool_calling",
            "provider_idempotency_keys", "lookup_by_idempotency_key",
        )
        parsed: dict[str, bool] = {}
        for name in names:
            raw = source.get(name, name == "chat")
            if type(raw) is not bool:
                raise ValueError(f"model capability {name} must be boolean")
            parsed[name] = raw
        if parsed["lookup_by_idempotency_key"] and not parsed["provider_idempotency_keys"]:
            raise ValueError("lookup_by_idempotency_key requires provider_idempotency_keys")
        return cls(locality=locality, **parsed)


@dataclass(frozen=True, slots=True)
class ModelProviderRegistration:
    model_ref: str
    provider_kind: str
    model_id: str
    capabilities: ModelProviderCapabilities
    factory: Callable[[], Any]


class ModelProviderRegistry:
    """In-process registry keyed by configured provider/model references."""

    def __init__(self) -> None:
        self._registrations: dict[str, ModelProviderRegistration] = {}

    def register(
        self, registration: ModelProviderRegistration, *, replace: bool = False
    ) -> None:
        key = registration.model_ref.strip().casefold()
        if not key or "/" not in key:
            raise ValueError("model_ref must use provider/model format")
        if key in self._registrations and not replace:
            raise ValueError(f"model provider already registered: {registration.model_ref}")
        self._registrations[key] = registration

    def get(self, model_ref: str) -> ModelProviderRegistration | None:
        return self._registrations.get(model_ref.strip().casefold())

    def build(self, model_ref: str) -> Any:
        registration = self.get(model_ref)
        if registration is None:
            raise KeyError(f"model provider is not registered: {model_ref}")
        if not registration.capabilities.chat:
            raise ValueError("registered model does not support chat")
        return registration.factory()

    def __len__(self) -> int:
        return len(self._registrations)

    @classmethod
    def from_configured_providers(
        cls,
        providers: Iterable[Any],
        *,
        locality_resolver: Callable[[Any], str],
        model_factory: Callable[..., Any],
        model_refs: set[str] | None = None,
    ) -> "ModelProviderRegistry":
        registry = cls()
        allowed_refs = (
            {item.casefold() for item in model_refs} if model_refs is not None else None
        )
        for provider in providers:
            provider_name = str(getattr(provider, "name", "") or "").strip()
            if not provider_name or not getattr(provider, "enabled", False):
                continue
            get_models = getattr(provider, "get_models", None)
            models = get_models() if callable(get_models) else []
            for model in models:
                if not isinstance(model, Mapping):
                    continue
                model_id = str(model.get("id") or "").strip()
                if not model_id:
                    continue
                locality = locality_resolver(provider)
                capabilities = ModelProviderCapabilities.from_mapping(
                    model.get("capabilities"), locality=locality
                )
                model_ref = f"{provider_name}/{model_id}"
                if allowed_refs is not None and model_ref.casefold() not in allowed_refs:
                    continue
                registry.register(
                    ModelProviderRegistration(
                        model_ref=model_ref,
                        provider_kind=str(getattr(provider, "kind", "") or ""),
                        model_id=model_id,
                        capabilities=capabilities,
                        factory=lambda row=provider, selected=model_id: model_factory(
                            row, model_id=selected
                        ),
                    )
                )
        return registry
