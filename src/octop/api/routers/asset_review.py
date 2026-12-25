"""Asset appraisal business API — project foundation."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from octop.api.deps import current_user, get_server, require_permission
from octop.infra.asset_review.projects import AssetReviewProjectRepository
from octop.infra.server import OctopServer
from octop.infra.users.identity import User

router = APIRouter(prefix="/asset-review/v1")


class ProjectCreateBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(min_length=2, max_length=200)
    project_code: str | None = Field(default=None, max_length=80)
    valuation_purpose: str | None = Field(default=None, max_length=200)
    valuation_type: str | None = Field(default=None, max_length=120)
    client_name: str | None = Field(default=None, max_length=200)
    appraised_entity_name: str | None = Field(default=None, max_length=200)
    benchmark_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    description: str | None = Field(default=None, max_length=4000)


def _repository(server: OctopServer) -> AssetReviewProjectRepository:
    if server.services is None:
        raise HTTPException(status_code=503, detail="database is not ready")
    return AssetReviewProjectRepository(server.services.db)


@router.get("/projects", summary="List appraisal projects")
async def list_projects(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> list[dict[str, Any]]:
    return _repository(server).list_for_user(user.id, limit=limit, offset=offset)


@router.post("/projects", status_code=201, summary="Create an appraisal project")
async def create_project(
    body: ProjectCreateBody,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    try:
        return _repository(server).create(owner_user_id=user.id, values=body.model_dump())
    except Exception as exc:
        # Surface unique project-code conflicts as a stable client error while
        # leaving unexpected database failures to OCTOP's exception handler.
        if "idx_ar_projects_code" in str(exc) or "UNIQUE constraint failed: ar_projects.project_code" in str(exc):
            raise HTTPException(status_code=409, detail="project code already exists") from exc
        raise


@router.get("/projects/{project_id}", summary="Get an appraisal project")
async def get_project(
    project_id: str,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    project = _repository(server).get_for_user(project_id, user.id)
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")
    return project
