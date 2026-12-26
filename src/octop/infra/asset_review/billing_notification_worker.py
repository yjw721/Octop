"""Lifecycle-managed worker for the project-scoped billing notification outbox.

Delivery is at-least-once: providers must deduplicate using notification_id or
dedupe_key because a process may stop after remote acceptance but before the
database records success.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from octop.infra.asset_review.billing_notification_providers import (
    BillingNotificationDeliveryError,
    BillingNotificationProviderRegistry,
)

logger = logging.getLogger(__name__)


class BillingNotificationWorkerService:
    def __init__(
        self,
        *,
        repository: Any,
        providers: BillingNotificationProviderRegistry,
        worker_id: str,
        lease_seconds: int = 60,
        idle_poll_seconds: float = 2.0,
        batch_size: int = 20,
        send_timeout_seconds: float = 30.0,
        retry_base_seconds: int = 60,
        retry_max_seconds: int = 3600,
        max_attempts: int = 5,
        evaluation_interval_seconds: int = 60,
        evaluation_batch_size: int = 500,
    ) -> None:
        if not worker_id.strip():
            raise ValueError("worker_id is required")
        if not providers:
            raise ValueError("notification worker requires at least one registered provider")
        if lease_seconds < 5 or lease_seconds > 3600:
            raise ValueError("lease_seconds must be between 5 and 3600")
        if not 0.05 <= float(idle_poll_seconds) <= 60:
            raise ValueError("idle_poll_seconds must be between 0.05 and 60")
        if not 1 <= batch_size <= 200:
            raise ValueError("batch_size must be between 1 and 200")
        if not 0.1 <= float(send_timeout_seconds) <= 3600:
            raise ValueError("send_timeout_seconds must be between 0.1 and 3600")
        if float(send_timeout_seconds) >= lease_seconds:
            raise ValueError("send_timeout_seconds must be shorter than lease_seconds")
        if retry_base_seconds < 0 or retry_max_seconds < retry_base_seconds:
            raise ValueError("invalid notification retry backoff")
        if not 1 <= max_attempts <= 100:
            raise ValueError("max_attempts must be between 1 and 100")
        if not 5 <= evaluation_interval_seconds <= 86400:
            raise ValueError("evaluation_interval_seconds must be between 5 and 86400")
        if not 1 <= evaluation_batch_size <= 5000:
            raise ValueError("evaluation_batch_size must be between 1 and 5000")
        self._repository = repository
        self._providers = providers
        self._worker_id = worker_id
        self._lease_seconds = lease_seconds
        self._idle_poll_seconds = float(idle_poll_seconds)
        self._batch_size = batch_size
        self._send_timeout_seconds = float(send_timeout_seconds)
        self._retry_base_seconds = retry_base_seconds
        self._retry_max_seconds = retry_max_seconds
        self._max_attempts = max_attempts
        self._evaluation_interval_seconds = evaluation_interval_seconds
        self._evaluation_batch_size = evaluation_batch_size
        self._last_evaluation_monotonic: float | None = None
        self._stop_event: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None
        self._metrics: dict[str, Any] = {"iterations": 0, "claimed": 0, "sent": 0, "failed": 0, "dead_lettered": 0, "cancelled_before_send": 0, "provider_errors_by_category": {}, "last_iteration_at": None, "last_success_at": None, "last_error_at": None, "last_error_category": None}

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def worker_id(self) -> str:
        return self._worker_id

    @property
    def metrics(self) -> dict[str, Any]:
        snapshot = dict(self._metrics)
        snapshot["provider_errors_by_category"] = dict(self._metrics["provider_errors_by_category"])
        snapshot["running"] = self.running
        snapshot["worker_id"] = self._worker_id
        return snapshot

    async def run_once(self) -> int:
        """Evaluate due rules on schedule, then deliver one bounded outbox batch."""
        self._metrics["iterations"] += 1
        self._metrics["last_iteration_at"] = int(time.time())
        monotonic_now = time.monotonic()
        if (
            self._last_evaluation_monotonic is None
            or monotonic_now - self._last_evaluation_monotonic >= self._evaluation_interval_seconds
        ):
            self._repository.enqueue_due_billing_sla_notifications(
                limit=self._evaluation_batch_size,
            )
            self._last_evaluation_monotonic = monotonic_now
        items = self._repository.claim_billing_notifications(
            worker_id=self._worker_id,
            lease_seconds=self._lease_seconds,
            limit=self._batch_size,
            channel_keys=self._providers.channel_keys,
        )
        self._metrics["claimed"] += len(items)
        for item in items:
            provider = self._providers.get(str(item.get("channel_key") or ""))
            if provider is None:
                # This should only occur if a provider registry is mutated while
                # running. Fail safely; never dispatch through an unknown channel.
                self._repository.finish_billing_notification(
                    notification_id=item["notification_id"],
                    worker_id=self._worker_id,
                    succeeded=False,
                    error="notification provider is no longer registered",
                    retry_after_seconds=self._retry_delay(int(item["attempt_count"])),
                    max_attempts=self._max_attempts,
                )
                continue
            if not self._repository.validate_billing_notification_before_delivery(
                notification_id=str(item["notification_id"]),
                worker_id=self._worker_id,
            ):
                self._metrics["cancelled_before_send"] += 1
                continue
            try:
                await asyncio.wait_for(
                    provider.send(item),
                    timeout=self._send_timeout_seconds,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                structured = exc if isinstance(exc, BillingNotificationDeliveryError) else None
                category = (
                    structured.category if structured is not None
                    else ("timeout" if isinstance(exc, TimeoutError) else "provider_error")
                )
                retryable = structured.retryable if structured is not None else True
                retry_after = structured.retry_after_seconds if structured is not None else None
                retry_delay = self._retry_delay(int(item["attempt_count"]))
                if retry_after is not None:
                    retry_delay = max(retry_delay, retry_after)
                error = f"{type(exc).__name__}: {exc}"
                result = self._repository.finish_billing_notification(
                    notification_id=item["notification_id"], worker_id=self._worker_id,
                    succeeded=False, error=error, error_category=category,
                    retryable=retryable, retry_after_seconds=retry_delay,
                    max_attempts=self._max_attempts,
                )
                counts = self._metrics["provider_errors_by_category"]
                counts[category] = counts.get(category, 0) + 1
                self._metrics["failed"] += 1
                if result.get("status") == "dead":
                    self._metrics["dead_lettered"] += 1
                self._metrics["last_error_at"] = int(time.time())
                self._metrics["last_error_category"] = category
                logger.warning(
                    "Billing notification delivery failed "
                    "(notification_id=%s, channel=%s, category=%s)",
                    item.get("notification_id"), item.get("channel_key"), category,
                )
            else:
                self._repository.finish_billing_notification(
                    notification_id=item["notification_id"], worker_id=self._worker_id,
                    succeeded=True, max_attempts=self._max_attempts,
                )
                self._metrics["sent"] += 1
                self._metrics["last_success_at"] = int(time.time())
        return len(items)

    def _retry_delay(self, attempt: int) -> int:
        exponent = max(0, min(attempt - 1, 30))
        delay = self._retry_base_seconds * (2**exponent)
        return min(delay, self._retry_max_seconds)

    async def start(self) -> None:
        if self.running:
            return
        if self._task is not None and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(
            self._run_forever(self._stop_event),
            name=f"asset-review-billing-notification-worker:{self._worker_id}",
        )

    async def _run_forever(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                processed = await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                self._metrics["last_error_at"] = int(time.time())
                self._metrics["last_error_category"] = "worker_iteration_error"
                counts = self._metrics["provider_errors_by_category"]
                counts["worker_iteration_error"] = counts.get("worker_iteration_error", 0) + 1
                logger.exception("Billing notification worker iteration failed")
                processed = 0
            if processed == 0 and not stop_event.is_set():
                try:
                    await asyncio.wait_for(
                        stop_event.wait(), timeout=self._idle_poll_seconds,
                    )
                except TimeoutError:
                    pass

    async def stop(self) -> None:
        task = self._task
        stop_event = self._stop_event
        if task is None:
            return
        if stop_event is not None:
            stop_event.set()
        try:
            await task
        finally:
            self._task = None
            self._stop_event = None

    async def __aenter__(self) -> BillingNotificationWorkerService:
        await self.start()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        await self.stop()
