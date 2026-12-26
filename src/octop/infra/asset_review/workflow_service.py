"""Lifecycle-managed runner for durable asset-review workflows."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from octop.infra.asset_review.agent_registry import AgentRegistry
from octop.infra.asset_review.workflow_orchestrator import NodeHandler, WorkflowWorker


class WorkflowWorkerService:
    """Own one durable worker task and expose deterministic async start/stop hooks.

    The service deliberately does not register business handlers. The application
    must provide an explicitly configured registry before starting the worker, so
    an incomplete deployment cannot claim and fail unrelated queued nodes.
    """

    def __init__(
        self,
        *,
        repository: Any,
        handlers: Mapping[str, NodeHandler] | AgentRegistry,
        worker_id: str,
        lease_seconds: int = 60,
        idle_poll_seconds: float = 1.0,
    ) -> None:
        if not worker_id.strip():
            raise ValueError("worker_id is required")
        self._handlers = handlers
        self._worker = WorkflowWorker(
            repository=repository,
            handlers=handlers,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
        )
        self._worker_id = worker_id
        self._idle_poll_seconds = max(0.05, min(float(idle_poll_seconds), 60.0))
        self._stop_event: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def worker_id(self) -> str:
        return self._worker_id

    async def start(self) -> None:
        """Start polling once; repeated calls while running are harmless."""
        if self.running:
            return
        if not self._handlers:
            raise RuntimeError(
                "workflow worker cannot start without at least one registered agent handler"
            )
        if self._task is not None and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(
            self._worker.run_forever(
                stop_event=self._stop_event,
                idle_poll_seconds=self._idle_poll_seconds,
            ),
            name=f"asset-review-workflow-worker:{self._worker_id}",
        )

    async def stop(self) -> None:
        """Request graceful shutdown and await the worker loop."""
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

    async def __aenter__(self) -> WorkflowWorkerService:
        await self.start()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        await self.stop()
