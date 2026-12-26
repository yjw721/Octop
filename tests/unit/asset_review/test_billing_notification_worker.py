from __future__ import annotations

import asyncio
from typing import Any

import pytest

from octop.infra.asset_review.billing_notification_providers import (
    BillingNotificationDeliveryError,
    BillingNotificationPermanentError,
    BillingNotificationRateLimited,
    BillingNotificationProviderRegistry,
)
from octop.infra.asset_review.billing_notification_worker import (
    BillingNotificationWorkerService,
)


class FakeProvider:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.sent: list[dict[str, Any]] = []

    async def send(self, notification):
        if self.error is not None:
            raise self.error
        self.sent.append(dict(notification))


class FakeRepository:
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.items = list(items)
        self.claim_calls: list[dict[str, Any]] = []
        self.finished: list[dict[str, Any]] = []
        self.evaluations: list[dict[str, Any]] = []
        self.validation_calls: list[dict[str, Any]] = []
        self.validation_result = True

    def enqueue_due_billing_sla_notifications(self, **kwargs):
        self.evaluations.append(kwargs)
        return {"created": 0, "skipped_unassigned": 0, "evaluated_at": 0}

    def claim_billing_notifications(self, **kwargs):
        self.claim_calls.append(kwargs)
        available = [
            item for item in self.items
            if item["channel_key"] in kwargs["channel_keys"]
        ][:kwargs["limit"]]
        self.items = [item for item in self.items if item not in available]
        return available

    def validate_billing_notification_before_delivery(self, **kwargs):
        self.validation_calls.append(kwargs)
        return self.validation_result

    def finish_billing_notification(self, **kwargs):
        self.finished.append(kwargs)
        return {**kwargs, "status": "dead" if not kwargs.get("retryable", True) else "failed"}


def _notification(notification_id: str, channel_key: str = "internal.test") -> dict[str, Any]:
    return {
        "notification_id": notification_id,
        "project_id": "project-one",
        "task_id": "task-one",
        "channel_key": channel_key,
        "dedupe_key": f"dedupe-{notification_id}",
        "attempt_count": 1,
        "payload": {},
    }


def _registry(provider: FakeProvider) -> BillingNotificationProviderRegistry:
    registry = BillingNotificationProviderRegistry()
    registry.register("internal.test", provider)
    return registry


@pytest.mark.asyncio
async def test_worker_delivers_only_registered_channels_and_records_success() -> None:
    provider = FakeProvider()
    repository = FakeRepository([
        _notification("notification-one"),
        _notification("notification-two", "unregistered.channel"),
    ])
    worker = BillingNotificationWorkerService(
        repository=repository,
        providers=_registry(provider),
        worker_id="notification-worker",
    )

    processed = await worker.run_once()

    assert processed == 1
    assert [item["notification_id"] for item in provider.sent] == ["notification-one"]
    assert repository.claim_calls[0]["channel_keys"] == ("internal.test",)
    assert repository.validation_calls == [{
        "notification_id": "notification-one", "worker_id": "notification-worker",
    }]
    assert repository.evaluations == [{"limit": 500}]
    assert repository.finished == [{
        "notification_id": "notification-one",
        "worker_id": "notification-worker",
        "succeeded": True,
        "max_attempts": 5,
    }]


@pytest.mark.asyncio
async def test_worker_uses_exponential_retry_and_dead_letter_limit() -> None:
    provider = FakeProvider(RuntimeError("provider unavailable"))
    notification = _notification("notification-one")
    notification["attempt_count"] = 3
    repository = FakeRepository([notification])
    worker = BillingNotificationWorkerService(
        repository=repository,
        providers=_registry(provider),
        worker_id="notification-worker",
        retry_base_seconds=7,
        retry_max_seconds=20,
        max_attempts=4,
    )

    await worker.run_once()

    assert repository.finished[0]["succeeded"] is False
    assert repository.finished[0]["retry_after_seconds"] == 20
    assert repository.finished[0]["max_attempts"] == 4


