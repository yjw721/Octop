"""Standalone foreground runner for the Asset Review notification worker."""

from __future__ import annotations

import asyncio
import signal
from typing import Any

import click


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

    server: Any | None = None
    try:
        # The explicit role flags take precedence over values loaded from the
        # persisted OCTOP env file during server startup.
        from octop.infra.server import OctopServer

        server = OctopServer()
        await server.start(
            serve_background=True,
            enable_asset_review_workflow_worker=False,
            enable_asset_review_notification_worker=True,
            asset_review_notification_worker_id=normalized_worker_id,
        )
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
        if server is not None:
            await server.stop()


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
