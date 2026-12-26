from __future__ import annotations

from click.testing import CliRunner

import octop.infra.server as server_module
from octop.cli.commands import asset_review_workflow_worker as command_module


class FakeWorkflow:
    running = True
    worker_id = "workflow-cli-worker"


class FakeServer:
    instances: list["FakeServer"] = []

    def __init__(self):
        self.started = False
        self.stopped = False
        self.start_kwargs = None
        self._asset_review_worker_service = FakeWorkflow()
        self.instances.append(self)

    async def start(self, **kwargs):
        self.started = True
        self.start_kwargs = kwargs

    @property
    def asset_review_workflow_worker_health(self):
        worker = self._asset_review_worker_service
        if worker is None:
            return {"status": "disabled", "worker_id": None}
        return {
            "status": "running" if worker.running else "stopped",
            "worker_id": worker.worker_id,
        }

    async def stop(self):
        self.stopped = True


def _return_immediately():
    async def _wait():
        return None
    return _wait()


def test_standalone_workflow_worker_starts_and_stops_runtime(monkeypatch) -> None:
    FakeServer.instances.clear()
    monkeypatch.setattr(server_module, "OctopServer", FakeServer)
    monkeypatch.setattr(command_module, "_wait_for_shutdown_signal", _return_immediately)

    result = CliRunner().invoke(
        command_module.asset_review_workflow_worker, ["--worker-id", "workflow-cli-worker"]
    )

    assert result.exit_code == 0, result.output or result.exception
    server = FakeServer.instances[0]
    assert server.started and server.stopped
    assert server.start_kwargs == {
        "serve_background": True,
        "enable_asset_review_workflow_worker": True,
        "enable_asset_review_notification_worker": False,
        "asset_review_workflow_worker_id": "workflow-cli-worker",
    }
    assert "workflow-cli-worker" in result.output


def test_standalone_workflow_worker_rejects_blank_id(monkeypatch) -> None:
    FakeServer.instances.clear()
    monkeypatch.setattr(server_module, "OctopServer", FakeServer)
    result = CliRunner().invoke(
        command_module.asset_review_workflow_worker, ["--worker-id", " "]
    )
    assert result.exit_code != 0
    assert "must not be blank" in result.output
    assert FakeServer.instances == []


def test_standalone_workflow_worker_fails_if_handler_worker_not_running(monkeypatch) -> None:
    class NotRunningServer(FakeServer):
        def __init__(self):
            super().__init__()
            self._asset_review_worker_service = None

    NotRunningServer.instances.clear()
    monkeypatch.setattr(server_module, "OctopServer", NotRunningServer)
    monkeypatch.setattr(command_module, "_wait_for_shutdown_signal", _return_immediately)
    result = CliRunner().invoke(command_module.asset_review_workflow_worker, [])
    assert result.exit_code != 0
    assert "did not start" in result.output
    assert NotRunningServer.instances[0].stopped