def test_worker_requires_explicit_provider_and_validates_configuration() -> None:
    registry = BillingNotificationProviderRegistry()
    with pytest.raises(ValueError, match="at least one registered provider"):
        BillingNotificationWorkerService(
            repository=FakeRepository([]),
            providers=registry,
            worker_id="notification-worker",
        )

    provider = FakeProvider()
    registry.register("internal.test", provider)
    with pytest.raises(ValueError, match="batch_size"):
        BillingNotificationWorkerService(
            repository=FakeRepository([]),
            providers=registry,
            worker_id="notification-worker",
            batch_size=0,
        )

    with pytest.raises(ValueError, match="shorter than lease_seconds"):
        BillingNotificationWorkerService(
            repository=FakeRepository([]),
            providers=registry,
            worker_id="notification-worker",
            lease_seconds=10,
            send_timeout_seconds=10,
        )


def test_provider_registry_rejects_invalid_and_duplicate_channel_keys() -> None:
    registry = BillingNotificationProviderRegistry()
    provider = FakeProvider()
    with pytest.raises(ValueError, match="stable provider identifier"):
        registry.register("", provider)
    registry.register("internal.test", provider)
    with pytest.raises(ValueError, match="already registered"):
        registry.register("internal.test", provider)
    assert registry.channel_keys == ("internal.test",)


@pytest.mark.asyncio
async def test_worker_starts_and_stops_gracefully() -> None:
    provider = FakeProvider()
    worker = BillingNotificationWorkerService(
        repository=FakeRepository([]),
        providers=_registry(provider),
        worker_id="notification-worker",
        idle_poll_seconds=60,
    )

    await worker.start()
    assert worker.running
    await asyncio.sleep(0)
    await worker.stop()
    assert not worker.running


@pytest.mark.asyncio
async def test_worker_evaluates_rules_on_configured_interval() -> None:
    provider = FakeProvider()
    repository = FakeRepository([])
    worker = BillingNotificationWorkerService(
        repository=repository,
        providers=_registry(provider),
        worker_id="notification-worker",
        evaluation_interval_seconds=3600,
        evaluation_batch_size=75,
    )

    await worker.run_once()
    await worker.run_once()

    assert repository.evaluations == [{"limit": 75}]


@pytest.mark.asyncio
async def test_worker_skips_provider_when_task_is_no_longer_deliverable() -> None:
    provider = FakeProvider()
    repository = FakeRepository([_notification("notification-stale")])
    repository.validation_result = False
    worker = BillingNotificationWorkerService(
        repository=repository,
        providers=_registry(provider),
        worker_id="notification-worker",
    )

    processed = await worker.run_once()

    assert processed == 1
    assert provider.sent == []
    assert repository.finished == []
    assert repository.validation_calls[0]["notification_id"] == "notification-stale"


@pytest.mark.asyncio
async def test_worker_dead_letters_permanent_provider_rejections_immediately() -> None:
    provider = FakeProvider(BillingNotificationPermanentError("invalid recipient"))
    repository = FakeRepository([_notification("notification-permanent")])
    worker = BillingNotificationWorkerService(
        repository=repository, providers=_registry(provider), worker_id="notification-worker",
    )

    await worker.run_once()

    failure = repository.finished[0]
    assert failure["retryable"] is False
    assert failure["error_category"] == "permanent_rejection"
    assert worker.metrics["dead_lettered"] == 1
    assert worker.metrics["provider_errors_by_category"] == {"permanent_rejection": 1}


@pytest.mark.asyncio
async def test_worker_honors_provider_rate_limit_retry_after_and_exposes_metrics() -> None:
    provider = FakeProvider(BillingNotificationRateLimited("slow down", retry_after_seconds=45))
    repository = FakeRepository([_notification("notification-rate-limited")])
    worker = BillingNotificationWorkerService(
        repository=repository, providers=_registry(provider), worker_id="notification-worker",
        retry_base_seconds=3, retry_max_seconds=30,
    )

    await worker.run_once()

    failure = repository.finished[0]
    assert failure["error_category"] == "rate_limited"
    assert failure["retry_after_seconds"] == 45
    assert failure["retryable"] is True
    metrics = worker.metrics
    assert metrics["claimed"] == 1
    assert metrics["failed"] == 1
    assert metrics["provider_errors_by_category"] == {"rate_limited": 1}
    metrics["provider_errors_by_category"]["rate_limited"] = 99
    assert worker.metrics["provider_errors_by_category"] == {"rate_limited": 1}
