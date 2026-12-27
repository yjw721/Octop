from __future__ import annotations

from types import SimpleNamespace

import pytest

from octop.infra.asset_review.agent_registry import AgentRegistry
from octop.infra.asset_review.document_parse_agent import (
    build_document_parse_handler,
    register_document_parse_agent,
)


class UserManagerStub:
    def __init__(self, user, row):
        self.user = user
        self.row = row

    def get_by_id(self, user_id):
        return self.user if user_id == 17 else None

    def get_row(self, user_id):
        return self.row if user_id == 17 else None


class RepositoryStub:
    def __init__(self, document):
        self.document = document

    def get_document(self, document_id):
        return self.document if document_id == "document-1" else None


@pytest.mark.asyncio
async def test_document_parse_handler_resolves_active_actor_and_delegates(monkeypatch):
    import octop.api.routers.asset_review as api

    user = object()
    server = SimpleNamespace(
        app_runtime=SimpleNamespace(
            user_manager=UserManagerStub(user, SimpleNamespace(disabled=False))
        )
    )
    repository = RepositoryStub(
        {"document_id": "document-1", "project_id": "project-1"}
    )
    monkeypatch.setattr(api, "_repo", lambda _server: repository)
    observed = {}

    async def parse_project_document(**kwargs):
        observed.update(kwargs)
        return {
            "document_id": "document-1",
            "parse_status": "parsed",
            "block_count": 12,
            "reused": False,
        }

    monkeypatch.setattr(api, "parse_project_document", parse_project_document)
    handler = build_document_parse_handler(server)
    result = await handler(
        {
            "workflow_run_id": "run-1",
            "node_execution_id": "node-1",
            "input": {
                "document_id": "document-1",
                "project_id": "project-1",
                "actor_user_id": 17,
            },
        }
    )

    assert observed == {
        "document_id": "document-1",
        "server": server,
        "user": user,
    }
    assert result == {
        "document_id": "document-1",
        "parse_status": "parsed",
        "block_count": 12,
        "reused": False,
        "workflow_run_id": "run-1",
        "node_execution_id": "node-1",
    }


@pytest.mark.asyncio
async def test_document_parse_handler_rejects_disabled_actor_and_wrong_project(
    monkeypatch,
):
    import octop.api.routers.asset_review as api

    disabled_server = SimpleNamespace(
        app_runtime=SimpleNamespace(
            user_manager=UserManagerStub(object(), SimpleNamespace(disabled=True))
        )
    )
    disabled_handler = build_document_parse_handler(disabled_server)
    with pytest.raises(PermissionError, match="not an active user"):
        await disabled_handler(
            {
                "input": {
                    "document_id": "document-1",
                    "project_id": "project-1",
                    "actor_user_id": 17,
                }
            }
        )

    active_server = SimpleNamespace(
        app_runtime=SimpleNamespace(
            user_manager=UserManagerStub(object(), SimpleNamespace(disabled=False))
        )
    )
    repository = RepositoryStub(
        {"document_id": "document-1", "project_id": "another-project"}
    )
    monkeypatch.setattr(api, "_repo", lambda _server: repository)
    handler = build_document_parse_handler(active_server)
    with pytest.raises(PermissionError, match="does not belong"):
        await handler(
            {
                "input": {
                    "document_id": "document-1",
                    "project_id": "project-1",
                    "actor_user_id": 17,
                }
            }
        )


@pytest.mark.asyncio
async def test_document_parse_handler_rejects_malformed_input():
    handler = build_document_parse_handler(SimpleNamespace())
    with pytest.raises(ValueError, match="input must be an object"):
        await handler({"input": None})
    with pytest.raises(ValueError, match="actor_user_id is required"):
        await handler(
            {
                "input": {
                    "document_id": "document-1",
                    "project_id": "project-1",
                }
            }
        )


def test_document_parse_agent_registration_uses_configurable_type():
    registry = AgentRegistry()
    definition = register_document_parse_agent(
        registry,
        SimpleNamespace(),
        agent_type="custom.appraisal.document-parser",
        version="2",
    )
    assert registry[definition.agent_type] is definition.handler
    assert definition.version == "2"
    assert definition.input_schema["required"] == [
        "document_id",
        "project_id",
        "actor_user_id",
    ]
