"""Durable workflow adapter for project source-document parsing."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from octop.infra.asset_review.agent_registry import AgentDefinition, AgentRegistry


DEFAULT_DOCUMENT_PARSE_AGENT_TYPE = "asset_review.document_parse"


def _row_value(row: Any, name: str) -> Any:
    if isinstance(row, Mapping):
        return row.get(name)
    return getattr(row, name, None)


def build_document_parse_handler(server: Any):
    """Resolve the actor at execution time and reuse the fenced parse operation."""

    async def handle(context: Mapping[str, Any]) -> Mapping[str, Any]:
        task_input = context.get("input")
        if not isinstance(task_input, Mapping):
            raise ValueError("document parse input must be an object")

        document_id = str(task_input.get("document_id") or "").strip()
        project_id = str(task_input.get("project_id") or "").strip()
        try:
            actor_user_id = int(task_input.get("actor_user_id"))
        except (TypeError, ValueError) as exc:
            raise ValueError("document parse actor_user_id is required") from exc
        if not document_id or not project_id or actor_user_id <= 0:
            raise ValueError(
                "document_id, project_id and a positive actor_user_id are required"
            )

        runtime = getattr(server, "app_runtime", None)
        user_manager = getattr(runtime, "user_manager", None)
        if user_manager is None:
            raise RuntimeError("user manager is unavailable for document parsing")
        user = user_manager.get_by_id(actor_user_id)
        user_row = user_manager.get_row(actor_user_id)
        if user is None or user_row is None or bool(_row_value(user_row, "disabled")):
            raise PermissionError("document parse actor is not an active user")

        from octop.api.routers.asset_review import (  # noqa: PLC0415
            _repo,
            parse_project_document,
        )

        repo = _repo(server)
        document = repo.get_document(document_id)
        if document is None or str(document["project_id"]) != project_id:
            raise PermissionError("document does not belong to the queued project")

        result = await parse_project_document(
            document_id=document_id,
            server=server,
            user=user,
        )
        return {
            "document_id": document_id,
            "parse_status": str(result["parse_status"]),
            "block_count": int(result["block_count"]),
            "reused": bool(result.get("reused", False)),
            "workflow_run_id": context.get("workflow_run_id"),
            "node_execution_id": context.get("node_execution_id"),
        }

    return handle


def register_document_parse_agent(
    registry: AgentRegistry,
    server: Any,
    *,
    agent_type: str = DEFAULT_DOCUMENT_PARSE_AGENT_TYPE,
    version: str = "1",
    replace: bool = False,
) -> AgentDefinition:
    """Register durable document parsing with explicit project-scoped inputs."""
    definition = AgentDefinition(
        agent_type=agent_type,
        version=version,
        display_name="Asset Review Document Parsing",
        description=(
            "Parse a project source document using resource limits, source integrity "
            "checks and fenced extraction artifacts."
        ),
        input_schema={
            "type": "object",
            "required": ["document_id", "project_id", "actor_user_id"],
            "properties": {
                "document_id": {"type": "string"},
                "project_id": {"type": "string"},
                "actor_user_id": {"type": "integer", "minimum": 1},
            },
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "required": ["document_id", "parse_status", "block_count", "reused"],
            "properties": {
                "document_id": {"type": "string"},
                "parse_status": {"type": "string"},
                "block_count": {"type": "integer", "minimum": 0},
                "reused": {"type": "boolean"},
                "workflow_run_id": {"type": ["string", "null"]},
                "node_execution_id": {"type": ["string", "null"]},
            },
        },
        handler=build_document_parse_handler(server),
    )
    registry.register(definition, replace=replace)
    return definition
