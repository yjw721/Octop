from __future__ import annotations

import os

from click.testing import CliRunner

import octop.infra.server as server_module
from octop.cli.commands import asset_review_notification_worker as command_module


class FakeServer:
    instances: list["FakeServer"] = []

    def __init__(self):
        self.started = False
        self.stopped = False
        self.start_kwargs = None
        self.instances.append(self)

    async def start(self, **kwargs):
        self.started = True
        self.start_kwargs = kwargs

    @property
    def asset_review_notification_worker_health(self):
        return {
            "status": "running",
            "worker_id": "cli-worker",
            "provider_channels": ["internal.test"],
        }

    async def stop(self):
        self.stopped = True


def test_standalone_command_starts_runtime_and_restores_environment(monkeypatch) -> None:
    FakeServer.instances.clear()
    monkeypatch.setattr(server_module, "OctopServer", FakeServer)
    monkeypatch.setattr(command_module, "_wait_for_shutdown_signal", _return_immediately)
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ENABLED", "0")
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_WORKER_ENABLED", "1")
    monkeypatch.delenv("OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ID", raising=False)

    result = CliRunner().invoke(
        command_module.asset_review_notification_worker, ["--worker-id", "cli-worker"]
    )

    assert result.exit_code == 0, result.output or result.exception
    server = FakeServer.instances[0]
    assert server.started and server.stopped
    assert server.start_kwargs == {
        "serve_background": True,
        "enable_asset_review_workflow_worker": False,
        "enable_asset_review_notification_worker": True,
        "asset_review_notification_worker_id": "cli-worker",
    }
    assert "is running" in result.output
    assert os.environ["OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ENABLED"] == "0"
    assert os.environ["OCTOP_ASSET_REVIEW_WORKER_ENABLED"] == "1"
    assert "OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ID" not in os.environ


async def _return_immediately() -> None:
    return None


def test_standalone_command_rejects_blank_worker_id_before_runtime(monkeypatch) -> None:
    FakeServer.instances.clear()
    monkeypatch.setattr(command_module, "OctopServer", FakeServer)
    result = CliRunner().invoke(
        command_module.asset_review_notification_worker, ["--worker-id", " "]
    )
    assert result.exit_code != 0
    assert "must not be blank" in result.output
    assert FakeServer.instances == []


def test_standalone_command_stops_runtime_when_worker_does_not_start(monkeypatch) -> None:
    class NotRunningServer(FakeServer):
        @property
        def asset_review_notification_worker_health(self):
            return {"status": "disabled", "worker_id": None, "provider_channels": []}

    NotRunningServer.instances.clear()
    monkeypatch.setattr(server_module, "OctopServer", NotRunningServer)
    monkeypatch.setattr(command_module, "_wait_for_shutdown_signal", _return_immediately)
    result = CliRunner().invoke(command_module.asset_review_notification_worker, [])
    assert result.exit_code != 0
    assert "did not start" in result.output
    assert NotRunningServer.instances[0].stopped
