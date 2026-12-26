"""Standalone foreground runner for the Asset Review workflow worker."""

from __future__ import annotations

import asyncio
import signal
from typing import Any

import click


async def _wait_for_shutdown_signal() -> None:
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

            def _handle_signal(_signum: int, _frame: Any) -> None:
                loop.call_soon_threadsafe(stopped.set)

            try:
                signal.signal(signum, _handle_signal)
            except (ValueError, OSError):
                previous_handlers.pop(signum, None)

    try:
        await stopped.wait()
    finally:
        for signum in installed:
            loop.remove_signal_handler(signum)
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)


async def _run_worker(*, worker_id: str | None = None) -> None:
    normalized_worker_id = worker_id.strip() if worker_id is not None else None
    if worker_id is not None and not normalized_worker_id:
        raise ValueError("--worker-id must not be blank")

    server: Any | None = None
    try:
        from octop.infra.server import OctopServer

        server = OctopServer()
        await server.start(
            serve_background=True,
            enable_asset_review_workflow_worker=True,
            enable_asset_review_notification_worker=False,
            asset_review_workflow_worker_id=normalized_worker_id,
        )
        health = server.asset_review_workflow_worker_health
        if health.get("status") != "running":
            raise RuntimeError(
                "Asset Review workflow worker did not start; "
                "check database connectivity and registered workflow handlers"
            )
        click.echo(
            "Asset Review workflow worker is running "
            f"(worker_id={health.get('worker_id')}). Press Ctrl+C to stop.",
            err=True,
        )
        await _wait_for_shutdown_signal()
    finally:
        if server is not None:
            await server.stop()


@click.command("asset-review-workflow-worker")
@click.option(
    "--worker-id",
    default=None,
    help="Logical worker ID; defaults to OCTOP_ASSET_REVIEW_WORKER_ID.",
)
def asset_review_workflow_worker(worker_id: str | None) -> None:
    """Run report-generation workflow nodes without starting the HTTP server."""
    try:
        asyncio.run(_run_worker(worker_id=worker_id))
    except KeyboardInterrupt:
        return
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
