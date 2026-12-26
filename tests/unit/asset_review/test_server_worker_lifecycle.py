from __future__ import annotations

from types import SimpleNamespace

import pytest

from octop.infra.server import OctopServer


class FakeWorkerService:
    instances: list["FakeWorkerService"] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.worker_id = kwargs["worker_id"]
        self.running = False
        self.started = False
        self.stopped = False
        self.instances.append(self)

    async def start(self):
        self.started = True
        self.running = True

    async def stop(self):
        self.stopped = True
        self.running = False


class FakeAssetReviewRepo:
    def __init__(self, db):
        self.db = db


@pytest.mark.asyncio
async def test_server_owns_worker_and_uses_environment_configuration(monkeypatch) -> None:
    import octop.infra.asset_review.workflow_service as worker_module
    import octop.infra.db.repos.asset_review as repo_module

    FakeWorkerService.instances.clear()
    monkeypatch.setattr(worker_module, "WorkflowWorkerService", FakeWorkerService)
    monkeypatch.setattr(repo_module, "AssetReviewRepo", FakeAssetReviewRepo)
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_WORKER_ID", "worker-from-env")
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_WORKER_LEASE_SECONDS", "90")
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_WORKER_POLL_SECONDS", "2.5")

    server = OctopServer()
    database = object()
    server.services = SimpleNamespace(db=database)
    handlers = {"test.agent": object()}

    await server.start_asset_review_worker(handlers)

    assert server._asset_review_worker_service is FakeWorkerService.instances[0]
    worker = server._asset_review_worker_service
    assert worker.started
    assert worker.kwargs["worker_id"] == "worker-from-env"
    assert worker.kwargs["lease_seconds"] == 90
    assert worker.kwargs["idle_poll_seconds"] == 2.5
    assert worker.kwargs["repository"].db is database
    assert worker.kwargs["handlers"] is handlers

    await server.start_asset_review_worker(handlers)
    assert len(FakeWorkerService.instances) == 1


@pytest.mark.asyncio
async def test_server_worker_start_requires_database_services() -> None:
    server = OctopServer()

    with pytest.raises(RuntimeError, match="shared services must be ready"):
        await server.start_asset_review_worker({"test.agent": object()})


@pytest.mark.asyncio
async def test_server_worker_start_rejects_invalid_environment_configuration(monkeypatch) -> None:
    server = OctopServer()
    server.services = SimpleNamespace(db=object())
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_WORKER_LEASE_SECONDS", "0")

    with pytest.raises(ValueError, match="OCTOP_ASSET_REVIEW_WORKER_LEASE_SECONDS"):
        await server.start_asset_review_worker({"test.agent": object()})
