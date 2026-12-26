from __future__ import annotations

from types import SimpleNamespace

import pytest

from octop.infra.asset_review import workflow_service
from octop.infra.db.repos import asset_review as asset_review_repo
from octop.infra.server import OctopServer


class _WorkerServiceStub:
    instances: list["_WorkerServiceStub"] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.running = False
        self.started = False
        self.instances.append(self)

    @property
    def worker_id(self):
        return self.kwargs["worker_id"]

    async def start(self):
        self.started = True
        self.running = True


@pytest.fixture
def server(monkeypatch):
    _WorkerServiceStub.instances.clear()
    monkeypatch.setattr(workflow_service, "WorkflowWorkerService", _WorkerServiceStub)

    class RepoStub:
        def __init__(self, db):
            self.db = db

    monkeypatch.setattr(asset_review_repo, "AssetReviewRepo", RepoStub)
    instance = object.__new__(OctopServer)
    instance.services = SimpleNamespace(db=object())
    instance.instance_id = "composition-test"
    instance._asset_review_worker_service = None
    return instance


@pytest.mark.asyncio
async def test_server_composes_worker_with_database_and_environment(server, monkeypatch):
    handlers = {"asset_review.chapter_generation": object()}
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_WORKER_ID", "configured-worker")
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_WORKER_LEASE_SECONDS", "90")
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_WORKER_POLL_SECONDS", "0.5")

    await server.start_asset_review_worker(handlers)

    service = server._asset_review_worker_service
    assert service is _WorkerServiceStub.instances[0]
    assert service.started is True
    assert service.kwargs["handlers"] is handlers
    assert service.kwargs["repository"].db is server.services.db
    assert service.kwargs["worker_id"] == "configured-worker"
    assert service.kwargs["lease_seconds"] == 90
    assert service.kwargs["idle_poll_seconds"] == 0.5


@pytest.mark.asyncio
async def test_server_worker_explicit_options_override_environment(server, monkeypatch):
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_WORKER_LEASE_SECONDS", "invalid")
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_WORKER_POLL_SECONDS", "invalid")

    await server.start_asset_review_worker(
        {"asset_review.chapter_generation": object()},
        worker_id="explicit-worker",
        lease_seconds=120,
        idle_poll_seconds=2.5,
    )

    service = server._asset_review_worker_service
    assert service.kwargs["worker_id"] == "explicit-worker"
    assert service.kwargs["lease_seconds"] == 120
    assert service.kwargs["idle_poll_seconds"] == 2.5


@pytest.mark.asyncio
async def test_server_does_not_attach_worker_when_start_fails(server, monkeypatch):
    class FailingService(_WorkerServiceStub):
        async def start(self):
            raise RuntimeError("worker startup failed")

    monkeypatch.setattr(workflow_service, "WorkflowWorkerService", FailingService)

    with pytest.raises(RuntimeError, match="worker startup failed"):
        await server.start_asset_review_worker(
            {"asset_review.chapter_generation": object()}
        )

    assert server._asset_review_worker_service is None


@pytest.mark.asyncio
async def test_server_requires_initialized_shared_services(server):
    server.services = None

    with pytest.raises(RuntimeError, match="shared services must be ready"):
        await server.start_asset_review_worker(
            {"asset_review.chapter_generation": object()}
        )


@pytest.mark.asyncio
async def test_server_worker_start_is_idempotent_while_running(server):
    handlers = {"asset_review.chapter_generation": object()}
    await server.start_asset_review_worker(handlers)
    first = server._asset_review_worker_service

    await server.start_asset_review_worker(handlers)

    assert server._asset_review_worker_service is first
    assert len(_WorkerServiceStub.instances) == 1
