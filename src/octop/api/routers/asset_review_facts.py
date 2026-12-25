"""Project fact API: sourced facts, immutable versions and human review."""
from __future__ import annotations

import base64
import binascii

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from octop.infra.asset_review.report_pipeline import (
    assemble_report_context, build_render_values, detect_fact_conflicts,
    extract_source_blocks, propose_field_matches, render_docx_template,
    unresolved_docx_variables,
)

from octop.api.deps import current_user, get_server, require_permission
from octop.infra.asset_review.facts import AssetReviewFactRepository
from octop.infra.server import OctopServer
from octop.infra.users.identity import User

router = APIRouter(prefix="/asset-review/v1")


def _repo(server: OctopServer) -> AssetReviewFactRepository:
    if server.services is None:
        raise HTTPException(status_code=503, detail="database is not ready")
    return AssetReviewFactRepository(server.services.db)


class FactCreateBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    fact_key: str = Field(min_length=2, max_length=240)
    field_code: str = Field(min_length=2, max_length=128)
    value: Any
    source_document_id: str = Field(min_length=10, max_length=40)
    source_location: dict[str, Any] = Field(default_factory=dict)
    subject_key: str | None = Field(default=None, max_length=240)
    period_key: str | None = Field(default=None, max_length=80)
    unit: str | None = Field(default=None, max_length=80)
    currency: str | None = Field(default=None, max_length=20)
    extraction_method: str = Field(default="manual", max_length=40)
    confidence: float | None = Field(default=None, ge=0, le=1)
    notes: str | None = Field(default=None, max_length=4000)


class FactReviewBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    review_status: Literal["pending", "confirmed", "rejected"]
    review_note: str | None = Field(default=None, max_length=4000)


@router.get("/projects/{project_id}/facts", summary="List current project facts")
async def list_project_facts(
    project_id: str,
    status: str | None = Query(default=None, pattern=r"^(pending|confirmed|rejected)$"),
    field_code: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> list[dict[str, Any]]:
    result = _repo(server).list_for_user(
        project_id, user.id, status=status, field_code=field_code, limit=limit, offset=offset
    )
    if result is None:
        raise HTTPException(status_code=404, detail="project not found")
    return result


@router.post("/projects/{project_id}/facts", status_code=201, summary="Create a sourced fact version")
async def create_project_fact(
    project_id: str,
    body: FactCreateBody,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    try:
        return _repo(server).create_version(
            project_id=project_id, user_id=user.id, **body.model_dump()
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/projects/{project_id}/facts/{fact_id}/review", summary="Review a project fact")
async def review_project_fact(
    project_id: str,
    fact_id: str,
    body: FactReviewBody,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    try:
        return _repo(server).review(
            project_id=project_id, fact_id=fact_id, user_id=user.id, **body.model_dump()
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class ExtractionPreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(min_length=4, max_length=16_000_000)
    dictionary_fields: list[dict[str, Any]] = Field(default_factory=list, max_length=2000)


class ChapterAssemblyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chapters: list[dict[str, Any]] = Field(default_factory=list, max_length=300)


class DocxRenderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template_base64: str = Field(min_length=4, max_length=16_000_000)
    variable_mapping: dict[str, str] = Field(default_factory=dict, max_length=2000)


@router.post("/projects/{project_id}/extraction/preview", summary="Preview source extraction proposals")
async def preview_project_extraction(
    project_id: str,
    body: ExtractionPreviewBody,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    if _repo(server).list_for_user(project_id, user.id, limit=1) is None:
        raise HTTPException(status_code=404, detail="project not found")
    try:
        raw = base64.b64decode(body.content_base64, validate=True)
        if len(raw) > 10 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="document exceeds 10 MiB limit")
        blocks = extract_source_blocks(body.filename, raw)
        proposals = propose_field_matches(blocks, body.dictionary_fields)
        return {
            "block_count": len(blocks),
            "proposal_count": len(proposals),
            "proposals": [
                {"field_code": p.field_code, "value": p.value,
                 "source_location": p.source_locator, "matched_alias": p.matched_alias,
                 "confidence": p.confidence, "status": "pending"}
                for p in proposals
            ],
        }
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/facts/conflicts", summary="Detect current fact conflicts")
async def get_project_fact_conflicts(
    project_id: str,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    facts = _repo(server).list_for_user(project_id, user.id, limit=500)
    if facts is None:
        raise HTTPException(status_code=404, detail="project not found")
    conflicts = detect_fact_conflicts(facts)
    return {"conflict_count": len(conflicts), "conflicts": conflicts}


@router.post("/projects/{project_id}/reports/assemble-context", summary="Assemble confirmed facts by report chapter")
async def assemble_project_report_context(
    project_id: str,
    body: ChapterAssemblyBody,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    facts = _repo(server).list_for_user(project_id, user.id, limit=500)
    if facts is None:
        raise HTTPException(status_code=404, detail="project not found")
    return assemble_report_context(facts, body.chapters, require_confirmed=True)


@router.post("/projects/{project_id}/reports/render-docx", summary="Render DOCX from confirmed project facts")
async def render_project_docx(
    project_id: str,
    body: DocxRenderBody,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    facts = _repo(server).list_for_user(project_id, user.id, limit=500)
    if facts is None:
        raise HTTPException(status_code=404, detail="project not found")
    try:
        template = base64.b64decode(body.template_base64, validate=True)
        if len(template) > 10 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="template exceeds 10 MiB limit")
        values = build_render_values(facts)
        unresolved = unresolved_docx_variables(template, body.variable_mapping, values)
        rendered = render_docx_template(template, values, body.variable_mapping)
        return {"content_base64": base64.b64encode(rendered).decode("ascii"),
                "rendered_field_count": len(values), "unresolved_variables": unresolved}
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
