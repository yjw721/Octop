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


class BillingNotificationDeliveryError(Exception):
    """Structured provider failure with an explicit retry classification."""

    def __init__(self, message: str, *, category: str = "provider_error", retryable: bool = True, retry_after_seconds: int | None = None) -> None:
        super().__init__(message)
        normalized_category = str(category).strip()
        if not normalized_category or len(normalized_category) > 64:
            raise ValueError("delivery error category must contain 1 to 64 characters")
        if retry_after_seconds is not None and retry_after_seconds < 0:
            raise ValueError("retry_after_seconds must be non-negative")
        self.category = normalized_category
        self.retryable = bool(retryable)
        self.retry_after_seconds = retry_after_seconds


class BillingNotificationRateLimited(BillingNotificationDeliveryError):
    """Provider rate limit; retry after the supplied delay when available."""

    def __init__(self, message: str, *, retry_after_seconds: int | None = None) -> None:
        super().__init__(message, category="rate_limited", retryable=True, retry_after_seconds=retry_after_seconds)


class BillingNotificationPermanentError(BillingNotificationDeliveryError):
    """Non-retryable provider rejection, such as invalid recipient/configuration."""

    def __init__(self, message: str, *, category: str = "permanent_rejection") -> None:
        super().__init__(message, category=category, retryable=False)
