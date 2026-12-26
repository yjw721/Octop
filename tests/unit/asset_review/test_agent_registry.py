from __future__ import annotations

import pytest

from octop.infra.asset_review.agent_registry import AgentDefinition, AgentRegistry
from octop.infra.asset_review.workflow_orchestrator import WorkflowOrchestrator, WorkflowSpec


async def _handler(_context):
    return {"ok": True}


def test_agent_registry_registers_and_exposes_metadata_without_business_constants() -> None:
    registry = AgentRegistry()
    registry.register(
        AgentDefinition(
            agent_type="custom.document-analysis",
            handler=_handler,
            version="2026.1",
            display_name="Document analysis",
            input_schema={"type": "object", "properties": {"document_ref": {"type": "string"}}},
        )
    )

    assert registry["custom.document-analysis"] is _handler
    assert registry.definition("custom.document-analysis").version == "2026.1"
    assert registry.metadata() == [
        {
            "agent_type": "custom.document-analysis",
            "version": "2026.1",
            "display_name": "Document analysis",
            "description": "",
            "input_schema": {"type": "object", "properties": {"document_ref": {"type": "string"}}},
            "output_schema": {},
            "enabled": True,
        }
    ]


def test_agent_registry_rejects_duplicate_and_invalid_definitions() -> None:
    registry = AgentRegistry()
    definition = AgentDefinition(agent_type="custom.writer", handler=_handler)
    registry.register(definition)
    with pytest.raises(ValueError, match="already registered"):
        registry.register(definition)
    with pytest.raises(ValueError, match="lowercase identifier"):
        registry.register(AgentDefinition(agent_type="Custom Writer", handler=_handler))
    with pytest.raises(ValueError, match="version is required"):
        registry.register(AgentDefinition(agent_type="custom.other", handler=_handler, version=" "))
    with pytest.raises(ValueError, match="disabled"):
        registry.register(
            AgentDefinition(agent_type="custom.disabled", handler=_handler, enabled=False)
        )


def test_agent_registry_replacement_and_unregistration_are_explicit() -> None:
    registry = AgentRegistry()
    registry.register(AgentDefinition(agent_type="custom.writer", handler=_handler))

    async def replacement(_context):
        return {"replacement": True}

    with pytest.raises(ValueError, match="already registered"):
        registry.register(AgentDefinition(agent_type="custom.writer", handler=replacement))
    registry.register(
        AgentDefinition(agent_type="custom.writer", handler=replacement, version="2"),
        replace=True,
    )
    assert registry["custom.writer"] is replacement
    assert registry.definition("custom.writer").version == "2"
    registry.unregister("custom.writer")
    assert len(registry) == 0
    with pytest.raises(KeyError):
        registry.unregister("custom.writer")


@pytest.mark.asyncio
async def test_workflow_orchestrator_accepts_runtime_agent_registry() -> None:
    registry = AgentRegistry()
    registry.register(AgentDefinition(agent_type="custom.chapter", handler=_handler))
    spec = WorkflowSpec.from_mapping(
        {
            "workflow_id": "config.workflow",
            "nodes": [{"node_id": "section", "agent_type": "custom.chapter"}],
        }
    )

    result = await WorkflowOrchestrator(registry).execute(spec, {"report_ref": "report-1"})

    assert result.status == "succeeded"
    assert result.nodes["section"].output == {"ok": True}


@pytest.mark.asyncio
async def test_orchestrator_observes_registry_replacement_after_construction() -> None:
    registry = AgentRegistry()
    registry.register(AgentDefinition(agent_type="custom.live", handler=_handler))
    orchestrator = WorkflowOrchestrator(registry)

    seen_context = {}

    async def replacement(context):
        seen_context.update(context)
        return {"handler_version": "2"}

    registry.register(
        AgentDefinition(agent_type="custom.live", handler=replacement, version="2"),
        replace=True,
    )
    spec = WorkflowSpec.from_mapping(
        {
            "workflow_id": "config.live-registry",
            "nodes": [{"node_id": "dynamic", "agent_type": "custom.live"}],
        }
    )
    result = await orchestrator.execute(spec, {})

    assert result.status == "succeeded"
    assert result.nodes["dynamic"].output == {"handler_version": "2"}

@pytest.mark.asyncio
async def test_durable_worker_observes_registry_replacement_after_construction() -> None:
    from octop.infra.asset_review.workflow_orchestrator import WorkflowWorker

    registry = AgentRegistry()
    registry.register(AgentDefinition(agent_type="custom.live", handler=_handler))

    class RepositoryStub:
        def claim_workflow_node(self, **_kwargs):
            return {
                "node_execution_id": "node-1",
                "lease_token": "lease-1",
                "run_id": "run-1",
                "agent_type": "custom.live",
                "node_id": "section",
                "depends_on": [],
                "input_mapping": {},
                "timeout_seconds": 5,
                "retry_delay_seconds": 0,
            }

        def get_workflow_run(self, _run_id):
            return {"run_id": "run-1", "workflow_id": "report-writing", "input": {}, "nodes": []}

        def finish_workflow_node(self, **kwargs):
            self.output = kwargs["output"]
            return {"status": "succeeded"}

        def heartbeat_workflow_node(self, **_kwargs):
            return True

        def fail_workflow_node(self, **kwargs):
            raise AssertionError(f"unexpected worker failure: {kwargs}")

    repository = RepositoryStub()
    worker = WorkflowWorker(
        repository=repository,
        handlers=registry,
        worker_id="registry-worker",
        lease_seconds=9,
    )

    async def replacement(_context):
        return {"handler_version": "2"}

    registry.register(
        AgentDefinition(agent_type="custom.live", handler=replacement, version="2"),
        replace=True,
    )

    result = await worker.run_once()

    assert result["status"] == "succeeded"
    assert repository.output == {"handler_version": "2"}
    assert seen_context["workflow_run_id"] == "run-1"
    assert seen_context["node_execution_id"] == "node-1"

