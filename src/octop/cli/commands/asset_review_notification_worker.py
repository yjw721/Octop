"""Standalone foreground runner for the Asset Review notification worker."""

from __future__ import annotations

import asyncio
import os
import signal
from typing import Any

import click


_WORKER_ENABLED_ENV = "OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ENABLED"
_WORKFLOW_WORKER_ENABLED_ENV = "OCTOP_ASSET_REVIEW_WORKER_ENABLED"
_WORKER_ID_ENV = "OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ID"


async def _wait_for_shutdown_signal() -> None:
    """Wait for SIGINT/SIGTERM, supporting event loops without signal handlers."""
    loop = asyncio.get_running_loop()
    stopped = asyncio.Event()
    previous_handlers: dict[signal.Signals, Any] = {}
    installed: list[signal.Signals] = []

    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stopped.set)
            installed.append(signum)
        except (NotImplementedError, RuntimeError, ValueError):
            previous_handlers[signum] = signal.getsignal(signum)

            def _handle_signal(_signum: int, _frame: object) -> None:
                loop.call_soon_threadsafe(stopped.set)

            try:
                signal.signal(signum, _handle_signal)
            except (ValueError, OSError):
                # The CLI normally runs on the main thread. If embedded in a
                # host thread, retain the supported loop handlers and allow
                # cancellation by the host instead of failing startup.
                previous_handlers.pop(signum, None)

    try:
        await stopped.wait()
    finally:
        for signum in installed:
            loop.remove_signal_handler(signum)
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)


async def _run_worker(*, worker_id: str | None = None) -> None:
    """Boot OCTOP extensions/providers and supervise only notification delivery."""
    normalized_worker_id = worker_id.strip() if worker_id is not None else None
    if worker_id is not None and not normalized_worker_id:
        raise ValueError("--worker-id must not be blank")

    env_names = (_WORKER_ENABLED_ENV, _WORKFLOW_WORKER_ENABLED_ENV, _WORKER_ID_ENV)
    previous = {name: os.environ.get(name) for name in env_names}
    os.environ[_WORKER_ENABLED_ENV] = "1"
    # This process is dedicated to notifications; do not also claim report
    # generation workflow nodes on the same replica.
    os.environ[_WORKFLOW_WORKER_ENABLED_ENV] = "0"
    if normalized_worker_id is not None:
        os.environ[_WORKER_ID_ENV] = normalized_worker_id

    server: Any | None = None
    try:
        # Keep the CLI's lazy command loading cheap; the full server runtime is
        # imported only when the dedicated worker command is actually invoked.
        from octop.infra.server import OctopServer

        server = OctopServer()
        await server.start(serve_background=True)
        health = server.asset_review_notification_worker_health
        if health.get("status") != "running":
            raise RuntimeError(
                "Asset Review notification worker did not start; "
                "check provider registration and worker configuration"
            )
        click.echo(
            "Asset Review notification worker is running "
            f"(worker_id={health.get('worker_id')}, "
            f"channels={','.join(health.get('provider_channels') or [])}). "
            "Press Ctrl+C to stop.",
            err=True,
        )
        await _wait_for_shutdown_signal()
    finally:
        try:
            if server is not None:
                await server.stop()
        finally:
            for name, value in previous.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value


@click.command("asset-review-notification-worker")
@click.option(
    "--worker-id",
    default=None,
    help="Logical worker ID; defaults to OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ID.",
)
def asset_review_notification_worker(worker_id: str | None) -> None:
    """Run notification delivery as a dedicated foreground process.

    Provider adapters are loaded through the normal OCTOP extension startup
    hooks. The command initializes the shared runtime and database but does
    not start the HTTP server. Use one process per container/replica.
    """
    try:
        asyncio.run(_run_worker(worker_id=worker_id))
    except KeyboardInterrupt:
        # SIGINT is normally consumed by the async signal waiter. This fallback
        # covers environments that do not support event-loop signal handlers.
        return
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
