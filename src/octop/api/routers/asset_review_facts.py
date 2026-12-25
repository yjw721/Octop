"""Project fact API: sourced facts, immutable versions and human review."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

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
