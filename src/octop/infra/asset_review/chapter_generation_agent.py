"""Durable workflow adapter for the existing Asset Review chapter generator.

The adapter deliberately delegates to the API's shared generation operation so
that project-role checks, evidence filtering, model authorization, response
validation and draft provenance stay consistent with synchronous generation.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from octop.infra.asset_review.agent_registry import AgentDefinition, AgentRegistry


DEFAULT_CHAPTER_GENERATION_AGENT_TYPE = "asset_review.chapter_generation"


def _row_value(row: Any, name: str) -> Any:
    if isinstance(row, Mapping):
        return row.get(name)
    return getattr(row, name, None)


def build_chapter_generation_handler(server: Any):
    """Build a handler bound to the live server; no user or DB snapshot is captured."""

    async def handle(context: Mapping[str, Any]) -> Mapping[str, Any]:
        task_input = context.get("input")
        if not isinstance(task_input, Mapping):
            raise ValueError("chapter generation input must be an object")

        report_id = str(task_input.get("report_id") or "").strip()
        section_code = str(task_input.get("section_code") or "").strip()
        try:
            actor_user_id = int(task_input.get("actor_user_id"))
        except (TypeError, ValueError) as exc:
            raise ValueError("chapter generation actor_user_id is required") from exc
        if not report_id or not section_code or actor_user_id <= 0:
            raise ValueError("report_id, section_code and a positive actor_user_id are required")

        runtime = getattr(server, "app_runtime", None)
        user_manager = getattr(runtime, "user_manager", None)
        if user_manager is None:
            raise RuntimeError("user manager is unavailable for durable chapter generation")

        # Resolve the user at execution time. The cached identity alone is not
        # sufficient because an account may have been disabled after enqueue.
        user = user_manager.get_by_id(actor_user_id)
        user_row = user_manager.get_row(actor_user_id)
        if user is None or user_row is None or bool(_row_value(user_row, "disabled")):
            raise PermissionError("chapter generation actor is not an active user")

        from octop.api.routers.asset_review import (  # noqa: PLC0415
            ChapterGenerate,
            generate_report_section,
        )

        model_ref = task_input.get("model_ref")
        if model_ref is not None and not isinstance(model_ref, str):
            raise ValueError("model_ref must be a string when supplied")
        allow_remote_model = task_input.get("allow_remote_model", False)
        if not isinstance(allow_remote_model, bool):
            raise ValueError("allow_remote_model must be a boolean")
        body = ChapterGenerate(
            model_ref=model_ref,
            allow_remote_model=allow_remote_model,
        )
        from octop.infra.asset_review.workflow_context import (  # noqa: PLC0415
            workflow_execution_context,
        )

        with workflow_execution_context(
            workflow_run_id=context.get("workflow_run_id"),
            node_execution_id=context.get("node_execution_id"),
        ):
            result = await generate_report_section(
                report_id=report_id,
                section_code=section_code,
                body=body,
                server=server,
                user=user,
                generation_idempotency_key=str(context.get("node_execution_id") or ""),
            )
        draft = result.get("draft") if isinstance(result, Mapping) else None
        if not isinstance(draft, Mapping) or not draft.get("draft_id"):
            raise RuntimeError("chapter generation did not return a persisted draft")
        return {
            "report_id": report_id,
            "section_code": section_code,
            "draft_id": str(draft["draft_id"]),
            "status": "draft_created",
            "workflow_run_id": context.get("workflow_run_id"),
            "node_execution_id": context.get("node_execution_id"),
        }

    return handle


def register_chapter_generation_agent(
    registry: AgentRegistry,
    server: Any,
    *,
    agent_type: str = DEFAULT_CHAPTER_GENERATION_AGENT_TYPE,
    version: str = "1",
    replace: bool = False,
) -> AgentDefinition:
    """Register the chapter generator into an application-composed registry."""
    definition = AgentDefinition(
        agent_type=agent_type,
        version=version,
        display_name="Asset Review Chapter Generation",
        description="Generate a report section using the active report, confirmed facts and authorized model configuration.",
        input_schema={
            "type": "object",
            "required": ["report_id", "section_code", "actor_user_id"],
            "properties": {
                "report_id": {"type": "string"},
                "section_code": {"type": "string"},
                "actor_user_id": {"type": "integer", "minimum": 1},
                "model_ref": {"type": ["string", "null"]},
                "allow_remote_model": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "required": ["report_id", "section_code", "draft_id", "status"],
            "properties": {
                "report_id": {"type": "string"},
                "section_code": {"type": "string"},
                "draft_id": {"type": "string"},
                "status": {"type": "string"},
                "workflow_run_id": {"type": ["string", "null"]},
                "node_execution_id": {"type": ["string", "null"]},
            },
        },
        handler=build_chapter_generation_handler(server),
    )
    registry.register(definition, replace=replace)
    return definition
