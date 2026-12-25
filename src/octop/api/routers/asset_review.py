"""Project-scoped asset valuation review APIs."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from octop.api.deps import current_user, get_server
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.server import OctopServer
from octop.infra.users.identity import User

router = APIRouter(prefix="/asset-review")


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    project_type: str = Field(min_length=1, max_length=100)
    valuation_subject: str = Field(default="", max_length=500)
    metadata: dict[str, Any] = Field(default_factory=dict)


class FactCreate(BaseModel):
    field_code: str = Field(min_length=1, max_length=128)
    subject_key: str = Field(default="", max_length=256)
    period_key: str = Field(default="", max_length=128)
    value: Any
    unit: str = Field(default="", max_length=64)
    source_document_id: str | None = Field(default=None, max_length=64)
    fact_key: str | None = Field(default=None, max_length=64)
    source_locator: dict[str, Any] = Field(default_factory=dict)


class FactReview(BaseModel):
    decision: str = Field(pattern="^(confirmed|rejected)$")
    comment: str = Field(default="", max_length=4000)


def _repo(server: OctopServer) -> AssetReviewRepo:
    if server.services is None:
        raise HTTPException(status_code=503, detail="database services unavailable")
    return AssetReviewRepo(server.services.db)


def _project_or_404(repo: AssetReviewRepo, project_id: str, user: User) -> dict[str, Any]:
    project = repo.get_project(project_id)
    if project is None or (not user.is_admin and int(project["owner_user_id"]) != user.id):
        raise HTTPException(status_code=404, detail="project not found")
    return project


@router.get("/projects")
async def list_projects(
    server: OctopServer = Depends(get_server), user: User = Depends(current_user)
) -> dict[str, Any]:
    return {"items": _repo(server).list_projects(user_id=user.id, is_admin=user.is_admin)}


@router.post("/projects", status_code=201)
async def create_project(
    body: ProjectCreate, server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    project = _repo(server).create_project(
        owner_user_id=user.id, name=body.name, project_type=body.project_type,
        valuation_subject=body.valuation_subject, metadata=body.metadata,
    )
    return {"project": project}


@router.get("/projects/{project_id}")
async def get_project(
    project_id: str, server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    return {"project": _project_or_404(repo, project_id, user)}


@router.get("/projects/{project_id}/facts")
async def list_project_facts(
    project_id: str, server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    return {"items": repo.list_current_facts(project_id)}


@router.post("/projects/{project_id}/facts", status_code=201)
async def create_project_fact(
    project_id: str, body: FactCreate, server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    fact = repo.create_fact_version(
        project_id=project_id, field_code=body.field_code, subject_key=body.subject_key,
        period_key=body.period_key, value=body.value, unit=body.unit,
        source_document_id=body.source_document_id, source_locator=body.source_locator,
        created_by=user.id, fact_key=body.fact_key,
    )
    return {"fact": fact}


@router.post("/facts/{fact_version_id}/review")
async def review_fact(
    fact_version_id: str, body: FactReview, server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    fact = repo.get_fact_version(fact_version_id)
    if fact is None:
        raise HTTPException(status_code=404, detail="fact not found")
    _project_or_404(repo, str(fact["project_id"]), user)
    current_ids = {row["fact_version_id"] for row in repo.list_current_facts(str(fact["project_id"]))}
    if fact_version_id not in current_ids:
        raise HTTPException(status_code=409, detail="only the current fact version can be reviewed")
    reviewed = repo.review_fact(
        fact_version_id=fact_version_id, decision=body.decision,
        comment=body.comment, reviewed_by=user.id,
    )
    return {"fact": reviewed}
