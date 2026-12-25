"""Asset appraisal business API — project foundation."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from octop.api.deps import current_user, get_server, require_permission
from octop.api.routers.asset_review_documents import router as documents_router
from octop.infra.asset_review.projects import AssetReviewProjectRepository
from octop.infra.asset_review.template_engine import WorkbookImportProfile
from octop.infra.asset_review.templates import AssetReviewTemplateRepository
from octop.infra.server import OctopServer
from octop.infra.users.identity import User

router = APIRouter(prefix="/asset-review/v1")
router.include_router(documents_router)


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


class ProjectPatchBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=200)
    project_code: str | None = Field(default=None, max_length=80)
    valuation_purpose: str | None = Field(default=None, max_length=200)
    valuation_type: str | None = Field(default=None, max_length=120)
    client_name: str | None = Field(default=None, max_length=200)
    appraised_entity_name: str | None = Field(default=None, max_length=200)
    benchmark_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    description: str | None = Field(default=None, max_length=4000)
    status: str | None = Field(default=None, pattern=r"^(draft|in_progress|completed|archived)$")


def _repository(server: OctopServer) -> AssetReviewProjectRepository:
    if server.services is None:
        raise HTTPException(status_code=503, detail="database is not ready")
    return AssetReviewProjectRepository(server.services.db)


def _template_repository(server: OctopServer) -> AssetReviewTemplateRepository:
    if server.services is None:
        raise HTTPException(status_code=503, detail="database is not ready")
    return AssetReviewTemplateRepository(server.services.db)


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
        if "idx_ar_projects_code" in str(exc) or (
            "UNIQUE constraint failed: ar_projects.project_code" in str(exc)
        ):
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


@router.patch("/projects/{project_id}", summary="Update an appraisal project")
async def update_project(
    project_id: str,
    body: ProjectPatchBody,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    values = body.model_dump(exclude_unset=True)
    if "name" in values and not values["name"]:
        raise HTTPException(status_code=422, detail="project name cannot be empty")
    try:
        project = _repository(server).update_for_user(project_id, user.id, values)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        if "idx_ar_projects_code" in str(exc) or (
            "UNIQUE constraint failed: ar_projects.project_code" in str(exc)
        ):
            raise HTTPException(status_code=409, detail="project code already exists") from exc
        raise
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")
    return project


class ProjectMemberWriteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    member_role: Literal["editor", "reviewer", "viewer"]


@router.get("/projects/{project_id}/members", summary="List appraisal project members")
async def list_project_members(
    project_id: str,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> list[dict[str, Any]]:
    members = _repository(server).list_members_for_user(project_id, user.id)
    if members is None:
        raise HTTPException(status_code=404, detail="project not found")
    return members


@router.put(
    "/projects/{project_id}/members/{member_user_id}",
    summary="Add or update an appraisal project member",
)
async def upsert_project_member(
    project_id: str,
    member_user_id: int,
    body: ProjectMemberWriteBody,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, bool]:
    try:
        _repository(server).upsert_member_for_owner(
            project_id, user.id, member_user_id, body.member_role
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"success": True}


@router.delete(
    "/projects/{project_id}/members/{member_user_id}",
    summary="Remove an appraisal project member",
)
async def remove_project_member(
    project_id: str,
    member_user_id: int,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, bool]:
    try:
        _repository(server).remove_member_for_owner(
        project_id, user.id, member_user_id
    )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"success": True}


class TemplateImportBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    template_document_id: str = Field(min_length=10, max_length=40)
    dictionary_document_id: str = Field(min_length=10, max_length=40)
    template_name: str = Field(min_length=2, max_length=200)
    template_code: str = Field(min_length=2, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_-]{1,79}$")
    business_type: str = Field(min_length=2, max_length=120)
    import_profile: dict[str, Any] | None = None


@router.get("/projects/{project_id}/templates", summary="List appraisal report templates")
async def list_report_templates(
    project_id: str,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> list[dict[str, Any]]:
    result = _template_repository(server).list_for_user(project_id, user.id)
    if result is None:
        raise HTTPException(status_code=404, detail="project not found")
    return result


@router.post(
    "/projects/{project_id}/templates/import",
    status_code=201,
    summary="Import a DOCX report template and XLSX field dictionary",
)
async def import_report_template(
    project_id: str,
    body: TemplateImportBody,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    try:
        profile = WorkbookImportProfile(**body.import_profile) if body.import_profile else None
        return _template_repository(server).import_from_documents(
            project_id=project_id,
            user_id=user.id,
            template_document_id=body.template_document_id,
            dictionary_document_id=body.dictionary_document_id,
            template_name=body.template_name,
            template_code=body.template_code,
            business_type=body.business_type,
            profile=profile,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class DictionaryFieldCreateBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    field_code: str = Field(min_length=2, max_length=128, pattern=r"^[A-Za-z][A-Za-z0-9_.-]{1,127}$")
    field_name: str = Field(min_length=1, max_length=200)
    system_name: str | None = Field(default=None, max_length=200)
    business_definition: str | None = Field(default=None, max_length=4000)
    data_domain: str | None = Field(default=None, max_length=120)
    data_type: str = Field(default="Text", max_length=40)
    unit: str | None = Field(default=None, max_length=80)
    currency: str | None = Field(default=None, max_length=20)
    precision_scale: int | None = Field(default=None, ge=0, le=12)
    nullable: bool = True
    normalization: dict[str, Any] = Field(default_factory=dict)
    sensitivity_level: str | None = Field(default=None, max_length=40)
    applicable_business_types: list[str] = Field(default_factory=list)
    source_priority: str | None = Field(default=None, max_length=500)
    related_rule_ids: list[str] = Field(default_factory=list)
    confirmation_status: Literal["pending", "confirmed"] = "pending"
    source_document_id: str | None = Field(default=None, max_length=40)
    source_sheet: str | None = Field(default=None, max_length=120)
    source_row: int | None = Field(default=None, ge=1)


class TemplateMappingUpdateBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    field_code: str = Field(min_length=2, max_length=128)
    confirmation_status: Literal["pending", "confirmed"] = "pending"


@router.get(
    "/projects/{project_id}/dictionary-fields",
    summary="List the latest version of each project dictionary field",
)
async def list_dictionary_fields(
    project_id: str,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> list[dict[str, Any]]:
    result = _template_repository(server).list_dictionary_fields(project_id, user.id)
    if result is None:
        raise HTTPException(status_code=404, detail="project not found")
    return result


@router.post(
    "/projects/{project_id}/dictionary-fields",
    status_code=201,
    summary="Create a new version of a project dictionary field",
)
async def create_dictionary_field(
    project_id: str,
    body: DictionaryFieldCreateBody,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    try:
        return _template_repository(server).create_dictionary_field(
            project_id=project_id, user_id=user.id, values=body.model_dump()
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch(
    "/projects/{project_id}/templates/{template_id}/mappings/{placeholder_key}",
    summary="Map a template variable to a project dictionary field",
)
async def update_template_mapping(
    project_id: str,
    template_id: str,
    placeholder_key: str,
    body: TemplateMappingUpdateBody,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    try:
        return _template_repository(server).update_mapping(
            project_id=project_id, template_id=template_id, user_id=user.id,
            placeholder_key=placeholder_key, field_code=body.field_code,
            confirmation_status=body.confirmation_status,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class ChapterMappingItem(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    chapter_code: str = Field(min_length=1, max_length=120)
    chapter_name: str = Field(min_length=1, max_length=300)
    chapter_attribute: str | None = Field(default=None, max_length=80)
    required_field_codes: list[str] = Field(default_factory=list)
    evidence_source: str | None = Field(default=None, max_length=1000)
    generation_mode: str | None = Field(default=None, max_length=80)


class ChapterMappingUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chapter_mappings: list[ChapterMappingItem] = Field(default_factory=list, max_length=300)


@router.put(
    "/projects/{project_id}/templates/{template_id}/chapters",
    summary="Replace configurable chapter mappings for a report template",
)
async def replace_template_chapters(
    project_id: str,
    template_id: str,
    body: ChapterMappingUpdateBody,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    try:
        return _template_repository(server).replace_chapter_mappings(
            project_id=project_id, template_id=template_id, user_id=user.id,
            chapter_mappings=[item.model_dump() for item in body.chapter_mappings],
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get(
    "/projects/{project_id}/templates/{template_id}/validation",
    summary="Validate report template mappings and chapter configuration",
)
async def validate_report_template(
    project_id: str,
    template_id: str,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    result = _template_repository(server).validate_for_publish(
        project_id=project_id, template_id=template_id, user_id=user.id
    )
    if result is None:
        raise HTTPException(status_code=404, detail="template not found")
    return result


@router.post(
    "/projects/{project_id}/templates/{template_id}/publish",
    summary="Publish a validated appraisal report template",
)
async def publish_report_template(
    project_id: str,
    template_id: str,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    try:
        return _template_repository(server).publish_template(
            project_id=project_id, template_id=template_id, user_id=user.id
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get(
    "/projects/{project_id}/templates/{template_id}",
    summary="Get an appraisal report template and field mappings",
)
async def get_report_template(
    project_id: str,
    template_id: str,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    result = _template_repository(server).get_for_user(project_id, template_id, user.id)
    if result is None:
        raise HTTPException(status_code=404, detail="template not found")
    return result
