"""Explicit notification channel contracts and runtime registry.

No external delivery provider is enabled by default. Deployments register only
channels whose credentials, consent and delivery semantics they have configured.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable


_CHANNEL_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


@runtime_checkable
class BillingNotificationProvider(Protocol):
    """A channel adapter; implementations must use notification_id/dedupe_key idempotently."""

    async def send(self, notification: Mapping[str, Any]) -> None:
        """Deliver one notification or raise an exception describing the failure."""


class BillingNotificationProviderRegistry:
    """Process-local registry of explicitly configured notification channels."""

    def __init__(self) -> None:
        self._providers: dict[str, BillingNotificationProvider] = {}

    def register(self, channel_key: str, provider: BillingNotificationProvider) -> None:
        key = str(channel_key).strip()
        if not _CHANNEL_KEY.fullmatch(key):
            raise ValueError("channel_key must be a stable provider identifier")
        if not isinstance(provider, BillingNotificationProvider):
            raise TypeError("provider must implement async send(notification)")
        if key in self._providers:
            raise ValueError(f"notification provider already registered: {key}")
        self._providers[key] = provider

    def get(self, channel_key: str) -> BillingNotificationProvider | None:
        return self._providers.get(channel_key)

    @property
    def channel_keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._providers))

    def __len__(self) -> int:
        return len(self._providers)

    def __bool__(self) -> bool:
        return bool(self._providers)
