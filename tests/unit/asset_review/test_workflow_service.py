from __future__ import annotations

import asyncio

import pytest

from octop.infra.asset_review.agent_registry import AgentDefinition, AgentRegistry
from octop.infra.asset_review.workflow_service import WorkflowWorkerService


class EmptyWorkflowRepository:
    def claim_workflow_node(self, **_kwargs):
        return None


async def _handler(_context):
    return {"ok": True}


@pytest.mark.asyncio
async def test_worker_service_start_is_idempotent_and_stop_is_graceful() -> None:
    service = WorkflowWorkerService(
        repository=EmptyWorkflowRepository(),
        handlers={"configured.agent": _handler},
        worker_id="service-test-worker",
        idle_poll_seconds=0.05,
    )

    await service.start()
    first_task = service._task
    await service.start()

    assert service.running
    assert service._task is first_task
    assert service.worker_id == "service-test-worker"

    await asyncio.wait_for(service.stop(), timeout=1)

    assert not service.running
    assert service._task is None


@pytest.mark.asyncio
async def test_worker_service_can_restart_after_graceful_stop() -> None:
    service = WorkflowWorkerService(
        repository=EmptyWorkflowRepository(),
        handlers={"configured.agent": _handler},
        worker_id="restartable-worker",
        idle_poll_seconds=0.05,
    )

    await service.start()
    await service.stop()
    await service.start()

    assert service.running
    await asyncio.wait_for(service.stop(), timeout=1)


def test_worker_service_accepts_live_agent_registry() -> None:
    registry = AgentRegistry()
    registry.register(AgentDefinition(agent_type="configured.agent", handler=_handler))

    service = WorkflowWorkerService(
        repository=EmptyWorkflowRepository(),
        handlers=registry,
        worker_id="registry-backed-worker",
    )

    assert service.worker_id == "registry-backed-worker"


@pytest.mark.asyncio
async def test_worker_service_refuses_to_start_without_registered_handlers() -> None:
    service = WorkflowWorkerService(
        repository=EmptyWorkflowRepository(),
        handlers={},
        worker_id="empty-registry-worker",
    )

    with pytest.raises(RuntimeError, match="at least one registered agent handler"):
        await service.start()

    assert not service.running


@pytest.mark.asyncio
async def test_worker_service_can_start_after_registry_is_populated() -> None:
    registry = AgentRegistry()
    service = WorkflowWorkerService(
        repository=EmptyWorkflowRepository(),
        handlers=registry,
        worker_id="late-bound-registry-worker",
        idle_poll_seconds=0.05,
    )

    with pytest.raises(RuntimeError, match="at least one registered agent handler"):
        await service.start()

    registry.register(AgentDefinition(agent_type="configured.agent", handler=_handler))
    await service.start()
    assert service.running
    await asyncio.wait_for(service.stop(), timeout=1)
