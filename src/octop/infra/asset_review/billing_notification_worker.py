"""Lifecycle-managed worker for the project-scoped billing notification outbox.

Delivery is at-least-once: providers must deduplicate using notification_id or
dedupe_key because a process may stop after remote acceptance but before the
database records success.
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import time
import uuid
from collections.abc import Mapping
from typing import Any

from octop.infra.asset_review.billing_notification_errors import (
    BillingNotificationWorkerIdentityConflict,
)
from octop.infra.asset_review.billing_notification_providers import (
    BillingNotificationDeliveryError,
    BillingNotificationProviderRegistry,
)

logger = logging.getLogger(__name__)


class BillingNotificationLeaseLost(RuntimeError):
    """Raised when the outbox lease is no longer owned by this worker."""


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
        channel_policies: Mapping[str, Mapping[str, Any]] | None = None,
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
        self._instance_token = uuid.uuid4().hex
        self._lease_seconds = lease_seconds
        self._idle_poll_seconds = float(idle_poll_seconds)
        self._batch_size = batch_size
        self._send_timeout_seconds = float(send_timeout_seconds)
        self._retry_base_seconds = retry_base_seconds
        self._retry_max_seconds = retry_max_seconds
        self._max_attempts = max_attempts
        self._evaluation_interval_seconds = evaluation_interval_seconds
        self._evaluation_batch_size = evaluation_batch_size
        configured_policies = dict(channel_policies or {})
        unknown_channels = set(configured_policies) - set(providers.channel_keys)
        if unknown_channels:
            raise ValueError(
                f"channel policies reference unregistered channels: {sorted(unknown_channels)}"
            )
        self._channel_policies: dict[str, dict[str, float | int]] = {}
        for channel_key in providers.channel_keys:
            policy = dict(configured_policies.get(channel_key, {}))
            raw_concurrency = policy.get("max_concurrency", 1)
            raw_interval = policy.get("min_interval_seconds", 0.0)
            if isinstance(raw_concurrency, bool) or not isinstance(raw_concurrency, int):
                raise ValueError(f"channel {channel_key} max_concurrency must be an integer")
            if isinstance(raw_interval, bool) or not isinstance(raw_interval, (int, float)):
                raise ValueError(f"channel {channel_key} min_interval_seconds must be numeric")
            max_concurrency = raw_concurrency
            min_interval_seconds = float(raw_interval)
            if not 1 <= max_concurrency <= batch_size:
                raise ValueError(
                    f"channel {channel_key} max_concurrency must be between 1 and batch_size"
                )
            if not 0.0 <= min_interval_seconds <= 3600.0:
                raise ValueError(
                    f"channel {channel_key} min_interval_seconds must be between 0 and 3600"
                )
            self._channel_policies[channel_key] = {
                "max_concurrency": max_concurrency,
                "min_interval_seconds": min_interval_seconds,
            }
        self._channel_rate_locks: dict[str, asyncio.Lock] = {}
        self._channel_next_send_at: dict[str, float] = {}
        self._last_evaluation_monotonic: float | None = None
        self._stop_event: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None
        self._metrics: dict[str, Any] = {
            "iterations": 0, "claimed": 0, "sent": 0, "failed": 0,
            "dead_lettered": 0, "cancelled_before_send": 0,
            "lease_renewals": 0, "lease_lost": 0,
            "provider_errors_by_category": {}, "last_iteration_at": None,
            "last_success_at": None, "last_error_at": None,
            "last_error_category": None,
        }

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
        snapshot["channel_policies"] = {key: dict(value) for key, value in self._channel_policies.items()}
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
        items: list[dict[str, Any]] = []
        for channel_key in self._providers.channel_keys:
            policy = self._channel_policies[channel_key]
            max_claims = min(self._batch_size, int(policy["max_concurrency"]))
            interval = float(policy["min_interval_seconds"])
            if interval > 0:
                lease_safe_slots = max(
                    1,
                    int((self._lease_seconds - self._send_timeout_seconds) // interval) + 1,
                )
                max_claims = min(max_claims, lease_safe_slots)
            claimed = self._repository.claim_billing_notifications(
                worker_id=self._worker_id,
                lease_seconds=self._lease_seconds,
                limit=max_claims,
                channel_keys=(channel_key,),
            )
            items.extend(claimed)
        self._metrics["claimed"] += len(items)
        delivery_tasks = [
            asyncio.create_task(self._deliver_notification(item)) for item in items
        ]
        try:
            await asyncio.gather(*delivery_tasks)
        except BillingNotificationWorkerIdentityConflict:
            for task in delivery_tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*delivery_tasks, return_exceptions=True)
            raise
        return len(items)


    async def _deliver_notification(self, item: Mapping[str, Any]) -> None:
        channel_key = str(item.get("channel_key") or "")
        provider = self._providers.get(channel_key)
        if provider is None:
            self._repository.finish_billing_notification(
                notification_id=item["notification_id"], worker_id=self._worker_id,
                succeeded=False, error="notification provider is no longer registered",
                error_category="provider_unavailable", retryable=True,
                retry_after_seconds=self._retry_delay(int(item["attempt_count"])),
                max_attempts=self._max_attempts,
            )
            return
        interval = float(self._channel_policies[channel_key]["min_interval_seconds"])
        if interval > 0:
            lock = self._channel_rate_locks.setdefault(channel_key, asyncio.Lock())
            async with lock:
                loop = asyncio.get_running_loop()
                now = loop.time()
                wait_seconds = max(0.0, self._channel_next_send_at.get(channel_key, now) - now)
                if wait_seconds:
                    await asyncio.sleep(wait_seconds)
                if not self._repository.validate_billing_notification_before_delivery(
                    notification_id=str(item["notification_id"]), worker_id=self._worker_id,
                ):
                    self._metrics["cancelled_before_send"] += 1
                    return
                self._channel_next_send_at[channel_key] = loop.time() + interval
        elif not self._repository.validate_billing_notification_before_delivery(
            notification_id=str(item["notification_id"]), worker_id=self._worker_id,
        ):
            self._metrics["cancelled_before_send"] += 1
            return
        try:
            await asyncio.wait_for(
                self._send_with_lease(provider, item), timeout=self._send_timeout_seconds,
            )
        except asyncio.CancelledError:
            raise
        except BillingNotificationLeaseLost:
            return
        except BillingNotificationWorkerIdentityConflict:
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
            result = self._repository.finish_billing_notification(
                notification_id=item["notification_id"], worker_id=self._worker_id,
                succeeded=False, error=f"{type(exc).__name__}: {exc}",
                error_category=category, retryable=retryable,
                retry_after_seconds=retry_delay, max_attempts=self._max_attempts,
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
                item.get("notification_id"), channel_key, category,
            )
        else:
            self._repository.finish_billing_notification(
                notification_id=item["notification_id"], worker_id=self._worker_id,
                succeeded=True, max_attempts=self._max_attempts,
            )
            self._metrics["sent"] += 1
            self._metrics["last_success_at"] = int(time.time())

    async def _send_with_lease(self, provider: Any, item: Mapping[str, Any]) -> None:
        notification_id = str(item["notification_id"])
        send_task = asyncio.create_task(provider.send(item))
        renewal_task = asyncio.create_task(
            self._renew_lease_until_send_finishes(notification_id),
        )
        try:
            done, _ = await asyncio.wait(
                {send_task, renewal_task}, return_when=asyncio.FIRST_COMPLETED,
            )
            if renewal_task in done:
                lease_retained = await renewal_task
                if not lease_retained:
                    self._metrics["lease_lost"] += 1
                    raise BillingNotificationLeaseLost(
                        "notification lease was lost during provider delivery"
                    )
            if send_task in done:
                renewal_task.cancel()
                await asyncio.gather(renewal_task, return_exceptions=True)
                await send_task
                return
            await send_task
        except BaseException:
            for task in (send_task, renewal_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(send_task, renewal_task, return_exceptions=True)
            raise

    async def _renew_lease_until_send_finishes(self, notification_id: str) -> bool:
        interval = max(0.5, self._lease_seconds / 3)
        while True:
            await asyncio.sleep(interval)
            retained = self._repository.renew_billing_notification_lease(
                notification_id=notification_id,
                worker_id=self._worker_id,
                lease_seconds=self._lease_seconds,
            )
            if not retained:
                return False
            self._metrics["lease_renewals"] += 1
            # A long-running provider call may outlive many poll intervals.
            # Persist liveness alongside lease renewal so the admin health view
            # does not mark a healthy, actively renewing worker as stale.
            self._persist_worker_state("running")

    def _retry_delay(self, attempt: int) -> int:
        exponent = max(0, min(attempt - 1, 30))
        delay = self._retry_base_seconds * (2**exponent)
        return min(delay, self._retry_max_seconds)

    def _persist_worker_state(self, status: str, error_category: str | None = None) -> None:
        recorder = getattr(self._repository, "record_billing_notification_worker_state", None)
        if recorder is None:
            return
        try:
            snapshot = self.metrics
            snapshot["running"] = status == "running"
            recorder(
                worker_id=self._worker_id,
                instance_token=self._instance_token,
                status=status,
                metrics=snapshot,
                host_name=socket.gethostname(),
                process_id=os.getpid(),
                error_category=error_category,
            )
        except BillingNotificationWorkerIdentityConflict:
            raise
        except Exception:
            logger.exception(
                "Could not persist billing notification worker heartbeat (worker_id=%s)",
                self._worker_id,
            )

    async def start(self) -> None:
        if self.running:
            return
        if self._task is not None and not self._task.done():
            return
        self._persist_worker_state("running")
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(
            self._run_forever(self._stop_event),
            name=f"asset-review-billing-notification-worker:{self._worker_id}",
        )

    async def _run_forever(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                processed = await self.run_once()
                self._persist_worker_state("running")
            except asyncio.CancelledError:
                raise
            except BillingNotificationWorkerIdentityConflict:
                logger.exception(
                    "Billing notification worker lost its instance identity (worker_id=%s)",
                    self._worker_id,
                )
                break
            except Exception:
                self._metrics["last_error_at"] = int(time.time())
                self._metrics["last_error_category"] = "worker_iteration_error"
                counts = self._metrics["provider_errors_by_category"]
                counts["worker_iteration_error"] = counts.get("worker_iteration_error", 0) + 1
                logger.exception("Billing notification worker iteration failed")
                self._persist_worker_state("running", "worker_iteration_error")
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
            try:
                self._persist_worker_state("stopped")
            except BillingNotificationWorkerIdentityConflict:
                logger.warning(
                    "Skipping stale worker shutdown update after identity takeover (worker_id=%s)",
                    self._worker_id,
                )

    async def __aenter__(self) -> BillingNotificationWorkerService:
        await self.start()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        await self.stop()
