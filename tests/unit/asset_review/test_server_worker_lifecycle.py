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
        self.metrics = {"iterations": 0, "sent": 0, "running": self.running}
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

    await server.start_asset_review_worker(handlers, worker_id="worker-from-cli")

    assert server._asset_review_worker_service is FakeWorkerService.instances[0]
    worker = server._asset_review_worker_service
    assert worker.started
    assert worker.kwargs["worker_id"] == "worker-from-cli"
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


class FakeNotificationWorkerService:
    instances: list["FakeNotificationWorkerService"] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.worker_id = kwargs["worker_id"]
        self.running = False
        self.started = False
        self.stopped = False
        self.metrics = {"iterations": 0, "sent": 0, "running": self.running}
        self.instances.append(self)

    async def start(self):
        self.started = True
        self.running = True

    async def stop(self):
        self.stopped = True
        self.running = False


class FakeNotificationProvider:
    async def send(self, notification):
        return None


@pytest.mark.asyncio
async def test_server_owns_optional_notification_worker_and_uses_env(monkeypatch) -> None:
    import octop.infra.asset_review.billing_notification_worker as worker_module
    import octop.infra.db.repos.asset_review as repo_module

    FakeNotificationWorkerService.instances.clear()
    monkeypatch.setattr(
        worker_module, "BillingNotificationWorkerService", FakeNotificationWorkerService,
    )
    monkeypatch.setattr(repo_module, "AssetReviewRepo", FakeAssetReviewRepo)
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_ID", "billing-notify-worker")
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_NOTIFICATION_LEASE_SECONDS", "90")
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_NOTIFICATION_POLL_SECONDS", "3.5")
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_NOTIFICATION_BATCH_SIZE", "15")
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_NOTIFICATION_EVALUATION_INTERVAL_SECONDS", "120")
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_NOTIFICATION_EVALUATION_BATCH_SIZE", "80")
    monkeypatch.setenv(
        "OCTOP_ASSET_REVIEW_NOTIFICATION_CHANNEL_POLICIES_JSON",
        '{"internal.test":{"max_concurrency":2,"min_interval_seconds":0.15}}',
    )

    server = OctopServer()
    database = object()
    server.services = SimpleNamespace(db=database)
    server.register_asset_review_notification_provider(
        "internal.test", FakeNotificationProvider(),
    )

    await server.start_asset_review_notification_worker()

    worker = server._asset_review_notification_worker_service
    assert worker is FakeNotificationWorkerService.instances[0]
    assert worker.started
    assert worker.kwargs["worker_id"] == "billing-notify-worker"
    assert worker.kwargs["lease_seconds"] == 90
    assert worker.kwargs["idle_poll_seconds"] == 3.5
    assert worker.kwargs["batch_size"] == 15
    assert worker.kwargs["evaluation_interval_seconds"] == 120
    assert worker.kwargs["evaluation_batch_size"] == 80
    assert worker.kwargs["channel_policies"] == {
        "internal.test": {"max_concurrency": 2, "min_interval_seconds": 0.15},
    }
    assert worker.kwargs["repository"].db is database
    assert worker.kwargs["providers"].channel_keys == ("internal.test",)

    await server.start_asset_review_notification_worker()
    assert len(FakeNotificationWorkerService.instances) == 1


@pytest.mark.asyncio
async def test_server_notification_worker_requires_services_and_provider() -> None:
    server = OctopServer()
    with pytest.raises(RuntimeError, match="shared services must be ready"):
        await server.start_asset_review_notification_worker()

    server.services = SimpleNamespace(db=object())
    with pytest.raises(ValueError, match="at least one registered provider"):
        await server.start_asset_review_notification_worker()


@pytest.mark.asyncio
async def test_server_notification_worker_validates_environment(monkeypatch) -> None:
    server = OctopServer()
    server.services = SimpleNamespace(db=object())
    server.register_asset_review_notification_provider(
        "internal.test", FakeNotificationProvider(),
    )
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_NOTIFICATION_BATCH_SIZE", "0")

    with pytest.raises(ValueError, match="OCTOP_ASSET_REVIEW_NOTIFICATION_BATCH_SIZE"):
        await server.start_asset_review_notification_worker()


@pytest.mark.asyncio
async def test_server_notification_worker_health_tracks_disabled_running_and_stopped() -> None:
    server = OctopServer()
    assert server.asset_review_notification_worker_health == {
        "status": "disabled", "worker_id": None,
        "provider_channels": [], "metrics": None,
    }

    worker = FakeNotificationWorkerService(worker_id="health-worker", providers=None)
    server._asset_review_notification_worker_service = worker
    assert server.asset_review_notification_worker_health["status"] == "stopped"
    assert server.asset_review_notification_worker_health["worker_id"] == "health-worker"

    worker.running = True
    assert server.asset_review_notification_worker_health["status"] == "running"
    assert server.asset_review_notification_worker_health["metrics"]["iterations"] == 0

    worker.running = False
    assert server.asset_review_notification_worker_health["status"] == "stopped"


@pytest.mark.asyncio
async def test_server_workflow_worker_health_tracks_disabled_and_running() -> None:
    server = OctopServer()
    assert server.asset_review_workflow_worker_health == {
        "status": "disabled", "worker_id": None,
    }

    worker = FakeWorkerService(worker_id="health-workflow-worker")
    server._asset_review_worker_service = worker
    assert server.asset_review_workflow_worker_health == {
        "status": "stopped", "worker_id": "health-workflow-worker",
    }

    worker.running = True
    assert server.asset_review_workflow_worker_health == {
        "status": "running", "worker_id": "health-workflow-worker",
    }
