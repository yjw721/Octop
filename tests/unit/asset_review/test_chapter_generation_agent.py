from __future__ import annotations

from types import SimpleNamespace

import pytest

from octop.infra.asset_review.agent_registry import AgentRegistry
from octop.infra.asset_review.chapter_generation_agent import (
    build_chapter_generation_handler,
    register_chapter_generation_agent,
)


class UserManagerStub:
    def __init__(self, user, row):
        self.user = user
        self.row = row

    def get_by_id(self, user_id):
        return self.user if user_id == 17 else None

    def get_row(self, user_id):
        return self.row if user_id == 17 else None


@pytest.mark.asyncio
async def test_chapter_handler_resolves_active_user_at_execution_and_reuses_generator(monkeypatch):
    import octop.api.routers.asset_review as api

    user = object()
    server = SimpleNamespace(
        app_runtime=SimpleNamespace(
            user_manager=UserManagerStub(user, SimpleNamespace(disabled=False))
        )
    )
    observed = {}

    async def generate_report_section(**kwargs):
        from octop.infra.asset_review.workflow_context import workflow_audit_fields

        observed.update(kwargs)
        observed["audit_context"] = workflow_audit_fields()
        return {"draft": {"draft_id": "draft-123"}}

    monkeypatch.setattr(api, "generate_report_section", generate_report_section)
    handler = build_chapter_generation_handler(server)

    result = await handler(
        {
            "workflow_run_id": "run-1",
            "node_execution_id": "node-1",
            "input": {
                "report_id": "report-1",
                "section_code": "valuation_conclusion",
                "actor_user_id": 17,
                "model_ref": "local/model-a",
                "allow_remote_model": False,
            },
        }
    )

    assert observed["report_id"] == "report-1"
    assert observed["section_code"] == "valuation_conclusion"
    assert observed["server"] is server
    assert observed["user"] is user
    assert observed["body"].model_ref == "local/model-a"
    assert observed["body"].allow_remote_model is False
    assert observed["audit_context"] == {
        "workflow_run_id": "run-1",
        "node_execution_id": "node-1",
    }
    assert observed["generation_idempotency_key"] == "node-1"
    assert result == {
        "report_id": "report-1",
        "section_code": "valuation_conclusion",
        "draft_id": "draft-123",
        "status": "draft_created",
        "workflow_run_id": "run-1",
        "node_execution_id": "node-1",
    }


@pytest.mark.asyncio
async def test_chapter_handler_rejects_disabled_user_before_generation(monkeypatch):
    import octop.api.routers.asset_review as api

    server = SimpleNamespace(
        app_runtime=SimpleNamespace(
            user_manager=UserManagerStub(object(), SimpleNamespace(disabled=True))
        )
    )

    async def should_not_run(**_kwargs):
        raise AssertionError("generation must not run for a disabled user")

    monkeypatch.setattr(api, "generate_report_section", should_not_run)
    handler = build_chapter_generation_handler(server)

    with pytest.raises(PermissionError, match="not an active user"):
        await handler(
            {
                "input": {
                    "report_id": "report-1",
                    "section_code": "section-a",
                    "actor_user_id": 17,
                }
            }
        )


@pytest.mark.asyncio
async def test_chapter_handler_rejects_missing_actor_and_malformed_input():
    handler = build_chapter_generation_handler(SimpleNamespace())

    with pytest.raises(ValueError, match="input must be an object"):
        await handler({"input": None})

    with pytest.raises(ValueError, match="actor_user_id is required"):
        await handler(
            {
                "input": {
                    "report_id": "report-1",
                    "section_code": "section-a",
                }
            }
        )


def test_chapter_agent_registration_uses_configurable_agent_type():
    registry = AgentRegistry()
    server = SimpleNamespace()

    definition = register_chapter_generation_agent(
        registry,
        server,
        agent_type="custom.appraisal.chapter-writer",
        version="2",
    )

    assert registry[definition.agent_type] is definition.handler
    assert definition.version == "2"
    assert definition.input_schema["required"] == [
        "report_id",
        "section_code",
        "actor_user_id",
    ]


@pytest.mark.asyncio
async def test_chapter_handler_rejects_non_boolean_remote_model_flag():
    server = SimpleNamespace(
        app_runtime=SimpleNamespace(
            user_manager=UserManagerStub(object(), SimpleNamespace(disabled=False))
        )
    )
    handler = build_chapter_generation_handler(server)

    with pytest.raises(ValueError, match="must be a boolean"):
        await handler(
            {
                "input": {
                    "report_id": "report-1",
                    "section_code": "section-a",
                    "actor_user_id": 17,
                    "allow_remote_model": "false",
                }
            }
        )


@pytest.mark.asyncio
async def test_workflow_execution_context_is_reset_after_handler_returns():
    from octop.infra.asset_review.workflow_context import workflow_audit_fields

    server = SimpleNamespace(
        app_runtime=SimpleNamespace(
            user_manager=UserManagerStub(object(), SimpleNamespace(disabled=False))
        )
    )
    handler = build_chapter_generation_handler(server)

    async def generate_report_section(**_kwargs):
        return {"draft": {"draft_id": "draft-context"}}

    import octop.api.routers.asset_review as api

    original = api.generate_report_section
    api.generate_report_section = generate_report_section
    try:
        await handler(
            {
                "workflow_run_id": "run-context",
                "node_execution_id": "node-context",
                "input": {
                    "report_id": "report-1",
                    "section_code": "section-a",
                    "actor_user_id": 17,
                },
            }
        )
        assert workflow_audit_fields() == {}
    finally:
        api.generate_report_section = original
