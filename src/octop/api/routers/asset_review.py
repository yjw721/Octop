"""Project-scoped asset valuation review APIs."""

from __future__ import annotations

import asyncio
import csv
import errno
import hashlib
import ipaddress
import json
import mimetypes
import os
import time
import zipfile
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from octop.api.deps import current_user, get_server
from octop.config import DEFAULT_MAX_UPLOAD_MB, upload_mb_to_bytes
from octop.infra.agents.providers.model_flags import is_chat_eligible_model
from octop.infra.agents.providers.probe import build_probe_chat_model
from octop.infra.asset_review.billing_file_import import (
    inspect_billing_workbook,
    parse_billing_file,
)
from octop.infra.asset_review.chapter_generation_agent import (
    DEFAULT_CHAPTER_GENERATION_AGENT_TYPE,
)
from octop.infra.asset_review.workflow_context import workflow_audit_fields
from octop.infra.asset_review.model_invocation_config import (
    load_model_invocation_settings,
)
from octop.infra.asset_review.model_pricing import estimate_model_cost
from octop.infra.asset_review.model_pricing_config import load_model_pricing_registry
from octop.infra.asset_review.model_provider_registry import (
    ModelProviderRegistry,
)
from octop.infra.asset_review.model_invocation_service import (
    ModelInvocationRequest,
    ModelInvocationService,
)
from octop.infra.asset_review.workflow_orchestrator import analyze_workflow_recovery
from octop.infra.asset_review.chapter_writer import (
    build_chapter_prompt,
    build_citation_trace,
    build_evidence_manifest,
    parse_chapter_response,
    resolve_prompt_profile,
    validate_numeric_claims,
)
from octop.infra.asset_review.report_generation import (
    build_chapter_context,
    build_generation_summary,
    resolve_template_values,
)
from octop.infra.asset_review.report_pipeline import (
    SourceBlock,
    apply_confirmed_field_mapping,
    extract_source_blocks,
    infer_document_scope,
    propose_field_matches,
    render_docx_template,
    render_docx_with_chapter_sections,
    source_location_matches,
    split_candidate_value_and_unit,
    unresolved_docx_variables,
)
from octop.infra.asset_review.standard_workbook import (
    WorkbookImportProfile,
    parse_standard_workbook,
)
from octop.infra.asset_review.storage import (
    allocate_document_id,
    delete_document_files,
    delete_extracted,
    delete_report,
    read_extracted,
    read_report,
    read_source,
    source_path,
    write_extracted,
    write_report,
    write_source,
)
from octop.infra.asset_review.template_registry import (
    inspect_docx_template,
    suggest_variable_mappings,
)
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.server import OctopServer
from octop.infra.users.groups import model_ref_allowed
from octop.infra.users.identity import User

router = APIRouter(prefix="/asset-review")


def _asset_review_max_upload_bytes(server: OctopServer) -> int:
    """Resolve the shared upload ceiling without accepting bool as an integer."""
    config = getattr(server.services, "config", None)
    configured_limit = getattr(config, "max_upload_bytes", None)
    if (
        isinstance(configured_limit, int)
        and not isinstance(configured_limit, bool)
        and configured_limit > 0
    ):
        return configured_limit
    return upload_mb_to_bytes(DEFAULT_MAX_UPLOAD_MB)


async def _read_billing_request_body(request: Request, *, max_bytes: int) -> bytes:
    """Read a raw billing upload incrementally and stop before buffering an oversized body."""
    if (
        not isinstance(max_bytes, int)
        or isinstance(max_bytes, bool)
        or max_bytes < 1
    ):
        raise HTTPException(status_code=503, detail="billing upload size limit is invalid")
    declared_length = request.headers.get("content-length")
    if declared_length is not None:
        if not declared_length.isascii() or not declared_length.isdecimal():
            raise HTTPException(status_code=400, detail="invalid billing upload content length")
        normalized_length = declared_length.lstrip("0") or "0"
        limit_text = str(max_bytes)
        if len(normalized_length) > len(limit_text) or (
            len(normalized_length) == len(limit_text) and int(normalized_length) > max_bytes
        ):
            raise HTTPException(status_code=413, detail="billing file exceeds upload size limit")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > max_bytes:
            raise HTTPException(
                status_code=413,
                detail="billing file exceeds upload size limit",
            )
        body.extend(chunk)
    return bytes(body)


@router.get("/notification-workers/health")
async def list_notification_worker_health(
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Expose process liveness snapshots to OCTOP administrators only."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="administrator access required")
    repo = _repo(server)
    raw_threshold = os.environ.get(
        "OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_STALE_AFTER_SECONDS", "180",
    )
    try:
        stale_after_seconds = int(raw_threshold)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=503, detail="notification worker stale threshold is invalid",
        ) from exc
    if not 5 <= stale_after_seconds <= 86400:
        raise HTTPException(
            status_code=503, detail="notification worker stale threshold is outside 5..86400",
        )
    workers = repo.list_billing_notification_workers(
        stale_after_seconds=stale_after_seconds,
    )
    # The instance token is an internal fencing value, not an operator-facing
    # identifier; do not expose it through the health API.
    for worker in workers:
        worker.pop("instance_token", None)
    return {
        "workers": workers,
        "stale_after_seconds": stale_after_seconds,
        "observed_at": int(time.time()),
    }


class ModelBudgetWrite(BaseModel):
    currency: str = Field(min_length=3, max_length=3)
    budget_amount: str = Field(min_length=1, max_length=64)
    period_start: int = Field(ge=0)
    period_end: int = Field(gt=0)
    alert_thresholds: list[float] = Field(min_length=1, max_length=20)
    enabled: bool = True


class BillingMappingWrite(BaseModel):
    provider_key: str = Field(min_length=1, max_length=100)
    model_provider_name: str = Field(default="", max_length=100)
    mapping_version: str = Field(min_length=1, max_length=100)
    field_map: dict[str, str] = Field(min_length=1)
    enabled: bool = False


class BillingImportWrite(BaseModel):
    mapping_id: str = Field(min_length=1, max_length=64)
    source_filename: str = Field(min_length=1, max_length=255)
    records: list[dict[str, Any]] = Field(min_length=1, max_length=10000)


class BillingImportBatchItemWrite(BaseModel):
    source_filename: str = Field(min_length=1, max_length=255)
    source_sheet_name: str = Field(default="", max_length=128)


class BillingImportBatchWrite(BaseModel):
    mapping_id: str = Field(min_length=1, max_length=64)
    items: list[BillingImportBatchItemWrite] = Field(min_length=1, max_length=100)


class BillingReviewTaskGenerate(BaseModel):
    import_id: str | None = Field(default=None, min_length=1, max_length=64)
    task_type: str | None = Field(default=None, min_length=1, max_length=128)


class BillingSlaPolicyWrite(BaseModel):
    task_type: str = Field(min_length=1, max_length=128)
    duration_seconds: int = Field(gt=0)
    enabled: bool = True
    policy_id: str | None = Field(default=None, min_length=1, max_length=64)


class BillingSlaNotificationRuleWrite(BaseModel):
    task_type: str = Field(min_length=1, max_length=128)
    trigger_type: str = Field(pattern="^(before_due|after_due)$")
    threshold_seconds: int = Field(ge=0)
    escalation_level: int = Field(default=0, ge=0)
    recipient_strategy: str = Field(pattern="^(assignee|project_owner|project_role|explicit_user)$")
    recipient_role: str | None = Field(default=None, min_length=1, max_length=64)
    recipient_user_id: int | None = Field(default=None, ge=1)
    channel_key: str = Field(min_length=1, max_length=128)
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    rule_id: str | None = Field(default=None, min_length=1, max_length=64)


class BillingNotificationReplayWrite(BaseModel):
    rationale: str = Field(min_length=1, max_length=4000)


class BillingTaskExtensionRequestWrite(BaseModel):
    requested_due_at: int = Field(gt=0)
    rationale: str = Field(min_length=1, max_length=4000)


class BillingTaskExtensionDecisionWrite(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    comment: str = Field(default="", max_length=4000)


class BillingReviewTaskBulkAssign(BaseModel):
    task_ids: list[str] = Field(min_length=1, max_length=100)
    assigned_to: int = Field(ge=1)
    comment: str = Field(default="", max_length=4000)


class BillingReviewTaskNoteWrite(BaseModel):
    note_type: str = Field(pattern="^(review|reply|decision)$")
    content: str = Field(min_length=1, max_length=10000)
    parent_note_id: str | None = Field(default=None, min_length=1, max_length=64)
    evidence_ids: list[str] = Field(default_factory=list, max_length=50)


class BillingReviewTaskWrite(BaseModel):
    assigned_to: int | None = Field(default=None, ge=1)
    status: str | None = Field(
        default=None, pattern="^(open|assigned|in_progress|completed|cancelled)$"
    )
    comment: str = Field(default="", max_length=4000)


class BillingLineReviewWrite(BaseModel):
    decision: str = Field(pattern="^(confirm|reject)$")
    rationale: str = Field(min_length=1, max_length=4000)
    invocation_id: str | None = Field(default=None, min_length=1, max_length=64)


class ModelBudgetAlertEventStatusWrite(BaseModel):
    status: str = Field(pattern="^(open|acknowledged|closed)$")
    comment: str = Field(default="", max_length=4000)


class WorkflowRecoveryApprovalRequest(BaseModel):
    rationale: str = Field(min_length=1, max_length=4000)


class WorkflowRecoveryApprovalDecision(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    comment: str = Field(default="", max_length=4000)


class ConfigurationRevisionCreate(BaseModel):
    owner_user_id: int | None = Field(default=None, ge=1, strict=True)
    config_type: str = Field(min_length=1, max_length=128)
    config_key: str = Field(min_length=1, max_length=200)
    schema_version: int = Field(ge=1, strict=True)
    configuration: dict[str, Any]


class ConfigurationLifecycleComment(BaseModel):
    comment: str = Field(default="", max_length=4000)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    project_type: str = Field(min_length=1, max_length=100)
    valuation_subject: str = Field(default="", max_length=500)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ProjectMemberCreate(BaseModel):
    user_id: int = Field(gt=0)
    role: str = Field(
        pattern="^(preparer|professional_reviewer|independent_reviewer|viewer)$"
    )


class ProjectMemberRoleUpdate(BaseModel):
    role: str = Field(
        pattern="^(preparer|professional_reviewer|independent_reviewer|viewer)$"
    )


class FactCreate(BaseModel):
    field_code: str = Field(min_length=1, max_length=128)
    subject_key: str = Field(default="", max_length=256)
    period_key: str = Field(default="", max_length=128)
    value: Any
    unit: str = Field(default="", max_length=64)
    currency: str = Field(default="", max_length=8)
    consolidation_scope: str = Field(default="", max_length=128)
    source_priority: int = Field(default=0, ge=0, le=1000, strict=True)
    scope_metadata: dict[str, Any] = Field(default_factory=dict)
    source_document_id: str | None = Field(default=None, max_length=64)
    fact_key: str | None = Field(default=None, max_length=64)
    source_locator: dict[str, Any] = Field(default_factory=dict)


class FactProposalGenerate(BaseModel):
    subject_key: str = Field(default="", max_length=256)
    period_key: str = Field(default="", max_length=128)
    currency: str = Field(default="", max_length=8)
    consolidation_scope: str = Field(default="", max_length=128)
    source_priority: int = Field(default=0, ge=0, le=1000, strict=True)
    scope_metadata: dict[str, Any] = Field(default_factory=dict)


class FactReview(BaseModel):
    decision: str = Field(pattern="^(confirmed|rejected)$")
    comment: str = Field(default="", max_length=4000)


class FactProposalReview(BaseModel):
    decision: str = Field(pattern="^(confirmed|rejected)$")
    comment: str = Field(default="", max_length=4000)


class FactProposalRevisionWrite(BaseModel):
    candidate_value: Any
    subject_key: str = Field(default="", max_length=256)
    period_key: str = Field(default="", max_length=128)
    unit: str = Field(default="", max_length=64)
    currency: str = Field(default="", max_length=8)
    consolidation_scope: str = Field(default="", max_length=128)
    source_priority: int = Field(default=0, ge=0, le=1000, strict=True)
    scope_metadata: dict[str, Any] = Field(default_factory=dict)
    rationale: str = Field(min_length=1, max_length=4000)


class ReportTemplateCreate(BaseModel):
    source_document_id: str = Field(min_length=26, max_length=26)
    template_code: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    business_type: str = Field(min_length=1, max_length=100)
    report_type: str = Field(min_length=1, max_length=100)


class TemplateVariableMapping(BaseModel):
    mapping_status: str = Field(pattern="^(mapped|ignored)$")
    field_code: str | None = Field(default=None, max_length=128)
    comment: str = Field(default="", max_length=4000)


class TemplateRenderTest(BaseModel):
    field_values: dict[str, Any] = Field(default_factory=dict)


class ReportGenerate(BaseModel):
    template_id: str = Field(min_length=1, max_length=64)
    subject_key: str | None = Field(default=None, max_length=256)
    period_key: str | None = Field(default=None, max_length=128)
    currency: str = Field(default="", max_length=8)
    consolidation_scope: str = Field(default="", max_length=128)


class WorkflowRunCreate(BaseModel):
    workflow_config: dict[str, Any]
    input_data: dict[str, Any] = Field(default_factory=dict)
    report_id: str | None = Field(default=None, max_length=64)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=200)


class ChapterGenerate(BaseModel):
    model_ref: str | None = Field(default=None, max_length=256)
    allow_remote_model: bool = False


class ChapterDraftRevision(BaseModel):
    content_markdown: str = Field(min_length=1, max_length=100000)
    reason: str = Field(default="", max_length=4000)


class ChapterDraftReview(BaseModel):
    decision: str = Field(pattern="^(accepted|rejected)$")
    comment: str = Field(default="", max_length=4000)


class ReportSubmit(BaseModel):
    reviewer_user_id: int = Field(gt=0)
    comment: str = Field(default="", max_length=4000)


class ReportReviewerReassignment(BaseModel):
    reviewer_user_id: int = Field(gt=0)
    comment: str = Field(min_length=1, max_length=4000)


class ReportReview(BaseModel):
    decision: str = Field(pattern="^(approve|request_changes)$")
    comment: str = Field(default="", max_length=4000)


class ReportFinalize(BaseModel):
    comment: str = Field(default="", max_length=4000)


class ReportIssueCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(min_length=1, max_length=10000)
    severity: str = Field(default="major", pattern="^(low|major|critical)$")
    section_code: str | None = Field(default=None, max_length=128)
    assigned_to: int | None = Field(default=None, gt=0)


class ReportIssueUpdate(BaseModel):
    decision: str = Field(pattern="^(respond|resolve)$")
    response_text: str = Field(default="", max_length=10000)
    comment: str = Field(default="", max_length=4000)


def _model_cost_audit_fields(
    model_ref: str,
    invocation_result: Any,
    *,
    invoked_at: int,
) -> dict[str, Any]:
    """Return a non-blocking, immutable pricing snapshot for an invocation."""
    input_tokens = getattr(invocation_result, "input_tokens", None)
    output_tokens = getattr(invocation_result, "output_tokens", None)
    cached_tokens = getattr(invocation_result, "cached_input_tokens", None)
    cached_valid = (
        cached_tokens is None
        or (
            isinstance(cached_tokens, int)
            and not isinstance(cached_tokens, bool)
            and input_tokens is not None
            and isinstance(input_tokens, int)
            and 0 <= cached_tokens <= input_tokens
        )
    )
    fields: dict[str, Any] = {
        "cached_input_tokens": cached_tokens if cached_valid else None,
        "pricing_status": "not_estimated",
    }
    try:
        registry = load_model_pricing_registry()
        if registry is None:
            return fields
        pricing = registry.resolve(model_ref, at=invoked_at)
        snapshot = {
            "model_ref": pricing.model_ref,
            "pricing_version": pricing.pricing_version,
            "currency": pricing.currency,
            "input_per_million": str(pricing.input_per_million),
            "output_per_million": str(pricing.output_per_million),
            "cached_input_per_million": (
                str(pricing.cached_input_per_million)
                if pricing.cached_input_per_million is not None else None
            ),
            "effective_from": pricing.effective_from,
            "effective_until": pricing.effective_until,
        }
        fields.update({
            "pricing_version": pricing.pricing_version,
            "pricing_currency": pricing.currency,
            "pricing_effective_at": invoked_at,
            "pricing_snapshot": snapshot,
        })
        if not cached_valid or (
            pricing.cached_input_per_million is not None and cached_tokens is None
        ):
            fields["pricing_status"] = "usage_incomplete"
            return fields
        estimate = estimate_model_cost(
            pricing,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached_tokens,
        )
        fields.update({
            "pricing_status": "estimated" if estimate.usage_complete else "usage_incomplete",
            "input_cost": format(estimate.input_cost, "f") if estimate.input_cost is not None else None,
            "output_cost": format(estimate.output_cost, "f") if estimate.output_cost is not None else None,
            "cached_input_cost": (
                format(estimate.cached_input_cost, "f")
                if estimate.cached_input_cost is not None else None
            ),
            "total_cost": format(estimate.total_cost, "f") if estimate.total_cost is not None else None,
        })
    except LookupError:
        fields["pricing_status"] = "pricing_unavailable"
    except (OSError, ValueError, TypeError):
        # Pricing configuration must never prevent report generation or audit.
        fields["pricing_status"] = "pricing_unavailable"
    return fields


def _repo(server: OctopServer) -> AssetReviewRepo:
    if server.services is None:
        raise HTTPException(status_code=503, detail="database services unavailable")
    return AssetReviewRepo(server.services.db)


def _project_or_404(repo: AssetReviewRepo, project_id: str, user: User) -> dict[str, Any]:
    project = repo.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")
    if not user.is_admin and repo.get_project_member_role(project_id, user.id) is None:
        raise HTTPException(status_code=404, detail="project not found")
    return project


def _require_project_roles(
    repo: AssetReviewRepo,
    project_id: str,
    user: User,
    allowed_roles: set[str],
) -> dict[str, Any]:
    project = _project_or_404(repo, project_id, user)
    if not user.is_admin:
        role = repo.get_project_member_role(project_id, user.id)
        if role not in allowed_roles:
            raise HTTPException(
                status_code=403, detail="project role does not permit this operation"
            )
    return project


def _require_project_manager(
    repo: AssetReviewRepo, project_id: str, user: User
) -> dict[str, Any]:
    return _require_project_roles(repo, project_id, user, {"project_owner"})


def _report_or_404(repo: AssetReviewRepo, report_id: str, user: User) -> dict[str, Any]:
    report = repo.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    project = repo.get_project(str(report["project_id"]))
    if project is None:
        raise HTTPException(status_code=404, detail="report not found")
    allowed = (
        user.is_admin
        or repo.get_project_member_role(str(project["project_id"]), user.id) is not None
    )
    if not allowed:
        raise HTTPException(status_code=404, detail="report not found")
    return report


async def _read_request_capped(request: Request, max_bytes: int) -> bytes:
    declared_size = request.headers.get("content-length")
    if declared_size:
        try:
            if int(declared_size) > max_bytes:
                raise HTTPException(status_code=413, detail="uploaded file exceeds size limit")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="invalid content length") from exc
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="uploaded file exceeds size limit")
        chunks.append(chunk)
    return b"".join(chunks)


_ALLOWED_DOCUMENT_SUFFIXES = {".pdf", ".docx", ".xlsx", ".xlsm", ".csv", ".txt", ".md"}


def _validate_document(filename: str, content: bytes) -> None:
    suffix = Path(filename).suffix.lower()
    if suffix not in _ALLOWED_DOCUMENT_SUFFIXES:
        raise HTTPException(status_code=415, detail="unsupported document type")
    if suffix == ".pdf" and not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="invalid PDF signature")
    if suffix in {".docx", ".xlsx", ".xlsm"}:
        if not zipfile.is_zipfile(BytesIO(content)):
            raise HTTPException(status_code=415, detail="invalid Office document container")
        try:
            with zipfile.ZipFile(BytesIO(content)) as archive:
                entries = archive.infolist()
                expanded_size = sum(item.file_size for item in entries)
                if len(entries) > 1000 or expanded_size > 200 * 1024 * 1024:
                    raise HTTPException(
                        status_code=413,
                        detail="Office document expands beyond the safety limit",
                    )
                names = set(archive.namelist())
                required = (
                    {"[Content_Types].xml", "word/document.xml"}
                    if suffix == ".docx"
                    else {"[Content_Types].xml", "xl/workbook.xml"}
                )
                if not required.issubset(names):
                    raise HTTPException(status_code=415, detail="invalid Office document structure")
        except zipfile.BadZipFile as exc:
            raise HTTPException(
                status_code=415, detail="invalid Office document container"
            ) from exc


def _public_document_metadata(document: dict[str, Any]) -> dict[str, Any]:
    """Exclude internal parser lease/fencing fields from API responses."""
    payload = dict(document)
    payload.pop("parse_claim_token", None)
    payload.pop("parse_claimed_at", None)
    return payload


def _document_or_404(repo: AssetReviewRepo, document_id: str, user: User) -> dict[str, Any]:
    document = repo.get_document(document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="document not found")
    _project_or_404(repo, str(document["project_id"]), user)
    return document


def _validate_fact_source_provenance(
    repo: AssetReviewRepo,
    *,
    project_id: str,
    source_document_id: str,
    source_locator: dict[str, Any],
    additional_locators: Sequence[dict[str, Any]] = (),
) -> None:
    """Require a fact's source locator to identify persisted parsed evidence."""
    document = repo.get_document(source_document_id)
    if document is None or str(document["project_id"]) != project_id:
        raise ValueError("source document must belong to the same project")
    if document.get("parse_status") != "parsed" or not document.get("extracted_key"):
        raise ValueError(
            "source document must be successfully parsed before fact creation"
        )
    if not isinstance(source_locator, dict) or not source_locator:
        raise ValueError(
            "a parsed source locator is required for document-backed facts"
        )
    try:
        source_content = read_source(source_document_id)
    except (FileNotFoundError, OSError, ValueError) as exc:
        raise ValueError("source document content is unavailable") from exc
    source_digest = hashlib.sha256(source_content).hexdigest()
    if source_digest != str(document.get("sha256") or ""):
        raise ValueError("source document integrity check failed")
    try:
        extracted_blocks = read_extracted(
            source_document_id, document.get("extracted_key")
        )
    except (FileNotFoundError, OSError, ValueError) as exc:
        raise ValueError("source document extracted evidence is unavailable") from exc
    valid_locators = [
        block["locator"]
        for block in extracted_blocks
        if isinstance(block, dict) and isinstance(block.get("locator"), dict)
    ]
    if source_locator not in valid_locators:
        raise ValueError("source locator does not identify a parsed evidence block")
    if any(locator not in valid_locators for locator in additional_locators):
        raise ValueError("context locator does not identify a parsed evidence block")


@router.post("/projects/{project_id}/documents", status_code=201)
async def upload_project_document(
    project_id: str,
    request: Request,
    filename_header: str = Header(..., alias="X-Asset-Review-Filename"),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_roles(repo, project_id, user, {"project_owner", "preparer"})
    config = getattr(server.services, "config", None)
    max_upload = getattr(config, "max_upload_bytes", None)
    max_bytes = (
        max_upload
        if isinstance(max_upload, int) and max_upload > 0
        else upload_mb_to_bytes(DEFAULT_MAX_UPLOAD_MB)
    )
    content = await _read_request_capped(request, max_bytes)
    if not content:
        raise HTTPException(status_code=400, detail="uploaded file is empty")
    filename = Path(unquote(filename_header).replace(chr(92), "/")).name
    filename = "".join(char for char in filename if ord(char) >= 32 and ord(char) != 127)
    _validate_document(filename, content)
    document_id = allocate_document_id()
    storage_key = write_source(document_id, content)
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    try:
        document = repo.create_document(
            project_id=project_id,
            filename=filename,
            media_type=media_type,
            byte_size=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            storage_key=storage_key,
            created_by=user.id,
            document_id=document_id,
        )
        # The repository and storage layer share this opaque document identifier.
        if document["document_id"] != document_id:
            raise RuntimeError("document id allocation mismatch")
    except Exception:
        delete_document_files(document_id)
        raise
    return {"document": _public_document_metadata(document)}


@router.get("/projects/{project_id}/documents")
async def list_project_documents(
    project_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    return {
        "items": [
            _public_document_metadata(item)
            for item in repo.list_documents(project_id)
        ]
    }


@router.get("/documents/{document_id}/download")
async def download_project_document(
    document_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> FileResponse:
    document = _document_or_404(_repo(server), document_id, user)
    try:
        path = source_path(document_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="document file not found") from exc
    with path.open("rb") as source:
        actual_hash = hashlib.file_digest(source, "sha256").hexdigest()
    if actual_hash != document["sha256"]:
        raise HTTPException(status_code=500, detail="document integrity check failed")
    return FileResponse(path, filename=document["filename"], media_type=document["media_type"])


def _parse_document_artifact(
    document_id: str,
    filename: str,
    expected_sha256: str,
    claim_token: str,
) -> tuple[list[dict[str, Any]], str]:
    """Parse in a worker thread and retry only transient local I/O failures."""
    for attempt in range(3):
        try:
            content = read_source(document_id)
            actual_hash = hashlib.sha256(content).hexdigest()
            if actual_hash != expected_sha256:
                raise ValueError("source SHA-256 integrity check failed")
            blocks = extract_source_blocks(filename, content)
            serialized = [
                {
                    "text": block.text,
                    "locator": block.locator,
                    "block_type": block.block_type,
                }
                for block in blocks
            ]
            extracted_key = write_extracted(
                document_id, serialized, claim_token=claim_token
            )
            return serialized, extracted_key
        except OSError as exc:
            transient_errors = {
                errno.EAGAIN,
                errno.EBUSY,
                errno.EINTR,
                errno.ETIMEDOUT,
            }
            if (
                attempt == 2
                or isinstance(exc, (FileNotFoundError, PermissionError))
                or exc.errno not in transient_errors
            ):
                raise
            time.sleep(0.1 * (attempt + 1))
    raise RuntimeError("document parsing retry loop exited unexpectedly")


def _is_complete_document_extraction(
    extracted: Any,
    expected_block_count: int,
) -> bool:
    if not isinstance(extracted, list) or len(extracted) != expected_block_count:
        return False
    return all(
        isinstance(block, dict)
        and isinstance(block.get("text"), str)
        and isinstance(block.get("locator"), dict)
        and isinstance(block.get("block_type"), str)
        for block in extracted
    )


@router.post("/documents/{document_id}/parse")
async def parse_project_document(
    document_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    document = _document_or_404(repo, document_id, user)
    _require_project_roles(
        repo, str(document["project_id"]), user, {"project_owner", "preparer"}
    )

    if document["parse_status"] == "parsed":
        try:
            content = read_source(document_id)
            actual_hash = hashlib.sha256(content).hexdigest()
            if actual_hash != document["sha256"]:
                claim_result = repo.claim_document_parse(
                    document_id, retry_parsed=True
                )
                if claim_result and claim_result["state"] == "claimed":
                    repo.update_document_parse(
                        document_id=document_id,
                        status="failed",
                        error="source SHA-256 integrity check failed",
                        claim_token=claim_result["token"],
                    )
                raise HTTPException(
                    status_code=422,
                    detail="source document integrity check failed",
                )
            extracted = read_extracted(
                document_id, document.get("extracted_key")
            )
            if _is_complete_document_extraction(
                extracted, int(document.get("block_count") or 0)
            ):
                return {
                    "document_id": document_id,
                    "parse_status": "parsed",
                    "block_count": len(extracted),
                    "reused": True,
                }
            claim_result = repo.claim_document_parse(
                document_id, retry_parsed=True
            )
        except (FileNotFoundError, ValueError):
            claim_result = repo.claim_document_parse(
                document_id, retry_parsed=True
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail="stored extraction could not be verified",
            ) from exc
    else:
        claim_result = repo.claim_document_parse(document_id)

    if claim_result is None:
        raise HTTPException(status_code=404, detail="document not found")
    claim_state = claim_result["state"]
    if claim_state == "parsing":
        raise HTTPException(
            status_code=409,
            detail="document parsing is already in progress",
        )
    if claim_state == "parsed":
        try:
            content = read_source(document_id)
            current_document = repo.get_document(document_id)
            if current_document is None:
                raise HTTPException(status_code=404, detail="document not found")
            if hashlib.sha256(content).hexdigest() != current_document["sha256"]:
                raise HTTPException(
                    status_code=422,
                    detail="source document integrity check failed",
                )
            extracted = read_extracted(
                document_id, current_document.get("extracted_key")
            )
        except HTTPException:
            raise
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(
                status_code=409,
                detail="document extraction is being repaired",
            ) from exc
        if not _is_complete_document_extraction(
            extracted, int(current_document.get("block_count") or 0)
        ):
            raise HTTPException(
                status_code=409,
                detail="document extraction is being repaired",
            )
        return {
            "document_id": document_id,
            "parse_status": "parsed",
            "block_count": len(extracted),
            "reused": True,
        }
    claim_token = claim_result.get("token")
    if not claim_token:
        raise HTTPException(status_code=409, detail="document parse claim is invalid")

    try:
        serialized, extracted_key = await asyncio.to_thread(
            _parse_document_artifact,
            document_id,
            str(document["filename"]),
            str(document["sha256"]),
            claim_token,
        )
        completed = repo.update_document_parse(
            document_id=document_id,
            status="parsed",
            block_count=len(serialized),
            extracted_key=extracted_key,
            claim_token=claim_token,
        )
        if not completed:
            delete_extracted(document_id, extracted_key)
            raise HTTPException(
                status_code=409,
                detail="document parse claim expired before completion",
            )
        return {
            "document_id": document_id,
            "parse_status": "parsed",
            "block_count": len(serialized),
            "reused": False,
        }
    except asyncio.CancelledError:
        repo.update_document_parse(
            document_id=document_id,
            status="failed",
            error="document parsing was cancelled",
            claim_token=claim_token,
        )
        if "extracted_key" in locals():
            delete_extracted(document_id, extracted_key)
        raise
    except Exception as exc:
        failed = repo.update_document_parse(
            document_id=document_id,
            status="failed",
            error=str(exc)[:1000],
            claim_token=claim_token,
        )
        if "extracted_key" in locals():
            delete_extracted(document_id, extracted_key)
        if not failed:
            raise HTTPException(
                status_code=409,
                detail="document parse claim expired; a newer attempt owns the document",
            ) from exc
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(
            status_code=422, detail="document parsing failed"
        ) from exc


@router.post("/documents/{document_id}/parse-async", status_code=202)
async def enqueue_project_document_parse(
    document_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    document = _document_or_404(repo, document_id, user)
    project_id = str(document["project_id"])
    _require_project_roles(
        repo, project_id, user, {"project_owner", "preparer"}
    )
    workflow_config = {
        "workflow_id": "asset_review.document_parse",
        "max_concurrency": 1,
        "nodes": [
            {
                "node_id": "parse_source_document",
                "agent_type": "asset_review.document_parse",
                "timeout_seconds": 7200,
                "retry": {"max_attempts": 3, "delay_seconds": 10},
                "recovery_policy": {
                    "side_effect_class": "idempotent_write",
                    "idempotency_strategy": "claim-token-fenced-extraction-artifact",
                    "idempotency_scope": "document_id+source_sha256",
                },
            }
        ],
    }
    input_data = {
        "document_id": document_id,
        "project_id": project_id,
        "actor_user_id": user.id,
    }
    try:
        run = repo.create_workflow_run(
            workflow_config=workflow_config,
            input_data=input_data,
            created_by=user.id,
            project_id=project_id,
            idempotency_key=(
                f"asset-review-document-parse:{document_id}:{document['sha256']}"
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "run": run,
        "queued": run.get("status") in {"queued", "running"},
    }


@router.get("/documents/{document_id}/text")
async def get_project_document_text(
    document_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    document = _document_or_404(_repo(server), document_id, user)
    if document["parse_status"] != "parsed":
        raise HTTPException(status_code=409, detail="document has not been parsed")
    try:
        blocks = read_extracted(document_id, document.get("extracted_key"))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="extracted text not found") from exc
    return {"document_id": document_id, "items": blocks}


@router.delete("/documents/{document_id}", status_code=204)
async def delete_project_document(
    document_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> None:
    repo = _repo(server)
    document = _document_or_404(repo, document_id, user)
    _require_project_roles(
        repo, str(document["project_id"]), user, {"project_owner", "preparer"}
    )
    try:
        deleted = repo.delete_document(document_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if deleted is not None:
        delete_document_files(document_id)


@router.get("/projects")
async def list_projects(
    server: OctopServer = Depends(get_server), user: User = Depends(current_user)
) -> dict[str, Any]:
    repo = _repo(server)
    items = repo.list_projects(user_id=user.id, is_admin=user.is_admin)
    for project in items:
        project["member_role"] = (
            "admin"
            if user.is_admin and int(project["owner_user_id"]) != user.id
            else repo.get_project_member_role(str(project["project_id"]), user.id)
        )
    return {"items": items}


@router.post("/projects", status_code=201)
async def create_project(
    body: ProjectCreate,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    project = _repo(server).create_project(
        owner_user_id=user.id,
        name=body.name,
        project_type=body.project_type,
        valuation_subject=body.valuation_subject,
        metadata=body.metadata,
    )
    project["member_role"] = "project_owner"
    return {"project": project}


@router.get("/projects/{project_id}")
async def get_project(
    project_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    project = _project_or_404(repo, project_id, user)
    project["member_role"] = (
        "admin"
        if user.is_admin and int(project["owner_user_id"]) != user.id
        else repo.get_project_member_role(project_id, user.id)
    )
    return {"project": project}


@router.get("/projects/{project_id}/members")
async def list_project_members(
    project_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    return {"items": repo.list_project_members(project_id)}


@router.get("/projects/{project_id}/member-events")
async def list_project_member_events(
    project_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    return {"items": repo.list_project_member_events(project_id)}


@router.get("/projects/{project_id}/user-directory")
async def search_project_user_directory(
    project_id: str,
    q: str = "",
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Search active OCTOP accounts for project membership assignment."""
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    query = q.strip().casefold()
    if len(query) < 2:
        return {"items": []}
    existing_ids = {
        int(item["user_id"]) for item in repo.list_project_members(project_id)
    }
    rows = server.user_manager.list_all(include_disabled=False)
    matches = []
    for row in rows:
        if int(row.id) in existing_ids:
            continue
        username = str(row.username or "")
        display_name = str(row.display_name or "")
        email = str(getattr(row, "email", None) or "")
        if (
            query not in username.casefold()
            and query not in display_name.casefold()
            and query not in email.casefold()
        ):
            continue
        matches.append(
            {
                "user_id": int(row.id),
                "username": username,
                "display_name": display_name or None,
                "email": email or None,
            }
        )
        if len(matches) >= 20:
            break
    return {"items": matches}


@router.post("/projects/{project_id}/members", status_code=201)
async def add_project_member(
    project_id: str,
    body: ProjectMemberCreate,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        member = repo.add_project_member(
            project_id=project_id,
            user_id=body.user_id,
            role=body.role,
            added_by=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        if "UNIQUE" in str(exc).upper() or "DUPLICATE" in str(exc).upper():
            raise HTTPException(status_code=409, detail="user is already a project member") from exc
        raise
    return {"member": member}


@router.patch("/projects/{project_id}/members/{member_user_id}")
async def update_project_member_role(
    project_id: str,
    member_user_id: int,
    body: ProjectMemberRoleUpdate,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        member = repo.update_project_member_role(
            project_id=project_id,
            user_id=member_user_id,
            role=body.role,
            changed_by=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if member is None:
        raise HTTPException(status_code=404, detail="project member not found")
    return {"member": member}


@router.delete("/projects/{project_id}/members/{member_user_id}", status_code=204)
async def remove_project_member(
    project_id: str,
    member_user_id: int,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> None:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        removed = repo.remove_project_member(
            project_id=project_id, user_id=member_user_id, removed_by=user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=404, detail="project member not found")


@router.get("/projects/{project_id}/facts")
async def list_project_facts(
    project_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    return {"items": repo.list_current_facts(project_id)}


@router.post("/projects/{project_id}/facts", status_code=201)
async def create_project_fact(
    project_id: str,
    body: FactCreate,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_roles(repo, project_id, user, {"project_owner", "preparer"})
    try:
        if body.source_document_id is not None:
            _validate_fact_source_provenance(
                repo,
                project_id=project_id,
                source_document_id=body.source_document_id,
                source_locator=body.source_locator,
            )
        fact = repo.create_fact_version(
            project_id=project_id,
            field_code=body.field_code,
            subject_key=body.subject_key,
            period_key=body.period_key,
            value=body.value,
            unit=body.unit,
            source_document_id=body.source_document_id,
            source_locator=body.source_locator,
            created_by=user.id,
            fact_key=body.fact_key,
            currency=body.currency,
            consolidation_scope=body.consolidation_scope,
            source_priority=body.source_priority,
            scope_metadata=body.scope_metadata,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"fact": fact}


@router.post("/projects/{project_id}/documents/{document_id}/fact-proposals")
async def propose_document_facts(
    project_id: str,
    document_id: str,
    body: FactProposalGenerate = FactProposalGenerate(),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Build evidence-linked, pending field proposals from parsed project documents."""
    repo = _repo(server)
    _require_project_roles(repo, project_id, user, {"project_owner", "preparer"})
    document = repo.get_document(document_id)
    if document is None or str(document.get("project_id")) != project_id:
        raise HTTPException(status_code=404, detail="document not found")
    if document.get("parse_status") != "parsed" or not document.get("extracted_key"):
        raise HTTPException(status_code=409, detail="document parsing is not complete")
    try:
        source = read_source(document_id)
        if hashlib.sha256(source).hexdigest() != str(document.get("sha256") or ""):
            raise ValueError("source document integrity check failed")
        blocks = read_extracted(document_id, document.get("extracted_key"))
        binding = repo.get_current_project_standard_package_binding(project_id)
        if binding is None:
            raise ValueError("project has no bound institution standard package")
        package_id = str(binding["package_id"])
        dictionary_items = []
        offset = 0
        while True:
            page = repo.list_standard_package_items(
                package_id, sheet_role="dictionary", limit=500, offset=offset
            )
            dictionary_items.extend(page)
            if len(page) < 500:
                break
            offset += len(page)
            if offset >= 10_000:
                raise ValueError("institution field dictionary exceeds 10,000 items")
        dictionary = []
        for item in dictionary_items:
            if item.get("review_state") != "confirmed":
                continue
            payload = item.get("payload") or {}
            if not isinstance(payload, dict):
                continue
            code = str(item.get("canonical_field_code") or "").strip()
            if not code:
                continue
            aliases = []
            for key, value in payload.items():
                key_text = str(key).casefold()
                if any(token in key_text for token in ("名称", "name", "别名", "alias")):
                    if isinstance(value, str):
                        aliases.extend(
                            part.strip()
                            for part in value.replace("；", ";").replace("，", ";").split(";")
                            if part.strip()
                        )
            dictionary.append({
                "field_code": code,
                "field_name": next(iter(aliases), code),
                "aliases": aliases,
                "dictionary_aliases": list(aliases),
            })
        dictionary_by_code = {
            item["field_code"]: item for item in dictionary
        }
        mapping_items = []
        offset = 0
        while True:
            page = repo.list_standard_package_items(
                package_id, sheet_role="field_mapping", limit=500, offset=offset
            )
            mapping_items.extend(page)
            if len(page) < 500:
                break
            offset += len(page)
            if offset >= 10_000:
                raise ValueError("institution field mappings exceed 10,000 items")
        mapping_target_columns = WorkbookImportProfile().mapping_target_columns
        source_name_tokens = (
            "源字段", "原字段", "原始字段", "系统字段", "源名称", "原名称",
            "原始名称", "别名", "source field", "source name", "alias",
        )
        mapping_configs_by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
        required_mappings: list[dict[str, Any]] = []
        for mapping in mapping_items:
            if mapping.get("review_state") != "confirmed":
                continue
            payload = mapping.get("payload") or {}
            if not isinstance(payload, dict):
                continue
            target_code = next(
                (
                    str(payload.get(column) or "").strip()
                    for column in mapping_target_columns
                    if str(payload.get(column) or "").strip()
                ),
                "",
            )
            target = dictionary_by_code.get(target_code)
            if target is None:
                continue
            config: dict[str, Any] = {
                "mapping_code": str(
                    next(
                        (
                            value for key, value in payload.items()
                            if "映射编码" in str(key) or "mapping code" in str(key).casefold()
                        ),
                        mapping.get("item_key") or mapping.get("item_id") or "",
                    )
                ),
                "target_field_code": target_code,
                "source_file_type": "",
                "source_template_version": "",
                "source_sheet_or_section": "",
                "source_location": "",
                "extraction_method": "",
                "data_type_conversion": "",
                "unit_currency_conversion": "",
                "normalization_rule": "",
                "source_priority_rule": "",
                "required": "",
                "applicable_conditions": "",
                "sample_file_id": "",
                "confirmation_status": "confirmed",
                "source_field_names": [],
                "source_aliases": [],
                "aliases": [],
            }
            for key, value in payload.items():
                key_text = str(key).casefold()
                if isinstance(value, str) and any(
                    token in key_text for token in source_name_tokens
                ):
                    aliases = [
                        part.strip()
                        for part in value.replace("；", ";").replace("，", ";").split(";")
                        if part.strip()
                    ]
                    config["aliases"].extend(aliases)
                    if "别名" in str(key) or "alias" in key_text:
                        config["source_aliases"].extend(aliases)
                    else:
                        config["source_field_names"].extend(aliases)
                if "源文件类型" in str(key) or "source file type" in key_text:
                    config["source_file_type"] = str(value or "")
                elif "源文件模板/版本" in str(key) or "source template" in key_text:
                    config["source_template_version"] = str(value or "")
                elif "源工作表/章节" in str(key) or "source sheet" in key_text:
                    config["source_sheet_or_section"] = str(value or "")
                elif "源位置" in str(key) or "source location" in key_text:
                    config["source_location"] = str(value or "")
                elif "提取方式" in str(key) or "extraction method" in key_text:
                    config["extraction_method"] = str(value or "")
                elif "数据类型转换" in str(key) or "data type conversion" in key_text:
                    config["data_type_conversion"] = str(value or "")
                elif "单位/币种转换" in str(key) or "unit/currency conversion" in key_text:
                    config["unit_currency_conversion"] = str(value or "")
                elif "标准化" in str(key) or "清洗规则" in str(key):
                    config["normalization_rule"] = str(value or "")
                elif "多来源冲突处理" in str(key) or "来源优先级" in str(key):
                    config["source_priority_rule"] = str(value or "")
                elif "是否必需" in str(key) or "required" == key_text:
                    config["required"] = str(value or "")
                elif "适用条件" in str(key) or "applicable condition" in key_text:
                    config["applicable_conditions"] = str(value or "")
                elif "样本文件ID" in str(key) or "sample file id" in key_text:
                    config["sample_file_id"] = str(value or "")
            source_type = config["source_file_type"].casefold()
            filename = str(document.get("filename") or "").casefold()
            extension = Path(filename).suffix
            if source_type and any(
                token in source_type for token in ("excel", "表格", "xlsx", "xlsm")
            ):
                config["source_type_match"] = extension in {".xlsx", ".xlsm"}
            elif source_type and any(
                token in source_type for token in ("word", "docx")
            ):
                config["source_type_match"] = extension == ".docx"
            elif source_type and "pdf" in source_type:
                config["source_type_match"] = extension == ".pdf"
            else:
                config["source_type_match"] = True
            if str(config.get("required") or "").strip().casefold() in {
                "是", "yes", "true", "1"
            }:
                required_mappings.append(config)
            if not config["source_type_match"]:
                continue
            target["aliases"].extend(config["aliases"])
            mapping_configs_by_code[target_code].append(config)
            target.setdefault("mapping_configs", []).append(config)
        source_blocks = [
            SourceBlock(
                str(block.get("text") or ""),
                dict(block.get("locator") or {}),
                str(block.get("block_type") or "text"),
            )
            for block in blocks
            if isinstance(block, dict)
        ]
        proposals = propose_field_matches(source_blocks, dictionary)
        scope_suggestions = infer_document_scope(source_blocks)
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    persisted = []
    for item in proposals:
        source_text = next(
            (
                str(block.get("text") or "")
                for block in blocks
                if isinstance(block, dict)
                and dict(block.get("locator") or {}) == item.source_locator
            ),
            "",
        )
        candidate_value, candidate_unit = split_candidate_value_and_unit(item.value)
        source_sheet = str(
            item.source_locator.get("sheet")
            or item.source_locator.get("section")
            or ""
        )
        mapping_config = next(
            (
                config
                for config in mapping_configs_by_code.get(item.field_code, [])
                if item.matched_alias in config.get("aliases", [])
                and (
                    not config.get("source_sheet_or_section")
                    or (
                        bool(source_sheet)
                        and (
                            str(config["source_sheet_or_section"]).casefold()
                            in source_sheet.casefold()
                            or source_sheet.casefold()
                            in str(config["source_sheet_or_section"]).casefold()
                        )
                    )
                )
            ),
            None,
        )
        candidate_value, candidate_unit, transformation = apply_confirmed_field_mapping(
            candidate_value,
            candidate_unit,
            mapping_config,
            currency=body.currency,
        )
        if mapping_config:
            applicability = str(
                mapping_config.get("applicable_conditions") or ""
            )
            if "主体" in applicability and not body.subject_key:
                transformation["warnings"].append(
                    "机构映射要求主体范围一致，但尚未选择主体标识"
                )
            if "期间" in applicability and not body.period_key:
                transformation["warnings"].append(
                    "机构映射要求期间一致，但尚未选择报告期间"
                )
            if "合并口径" in applicability and not body.consolidation_scope:
                transformation["warnings"].append(
                    "机构映射要求合并口径一致，但尚未选择合并口径"
                )
            if "币种" in applicability and not body.currency:
                transformation["warnings"].append(
                    "机构映射要求币种一致，但尚未选择币种"
                )
            if "审计后报表" in applicability and "审计后" not in str(
                document.get("filename") or ""
            ):
                transformation["warnings"].append(
                    "映射适用条件要求审计后报表，当前文件名未能确认该条件"
                )
            extraction_method = str(mapping_config.get("extraction_method") or "").strip()
            supported_methods = (
                "表头匹配",
                "标签匹配",
                "关键词匹配",
                "正则",
                "header match",
                "label match",
                "keyword match",
                "regex",
            )
            extraction_method_supported = any(
                token in extraction_method.casefold()
                for token in supported_methods
            )
            if extraction_method and not extraction_method_supported:
                transformation["warnings"].append(
                    "机构提取方式未纳入自动执行范围，当前结果仅作为待确认候选"
                )
            mapping_config["extraction_method_supported"] = (
                None if not extraction_method else extraction_method_supported
            )
        proposal_scope_metadata = dict(body.scope_metadata)
        if mapping_config:
            mapping_metadata = dict(mapping_config)
            if item.context_locator:
                mapping_metadata["context_locator"] = item.context_locator
                mapping_metadata["context_text"] = item.context_text
            proposal_scope_metadata["institution_mapping"] = mapping_metadata
        proposal_scope_metadata["normalization"] = transformation
        mapping_priority = 0
        if mapping_config:
            priority_match = re.search(
                r"(?:优先级|priority)\s*[:：=]?\s*(\d+)",
                str(mapping_config.get("source_priority_rule") or ""),
                re.IGNORECASE,
            )
            if priority_match:
                mapping_priority = min(int(priority_match.group(1)), 1000)
            priority_rule = str(
                mapping_config.get("source_priority_rule") or ""
            )
            if (
                "优先采用" in priority_rule
                and "审计后报表" in priority_rule
                and "审计后" in str(document.get("filename") or "")
            ):
                mapping_priority = max(mapping_priority, 90)
        effective_source_priority = body.source_priority or mapping_priority
        fingerprint_payload = {
            "document_sha256": document["sha256"],
            "binding_id": binding["binding_id"],
            "field_code": item.field_code,
            "raw_value": item.value,
            "value": candidate_value,
            "unit": candidate_unit,
            "mapping_code": (mapping_config or {}).get("mapping_code"),
            "locator": item.source_locator,
            "alias": item.matched_alias,
            "subject_key": body.subject_key,
            "period_key": body.period_key,
            "currency": body.currency,
            "consolidation_scope": body.consolidation_scope,
            "source_priority": effective_source_priority,
            "scope_metadata": proposal_scope_metadata,
        }
        fingerprint = hashlib.sha256(
            json.dumps(
                fingerprint_payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        persisted.append(
            repo.create_fact_proposal(
                project_id=project_id,
                source_document_id=document_id,
                standard_binding_id=str(binding["binding_id"]),
                proposal_fingerprint=fingerprint,
                field_code=item.field_code,
                candidate_value=candidate_value,
                unit=candidate_unit,
                matched_alias=item.matched_alias,
                confidence=item.confidence,
                source_locator=item.source_locator,
                source_text=source_text,
                created_by=user.id,
                subject_key=body.subject_key,
                period_key=body.period_key,
                currency=body.currency,
                consolidation_scope=body.consolidation_scope,
                source_priority=effective_source_priority,
                scope_metadata=proposal_scope_metadata,
            )
        )

    unmatched_required_mappings = []
    for mapping in required_mappings:
        target_code = str(mapping.get("target_field_code") or "")
        source_scope = str(mapping.get("source_sheet_or_section") or "")
        matched = any(
            proposal.get("status") in {"pending", "confirmed"}
            and proposal.get("field_code") == target_code
            and proposal.get("matched_alias") in (mapping.get("aliases") or [])
            and source_location_matches(
                proposal.get("source_locator") or {},
                mapping.get("source_location"),
            )
            and bool(mapping.get("source_type_match"))
            and (
                not source_scope
                or (
                    bool(
                        (proposal.get("source_locator") or {}).get("sheet")
                        or (proposal.get("source_locator") or {}).get("section")
                    )
                    and (
                        source_scope.casefold()
                        in str(
                            (proposal.get("source_locator") or {}).get("sheet")
                            or (proposal.get("source_locator") or {}).get("section")
                            or ""
                        ).casefold()
                        or str(
                            (proposal.get("source_locator") or {}).get("sheet")
                            or (proposal.get("source_locator") or {}).get("section")
                            or ""
                        ).casefold() in source_scope.casefold()
                    )
                )
            )
            for proposal in persisted
        )
        if not matched:
            unmatched_required_mappings.append(
                {
                    "mapping_code": mapping.get("mapping_code"),
                    "field_code": target_code,
                    "source_file_type": mapping.get("source_file_type"),
                    "source_sheet_or_section": source_scope,
                    "source_location": mapping.get("source_location"),
                    "sample_file_id": mapping.get("sample_file_id"),
                    "applicable_conditions": mapping.get("applicable_conditions"),
                    "source_type_match": mapping.get("source_type_match"),
                }
            )
    return {
        "document_id": document_id,
        "standard_binding_id": binding["binding_id"],
        "dictionary_count": len(dictionary),
        "proposal_count": len(persisted),
        "scope_suggestions": scope_suggestions,
        "unmatched_required_mappings": unmatched_required_mappings,
        "items": persisted,
        "confirmation_policy": (
            "proposals are persisted as pending; only professional confirmation "
            "creates a confirmed fact usable in report context"
        ),
    }


@router.get("/projects/{project_id}/fact-proposals")
async def list_project_fact_proposals(
    project_id: str,
    status: str | None = Query(default=None, pattern="^(pending|confirmed|rejected)$"),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    return {"items": repo.list_fact_proposals(project_id, status=status)}


@router.post("/fact-proposals/{proposal_id}/revise")
async def revise_document_fact_proposal(
    proposal_id: str,
    body: FactProposalRevisionWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    proposal = repo.get_fact_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="fact proposal not found")
    project_id = str(proposal["project_id"])
    _require_project_roles(
        repo, project_id, user, {"project_owner", "professional_reviewer"}
    )
    try:
        mapping_metadata = (
            (proposal.get("scope_metadata") or {}).get("institution_mapping") or {}
        )
        context_locator = mapping_metadata.get("context_locator")
        _validate_fact_source_provenance(
            repo,
            project_id=project_id,
            source_document_id=str(proposal["source_document_id"]),
            source_locator=dict(proposal["source_locator"]),
            additional_locators=(
                [context_locator] if isinstance(context_locator, dict) else []
            ),
        )
        revision_scope_metadata = dict(proposal.get("scope_metadata") or {})
        revision_scope_metadata.update(body.scope_metadata)
        revised = repo.revise_fact_proposal(
            proposal_id,
            candidate_value=body.candidate_value,
            subject_key=body.subject_key,
            period_key=body.period_key,
            unit=body.unit,
            currency=body.currency,
            consolidation_scope=body.consolidation_scope,
            source_priority=body.source_priority,
            scope_metadata=revision_scope_metadata,
            rationale=body.rationale,
            actor_user_id=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if revised is None:
        raise HTTPException(status_code=404, detail="fact proposal not found")
    return {
        "proposal": revised,
        "revisions": repo.list_fact_proposal_revisions(proposal_id),
    }


@router.post("/fact-proposals/{proposal_id}/review")
async def review_document_fact_proposal(
    proposal_id: str,
    body: FactProposalReview,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    proposal = repo.get_fact_proposal(proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="fact proposal not found")
    project_id = str(proposal["project_id"])
    _require_project_roles(
        repo, project_id, user, {"project_owner", "professional_reviewer"}
    )
    if body.decision == "confirmed":
        try:
            mapping_metadata = (
                (proposal.get("scope_metadata") or {}).get("institution_mapping") or {}
            )
            context_locator = mapping_metadata.get("context_locator")
            _validate_fact_source_provenance(
                repo,
                project_id=project_id,
                source_document_id=str(proposal["source_document_id"]),
                source_locator=dict(proposal["source_locator"]),
                additional_locators=(
                    [context_locator] if isinstance(context_locator, dict) else []
                ),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        reviewed = repo.review_fact_proposal(
            proposal_id,
            decision=body.decision,
            comment=body.comment,
            reviewed_by=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if reviewed is None:
        raise HTTPException(status_code=404, detail="fact proposal not found")
    return {
        "proposal": reviewed,
        "events": repo.list_fact_proposal_events(proposal_id),
        "revisions": repo.list_fact_proposal_revisions(proposal_id),
        "fact": (
            repo.get_fact_version(str(reviewed["fact_version_id"]))
            if reviewed.get("fact_version_id") else None
        ),
    }


@router.post("/facts/{fact_version_id}/review")
async def review_fact(
    fact_version_id: str,
    body: FactReview,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    fact = repo.get_fact_version(fact_version_id)
    if fact is None:
        raise HTTPException(status_code=404, detail="fact not found")
    _require_project_roles(
        repo, str(fact["project_id"]), user, {"project_owner", "professional_reviewer"}
    )
    current_ids = {
        row["fact_version_id"] for row in repo.list_current_facts(str(fact["project_id"]))
    }
    if fact_version_id not in current_ids:
        raise HTTPException(status_code=409, detail="only the current fact version can be reviewed")
    try:
        reviewed = repo.review_fact(
            fact_version_id=fact_version_id,
            decision=body.decision,
            comment=body.comment,
            reviewed_by=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"fact": reviewed}


@router.get("/standards/packages/{package_id}/source")
async def download_standard_workbook(
    package_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> FileResponse:
    package = _standard_package_or_404(_repo(server), package_id, user)
    try:
        path = source_path(package_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="source workbook not found") from exc
    with path.open("rb") as source:
        actual_hash = hashlib.file_digest(source, "sha256").hexdigest()
    if actual_hash != package["source_sha256"]:
        raise HTTPException(status_code=500, detail="source workbook integrity check failed")
    return FileResponse(
        path,
        filename=package["source_filename"],
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


class StandardItemReview(BaseModel):
    decision: str = Field(pattern="^(confirmed|rejected)$")
    comment: str = Field(default="", max_length=4000)

class ProjectStandardPackageBind(BaseModel):
    package_id: str = Field(min_length=1, max_length=128)


class ProjectStandardPackageRollback(BaseModel):
    binding_id: str = Field(min_length=1, max_length=128)


class StandardItemsReview(BaseModel):
    item_ids: list[str] = Field(min_length=1, max_length=200)
    decision: str = Field(pattern="^(confirmed|rejected)$")
    comment: str = Field(default="", max_length=4000)



def _validate_standard_workbook(filename: str, content: bytes) -> None:
    if Path(filename).suffix.lower() != ".xlsx":
        raise HTTPException(status_code=415, detail="institution workbook must be .xlsx")
    if not zipfile.is_zipfile(BytesIO(content)):
        raise HTTPException(status_code=415, detail="invalid Excel workbook container")
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            expanded_size = sum(item.file_size for item in entries)
            if len(entries) > 2000 or expanded_size > 100 * 1024 * 1024:
                raise HTTPException(
                    status_code=413, detail="workbook expands beyond the safety limit"
                )
            names = set(archive.namelist())
            if not {"[Content_Types].xml", "xl/workbook.xml"}.issubset(names):
                raise HTTPException(status_code=415, detail="invalid Excel workbook structure")
    except zipfile.BadZipFile as exc:
        raise HTTPException(status_code=415, detail="invalid Excel workbook container") from exc


def _standard_package_or_404(repo: AssetReviewRepo, package_id: str, user: User) -> dict[str, Any]:
    package = repo.get_standard_package(package_id)
    if package is None or (not user.is_admin and int(package["owner_user_id"]) != user.id):
        raise HTTPException(status_code=404, detail="standard package not found")
    return package


def _standard_item_or_404(repo: AssetReviewRepo, item_id: str, user: User) -> dict[str, Any]:
    item = repo.get_standard_item(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="standard item not found")
    package = repo.get_standard_package(str(item["package_id"]))
    if package is None or (not user.is_admin and int(package["owner_user_id"]) != user.id):
        # Keep the response identical for unknown and cross-owner item IDs.
        raise HTTPException(status_code=404, detail="standard item not found")
    return item


@router.post("/standards/packages/preview")
async def preview_standard_workbook(
    request: Request,
    filename_header: str = Header(..., alias="X-Asset-Review-Filename"),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    _ = user  # Enforce authenticated access even though preview does not persist user-owned data.
    max_bytes = _asset_review_max_upload_bytes(server)
    try:
        import_profile = WorkbookImportProfile.from_mapping(
            getattr(config, "asset_review_workbook", None)
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=500, detail="institution workbook import profile is invalid"
        ) from exc
    content = await _read_request_capped(request, min(max_bytes, import_profile.max_workbook_bytes))
    if not content:
        raise HTTPException(status_code=400, detail="uploaded workbook is empty")
    filename = Path(unquote(filename_header).replace(chr(92), "/")).name
    _validate_standard_workbook(filename, content)
    try:
        parsed = parse_standard_workbook(content, filename, profile=import_profile)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail="workbook parsing failed") from exc
    summary = parsed["summary"]
    return {
        "filename": filename,
        "source_sha256": summary["sha256"],
        "profile_sha256": summary["profile_sha256"],
        "summary": summary,
        "item_count": len(parsed["items"]),
        "preview_items": parsed["items"][:100],
    }


@router.post("/standards/packages/import", status_code=201)
async def import_standard_workbook(
    request: Request,
    filename_header: str = Header(..., alias="X-Asset-Review-Filename"),
    expected_profile_sha256: str | None = Header(
        default=None, alias="X-Asset-Review-Profile-SHA256"
    ),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    max_bytes = _asset_review_max_upload_bytes(server)
    try:
        import_profile = WorkbookImportProfile.from_mapping(
            getattr(config, "asset_review_workbook", None)
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=500, detail="institution workbook import profile is invalid"
        ) from exc
    content = await _read_request_capped(request, min(max_bytes, import_profile.max_workbook_bytes))
    if not content:
        raise HTTPException(status_code=400, detail="uploaded workbook is empty")
    filename = Path(unquote(filename_header).replace(chr(92), "/")).name
    _validate_standard_workbook(filename, content)
    try:
        parsed = parse_standard_workbook(
            content,
            filename,
            profile=import_profile,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail="workbook parsing failed") from exc

    if (
        expected_profile_sha256
        and expected_profile_sha256 != parsed["summary"]["profile_sha256"]
    ):
        raise HTTPException(
            status_code=409,
            detail="workbook import profile changed after preview; preview the workbook again",
        )

    import_fingerprint = hashlib.sha256(
        (
            parsed["summary"]["sha256"]
            + ":"
            + str(parsed["summary"]["profile_sha256"])
        ).encode("utf-8")
    ).hexdigest()
    existing = repo.get_standard_package_by_fingerprint(
        owner_user_id=user.id, import_fingerprint=import_fingerprint
    )
    if existing is not None:
        return {"package": existing, "duplicate": True}

    package_id = allocate_document_id()
    storage_key = write_source(package_id, content)
    try:
        package = repo.create_standard_package(
            package_id=package_id,
            owner_user_id=user.id,
            name=Path(filename).stem[:200],
            source_filename=filename,
            source_sha256=parsed["summary"]["sha256"],
            source_storage_key=storage_key,
            summary=parsed["summary"],
            items=parsed["items"],
            created_by=user.id,
            import_fingerprint=import_fingerprint,
        )
    except Exception:
        delete_document_files(package_id)
        raise
    duplicate = str(package.get("source_storage_key") or "") != storage_key
    if duplicate:
        delete_document_files(package_id)
    return {"package": package, "duplicate": duplicate}


@router.get("/standards/packages")
async def list_standard_packages(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    return _repo(server).list_standard_packages_page(
        user_id=user.id, is_admin=user.is_admin, limit=limit, offset=offset
    )


@router.get("/standards/packages/{package_id}")
async def get_standard_package(
    package_id: str,
    sheet_name: str | None = None,
    sheet_role: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    package = _standard_package_or_404(repo, package_id, user)
    total = repo.count_standard_package_items(
        package_id, sheet_name=sheet_name, sheet_role=sheet_role
    )
    items = repo.list_standard_package_items(
        package_id,
        sheet_name=sheet_name,
        sheet_role=sheet_role,
        limit=limit,
        offset=offset,
    )
    return {
        "package": package,
        "items": items,
        "total": total,
        "has_more": offset + len(items) < total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/standards/packages/{package_id}/compare")
async def compare_standard_packages(
    package_id: str,
    against_package_id: str = Query(..., min_length=1, max_length=128),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    base = _standard_package_or_404(repo, package_id, user)
    target = _standard_package_or_404(repo, against_package_id, user)
    if int(base["owner_user_id"]) != int(target["owner_user_id"]):
        raise HTTPException(status_code=404, detail="standard package not found")
    return repo.compare_standard_packages(package_id, against_package_id)


@router.get("/standards/packages/{package_id}/events")
async def list_standard_package_events(
    package_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _standard_package_or_404(repo, package_id, user)
    return {"items": repo.list_standard_package_events(package_id)}


@router.get("/standards/items/{item_id}/events")
async def list_standard_item_events(
    item_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _standard_item_or_404(repo, item_id, user)
    return {"items": repo.list_standard_item_events(item_id)}


@router.post("/standards/items/{item_id}/review")
async def review_standard_item(
    item_id: str,
    body: StandardItemReview,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _standard_item_or_404(repo, item_id, user)
    try:
        reviewed = repo.review_standard_item(
            item_id=item_id,
            decision=body.decision,
            comment=body.comment,
            reviewed_by=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if reviewed is None:
        raise HTTPException(status_code=404, detail="standard item not found")
    return {"item": reviewed}


@router.post("/standards/packages/{package_id}/review")
async def review_standard_items(
    package_id: str,
    body: StandardItemsReview,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _standard_package_or_404(repo, package_id, user)
    try:
        items = repo.review_standard_items(
            package_id=package_id,
            item_ids=body.item_ids,
            decision=body.decision,
            comment=body.comment,
            reviewed_by=user.id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="standard package or item not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"items": items, "reviewed_count": len(items)}


@router.post("/standards/packages/{package_id}/activate")
async def activate_standard_package(
    package_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _standard_package_or_404(repo, package_id, user)
    try:
        package = repo.activate_standard_package(package_id, activated_by=user.id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if package is None:
        raise HTTPException(status_code=404, detail="standard package not found")
    return {"package": package}


def _report_template_or_404(repo: AssetReviewRepo, template_id: str, user: User) -> dict[str, Any]:
    template = repo.get_report_template(template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="report template not found")
    _project_or_404(repo, str(template["project_id"]), user)
    return template


@router.post("/projects/{project_id}/templates", status_code=201)
async def register_report_template(
    project_id: str,
    body: ReportTemplateCreate,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_roles(repo, project_id, user, {"project_owner", "preparer"})
    document = repo.get_document(body.source_document_id)
    if document is None or str(document["project_id"]) != project_id:
        raise HTTPException(status_code=404, detail="template source document not found")
    if not str(document["filename"]).casefold().endswith(".docx"):
        raise HTTPException(status_code=415, detail="report template source must be DOCX")
    try:
        content = read_source(body.source_document_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="template source file not found") from exc
    actual_hash = hashlib.sha256(content).hexdigest()
    if actual_hash != document["sha256"]:
        raise HTTPException(status_code=500, detail="template source integrity check failed")
    try:
        inspected = inspect_docx_template(content)
        template = repo.create_report_template(
            project_id=project_id,
            source_document_id=body.source_document_id,
            template_code=body.template_code.strip(),
            name=body.name.strip(),
            business_type=body.business_type.strip(),
            report_type=body.report_type.strip(),
            source_sha256=actual_hash,
            structure=inspected["structure"],
            variables=inspected["variables"],
            created_by=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail="DOCX template inspection failed") from exc
    return {"template": template}


@router.get("/projects/{project_id}/templates")
async def list_report_templates(
    project_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    return {"items": repo.list_report_templates(project_id)}


@router.get("/templates/{template_id}")
async def get_report_template(
    template_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    template = _report_template_or_404(repo, template_id, user)
    project = _project_or_404(repo, str(template["project_id"]), user)
    packages = repo.list_standard_packages(user_id=int(project["owner_user_id"]))
    active = next(
        (item for item in packages if item["package_id"] == template.get("standard_package_id")),
        None,
    )
    if active is None:
        active = next((item for item in packages if item["status"] == "active"), None)
    dictionary_items = (
        repo.list_standard_package_items(str(active["package_id"]), sheet_role="dictionary")
        if active
        else []
    )
    try:
        import_profile = WorkbookImportProfile.from_mapping(
            getattr(getattr(server.services, "config", None), "asset_review_workbook", None)
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=500, detail="institution workbook import profile is invalid"
        ) from exc
    suggestions = suggest_variable_mappings(
        [item["variable_name"] for item in template["variables"]],
        [item for item in dictionary_items if item["review_state"] == "confirmed"],
        field_code_columns=import_profile.field_code_columns,
        field_name_columns=import_profile.field_name_columns,
    )
    return {"template": template, "mapping_suggestions": suggestions}


@router.get("/templates/{template_id}/events")
async def list_report_template_events(
    template_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _report_template_or_404(repo, template_id, user)
    return {"items": repo.list_report_template_events(template_id)}


@router.post("/templates/{template_id}/variables/{variable_name}/mapping")
async def map_report_template_variable(
    template_id: str,
    variable_name: str,
    body: TemplateVariableMapping,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    template = _report_template_or_404(repo, template_id, user)
    _require_project_roles(
        repo, str(template["project_id"]), user, {"project_owner", "preparer"}
    )
    if body.mapping_status == "ignored" and not body.comment.strip():
        raise HTTPException(
            status_code=422, detail="ignoring a template variable requires a reason"
        )
    try:
        variable = repo.map_report_template_variable(
            template_id=template_id,
            variable_name=variable_name,
            mapping_status=body.mapping_status,
            field_code=body.field_code,
            comment=body.comment.strip(),
            reviewed_by=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if variable is None:
        raise HTTPException(status_code=404, detail="template variable not found")
    return {"variable": variable}


@router.post("/templates/{template_id}/publish")
async def publish_report_template(
    template_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    template = _report_template_or_404(repo, template_id, user)
    _require_project_roles(
        repo, str(template["project_id"]), user, {"project_owner", "preparer"}
    )
    try:
        template = repo.publish_report_template(template_id=template_id, published_by=user.id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if template is None:
        raise HTTPException(status_code=404, detail="report template not found")
    return {"template": template}


@router.get("/templates/{template_id}/source")
async def download_report_template_source(
    template_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> FileResponse:
    repo = _repo(server)
    template = _report_template_or_404(repo, template_id, user)
    document = repo.get_document(str(template["source_document_id"]))
    if document is None:
        raise HTTPException(status_code=404, detail="template source document not found")
    try:
        path = source_path(str(template["source_document_id"]))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="template source file not found") from exc
    with path.open("rb") as source:
        actual_hash = hashlib.file_digest(source, "sha256").hexdigest()
    if actual_hash != template["source_sha256"]:
        raise HTTPException(status_code=500, detail="template source integrity check failed")
    return FileResponse(
        path,
        filename=document["filename"],
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


@router.post("/templates/{template_id}/test")
async def test_report_template_render(
    template_id: str,
    body: TemplateRenderTest,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    template = _report_template_or_404(repo, template_id, user)
    if len(body.field_values) > 5000:
        raise HTTPException(status_code=413, detail="too many test field values")
    if any(len(str(key)) > 128 for key in body.field_values):
        raise HTTPException(status_code=422, detail="test field code is too long")
    if any(len(str(value)) > 100_000 for value in body.field_values.values()):
        raise HTTPException(status_code=413, detail="test field value is too large")
    variables = template["variables"]
    pending = [item["variable_name"] for item in variables if item["mapping_status"] == "pending"]
    if pending:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "all variables must be mapped or explicitly ignored before testing",
                "pending_variables": pending,
            },
        )
    document = repo.get_document(str(template["source_document_id"]))
    if document is None:
        raise HTTPException(status_code=404, detail="template source document not found")
    try:
        content = read_source(str(template["source_document_id"]))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="template source file not found") from exc
    if hashlib.sha256(content).hexdigest() != template["source_sha256"]:
        raise HTTPException(status_code=500, detail="template source integrity check failed")
    variable_mapping: dict[str, str] = {}
    field_values = dict(body.field_values)
    for item in variables:
        if item["mapping_status"] == "mapped":
            variable_mapping[str(item["variable_name"])] = str(item["field_code"])
        else:
            variable_mapping[str(item["variable_name"])] = "__ASSET_REVIEW_IGNORED__"
    if any(item["mapping_status"] == "ignored" for item in variables):
        field_values["__ASSET_REVIEW_IGNORED__"] = ""
    unresolved = unresolved_docx_variables(content, variable_mapping, field_values)
    if unresolved:
        return {
            "test_passed": False,
            "unresolved_variables": unresolved,
            "message": "缺少测试值或映射字段值；本次未生成可发布报告",
        }
    try:
        rendered = render_docx_template(content, field_values, variable_mapping)
    except Exception as exc:
        raise HTTPException(status_code=422, detail="DOCX test rendering failed") from exc
    return {
        "test_passed": True,
        "unresolved_variables": [],
        "rendered_size": len(rendered),
        "rendered_sha256": hashlib.sha256(rendered).hexdigest(),
        "message": "模板变量均已解析，DOCX 试渲染成功；测试值未写入项目事实或正式报告",
    }


@router.post("/templates/{template_id}/test/preview")
async def download_report_template_preview(
    template_id: str,
    body: TemplateRenderTest,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> StreamingResponse:
    """Return a non-persistent DOCX preview after the normal template test passes."""
    repo = _repo(server)
    template = _report_template_or_404(repo, template_id, user)
    initial_mapping_signature = [
        (
            str(item["variable_name"]),
            str(item["mapping_status"]),
            str(item.get("field_code") or ""),
        )
        for item in template["variables"]
    ]
    test_result = await test_report_template_render(
        template_id, body, server=server, user=user
    )
    if not test_result["test_passed"]:
        raise HTTPException(status_code=409, detail=test_result)

    # Re-read the template after preflight so a concurrent mapping edit cannot
    # cause the downloaded preview to use stale variable decisions.
    template = _report_template_or_404(repo, template_id, user)
    current_mapping_signature = [
        (
            str(item["variable_name"]),
            str(item["mapping_status"]),
            str(item.get("field_code") or ""),
        )
        for item in template["variables"]
    ]
    if current_mapping_signature != initial_mapping_signature:
        raise HTTPException(
            status_code=409,
            detail="template mappings changed; run the test again",
        )
    document = repo.get_document(str(template["source_document_id"]))
    if document is None:
        raise HTTPException(status_code=404, detail="template source document not found")
    try:
        content = read_source(str(template["source_document_id"]))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="template source file not found") from exc
    if hashlib.sha256(content).hexdigest() != template["source_sha256"]:
        raise HTTPException(status_code=500, detail="template source integrity check failed")

    variables = template["variables"]
    if any(item["mapping_status"] == "pending" for item in variables):
        raise HTTPException(status_code=409, detail="template mappings changed; run the test again")
    variable_mapping = {
        str(item["variable_name"]): (
            str(item["field_code"])
            if item["mapping_status"] == "mapped"
            else "__ASSET_REVIEW_IGNORED__"
        )
        for item in variables
    }
    field_values = dict(body.field_values)
    if any(item["mapping_status"] == "ignored" for item in variables):
        field_values["__ASSET_REVIEW_IGNORED__"] = ""
    unresolved = unresolved_docx_variables(content, variable_mapping, field_values)
    if unresolved:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "template mappings changed; run the test again",
                "unresolved_variables": unresolved,
            },
        )
    try:
        rendered = render_docx_template(content, field_values, variable_mapping)
    except Exception as exc:
        raise HTTPException(status_code=422, detail="DOCX preview rendering failed") from exc
    return StreamingResponse(
        BytesIO(rendered),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": 'attachment; filename="template-preview.docx"'},
    )


@router.post("/projects/{project_id}/workflow-runs", status_code=201)
async def create_project_workflow_run(
    project_id: str,
    body: WorkflowRunCreate,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_roles(repo, project_id, user, {"project_owner", "preparer"})
    if body.report_id:
        report = repo.get_report(body.report_id)
        if report is None or str(report["project_id"]) != project_id:
            raise HTTPException(status_code=404, detail="report not found")
    try:
        run = repo.create_workflow_run(
            workflow_config=body.workflow_config,
            input_data=body.input_data,
            created_by=user.id,
            project_id=project_id,
            report_id=body.report_id,
            idempotency_key=body.idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"run": run}


@router.get("/projects/{project_id}/workflow-runs")
async def list_project_workflow_runs(
    project_id: str,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if status is not None and status not in {"queued", "running", "succeeded", "failed", "cancelled"}:
        raise HTTPException(status_code=422, detail="unsupported workflow run status")
    if limit < 1 or limit > 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    if offset < 0:
        raise HTTPException(status_code=422, detail="offset cannot be negative")
    rows = repo.list_workflow_run_summaries(
        project_id=project_id, status=status, limit=limit + 1, offset=offset
    )
    return {
        "items": rows[:limit],
        "has_more": len(rows) > limit,
        "limit": limit,
        "offset": offset,
    }


@router.get("/workflow-runs/{run_id}")
async def get_workflow_run_detail(
    run_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    run = repo.get_workflow_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="workflow run not found")
    if run.get("project_id"):
        _project_or_404(repo, str(run["project_id"]), user)
    elif not user.is_admin and int(run["created_by"]) != user.id:
        raise HTTPException(status_code=404, detail="workflow run not found")
    return {"run": run}


@router.get("/workflow-runs/{run_id}/side-effects")
async def list_workflow_run_side_effects(
    run_id: str,
    node_execution_id: str | None = None,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return a permission-scoped side-effect ledger and read-only assessment."""
    repo = _repo(server)
    run = repo.get_workflow_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="workflow run not found")
    if run.get("project_id"):
        _project_or_404(repo, str(run["project_id"]), user)
    elif not user.is_admin and int(run["created_by"]) != user.id:
        raise HTTPException(status_code=404, detail="workflow run not found")
    if node_execution_id is not None and not any(
        str(node.get("node_execution_id")) == node_execution_id
        for node in run.get("nodes", [])
    ):
        raise HTTPException(status_code=404, detail="workflow node not found")
    from octop.infra.asset_review.side_effect_reconciliation import (
        assess_side_effect_reconciliation,
    )

    effects = repo.list_workflow_side_effects(
        run_id=run_id, node_execution_id=node_execution_id
    )
    assessment = assess_side_effect_reconciliation(effects)
    # Event metadata is retained in the ledger for audit, but this endpoint
    # exposes only the normalized event type/actor/time and bounded metadata.
    safe_effects = [
        {
            **{
                key: value
                for key, value in effect.items()
                if key
                not in {
                    "events",
                    "provider_idempotency_key",
                    "request_sha256",
                    "response_sha256",
                }
            },
            "events": [
                {
                    "event_id": event["event_id"],
                    "event_type": event["event_type"],
                    "actor": event["actor"],
                    "created_at": event["created_at"],
                }
                for event in effect.get("events", [])
            ],
        }
        for effect in effects
    ]
    return {"items": safe_effects, "reconciliation": assessment}


@router.get("/workflow-runs/{run_id}/recovery-analysis")
async def analyze_workflow_run_recovery(
    run_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return a permission-scoped, read-only recovery impact assessment."""
    repo = _repo(server)
    run = repo.get_workflow_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="workflow run not found")
    if run.get("project_id"):
        _project_or_404(repo, str(run["project_id"]), user)
    elif not user.is_admin and int(run["created_by"]) != user.id:
        raise HTTPException(status_code=404, detail="workflow run not found")
    try:
        analysis = analyze_workflow_recovery(run)
    except (TypeError, ValueError) as exc:
        # Persisted workflow definitions can predate current validation rules.
        # Do not expose raw config, node outputs, or event payloads on this API.
        raise HTTPException(
            status_code=409,
            detail="workflow recovery analysis is unavailable for inconsistent persisted state",
        ) from exc
    return {"analysis": analysis}


@router.post("/workflow-runs/{run_id}/recovery-approvals")
async def request_workflow_recovery_approval(
    run_id: str,
    payload: WorkflowRecoveryApprovalRequest,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Create an auditable operator-review request; never requeues the workflow."""
    repo = _repo(server)
    run = repo.get_workflow_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="workflow run not found")
    if run.get("project_id"):
        project = _project_or_404(repo, str(run["project_id"]), user)
        if not user.is_admin and user.id not in {
            int(run["created_by"]), int(project["owner_user_id"])
        }:
            raise HTTPException(status_code=404, detail="workflow run not found")
    elif not user.is_admin and int(run["created_by"]) != user.id:
        raise HTTPException(status_code=404, detail="workflow run not found")
    try:
        analysis = analyze_workflow_recovery(run)
        if analysis["run_status"] != "failed" or not analysis["failed_node_ids"]:
            raise ValueError("recovery review requires a failed workflow with failed nodes")
        approval = repo.create_workflow_recovery_approval(
            run_id=run_id,
            requested_by=user.id,
            rationale=payload.rationale,
            analysis=analysis,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"approval": approval, "replay_enqueued": False}


@router.get("/workflow-runs/{run_id}/recovery-approvals")
async def list_workflow_recovery_approvals(
    run_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    run = repo.get_workflow_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="workflow run not found")
    can_request = user.is_admin or int(run["created_by"]) == user.id
    can_decide_for_project = user.is_admin
    if run.get("project_id"):
        project = _project_or_404(repo, str(run["project_id"]), user)
        member = repo.get_project_member(str(run["project_id"]), user.id)
        is_owner = user.id == int(project["owner_user_id"])
        can_request = can_request or is_owner
        can_decide_for_project = (
            user.is_admin
            or is_owner
            or (
                member is not None
                and member["role"] in {"professional_reviewer", "independent_reviewer"}
            )
        )
    elif not user.is_admin and int(run["created_by"]) != user.id:
        raise HTTPException(status_code=404, detail="workflow run not found")
    items = repo.list_workflow_recovery_approvals(run_id=run_id)
    for item in items:
        item["can_decide"] = (
            can_decide_for_project and int(item["requested_by"]) != user.id
        )
    return {"items": items, "can_request": can_request}


@router.post("/recovery-approvals/{approval_id}/decision")
async def decide_workflow_recovery_approval(
    approval_id: str,
    payload: WorkflowRecoveryApprovalDecision,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Record an independent decision; an approval is not a replay command."""
    repo = _repo(server)
    approval = repo.get_workflow_recovery_approval(approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="recovery approval not found")
    run = repo.get_workflow_run(str(approval["run_id"]))
    if run is None:
        raise HTTPException(status_code=404, detail="recovery approval not found")
    if run.get("project_id"):
        project = _project_or_404(repo, str(run["project_id"]), user)
        member = repo.get_project_member(str(run["project_id"]), user.id)
        can_decide = (
            user.is_admin
            or user.id == int(project["owner_user_id"])
            or (
                member is not None
                and member["role"] in {"professional_reviewer", "independent_reviewer"}
            )
        )
    else:
        can_decide = user.is_admin
    if not can_decide or int(approval["requested_by"]) == user.id:
        raise HTTPException(status_code=404, detail="recovery approval not found")
    try:
        current_analysis = analyze_workflow_recovery(run)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=409,
            detail="workflow recovery analysis is no longer valid",
        ) from exc
    if (
        current_analysis["run_status"] != "failed"
        or current_analysis != approval["analysis"]
    ):
        raise HTTPException(
            status_code=409,
            detail="workflow state changed after the recovery request; submit a new review",
        )
    try:
        decided = repo.decide_workflow_recovery_approval(
            approval_id=approval_id,
            actor_user_id=user.id,
            decision=payload.decision,
            comment=payload.comment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"approval": decided, "replay_enqueued": False}


@router.post("/workflow-runs/{run_id}/retry")
async def retry_workflow_run(
    run_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Request a guarded manual retry; only project owners/creators may do so."""
    repo = _repo(server)
    run = repo.get_workflow_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="workflow run not found")
    if run.get("project_id"):
        project = _project_or_404(repo, str(run["project_id"]), user)
        if not user.is_admin and user.id not in {
            int(run["created_by"]), int(project["owner_user_id"])
        }:
            raise HTTPException(status_code=404, detail="workflow run not found")
    elif not user.is_admin and int(run["created_by"]) != user.id:
        raise HTTPException(status_code=404, detail="workflow run not found")
    try:
        retried = repo.retry_failed_single_node_workflow_run(
            run_id=run_id, actor_user_id=user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"run": retried}


@router.post("/workflow-runs/{run_id}/cancel")
async def cancel_workflow_run(
    run_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    run = repo.get_workflow_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="workflow run not found")
    if run.get("project_id"):
        project = _project_or_404(repo, str(run["project_id"]), user)
        if not user.is_admin and user.id not in {int(run["created_by"]), int(project["owner_user_id"])}:
            raise HTTPException(status_code=404, detail="workflow run not found")
    elif not user.is_admin and int(run["created_by"]) != user.id:
        raise HTTPException(status_code=404, detail="workflow run not found")
    try:
        return {"run": repo.cancel_workflow_run(run_id=run_id, actor_user_id=user.id)}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/projects/{project_id}/model-invocations")
async def list_project_model_invocations(
    project_id: str,
    report_id: str | None = None,
    workflow_run_id: str | None = None,
    node_execution_id: str | None = None,
    status: str | None = None,
    pricing_status: str | None = None,
    model_ref: str | None = None,
    created_after: int | None = None,
    created_before: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """List privacy-preserving, paginated model invocation details."""
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if report_id:
        report = repo.get_report(report_id)
        if report is None or str(report.get("project_id")) != project_id:
            raise HTTPException(status_code=404, detail="report not found")
    try:
        return repo.list_model_invocation_details(
            project_id=project_id,
            report_id=report_id,
            workflow_run_id=workflow_run_id,
            node_execution_id=node_execution_id,
            status=status,
            pricing_status=pricing_status,
            model_ref=model_ref,
            created_after=created_after,
            created_before=created_before,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/model-invocation-summary")
async def list_project_model_invocation_summary(
    project_id: str,
    report_id: str | None = None,
    created_after: int | None = None,
    created_before: int | None = None,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return aggregated model telemetry for authorized project members."""
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if report_id:
        report = repo.get_report(report_id)
        if report is None or str(report.get("project_id")) != project_id:
            raise HTTPException(status_code=404, detail="report not found")
    try:
        summary = repo.summarize_model_invocations(
            project_id=project_id,
            report_id=report_id,
            created_after=created_after,
            created_before=created_before,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"summary": summary}


@router.get("/projects/{project_id}/billing-mapping-profiles")
async def list_project_billing_mapping_profiles(
    project_id: str,
    include_disabled: bool = False,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if include_disabled:
        _require_project_manager(repo, project_id, user)
    return {"items": repo.list_billing_mapping_profiles(
        project_id=project_id, include_disabled=include_disabled
    )}


@router.post("/projects/{project_id}/billing-mapping-profiles", status_code=201)
async def save_project_billing_mapping_profile(
    project_id: str,
    body: BillingMappingWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    if body.enabled:
        raise HTTPException(
            status_code=422,
            detail="new mapping versions must be validated and published through the publish endpoint",
        )
    try:
        profile = repo.save_billing_mapping_profile(
            project_id=project_id,
            actor_user_id=user.id,
            provider_key=body.provider_key,
            mapping_version=body.mapping_version,
            field_map=body.field_map,
            model_provider_name=body.model_provider_name,
            enabled=False,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="project not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"mapping": profile}


@router.post("/projects/{project_id}/billing-mapping-profiles/{mapping_id}/validate")
async def validate_project_billing_mapping_profile(
    project_id: str,
    mapping_id: str,
    request: Request,
    filename: str = Query(min_length=1, max_length=255),
    sheet_name: str | None = Query(default=None, max_length=128),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Validate every row in a provider file without creating an import batch."""
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    if repo.get_billing_mapping_profile(project_id=project_id, mapping_id=mapping_id) is None:
        raise HTTPException(status_code=404, detail="billing mapping profile not found")
    payload_limit = _asset_review_max_upload_bytes(server)
    content = await _read_billing_request_body(request, max_bytes=payload_limit)
    if len(content) > payload_limit:
        raise HTTPException(status_code=413, detail="billing file exceeds upload size limit")
    try:
        records = parse_billing_file(
            content, filename=filename, sheet_name=sheet_name, max_rows=10000,
            max_file_bytes=payload_limit,
        )
        return {"validation": repo.validate_billing_mapping_profile(
            project_id=project_id, mapping_id=mapping_id, actor_user_id=user.id,
            source_filename=Path(filename).name,
            source_sha256=hashlib.sha256(content).hexdigest(), records=records,
        )}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="billing mapping profile not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-mapping-profiles/{mapping_id}/validations")
async def list_project_billing_mapping_validations(
    project_id: str,
    mapping_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if repo.get_billing_mapping_profile(project_id=project_id, mapping_id=mapping_id) is None:
        raise HTTPException(status_code=404, detail="billing mapping profile not found")
    return repo.list_billing_mapping_validations(
        project_id=project_id, mapping_id=mapping_id, limit=limit, offset=offset
    )


@router.post("/projects/{project_id}/billing-mapping-profiles/{mapping_id}/publish")
async def publish_project_billing_mapping_profile(
    project_id: str,
    mapping_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        return {"mapping": repo.publish_billing_mapping_profile(
            project_id=project_id, mapping_id=mapping_id, actor_user_id=user.id,
        )}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="billing mapping profile not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/projects/{project_id}/billing-mapping-profiles/{mapping_id}/disable")
async def disable_project_billing_mapping_profile(
    project_id: str,
    mapping_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        return {"mapping": repo.disable_billing_mapping_profile(
            project_id=project_id, mapping_id=mapping_id, actor_user_id=user.id,
        )}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="billing mapping profile not found") from exc


@router.get("/projects/{project_id}/billing-mapping-profiles/{mapping_id}/events")
async def list_project_billing_mapping_profile_events(
    project_id: str,
    mapping_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if repo.get_billing_mapping_profile(project_id=project_id, mapping_id=mapping_id) is None:
        raise HTTPException(status_code=404, detail="billing mapping profile not found")
    return repo.list_billing_mapping_profile_events(
        project_id=project_id, mapping_id=mapping_id, limit=limit, offset=offset
    )


@router.post("/projects/{project_id}/billing-import-batches", status_code=201)
async def create_project_billing_import_batch(
    project_id: str,
    body: BillingImportBatchWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        batch = repo.create_billing_import_batch(
            project_id=project_id,
            mapping_id=body.mapping_id,
            created_by=user.id,
            items=[item.model_dump() for item in body.items],
        )
        return {"batch": batch}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="project or enabled billing mapping not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-import-batches")
async def list_project_billing_import_batches(
    project_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    try:
        return repo.list_billing_import_batches(project_id=project_id, limit=limit, offset=offset)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/projects/{project_id}/billing-import-batches/{batch_id}/items/{batch_item_id}/retry")
async def retry_project_billing_import_batch_item(
    project_id: str,
    batch_id: str,
    batch_item_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        return {"batch": repo.retry_billing_import_batch_item(
            project_id=project_id, batch_id=batch_id, batch_item_id=batch_item_id,
        )}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/projects/{project_id}/billing-import-batches/recover-stale")
async def recover_stale_project_billing_import_batch_items(
    project_id: str,
    stale_after_seconds: int = Query(default=900, ge=60, le=86400),
    batch_id: str | None = Query(default=None, max_length=64),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        return repo.recover_stale_billing_import_batch_items(
            project_id=project_id,
            stale_before=int(time.time()) - stale_after_seconds,
            batch_id=batch_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-import-batches/{batch_id}")
async def get_project_billing_import_batch(
    project_id: str,
    batch_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    batch = repo.get_billing_import_batch(project_id=project_id, batch_id=batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="billing import batch not found")
    return {"batch": batch}


@router.get("/projects/{project_id}/billing-imports")
async def list_project_billing_imports(
    project_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    try:
        return repo.list_billing_imports(
            project_id=project_id, limit=limit, offset=offset
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/projects/{project_id}/billing-imports", status_code=201)
async def create_project_billing_import(
    project_id: str,
    body: BillingImportWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        import hashlib
        canonical_payload = json.dumps(
            body.records, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        payload_limit = _asset_review_max_upload_bytes(server)
        if len(canonical_payload) > payload_limit:
            raise HTTPException(status_code=413, detail="billing import payload exceeds size limit")
        payload_digest = hashlib.sha256(canonical_payload).hexdigest()
        return {"import": repo.create_billing_import(
            project_id=project_id,
            mapping_id=body.mapping_id,
            imported_by=user.id,
            source_filename=body.source_filename,
            source_sha256=payload_digest,
            records=body.records,
        )}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="billing mapping profile not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/projects/{project_id}/billing-imports/file/worksheets")
async def inspect_project_billing_workbook(
    project_id: str,
    request: Request,
    filename: str = Query(min_length=1, max_length=255),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return available non-empty XLSX worksheets without staging an import."""
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    if Path(filename).suffix.casefold() != ".xlsx":
        raise HTTPException(status_code=422, detail="worksheet inspection requires an XLSX file")
    payload_limit = _asset_review_max_upload_bytes(server)
    content = await _read_billing_request_body(request, max_bytes=payload_limit)
    if len(content) > payload_limit:
        raise HTTPException(status_code=413, detail="billing file exceeds upload size limit")
    try:
        return inspect_billing_workbook(content, max_file_bytes=payload_limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/projects/{project_id}/billing-imports/file", status_code=201)
async def create_project_billing_file_import(
    project_id: str,
    request: Request,
    mapping_id: str = Query(min_length=1, max_length=64),
    filename: str = Query(min_length=1, max_length=255),
    sheet_name: str | None = Query(default=None, max_length=128),
    batch_id: str | None = Query(default=None, max_length=64),
    batch_item_id: str | None = Query(default=None, max_length=64),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Stage a billing file and optionally persist its batch-item lifecycle."""
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    if bool(batch_id) != bool(batch_item_id):
        raise HTTPException(status_code=422, detail="batch_id and batch_item_id must be supplied together")
    batch_item = None
    if batch_id and batch_item_id:
        batch_item = repo.get_billing_import_batch_item(
            project_id=project_id, batch_id=batch_id, batch_item_id=batch_item_id,
        )
        if batch_item is None:
            raise HTTPException(status_code=404, detail="billing import batch item not found")
        batch = repo.get_billing_import_batch(project_id=project_id, batch_id=batch_id)
        if batch is None or str(batch["mapping_id"]) != mapping_id:
            raise HTTPException(status_code=422, detail="batch mapping does not match the requested mapping")
        if str(batch_item["source_filename"]) != Path(filename).name:
            raise HTTPException(status_code=422, detail="filename does not match the batch item")
        if str(batch_item["source_sheet_name"] or "") != str(sheet_name or ""):
            raise HTTPException(status_code=422, detail="worksheet does not match the batch item")
        if batch_item["status"] in {"succeeded", "failed"}:
            raise HTTPException(status_code=409, detail="batch item has already completed")
        if batch_item["status"] == "processing":
            raise HTTPException(status_code=409, detail="batch item is already being processed")
        try:
            repo.update_billing_import_batch_item(
                project_id=project_id, batch_id=batch_id, batch_item_id=batch_item_id,
                status="processing", error_message="",
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    digest = ""
    try:
        payload_limit = _asset_review_max_upload_bytes(server)
        content = await _read_billing_request_body(request, max_bytes=payload_limit)
        digest = hashlib.sha256(content).hexdigest()
        if len(content) > payload_limit:
            raise HTTPException(status_code=413, detail="billing file exceeds upload size limit")
        records = parse_billing_file(
            content, filename=filename, sheet_name=sheet_name, max_rows=10000,
            max_file_bytes=payload_limit,
        )
        imported = repo.create_billing_import(
            project_id=project_id,
            mapping_id=mapping_id,
            imported_by=user.id,
            source_filename=Path(filename).name,
            source_sha256=digest,
            source_sheet_name=sheet_name or "",
            records=records,
        )
        if batch_id and batch_item_id:
            repo.update_billing_import_batch_item(
                project_id=project_id, batch_id=batch_id, batch_item_id=batch_item_id,
                status="succeeded", source_sha256=digest, import_id=imported["import_id"],
                parsed_record_count=len(records), error_message="",
            )
        return {"import": imported, "parsed_record_count": len(records)}
    except HTTPException as exc:
        if batch_id and batch_item_id:
            repo.update_billing_import_batch_item(
                project_id=project_id, batch_id=batch_id, batch_item_id=batch_item_id,
                status="failed", source_sha256=digest or None, error_message=str(exc.detail),
            )
        raise
    except LookupError as exc:
        if batch_id and batch_item_id:
            repo.update_billing_import_batch_item(
                project_id=project_id, batch_id=batch_id, batch_item_id=batch_item_id,
                status="failed", source_sha256=digest or None, error_message=str(exc),
            )
        raise HTTPException(status_code=404, detail="billing mapping profile not found") from exc
    except ValueError as exc:
        if batch_id and batch_item_id:
            repo.update_billing_import_batch_item(
                project_id=project_id, batch_id=batch_id, batch_item_id=batch_item_id,
                status="failed", source_sha256=digest or None, error_message=str(exc),
            )
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        if batch_id and batch_item_id:
            repo.update_billing_import_batch_item(
                project_id=project_id, batch_id=batch_id, batch_item_id=batch_item_id,
                status="failed", source_sha256=digest or None,
                error_message="unexpected server-side file import failure",
            )
        raise


@router.post("/projects/{project_id}/billing-imports/file/preview")
async def preview_project_billing_file_mapping(
    project_id: str,
    request: Request,
    mapping_id: str = Query(min_length=1, max_length=64),
    filename: str = Query(min_length=1, max_length=255),
    sheet_name: str | None = Query(default=None, max_length=128),
    sample_limit: int = Query(default=10, ge=1, le=50),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Preview a file through a saved mapping without creating an import."""
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    profile = repo.get_billing_mapping_profile(project_id=project_id, mapping_id=mapping_id)
    if profile is None or not profile.get("enabled"):
        raise HTTPException(status_code=404, detail="enabled billing mapping profile not found")
    payload_limit = _asset_review_max_upload_bytes(server)
    content = await _read_billing_request_body(request, max_bytes=payload_limit)
    if len(content) > payload_limit:
        raise HTTPException(status_code=413, detail="billing file exceeds upload size limit")
    try:
        records = parse_billing_file(
            content, filename=filename, sheet_name=sheet_name, max_rows=10000,
            max_file_bytes=payload_limit,
        )
        field_map = profile.get("mapping", {}).get("field_map", {})
        required_fields = {
            "external_record_key", "model_ref", "operation",
            "occurred_at", "currency", "amount",
        }
        mapped_fields = set(field_map)
        missing_mapping_fields = sorted(required_fields - mapped_fields)
        samples = []
        for index, record in enumerate(records[:sample_limit]):
            normalized = {
                key: repo._billing_mapping_value(record, source_path)
                for key, source_path in field_map.items()
            }
            missing_values = sorted(
                key for key in required_fields & mapped_fields
                if normalized.get(key) in (None, "")
            )
            samples.append({
                "record_index": index,
                "normalized": normalized,
                "missing_values": missing_values,
            })
        return {
            "mapping_id": mapping_id,
            "mapping_version": profile["mapping_version"],
            "provider_key": profile["provider_key"],
            "total_record_count": len(records),
            "sample_count": len(samples),
            "missing_mapping_fields": missing_mapping_fields,
            "samples": samples,
            "persisted": False,
        }
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-imports/{import_id}/lines")
async def list_project_billing_import_lines(
    project_id: str,
    import_id: str,
    match_status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if repo.get_billing_import(project_id=project_id, import_id=import_id) is None:
        raise HTTPException(status_code=404, detail="billing import not found")
    try:
        return repo.list_billing_import_lines(
            project_id=project_id,
            import_id=import_id,
            match_status=match_status,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc



@router.get("/projects/{project_id}/billing-imports/{import_id}/export")
async def export_project_billing_import(
    project_id: str,
    import_id: str,
    export_type: str = Query(default="reconciliation", pattern="^(raw|normalized|reconciliation)$"),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> StreamingResponse:
    """Export one project-scoped billing import as a spreadsheet-safe CSV."""
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    imported = repo.get_billing_import(project_id=project_id, import_id=import_id)
    if imported is None:
        raise HTTPException(status_code=404, detail="billing import not found")
    config = getattr(server.services, "config", None)
    configured_limit = getattr(config, "max_billing_export_rows", None)
    if not isinstance(configured_limit, int) or configured_limit <= 0:
        try:
            configured_limit = int(os.getenv("OCTOP_ASSET_REVIEW_MAX_BILLING_EXPORT_ROWS", "10000"))
        except ValueError:
            configured_limit = 10000
    max_rows = configured_limit if configured_limit > 0 else 10000
    total_rows = int(imported.get("record_count") or 0)
    if total_rows > max_rows:
        raise HTTPException(
            status_code=413,
            detail=f"billing export exceeds configured row limit ({max_rows})",
        )
    fields = {
        "raw": ["record_index", "external_record_key", "raw_record"],
        "normalized": [
            "record_index", "external_record_key", "provider_request_id", "model_ref",
            "operation", "occurred_at", "currency", "amount", "input_tokens", "output_tokens",
            "validation_errors",
        ],
        "reconciliation": [
            "record_index", "external_record_key", "provider_request_id", "model_ref",
            "operation", "occurred_at", "currency", "amount", "input_tokens", "output_tokens",
            "match_status", "matched_invocation_id", "discrepancy", "validation_errors",
        ],
    }[export_type]

    def safe_cell(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False, sort_keys=True)
        rendered = str(value)
        stripped = rendered.strip()
        negative_number = (
            stripped.startswith("-")
            and stripped[1:].replace(".", "", 1).isdigit()
        )
        if not negative_number and rendered.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
            return "'" + rendered
        return rendered

    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    offset = 0
    while offset < total_rows:
        page = repo.list_billing_import_lines(
            project_id=project_id, import_id=import_id,
            limit=min(200, max_rows - offset), offset=offset,
        )
        items = page["items"]
        if not items:
            break
        for item in items:
            if export_type == "raw":
                row = {
                    "record_index": item.get("record_index"),
                    "external_record_key": item.get("external_record_key"),
                    "raw_record": item.get("raw_record"),
                }
            elif export_type == "normalized":
                row = {key: item.get(key) for key in fields}
                row["validation_errors"] = item.get("validation_errors")
            else:
                row = {key: item.get(key) for key in fields}
                row["discrepancy"] = item.get("discrepancy")
                row["validation_errors"] = item.get("validation_errors")
            writer.writerow({key: safe_cell(value) for key, value in row.items()})
        offset += len(items)
    filename = f"billing-{export_type}-{import_id}.csv"
    payload = "\ufeff" + output.getvalue()
    return StreamingResponse(
        iter([payload]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/projects/{project_id}/billing-imports/{import_id}/reconcile")
async def reconcile_project_billing_import(
    project_id: str, import_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        return repo.reconcile_billing_import(
            project_id=project_id, import_id=import_id, actor_user_id=user.id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/projects/{project_id}/billing-imports/{import_id}/lines/{line_id}/review")
async def review_project_billing_import_line(
    project_id: str, import_id: str, line_id: str, body: BillingLineReviewWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        return repo.review_billing_import_line(
            project_id=project_id, import_id=import_id, line_id=line_id,
            actor_user_id=user.id, decision=body.decision,
            rationale=body.rationale, invocation_id=body.invocation_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/projects/{project_id}/billing-review-tasks/generate")
async def generate_project_billing_review_tasks(
    project_id: str, body: BillingReviewTaskGenerate,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        return repo.generate_billing_review_tasks(
            project_id=project_id, actor_user_id=user.id, import_id=body.import_id,
            task_type=body.task_type,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-review-tasks")
async def list_project_billing_review_tasks(
    project_id: str,
    status: str | None = None,
    assigned_to: int | None = Query(default=None, ge=1),
    import_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if import_id is not None and repo.get_billing_import(project_id=project_id, import_id=import_id) is None:
        raise HTTPException(status_code=404, detail="billing import not found")
    try:
        return repo.list_billing_review_tasks(
            project_id=project_id, status=status, assigned_to=assigned_to,
            import_id=import_id, limit=limit, offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc




@router.get("/projects/{project_id}/billing-sla-policies")
async def list_project_billing_sla_policies(
    project_id: str,
    enabled: bool | None = None,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    return {"items": repo.list_billing_sla_policies(project_id=project_id, enabled=enabled)}


@router.post("/projects/{project_id}/billing-sla-policies", status_code=201)
async def save_project_billing_sla_policy(
    project_id: str,
    body: BillingSlaPolicyWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        return repo.save_billing_sla_policy(
            project_id=project_id, actor_user_id=user.id, task_type=body.task_type,
            duration_seconds=body.duration_seconds, enabled=body.enabled, policy_id=body.policy_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-sla-policies/{policy_id}/revisions")
async def list_project_billing_sla_policy_revisions(
    project_id: str,
    policy_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if not any(item["policy_id"] == policy_id for item in repo.list_billing_sla_policies(project_id=project_id)):
        raise HTTPException(status_code=404, detail="billing SLA policy not found")
    return repo.list_billing_sla_policy_revisions(
        project_id=project_id, policy_id=policy_id, limit=limit, offset=offset,
    )


@router.get("/projects/{project_id}/billing-sla-notification-rules")
async def list_project_billing_sla_notification_rules(
    project_id: str,
    task_type: str | None = Query(default=None, min_length=1, max_length=128),
    enabled: bool | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    try:
        return repo.list_billing_sla_notification_rules(
            project_id=project_id, task_type=task_type, enabled=enabled,
            limit=limit, offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/projects/{project_id}/billing-sla-notification-rules", status_code=201)
async def save_project_billing_sla_notification_rule(
    project_id: str,
    body: BillingSlaNotificationRuleWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        return repo.save_billing_sla_notification_rule(
            project_id=project_id, actor_user_id=user.id, task_type=body.task_type,
            trigger_type=body.trigger_type, threshold_seconds=body.threshold_seconds,
            escalation_level=body.escalation_level,
            recipient_strategy=body.recipient_strategy, recipient_role=body.recipient_role,
            recipient_user_id=body.recipient_user_id, channel_key=body.channel_key,
            config=body.config, enabled=body.enabled, rule_id=body.rule_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-sla-notification-rules/{rule_id}/revisions")
async def list_project_billing_sla_notification_rule_revisions(
    project_id: str,
    rule_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    rules = repo.list_billing_sla_notification_rules(project_id=project_id, limit=500)["items"]
    if not any(item["rule_id"] == rule_id for item in rules):
        raise HTTPException(status_code=404, detail="SLA notification rule not found")
    return repo.list_billing_sla_notification_rule_revisions(
        project_id=project_id, rule_id=rule_id, limit=limit, offset=offset,
    )


@router.post("/projects/{project_id}/billing-sla-notifications/evaluate")
async def evaluate_project_billing_sla_notifications(
    project_id: str,
    as_of: int | None = Query(default=None, ge=0),
    limit: int = Query(default=500, ge=1, le=5000),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        return repo.enqueue_due_billing_sla_notifications(
            project_id=project_id, as_of=as_of, limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/notification-worker/health")
async def get_asset_review_notification_worker_health(
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Expose process-local notification worker health to OCTOP administrators."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="administrator permission required")
    return server.asset_review_notification_worker_health


@router.get("/projects/{project_id}/billing-notification-delivery-summary")
async def get_project_billing_notification_delivery_summary(
    project_id: str,
    channel_key: str | None = Query(default=None, min_length=1, max_length=128),
    task_type: str | None = Query(default=None, min_length=1, max_length=128),
    created_after: int | None = Query(default=None, ge=0),
    created_before: int | None = Query(default=None, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    try:
        return repo.summarize_billing_notification_delivery(
            project_id=project_id, channel_key=channel_key, task_type=task_type,
            created_after=created_after, created_before=created_before,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-notifications")
async def list_project_billing_notifications(
    project_id: str,
    task_id: str | None = None,
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    try:
        return repo.list_billing_notifications(
            project_id=project_id, task_id=task_id, status=status,
            limit=limit, offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/projects/{project_id}/billing-notifications/{notification_id}/replay")
async def replay_project_billing_notification(
    project_id: str,
    notification_id: str,
    body: BillingNotificationReplayWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        return repo.replay_dead_billing_notification(
            project_id=project_id, notification_id=notification_id,
            actor_user_id=user.id, rationale=body.rationale,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-notifications/{notification_id}/events")
async def list_project_billing_notification_events(
    project_id: str,
    notification_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    result = repo.list_billing_notification_events(
        project_id=project_id, notification_id=notification_id,
        limit=limit, offset=offset,
    )
    if result["total"] == 0:
        raise HTTPException(status_code=404, detail="billing notification not found")
    return result


@router.get("/projects/{project_id}/billing-review-tasks/sla-summary")
async def summarize_project_billing_review_sla(
    project_id: str,
    assigned_to: int | None = Query(default=None, ge=1),
    task_type: str | None = Query(default=None, min_length=1, max_length=128),
    created_after: int | None = Query(default=None, ge=0),
    created_before: int | None = Query(default=None, ge=0),
    as_of: int | None = Query(default=None, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    try:
        return repo.summarize_billing_review_sla(
            project_id=project_id, assigned_to=assigned_to, task_type=task_type,
            created_after=created_after, created_before=created_before, as_of=as_of,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-review-tasks/overdue")
async def list_project_overdue_billing_review_tasks(
    project_id: str,
    assigned_to: int | None = Query(default=None, ge=1),
    as_of: int | None = Query(default=None, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    try:
        return repo.list_overdue_billing_review_tasks(
            project_id=project_id, assigned_to=assigned_to, as_of=as_of,
            limit=limit, offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/projects/{project_id}/billing-review-tasks/{task_id}/extension-requests", status_code=201)
async def create_project_billing_task_extension_request(
    project_id: str,
    task_id: str,
    body: BillingTaskExtensionRequestWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    task = repo.get_billing_review_task(project_id=project_id, task_id=task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="billing review task not found")
    role = repo.get_project_member_role(project_id, user.id)
    if not user.is_admin and role != "project_owner" and task.get("assigned_to") != user.id:
        raise HTTPException(status_code=403, detail="only the task assignee or project owner can request an extension")
    try:
        return repo.create_billing_task_extension_request(
            project_id=project_id, task_id=task_id, requested_by=user.id,
            requested_due_at=body.requested_due_at, rationale=body.rationale,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-task-extension-requests")
async def list_project_billing_task_extension_requests(
    project_id: str,
    task_id: str | None = None,
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    try:
        return repo.list_billing_task_extension_requests(
            project_id=project_id, task_id=task_id, status=status,
            limit=limit, offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/projects/{project_id}/billing-task-extension-requests/{request_id}/decision")
async def decide_project_billing_task_extension_request(
    project_id: str,
    request_id: str,
    body: BillingTaskExtensionDecisionWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        return repo.decide_billing_task_extension_request(
            project_id=project_id, request_id=request_id, decided_by=user.id,
            decision=body.decision, comment=body.comment,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-review-tasks/{task_id}/extension-events")
async def list_project_billing_task_extension_events(
    project_id: str,
    task_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if repo.get_billing_review_task(project_id=project_id, task_id=task_id) is None:
        raise HTTPException(status_code=404, detail="billing review task not found")
    return repo.list_billing_task_extension_events(
        project_id=project_id, task_id=task_id, limit=limit, offset=offset,
    )


@router.post("/projects/{project_id}/billing-review-tasks/bulk-assign")
async def bulk_assign_project_billing_review_tasks(
    project_id: str, body: BillingReviewTaskBulkAssign,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    members = {
        int(item["user_id"]): item
        for item in repo.list_project_members(project_id)
    }
    assignee = members.get(body.assigned_to)
    if assignee is None or assignee.get("disabled"):
        raise HTTPException(status_code=422, detail="assignee must be an active project member")
    try:
        return repo.bulk_assign_billing_review_tasks(
            project_id=project_id, actor_user_id=user.id,
            task_ids=body.task_ids, assigned_to=body.assigned_to, comment=body.comment,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-review-tasks/{task_id}")
async def get_project_billing_review_task_detail(
    project_id: str, task_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    task = repo.get_billing_review_task_detail(project_id=project_id, task_id=task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="billing review task not found")
    return task


@router.patch("/projects/{project_id}/billing-review-tasks/{task_id}")
async def update_project_billing_review_task(
    project_id: str, task_id: str, body: BillingReviewTaskWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    update_assignee = "assigned_to" in body.model_fields_set
    if update_assignee:
        _require_project_manager(repo, project_id, user)
        if body.assigned_to is not None:
            member = repo.get_project_member(project_id, body.assigned_to)
            if member is None:
                raise HTTPException(status_code=422, detail="assignee must be an active project member")
            members = {int(item["user_id"]): item for item in repo.list_project_members(project_id)}
            if body.assigned_to not in members or members[body.assigned_to].get("disabled"):
                raise HTTPException(status_code=422, detail="assignee must be an active project member")
    try:
        current = repo.get_billing_review_task(project_id=project_id, task_id=task_id)
        if current is None:
            raise HTTPException(status_code=404, detail="billing review task not found")
        project_role = repo.get_project_member_role(project_id, user.id)
        if not user.is_admin and not update_assignee and (
            current.get("assigned_to") != user.id and project_role != "project_owner"
        ):
            raise HTTPException(status_code=403, detail="only the assignee or project owner can update this task")
        return repo.update_billing_review_task(
            project_id=project_id, task_id=task_id, actor_user_id=user.id,
            assigned_to=body.assigned_to, update_assignee=update_assignee,
            status=body.status, comment=body.comment,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post(
    "/projects/{project_id}/billing-review-tasks/{task_id}/notes",
    status_code=201,
)
async def create_project_billing_review_task_note(
    project_id: str,
    task_id: str,
    body: BillingReviewTaskNoteWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    task = repo.get_billing_review_task(project_id=project_id, task_id=task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="billing review task not found")
    role = repo.get_project_member_role(project_id, user.id)
    if (
        not user.is_admin
        and role != "project_owner"
        and task.get("assigned_to") != user.id
    ):
        raise HTTPException(
            status_code=403,
            detail="only the task assignee or project owner can add review notes",
        )
    if body.note_type == "reply" and body.parent_note_id is None:
        raise HTTPException(status_code=422, detail="reply notes require a parent note")
    if body.note_type != "reply" and body.parent_note_id is not None:
        raise HTTPException(status_code=422, detail="only reply notes can reference a parent note")
    if body.note_type == "decision" and not user.is_admin and role != "project_owner":
        raise HTTPException(status_code=403, detail="only the project owner can add decision notes")
    try:
        note = repo.create_billing_review_task_note(
            project_id=project_id,
            task_id=task_id,
            note_id=allocate_document_id(),
            created_by=user.id,
            note_type=body.note_type,
            content=body.content,
            parent_note_id=body.parent_note_id,
            evidence_ids=body.evidence_ids,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"note": note}


@router.get("/projects/{project_id}/billing-review-tasks/{task_id}/notes")
async def list_project_billing_review_task_notes(
    project_id: str,
    task_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if repo.get_billing_review_task(project_id=project_id, task_id=task_id) is None:
        raise HTTPException(status_code=404, detail="billing review task not found")
    return repo.list_billing_review_task_notes(
        project_id=project_id, task_id=task_id, limit=limit, offset=offset,
    )


@router.get("/projects/{project_id}/billing-review-tasks/{task_id}/events")
async def list_project_billing_review_task_events(
    project_id: str, task_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    task = repo.get_billing_review_task(project_id=project_id, task_id=task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="billing review task not found")
    return repo.list_billing_review_task_events(
        project_id=project_id, task_id=task_id, limit=limit, offset=offset,
    )


@router.post(
    "/projects/{project_id}/billing-review-tasks/{task_id}/evidence",
    status_code=201,
)
async def upload_project_billing_review_task_evidence(
    project_id: str,
    task_id: str,
    request: Request,
    filename_header: str = Header(..., alias="X-Asset-Review-Filename"),
    description_header: str = Header(default="", alias="X-Asset-Review-Evidence-Description"),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    task = repo.get_billing_review_task(project_id=project_id, task_id=task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="billing review task not found")
    role = repo.get_project_member_role(project_id, user.id)
    if (
        not user.is_admin
        and role != "project_owner"
        and task.get("assigned_to") != user.id
    ):
        raise HTTPException(
            status_code=403,
            detail="only the task assignee or project owner can upload evidence",
        )
    config = getattr(server.services, "config", None)
    configured_max = getattr(config, "max_upload_bytes", None)
    max_bytes = (
        configured_max
        if isinstance(configured_max, int) and not isinstance(configured_max, bool) and configured_max > 0
        else upload_mb_to_bytes(DEFAULT_MAX_UPLOAD_MB)
    )
    content = await _read_request_capped(request, max_bytes)
    if not content:
        raise HTTPException(status_code=400, detail="uploaded evidence file is empty")
    filename = Path(unquote(filename_header).replace(chr(92), "/")).name
    if not filename or filename in {".", ".."} or len(filename) > 255:
        raise HTTPException(status_code=422, detail="invalid evidence filename")
    description = unquote(description_header).strip()
    if len(description) > 2000:
        raise HTTPException(
            status_code=422,
            detail="evidence description cannot exceed 2000 characters",
        )
    evidence_id = allocate_document_id()
    storage_key = write_source(evidence_id, content)
    digest = hashlib.sha256(content).hexdigest()
    try:
        evidence = repo.create_billing_review_task_evidence(
            project_id=project_id,
            task_id=task_id,
            evidence_id=evidence_id,
            uploaded_by=user.id,
            filename=filename,
            media_type=mimetypes.guess_type(filename)[0] or "application/octet-stream",
            byte_size=len(content),
            sha256=digest,
            storage_key=storage_key,
            description=description,
        )
    except Exception:
        delete_document_files(evidence_id)
        raise
    return {"evidence": evidence}


@router.get("/projects/{project_id}/billing-review-tasks/{task_id}/evidence")
async def list_project_billing_review_task_evidence(
    project_id: str,
    task_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if repo.get_billing_review_task(project_id=project_id, task_id=task_id) is None:
        raise HTTPException(status_code=404, detail="billing review task not found")
    return repo.list_billing_review_task_evidence(
        project_id=project_id, task_id=task_id, limit=limit, offset=offset,
    )


@router.get(
    "/projects/{project_id}/billing-review-tasks/{task_id}/evidence/{evidence_id}/download"
)
async def download_project_billing_review_task_evidence(
    project_id: str,
    task_id: str,
    evidence_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> FileResponse:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    evidence = repo.get_billing_review_task_evidence(
        project_id=project_id, task_id=task_id, evidence_id=evidence_id,
    )
    if evidence is None:
        raise HTTPException(status_code=404, detail="billing review evidence not found")
    try:
        path = source_path(evidence_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="billing review evidence file not found") from exc
    with path.open("rb") as source:
        actual_hash = hashlib.file_digest(source, "sha256").hexdigest()
    if actual_hash != evidence["sha256"]:
        raise HTTPException(
            status_code=500,
            detail="billing review evidence integrity check failed",
        )
    return FileResponse(
        path,
        filename=evidence["filename"],
        media_type="application/octet-stream",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/projects/{project_id}/billing-imports/{import_id}/reconciliation-events")
async def list_project_billing_reconciliation_events(
    project_id: str, import_id: str, line_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if repo.get_billing_import(project_id=project_id, import_id=import_id) is None:
        raise HTTPException(status_code=404, detail="billing import not found")
    return repo.list_billing_reconciliation_events(
        project_id=project_id, import_id=import_id, line_id=line_id,
        limit=limit, offset=offset,
    )


@router.get("/projects/{project_id}/model-budgets")
async def list_project_model_budgets(
    project_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    items = repo.list_model_budgets(project_id=project_id)
    return {
        "items": [
            {**item, "summary": repo.summarize_model_budget(budget=item)}
            for item in items
        ]
    }


@router.get("/projects/{project_id}/model-budgets/{budget_id}/revisions")
async def list_project_model_budget_revisions(
    project_id: str,
    budget_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    budget = next(
        (item for item in repo.list_model_budgets(project_id=project_id)
         if str(item["budget_id"]) == budget_id),
        None,
    )
    if budget is None:
        raise HTTPException(status_code=404, detail="model budget not found")
    return {
        "items": repo.list_model_budget_revisions(
            project_id=project_id,
            budget_id=budget_id,
            limit=limit,
            offset=offset,
        ),
        "limit": limit,
        "offset": offset,
    }


@router.post("/projects/{project_id}/model-budget-alert-events/evaluate")
async def evaluate_project_model_budget_alert_events(
    project_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    return repo.evaluate_model_budget_alert_events(
        project_id=project_id,
        actor_user_id=user.id,
    )


@router.get("/projects/{project_id}/model-budget-alert-events")
async def list_project_model_budget_alert_events(
    project_id: str,
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    try:
        return repo.list_model_budget_alert_events(
            project_id=project_id,
            status=status,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/model-budget-alert-events/{event_id}/history")
async def list_project_model_budget_alert_event_history(
    project_id: str,
    event_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    return {
        "items": repo.list_model_budget_alert_event_history(
            project_id=project_id,
            event_id=event_id,
            limit=limit,
            offset=offset,
        ),
        "limit": limit,
        "offset": offset,
    }


@router.post("/projects/{project_id}/model-budget-alert-events/{event_id}/status")
async def update_project_model_budget_alert_event_status(
    project_id: str,
    event_id: str,
    body: ModelBudgetAlertEventStatusWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        event = repo.update_model_budget_alert_event_status(
            project_id=project_id,
            event_id=event_id,
            actor_user_id=user.id,
            status=body.status,
            comment=body.comment,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="model budget alert event not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"event": event}


@router.post("/projects/{project_id}/model-budgets", status_code=201)
async def create_project_model_budget(
    project_id: str,
    body: ModelBudgetWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        budget = repo.save_model_budget(
            project_id=project_id,
            actor_user_id=user.id,
            currency=body.currency,
            budget_amount=body.budget_amount,
            period_start=body.period_start,
            period_end=body.period_end,
            alert_thresholds=body.alert_thresholds,
            enabled=body.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"budget": budget, "summary": repo.summarize_model_budget(budget=budget)}


@router.put("/projects/{project_id}/model-budgets/{budget_id}")
async def update_project_model_budget(
    project_id: str,
    budget_id: str,
    body: ModelBudgetWrite,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        budget = repo.save_model_budget(
            project_id=project_id,
            budget_id=budget_id,
            actor_user_id=user.id,
            currency=body.currency,
            budget_amount=body.budget_amount,
            period_start=body.period_start,
            period_end=body.period_end,
            alert_thresholds=body.alert_thresholds,
            enabled=body.enabled,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="model budget not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"budget": budget, "summary": repo.summarize_model_budget(budget=budget)}


@router.get("/projects/{project_id}/model-invocation-cost-summary")
async def list_project_model_invocation_cost_summary(
    project_id: str, report_id: str | None = None,
    created_after: int | None = None, created_before: int | None = None,
    server: OctopServer = Depends(get_server), user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return cost estimates grouped by currency for authorized project members."""
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if report_id:
        report = repo.get_report(report_id)
        if report is None or str(report.get("project_id")) != project_id:
            raise HTTPException(status_code=404, detail="report not found")
    try:
        summary = repo.summarize_model_invocation_costs(
            project_id=project_id, report_id=report_id,
            created_after=created_after, created_before=created_before,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"summary": summary}


@router.get("/projects/{project_id}/reports")
async def list_project_reports(
    project_id: str, server: OctopServer = Depends(get_server), user: User = Depends(current_user)
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    return {"items": repo.list_reports(project_id)}


@router.post("/projects/{project_id}/reports/generate", status_code=201)
async def generate_report_draft(
    project_id: str,
    body: ReportGenerate,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    project = _require_project_roles(repo, project_id, user, {"project_owner", "preparer"})
    template = repo.get_report_template(body.template_id)
    if template is None or str(template["project_id"]) != project_id:
        raise HTTPException(status_code=404, detail="report template not found")
    if template["status"] != "published":
        raise HTTPException(
            status_code=409, detail="only a published template can generate a report"
        )
    if str(template["business_type"]) != str(project["project_type"]):
        raise HTTPException(
            status_code=409, detail="template business type does not match project type"
        )
    if int(template.get("pending_count") or 0):
        raise HTTPException(status_code=409, detail="template contains pending variable mappings")
    package_id = template.get("standard_package_id")
    if not package_id or repo.get_standard_package(str(package_id)) is None:
        raise HTTPException(
            status_code=409, detail="pinned institution standard package is unavailable"
        )
    document = repo.get_document(str(template["source_document_id"]))
    if document is None or str(document["project_id"]) != project_id:
        raise HTTPException(status_code=404, detail="template source document not found")
    try:
        template_bytes = read_source(str(template["source_document_id"]))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="template source file not found") from exc
    if hashlib.sha256(template_bytes).hexdigest() != template["source_sha256"]:
        raise HTTPException(status_code=500, detail="template source integrity check failed")
    all_facts = repo.list_current_facts(project_id)
    facts = [
        item
        for item in all_facts
        if item.get("status") == "confirmed"
        and (body.subject_key is None or str(item.get("subject_key") or "") == body.subject_key)
        and (body.period_key is None or str(item.get("period_key") or "") == body.period_key)
        and (not body.currency or str(item.get("currency") or "").upper() == body.currency.upper())
        and (
            not body.consolidation_scope
            or str(item.get("consolidation_scope") or "") == body.consolidation_scope
        )
    ]
    variable_mapping, field_values, ambiguous = resolve_template_values(
        template["variables"],
        facts,
        subject_key=body.subject_key,
        period_key=body.period_key,
        currency=body.currency,
        consolidation_scope=body.consolidation_scope,
    )
    unresolved = [
        str(item["variable_name"])
        for item in template["variables"]
        if item["mapping_status"] == "pending"
        or (
            item["mapping_status"] == "mapped"
            and str(item["variable_name"]) not in variable_mapping
        )
    ]
    try:
        sections = build_chapter_context(
            template=template,
            standard_items=repo.list_standard_package_items(
                str(package_id), sheet_role="report_section_mapping"
            ),
            facts=facts,
            subject_key=body.subject_key,
            period_key=body.period_key,
            currency=body.currency,
            consolidation_scope=body.consolidation_scope,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        unresolved = sorted(
            set(
                unresolved
                + unresolved_docx_variables(template_bytes, variable_mapping, field_values)
            )
        )
        rendered = render_docx_template(template_bytes, field_values, variable_mapping)
    except Exception as exc:
        raise HTTPException(status_code=422, detail="report DOCX rendering failed") from exc
    summary = build_generation_summary(
        variables=template["variables"],
        unresolved_variables=unresolved,
        ambiguous_fields=ambiguous,
        sections=sections,
        confirmed_fact_count=len(facts),
        excluded_unconfirmed_count=sum(
            1 for item in all_facts if item.get("status") != "confirmed"
        ),
    )
    report_id = allocate_document_id()
    storage_key = write_report(project_id, report_id, rendered)
    try:
        report = repo.create_report_draft(
            report_id=report_id,
            project_id=project_id,
            template_id=str(template["template_id"]),
            template_version=int(template["version"]),
            standard_package_id=str(package_id),
            subject_key=body.subject_key,
            period_key=body.period_key,
            file_storage_key=storage_key,
            file_sha256=hashlib.sha256(rendered).hexdigest(),
            byte_size=len(rendered),
            facts_snapshot=facts,
            generation_summary=summary,
            sections=sections,
            created_by=user.id,
            currency=body.currency,
            consolidation_scope=body.consolidation_scope,
        )
    except Exception:
        delete_report(project_id, report_id)
        raise
    return {"report": report}


def _is_local_model_endpoint(provider: Any) -> bool:
    """Recognize local Ollama or loopback/private-network model endpoints."""
    is_ollama = str(getattr(provider, "kind", "")).lower() == "ollama"
    base_url = str(getattr(provider, "base_url", "") or "").strip()
    if not base_url:
        return False
    try:
        host = (urlsplit(base_url).hostname or "").lower()
    except ValueError:
        return False
    if (
        host in {"localhost", "host.docker.internal"}
        or host.endswith((".local", ".internal"))
        or (is_ollama and "." not in host)
    ):
        return True
    try:
        address = ipaddress.ip_address(host)
        return address.is_private or address.is_loopback
    except ValueError:
        return False


def _choose_chapter_model(
    server: OctopServer, user: User, project: dict[str, Any], request: ChapterGenerate
) -> tuple[Any, str]:
    services = server.services
    if services is None:
        raise HTTPException(status_code=503, detail="database services unavailable")
    providers = services.provider_repo.list_all()
    chosen_provider = None
    chosen_model_id = ""
    if request.model_ref:
        provider_name, separator, model_id = request.model_ref.partition("/")
        if not separator or not provider_name or not model_id:
            raise HTTPException(status_code=422, detail="model_ref must use provider/model format")
        chosen_provider = next(
            (item for item in providers if item.name.casefold() == provider_name.casefold()), None
        )
        chosen_model_id = model_id
        if chosen_provider is None or not chosen_provider.enabled or not chosen_provider.api_key:
            raise HTTPException(status_code=404, detail="requested model provider is unavailable")
        if not _is_local_model_endpoint(chosen_provider):
            metadata = project.get("metadata") or {}
            if isinstance(metadata, str):
                try:
                    metadata = json.loads(metadata)
                except json.JSONDecodeError:
                    metadata = {}
            classification = (
                str(metadata.get("data_classification") or metadata.get("sensitivity") or "")
                .strip()
                .lower()
                if isinstance(metadata, dict)
                else ""
            )
            if not request.allow_remote_model or classification not in {"public", "non_sensitive"}:
                raise HTTPException(
                    status_code=403,
                    detail=(
                        "remote model use requires explicit opt-in and a "
                        "public/non_sensitive project"
                    ),
                )
    else:
        for provider in providers:
            if (
                not provider.enabled
                or not provider.api_key
                or not _is_local_model_endpoint(provider)
            ):
                continue
            candidate = next(
                (
                    item
                    for item in provider.get_models()
                    if isinstance(item, dict)
                    and is_chat_eligible_model(
                        item, provider_name=provider.name, provider_api_key=provider.api_key
                    )
                ),
                None,
            )
            if candidate is not None:
                chosen_provider, chosen_model_id = provider, str(candidate["id"])
                break
        if chosen_provider is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "no enabled local chat model is configured; remote use requires "
                    "explicit opt-in "
                    "for a public/non-sensitive project"
                ),
            )

    model_entry = next(
        (
            item
            for item in chosen_provider.get_models()
            if isinstance(item, dict) and str(item.get("id") or "") == chosen_model_id
        ),
        None,
    )
    if model_entry is None or not is_chat_eligible_model(
        model_entry, provider_name=chosen_provider.name, provider_api_key=chosen_provider.api_key
    ):
        raise HTTPException(status_code=404, detail="chat model is unavailable or disabled")
    model_ref = f"{chosen_provider.name}/{chosen_model_id}"
    if not model_ref_allowed(
        services.repos, user_id=user.id, is_admin=user.is_admin, model_ref=model_ref
    ):
        raise HTTPException(status_code=403, detail="user is not allowed to use this model")
    try:
        model_registry = ModelProviderRegistry.from_configured_providers(
            providers,
            locality_resolver=lambda provider: (
                "local" if _is_local_model_endpoint(provider) else "remote"
            ),
            model_factory=build_probe_chat_model,
            model_refs={model_ref},
        )
        registration = model_registry.get(model_ref)
        if registration is None or not registration.capabilities.chat:
            raise ValueError("selected chat model is not registered")
        model = model_registry.build(model_ref)
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail="configured model could not be initialized"
        ) from exc
    return model, model_ref


@router.post("/reports/{report_id}/sections/{section_code}/generate", status_code=201)
async def generate_report_section(
    report_id: str,
    section_code: str,
    body: ChapterGenerate,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
    generation_idempotency_key: str | None = None,
) -> dict[str, Any]:
    repo = _repo(server)
    report = repo.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    project = _require_project_roles(
        repo, str(report["project_id"]), user, {"project_owner", "preparer"}
    )
    if report.get("status") != "draft":
        raise HTTPException(
            status_code=409, detail="only draft reports can generate chapter content"
        )
    section = next(
        (item for item in report.get("sections", []) if item.get("section_code") == section_code),
        None,
    )
    if section is None:
        raise HTTPException(status_code=404, detail="report section not found")
    if section.get("status") == "reviewed":
        raise HTTPException(
            status_code=409, detail="reviewed report sections cannot be overwritten"
        )
    template = repo.get_report_template(str(report["template_id"]))
    if template is None:
        raise HTTPException(status_code=409, detail="report template is unavailable")

    standard_items = (
        repo.list_standard_package_items(
            str(report["standard_package_id"]), sheet_role="report_section_mapping"
        )
        if report.get("standard_package_id")
        else []
    )
    guidance: dict[str, Any] = {}
    for item in standard_items:
        if item.get("review_state") != "confirmed":
            continue
        payload = item.get("payload") or {}
        if not isinstance(payload, dict):
            continue
        if (
            str(payload.get("模板ID") or payload.get("模板编码") or "")
            == str(report.get("template_code") or "")
            and str(payload.get("业务类型") or "") == str(template.get("business_type") or "")
            and str(payload.get("章节编码") or "") == section_code
        ):
            guidance = payload
            break

    required_codes = set(section.get("required_field_codes") or [])
    facts = [
        item
        for item in (report.get("facts_snapshot") or [])
        if isinstance(item, dict)
        and item.get("status") == "confirmed"
        and bool(required_codes)
        and str(item.get("field_code") or "") in required_codes
        and (
            report.get("subject_key") is None
            or str(item.get("subject_key") or "") == str(report.get("subject_key"))
        )
        and (
            report.get("period_key") is None
            or str(item.get("period_key") or "") == str(report.get("period_key"))
        )
    ]
    prompt_profile = resolve_prompt_profile(guidance)
    prompt = build_chapter_prompt(
        report=report,
        section=section,
        facts=facts,
        guidance=guidance,
        prompt_profile=prompt_profile,
    )
    model, model_ref = _choose_chapter_model(server, user, project, body)
    try:
        invocation_settings = load_model_invocation_settings()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="model invocation configuration is invalid") from exc
    invocation_started = asyncio.get_running_loop().time()
    pricing_timestamp = int(time.time())
    invocation_status = "succeeded"
    invocation_error = ""
    response = None
    invocation_result = None
    try:
        invocation_result = await ModelInvocationService().invoke(
            model,
            ModelInvocationRequest(
                model_ref=model_ref,
                operation="chapter_generation",
                messages=[
                    SystemMessage(content=prompt["system"]),
                    HumanMessage(content=prompt["user"]),
                ],
                timeout_seconds=invocation_settings.timeout_seconds,
            ),
        )
        response = invocation_result.response
    except asyncio.CancelledError:
        # Cancellation only stops the local await; it cannot prove the remote
        # model provider did not finish processing the request.
        invocation_status = "timed_out"
        invocation_error = "cancelled_outcome_unknown"
        elapsed_ms = max(
            0,
            int((asyncio.get_running_loop().time() - invocation_started) * 1000),
        )
        try:
            repo.record_model_invocation(
                project_id=str(report["project_id"]),
                report_id=report_id,
                **workflow_audit_fields(),
                actor_user_id=user.id,
                model_ref=model_ref,
                operation="chapter_generation",
                prompt_version=prompt["prompt_version"],
                prompt_sha256=hashlib.sha256(
                    (prompt["system"] + "\\n" + prompt["user"]).encode("utf-8")
                ).hexdigest(),
                status=invocation_status,
                latency_ms=elapsed_ms,
                error_category=invocation_error,
            )
        except Exception as audit_exc:
            raise HTTPException(
                status_code=503,
                detail="model invocation audit could not be persisted",
            ) from audit_exc
        raise
    except TimeoutError as exc:
        invocation_status = "timed_out"
        invocation_error = "timeout_outcome_unknown"
        elapsed_ms = max(0, int((asyncio.get_running_loop().time() - invocation_started) * 1000))
        try:
            repo.record_model_invocation(
                project_id=str(report["project_id"]),
                report_id=report_id,
                **workflow_audit_fields(),
                actor_user_id=user.id,
                model_ref=model_ref,
                operation="chapter_generation",
                prompt_version=prompt["prompt_version"],
                prompt_sha256=hashlib.sha256(
                    (prompt["system"] + "\n" + prompt["user"]).encode("utf-8")
                ).hexdigest(),
                status=invocation_status,
                latency_ms=elapsed_ms,
                error_category=invocation_error,
            )
        except Exception as audit_exc:
            raise HTTPException(status_code=503, detail="model invocation audit could not be persisted") from audit_exc
        raise HTTPException(status_code=504, detail="chapter generation timed out") from exc
    except Exception as exc:
        invocation_status = "failed"
        invocation_error = type(exc).__name__
        elapsed_ms = max(0, int((asyncio.get_running_loop().time() - invocation_started) * 1000))
        try:
            repo.record_model_invocation(
                project_id=str(report["project_id"]),
                report_id=report_id,
                **workflow_audit_fields(),
                actor_user_id=user.id,
                model_ref=model_ref,
                operation="chapter_generation",
                prompt_version=prompt["prompt_version"],
                prompt_sha256=hashlib.sha256(
                    (prompt["system"] + "\n" + prompt["user"]).encode("utf-8")
                ).hexdigest(),
                status=invocation_status,
                latency_ms=elapsed_ms,
                error_category=invocation_error,
            )
        except Exception as audit_exc:
            raise HTTPException(status_code=503, detail="model invocation audit could not be persisted") from audit_exc
        raise HTTPException(
            status_code=502, detail="chapter generation failed at model provider"
        ) from exc

    response_content = invocation_result.response_content
    input_tokens = invocation_result.input_tokens
    output_tokens = invocation_result.output_tokens
    total_tokens = invocation_result.total_tokens
    elapsed_ms = invocation_result.latency_ms
    try:
        repo.record_model_invocation(
            project_id=str(report["project_id"]),
            report_id=report_id,
            **workflow_audit_fields(),
            actor_user_id=user.id,
            model_ref=model_ref,
            operation="chapter_generation",
            prompt_version=prompt["prompt_version"],
            prompt_sha256=hashlib.sha256(
                (prompt["system"] + "\n" + prompt["user"]).encode("utf-8")
            ).hexdigest(),
            response_sha256=invocation_result.response_sha256,
            provider_request_id=invocation_result.provider_request_id,
            status="succeeded",
            latency_ms=elapsed_ms,
            input_tokens=int(input_tokens) if input_tokens is not None else None,
            output_tokens=int(output_tokens) if output_tokens is not None else None,
            total_tokens=int(total_tokens) if total_tokens is not None else None,
            **_model_cost_audit_fields(
                model_ref, invocation_result, invoked_at=pricing_timestamp
            ),
        )
    except Exception as audit_exc:
        raise HTTPException(status_code=503, detail="model invocation audit could not be persisted") from audit_exc

    allowed_fact_fields = {
        str(item.get("fact_version_id") or item.get("fact_id")): str(item.get("field_code") or "")
        for item in facts
        if (item.get("fact_version_id") or item.get("fact_id")) and item.get("field_code")
    }
    allowed_ids = set(allowed_fact_fields)
    try:
        parsed = parse_chapter_response(
            response_content,
            allowed_fact_ids=allowed_ids,
            allowed_fact_fields=allowed_fact_fields,
        )
        parsed["warnings"].extend(
            validate_numeric_claims(
                parsed["content_markdown"],
                facts=facts,
                citations=parsed["citations"],
            )
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=502, detail="model returned an invalid chapter response"
        ) from exc
    draft = repo.create_chapter_draft(
        report_id=report_id,
        section_code=section_code,
        content_markdown=parsed["content_markdown"],
        citations=parsed["citations"],
        missing_data=parsed["missing_data"],
        warnings=parsed["warnings"],
        model_ref=model_ref,
        prompt_version=prompt["prompt_version"],
        input_snapshot={
            "provenance_schema_version": 1,
            "section": {
                "section_code": section_code,
                "section_name": section.get("section_name"),
                "required_field_codes": section.get("required_field_codes") or [],
            },
            "report_context": {
                "report_id": report_id,
                "template_code": report.get("template_code"),
                "template_version": report.get("template_version"),
                "standard_package_id": report.get("standard_package_id"),
                "subject_key": report.get("subject_key"),
                "period_key": report.get("period_key"),
                "currency": report.get("currency"),
                "consolidation_scope": report.get("consolidation_scope"),
                "business_type": report.get("business_type"),
            },
            "fact_version_ids": sorted(allowed_ids),
            "evidence_manifest": build_evidence_manifest(facts),
            "guidance": guidance,
            "prompt_profile": prompt_profile,
            "prompt_sha256": hashlib.sha256(
                (prompt["system"] + "\n" + prompt["user"]).encode("utf-8")
            ).hexdigest(),
            "prompt_profile_sha256": hashlib.sha256(
                json.dumps(prompt_profile, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest(),
        },
        created_by=user.id,
        idempotency_key=generation_idempotency_key,
    )
    return {"draft": draft}


@router.post(
    "/reports/{report_id}/sections/{section_code}/generate-async", status_code=202
)
async def enqueue_report_section_generation(
    report_id: str,
    section_code: str,
    body: ChapterGenerate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Queue chapter generation using a server-defined, single-node workflow."""
    repo = _repo(server)
    report = repo.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    project = _require_project_roles(
        repo, str(report["project_id"]), user, {"project_owner", "preparer"}
    )
    if report.get("status") != "draft":
        raise HTTPException(
            status_code=409, detail="only draft reports can queue chapter generation"
        )
    section = next(
        (item for item in report.get("sections", []) if item.get("section_code") == section_code),
        None,
    )
    if section is None:
        raise HTTPException(status_code=404, detail="report section not found")
    if section.get("status") == "reviewed":
        raise HTTPException(
            status_code=409, detail="reviewed report sections cannot be overwritten"
        )
    if repo.get_report_template(str(report.get("template_id") or "")) is None:
        raise HTTPException(status_code=409, detail="report template is unavailable")

    # Resolve model eligibility and current user authorization before enqueue;
    # the handler repeats these checks at execution time.
    _choose_chapter_model(server, user, project, body)
    from octop.infra.asset_review.workflow_orchestrator import WorkflowSpec

    workflow_config = {
        "workflow_id": "asset_review.chapter_generation",
        "max_concurrency": 1,
        "nodes": [
            {
                "node_id": "generate_chapter",
                "agent_type": DEFAULT_CHAPTER_GENERATION_AGENT_TYPE,
                "timeout_seconds": 180,
                "retry": {"max_attempts": 1, "delay_seconds": 0},
                "recovery_policy": {
                    "side_effect_class": "non_idempotent_write",
                },
            }
        ],
    }
    input_data = {
        "report_id": report_id,
        "section_code": section_code,
        "actor_user_id": user.id,
        "model_ref": body.model_ref,
        "allow_remote_model": body.allow_remote_model,
    }
    try:
        WorkflowSpec.from_mapping(workflow_config)
        run = repo.create_workflow_run(
            workflow_config=workflow_config,
            input_data=input_data,
            created_by=user.id,
            project_id=str(report["project_id"]),
            report_id=report_id,
            idempotency_key=idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"run": run, "queued": run.get("status") == "queued"}


@router.get("/reports/{report_id}/sections/{section_code}/drafts")
async def list_report_section_drafts(
    report_id: str,
    section_code: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    report = repo.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    _report_or_404(repo, report_id, user)
    if not any(item.get("section_code") == section_code for item in report.get("sections", [])):
        raise HTTPException(status_code=404, detail="report section not found")
    return {"items": repo.list_chapter_drafts(report_id, section_code)}


@router.post("/chapter-drafts/{draft_id}/revise", status_code=201)
async def revise_chapter_draft(
    draft_id: str,
    body: ChapterDraftRevision,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    original = repo.get_chapter_draft(draft_id)
    if original is None:
        raise HTTPException(status_code=404, detail="chapter draft not found")
    report = repo.get_report(str(original["report_id"]))
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    _require_project_roles(
        repo, str(report["project_id"]), user, {"project_owner", "preparer"}
    )
    if report.get("workflow_status") not in {"drafting", "rectification"}:
        raise HTTPException(
            status_code=409,
            detail="chapter revisions are allowed only during drafting or rectification",
        )
    if report.get("status") != "draft":
        raise HTTPException(status_code=409, detail="only draft reports can be edited")
    if original.get("status") == "accepted" and report.get("workflow_status") != "rectification":
        raise HTTPException(
            status_code=409,
            detail="accepted chapter drafts can only be revised during rectification",
        )
    snapshot = dict(original.get("input_snapshot") or {})
    snapshot["revision_of"] = draft_id
    snapshot["revision_reason"] = body.reason
    if (
        report.get("workflow_status") != "rectification"
        and any(
            item.get("section_code") == original.get("section_code")
            and item.get("status") == "reviewed"
            for item in report.get("sections", [])
        )
    ):
        raise HTTPException(
            status_code=409,
            detail="reviewed report sections can only be revised during rectification",
        )
    citations = list(original.get("citations") or [])
    evidence_manifest = snapshot.get("evidence_manifest") or {}
    evidence_facts = evidence_manifest.get("facts") or []
    warnings = [
        item
        for item in list(original.get("warnings") or [])
        if not str(item).startswith("章节存在未能在本节已引用事实中匹配的数值或日期：")
    ]
    warnings.extend(
        validate_numeric_claims(
            body.content_markdown.strip(),
            facts=evidence_facts,
            citations=citations,
        )
    )
    draft = repo.create_chapter_draft(
        report_id=str(original["report_id"]),
        section_code=str(original["section_code"]),
        content_markdown=body.content_markdown.strip(),
        citations=citations,
        missing_data=list(original.get("missing_data") or []),
        warnings=warnings,
        model_ref="human/edited",
        prompt_version=str(original.get("prompt_version") or "manual-edit"),
        input_snapshot=snapshot,
        created_by=user.id,
    )
    return {"draft": draft}


@router.post("/chapter-drafts/{draft_id}/review")
async def review_chapter_draft(
    draft_id: str,
    body: ChapterDraftReview,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    draft = repo.get_chapter_draft(draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="chapter draft not found")
    report = repo.get_report(str(draft["report_id"]))
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    _require_project_roles(
        repo, str(report["project_id"]), user, {"project_owner", "professional_reviewer"}
    )
    if report.get("status") != "draft":
        raise HTTPException(status_code=409, detail="only draft reports can be reviewed")
    if (
        body.decision == "accepted"
        and (draft.get("missing_data") or draft.get("warnings"))
        and not body.comment.strip()
    ):
        raise HTTPException(
            status_code=422,
            detail="accepting a chapter with missing data or warnings requires a review comment",
        )
    try:
        reviewed = repo.review_chapter_draft(
            draft_id=draft_id,
            decision=body.decision,
            comment=body.comment,
            reviewed_by=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if reviewed is None:
        raise HTTPException(status_code=404, detail="chapter draft not found")
    return {"draft": reviewed, "events": repo.list_chapter_draft_events(draft_id)}


@router.get("/chapter-drafts/{draft_id}/events")
async def list_chapter_draft_events(
    draft_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    draft = repo.get_chapter_draft(draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="chapter draft not found")
    report = repo.get_report(str(draft["report_id"]))
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    _report_or_404(repo, str(report["report_id"]), user)
    return {"items": repo.list_chapter_draft_events(draft_id)}


@router.get("/chapter-drafts/{draft_id}/provenance")
async def get_chapter_draft_provenance(
    draft_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return value-bearing source evidence and prompt hashes for an auditable chapter draft."""
    repo = _repo(server)
    draft = repo.get_chapter_draft(draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="chapter draft not found")
    report = repo.get_report(str(draft["report_id"]))
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    _report_or_404(repo, str(report["report_id"]), user)
    return {"provenance": build_citation_trace(draft)}


@router.get("/review-inbox")
async def list_assigned_report_review_inbox(
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    return {"items": repo.list_reports_for_reviewer(user.id)}


@router.post("/reports/{report_id}/submit")
async def submit_report_for_review(
    report_id: str,
    body: ReportSubmit,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    report = repo.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    _require_project_manager(repo, str(report["project_id"]), user)
    try:
        submitted = repo.submit_report_for_review(
            report_id=report_id,
            reviewer_user_id=body.reviewer_user_id,
            submitted_by=user.id,
            comment=body.comment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if submitted is None:
        raise HTTPException(status_code=404, detail="report not found")
    return {"report": submitted, "events": repo.list_report_workflow_events(report_id)}


@router.post("/reports/{report_id}/reassign-reviewer")
async def reassign_report_independent_reviewer(
    report_id: str,
    body: ReportReviewerReassignment,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    report = repo.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    project = repo.get_project(str(report["project_id"]))
    if project is None or int(project["owner_user_id"]) != user.id:
        raise HTTPException(status_code=404, detail="report not found")
    try:
        reassigned = repo.reassign_report_reviewer(
            report_id=report_id,
            reviewer_user_id=body.reviewer_user_id,
            reassigned_by=user.id,
            comment=body.comment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if reassigned is None:
        raise HTTPException(status_code=404, detail="report not found")
    return {"report": reassigned, "events": repo.list_report_workflow_events(report_id)}


@router.post("/reports/{report_id}/review")
async def review_report_submission(
    report_id: str,
    body: ReportReview,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    report = _report_or_404(repo, report_id, user)
    _require_project_roles(
        repo, str(report["project_id"]), user, {"independent_reviewer"}
    )
    try:
        reviewed = repo.review_report_submission(
            report_id=report_id,
            decision=body.decision,
            comment=body.comment,
            reviewed_by=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if reviewed is None:
        raise HTTPException(status_code=404, detail="report not found")
    return {"report": reviewed, "events": repo.list_report_workflow_events(report_id)}


@router.post("/reports/{report_id}/finalize")
async def finalize_project_report(
    report_id: str,
    body: ReportFinalize,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    report = repo.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    project = repo.get_project(str(report["project_id"]))
    if project is None or int(project["owner_user_id"]) != user.id:
        raise HTTPException(status_code=404, detail="report not found")
    if report.get("workflow_status") != "approved":
        raise HTTPException(status_code=409, detail="only an approved report can be finalized")
    if report.get("is_stale"):
        raise HTTPException(
            status_code=409,
            detail="report fact snapshot is stale; regenerate the report before finalization",
        )

    template = repo.get_report_template(str(report["template_id"]))
    if (
        template is None
        or str(template["project_id"]) != str(report["project_id"])
        or int(template["version"]) != int(report["template_version"])
    ):
        raise HTTPException(status_code=409, detail="pinned report template version is unavailable")
    source_document = repo.get_document(str(template["source_document_id"]))
    if source_document is None or str(source_document["project_id"]) != str(report["project_id"]):
        raise HTTPException(status_code=409, detail="report template source is unavailable")
    try:
        template_bytes = read_source(str(template["source_document_id"]))
        if hashlib.sha256(template_bytes).hexdigest() != str(template["source_sha256"]):
            raise ValueError("report template source integrity check failed")
        facts_snapshot = report.get("facts_snapshot") or []
        allowed_fact_fields = {
            str(fact["fact_version_id"]): str(fact["field_code"])
            for fact in facts_snapshot
            if fact.get("status") == "confirmed"
            and fact.get("fact_version_id")
            and fact.get("field_code")
        }
        variable_mapping, field_values, ambiguous = resolve_template_values(
            template["variables"],
            facts_snapshot,
            subject_key=report.get("subject_key"),
            period_key=report.get("period_key"),
            currency=str(report.get("currency") or ""),
            consolidation_scope=str(report.get("consolidation_scope") or ""),
        )
        unresolved = [
            str(item["variable_name"])
            for item in template["variables"]
            if item["mapping_status"] == "pending"
            or (
                item["mapping_status"] == "mapped"
                and str(item["variable_name"]) not in variable_mapping
            )
        ]
        unresolved.extend(
            unresolved_docx_variables(template_bytes, variable_mapping, field_values)
        )
        if ambiguous:
            raise ValueError("report still contains ambiguous scoped facts")
        if unresolved:
            raise ValueError(
                "report still contains unresolved template variables: "
                + ", ".join(sorted(set(unresolved)))
            )

        final_sections = []
        for section in report.get("sections") or []:
            drafts = repo.list_chapter_drafts(report_id, str(section["section_code"]))
            if not drafts or drafts[0].get("status") != "accepted":
                raise ValueError(
                    f"section {section['section_code']} has no latest accepted chapter draft"
                )
            draft = drafts[0]
            input_snapshot = draft.get("input_snapshot") or {}
            evidence_manifest = input_snapshot.get("evidence_manifest") or {}
            section_fact_fields = {
                str(fact["fact_version_id"]): str(fact["field_code"])
                for fact in evidence_manifest.get("facts") or []
                if isinstance(fact, dict)
                and fact.get("fact_version_id")
                and fact.get("field_code")
            }
            numeric_warnings = validate_numeric_claims(
                str(draft.get("content_markdown") or ""),
                facts=evidence_manifest.get("facts") or [],
                citations=draft.get("citations") or [],
            )
            stored_warnings = set(str(item) for item in draft.get("warnings") or [])
            if any(item not in stored_warnings for item in numeric_warnings):
                raise ValueError(
                    f"section {section['section_code']} has unreviewed numeric or date claims"
                )
            for citation in draft.get("citations") or []:
                if not isinstance(citation, dict):
                    raise ValueError(
                        f"section {section['section_code']} contains an invalid citation"
                    )
                fact_id = str(citation.get("fact_version_id") or "")
                field_code = str(citation.get("field_code") or "")
                if (
                    not fact_id
                    or allowed_fact_fields.get(fact_id) != field_code
                    or section_fact_fields.get(fact_id) != field_code
                ):
                    raise ValueError(
                        f"section {section['section_code']} contains a citation "
                        "outside the report's confirmed fact snapshot"
                    )
            if draft.get("missing_data") or draft.get("warnings"):
                # These can only be accepted with a review comment; retain the
                # accepted content but do not silently suppress the warnings.
                pass
            final_sections.append(
                {
                    "section_code": section["section_code"],
                    "section_name": section["section_name"],
                    "ordinal": section["ordinal"],
                    "content_markdown": draft["content_markdown"],
                }
            )
        if not final_sections:
            raise ValueError("report has no sections to render")

        final_content = render_docx_with_chapter_sections(
            template_bytes,
            field_values,
            variable_mapping,
            final_sections,
        )
        if not final_content:
            raise ValueError("final report renderer produced an empty document")
        final_storage_key = write_report(
            str(report["project_id"]), report_id, final_content, stage="final"
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        finalized = repo.finalize_report(
            report_id=report_id,
            finalized_by=user.id,
            comment=body.comment,
            final_file_storage_key=final_storage_key,
            final_file_sha256=hashlib.sha256(final_content).hexdigest(),
            final_byte_size=len(final_content),
        )
    except ValueError as exc:
        delete_report(str(report["project_id"]), report_id, stage="final")
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if finalized is None:
        delete_report(str(report["project_id"]), report_id, stage="final")
        raise HTTPException(status_code=404, detail="report not found")
    return {"report": finalized, "events": repo.list_report_workflow_events(report_id)}


@router.get("/reports/{report_id}/workflow-events")
async def list_report_workflow_events(
    report_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _report_or_404(repo, report_id, user)
    return {"items": repo.list_report_workflow_events(report_id)}


@router.get("/reports/{report_id}/issues")
async def list_report_issues(
    report_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _report_or_404(repo, report_id, user)
    return {"items": repo.list_report_issues(report_id)}


@router.post("/reports/{report_id}/issues", status_code=201)
async def create_report_issue(
    report_id: str,
    body: ReportIssueCreate,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    report = _report_or_404(repo, report_id, user)
    _require_project_roles(
        repo, str(report["project_id"]), user, {"independent_reviewer", "professional_reviewer"}
    )
    try:
        issue = repo.create_report_issue(
            report_id=report_id,
            title=body.title,
            description=body.description,
            severity=body.severity,
            section_code=body.section_code,
            assigned_to=body.assigned_to,
            created_by=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"issue": issue, "events": repo.list_report_issue_events(str(issue["issue_id"]))}


@router.post("/report-issues/{issue_id}/update")
async def update_report_issue(
    issue_id: str,
    body: ReportIssueUpdate,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    issue = repo.get_report_issue(issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="report issue not found")
    _report_or_404(repo, str(issue["report_id"]), user)
    try:
        updated = repo.update_report_issue(
            issue_id=issue_id,
            decision=body.decision,
            response_text=body.response_text,
            comment=body.comment,
            actor_user_id=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="report issue not found")
    return {"issue": updated, "events": repo.list_report_issue_events(issue_id)}


@router.get("/report-issues/{issue_id}/events")
async def list_report_issue_events(
    issue_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    issue = repo.get_report_issue(issue_id)
    if issue is None:
        raise HTTPException(status_code=404, detail="report issue not found")
    _report_or_404(repo, str(issue["report_id"]), user)
    return {"items": repo.list_report_issue_events(issue_id)}


@router.get("/reports/{report_id}")
async def get_project_report(
    report_id: str, server: OctopServer = Depends(get_server), user: User = Depends(current_user)
) -> dict[str, Any]:
    repo = _repo(server)
    report = repo.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    _report_or_404(repo, report_id, user)
    return {"report": report}


@router.get("/reports/{report_id}/download")
async def download_project_report(
    report_id: str, server: OctopServer = Depends(get_server), user: User = Depends(current_user)
) -> Any:
    repo = _repo(server)
    report = repo.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    _report_or_404(repo, report_id, user)
    final_key_suffix = f"/{report_id}-final.docx"
    report_stage = (
        "final"
        if report.get("workflow_status") == "finalized"
        and str(report.get("file_storage_key") or "").endswith(final_key_suffix)
        else "draft"
    )
    try:
        content = read_report(
            str(report["project_id"]), report_id, stage=report_stage
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="generated report file not found") from exc
    if hashlib.sha256(content).hexdigest() != report["file_sha256"]:
        raise HTTPException(status_code=500, detail="generated report integrity check failed")
    file_stage = "final" if report.get("workflow_status") == "finalized" else "draft"
    filename = f"asset-review-report-{report_id}-{file_stage}-v{report['version']}.docx"
    return StreamingResponse(
        BytesIO(content),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/projects/{project_id}/unmatched-model-invocations")
async def list_project_unmatched_model_invocations(
    project_id: str,
    model_ref: str | None = None,
    pricing_status: str | None = None,
    created_after: int | None = Query(default=None, ge=0),
    created_before: int | None = Query(default=None, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    try:
        return repo.list_unbilled_model_invocations(
            project_id=project_id,
            model_ref=model_ref,
            pricing_status=pricing_status,
            created_after=created_after,
            created_before=created_before,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/billing-analytics")
async def summarize_project_billing_analytics(
    project_id: str,
    provider_key: str | None = None,
    mapping_id: str | None = None,
    import_id: str | None = None,
    model_ref: str | None = None,
    currency: str | None = None,
    match_status: str | None = None,
    created_after: int | None = Query(default=None, ge=0),
    created_before: int | None = Query(default=None, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return project-authorized billing, reconciliation and usage comparisons."""
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    if import_id and repo.get_billing_import(project_id=project_id, import_id=import_id) is None:
        raise HTTPException(status_code=404, detail="billing import not found")
    try:
        return repo.summarize_billing_imports(
            project_id=project_id,
            provider_key=provider_key,
            mapping_id=mapping_id,
            import_id=import_id,
            model_ref=model_ref,
            currency=currency,
            match_status=match_status,
            created_after=created_after,
            created_before=created_before,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/configurations", status_code=201)
async def create_configuration_revision(
    body: ConfigurationRevisionCreate,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="administrator access required")
    repo = _repo(server)
    try:
        revision = repo.create_configuration_revision(
            owner_user_id=body.owner_user_id or user.id,
            config_type=body.config_type,
            config_key=body.config_key,
            configuration=body.configuration,
            schema_version=body.schema_version,
            created_by=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"revision": revision}


@router.get("/configurations")
async def list_configuration_revisions(
    config_type: str | None = Query(default=None, min_length=1, max_length=128),
    config_key: str | None = Query(default=None, min_length=1, max_length=200),
    owner_user_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    if not user.is_admin:
        if owner_user_id is None or owner_user_id != user.id:
            raise HTTPException(status_code=403, detail="configuration owner access required")
        owner_user_id = user.id
    revisions = _repo(server).list_configuration_revisions(
        owner_user_id=owner_user_id,
        config_type=config_type,
        config_key=config_key,
        limit=limit + 1,
        offset=offset,
    )
    return {
        "revisions": revisions[:limit],
        "has_more": len(revisions) > limit,
        "limit": limit,
        "offset": offset,
    }


@router.get("/configurations/{revision_id}")
async def get_configuration_revision(
    revision_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    revision = _repo(server).get_configuration_revision(revision_id)
    if revision is None or (
        not user.is_admin and int(revision["owner_user_id"]) != user.id
    ):
        raise HTTPException(status_code=404, detail="configuration revision not found")
    return {
        "revision": revision,
        "events": _repo(server).list_configuration_events(revision_id),
        "validation_runs": _repo(server).list_configuration_validation_runs(revision_id),
    }


@router.post("/configurations/{revision_id}/testing")
async def start_configuration_testing(
    revision_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="administrator access required")
    repo = _repo(server)
    revision = repo.get_configuration_revision(revision_id)
    if revision is None or (
        not user.is_admin and int(revision["owner_user_id"]) != user.id
    ):
        raise HTTPException(status_code=404, detail="configuration revision not found")
    try:
        result = repo.transition_configuration_revision(
            revision_id, target_status="testing", actor_user_id=user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"revision": result}


@router.post("/configurations/{revision_id}/validate")
async def validate_configuration_revision(
    revision_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="administrator access required")
    repo = _repo(server)
    revision = repo.get_configuration_revision(revision_id)
    if revision is None or (
        not user.is_admin and int(revision["owner_user_id"]) != user.id
    ):
        raise HTTPException(status_code=404, detail="configuration revision not found")
    from octop.infra.asset_review.configuration_service import (  # noqa: PLC0415
        ConfigurationService,
    )
    service = ConfigurationService(repo, server.asset_review_configuration_schemas)
    try:
        run = service.validate_revision(revision_id, executed_by=user.id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"validation_run": run}


@router.post("/configurations/{revision_id}/submit")
async def submit_configuration_for_approval(
    revision_id: str,
    body: ConfigurationLifecycleComment,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="administrator access required")
    repo = _repo(server)
    revision = repo.get_configuration_revision(revision_id)
    if revision is None or (
        not user.is_admin and int(revision["owner_user_id"]) != user.id
    ):
        raise HTTPException(status_code=404, detail="configuration revision not found")
    from octop.infra.asset_review.configuration_service import (  # noqa: PLC0415
        ConfigurationService,
    )
    service = ConfigurationService(repo, server.asset_review_configuration_schemas)
    try:
        result = service.submit_for_approval(
            revision_id, actor_user_id=user.id, comment=body.comment
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"revision": result}


@router.post("/configurations/{revision_id}/publish")
async def publish_configuration_revision(
    revision_id: str,
    body: ConfigurationLifecycleComment,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="administrator access required")
    repo = _repo(server)
    revision = repo.get_configuration_revision(revision_id)
    if revision is None or (
        not user.is_admin and int(revision["owner_user_id"]) != user.id
    ):
        raise HTTPException(status_code=404, detail="configuration revision not found")
    from octop.infra.asset_review.configuration_service import (  # noqa: PLC0415
        ConfigurationService,
    )
    service = ConfigurationService(repo, server.asset_review_configuration_schemas)
    try:
        result = service.publish(
            revision_id, approver_user_id=user.id, comment=body.comment
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"revision": result}


@router.post("/configurations/{revision_id}/retire")
async def retire_configuration_revision(
    revision_id: str,
    body: ConfigurationLifecycleComment,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="administrator access required")
    repo = _repo(server)
    revision = repo.get_configuration_revision(revision_id)
    if revision is None or (
        not user.is_admin and int(revision["owner_user_id"]) != user.id
    ):
        raise HTTPException(status_code=404, detail="configuration revision not found")
    try:
        result = repo.transition_configuration_revision(
            revision_id,
            target_status="retired",
            actor_user_id=user.id,
            comment=body.comment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"revision": result}


@router.post("/configurations/{revision_id}/rollback", status_code=201)
async def rollback_configuration_revision(
    revision_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="administrator access required")
    repo = _repo(server)
    source = repo.get_configuration_revision(revision_id)
    if source is None or (
        not user.is_admin and int(source["owner_user_id"]) != user.id
    ):
        raise HTTPException(status_code=404, detail="configuration revision not found")
    from octop.infra.asset_review.configuration_service import (  # noqa: PLC0415
        ConfigurationService,
    )
    service = ConfigurationService(repo, server.asset_review_configuration_schemas)
    try:
        revision = service.rollback_to_revision(revision_id, created_by=user.id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"revision": revision}


@router.post("/projects/{project_id}/configurations/{revision_id}/bind", status_code=201)
async def bind_configuration_to_project(
    project_id: str,
    revision_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    revision = repo.get_configuration_revision(revision_id)
    if revision is None:
        raise HTTPException(status_code=404, detail="configuration revision not found")
    if int(revision["owner_user_id"]) != int(
        repo.get_project(project_id)["owner_user_id"]
    ):
        raise HTTPException(status_code=404, detail="configuration revision not found")
    try:
        binding = repo.bind_project_configuration(
            project_id=project_id,
            revision_id=revision_id,
            bound_by=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"binding": binding}


@router.get("/projects/{project_id}/configurations/available")
async def list_project_available_configuration_revisions(
    project_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    project = _project_or_404(repo, project_id, user)
    revisions = repo.list_configuration_revisions(
        owner_user_id=int(project["owner_user_id"]),
        status="published",
        exclude_config_type="configuration_schema",
        limit=limit + 1,
        offset=offset,
    )
    return {
        "revisions": revisions[:limit],
        "has_more": len(revisions) > limit,
        "limit": limit,
        "offset": offset,
    }


@router.get("/projects/{project_id}/configurations/{config_type}/{config_key}")
async def get_project_configuration_binding(
    project_id: str,
    config_type: str,
    config_key: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    binding = repo.get_project_configuration_binding_by_key(
        project_id,
        config_type=config_type,
        config_key=config_key,
    )
    if binding is None:
        raise HTTPException(status_code=404, detail="project configuration binding not found")
    return {"binding": binding}


@router.get("/projects/{project_id}/available-standard-packages")
async def list_project_available_standard_packages(
    project_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    project = _project_or_404(repo, project_id, user)
    result = repo.list_standard_packages_page(
        user_id=int(project["owner_user_id"]),
        limit=limit,
        offset=offset,
        status="active",
    )
    return result


@router.get("/projects/{project_id}/standard-package-binding")
async def get_project_standard_package_binding(
    project_id: str,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    return {
        "binding": repo.get_current_project_standard_package_binding(project_id)
    }


@router.get("/projects/{project_id}/standard-package-bindings")
async def list_project_standard_package_bindings(
    project_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    bindings = repo.list_project_standard_package_bindings(
        project_id, limit=limit + 1, offset=offset
    )
    total = repo.count_project_standard_package_bindings(project_id)
    return {
        "bindings": bindings[:limit],
        "total": total,
        "has_more": len(bindings) > limit,
        "limit": limit,
        "offset": offset,
    }


@router.post("/projects/{project_id}/standard-package-binding", status_code=201)
async def bind_standard_package_to_project(
    project_id: str,
    payload: ProjectStandardPackageBind,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        binding = repo.bind_project_standard_package(
            project_id, payload.package_id, bound_by=user.id
        )
    except ValueError as exc:
        if str(exc) in {
            "project not found",
            "standard package not found",
            "standard package belongs to a different institution",
        }:
            raise HTTPException(status_code=404, detail="standard package not found") from exc
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"binding": binding}


@router.post("/projects/{project_id}/standard-package-binding/rollback", status_code=201)
async def rollback_project_standard_package_binding(
    project_id: str,
    payload: ProjectStandardPackageRollback,
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _require_project_manager(repo, project_id, user)
    try:
        binding = repo.rollback_project_standard_package_binding(
            project_id,
            payload.binding_id,
            rolled_back_by=user.id,
        )
    except ValueError as exc:
        if "history was not found" in str(exc) or str(exc) == "project not found":
            raise HTTPException(
                status_code=404, detail="project standard binding not found"
            ) from exc
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"binding": binding}


@router.get("/projects/{project_id}/configurations")
async def list_project_configuration_bindings(
    project_id: str,
    config_type: str | None = Query(default=None, min_length=1, max_length=128),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    server: OctopServer = Depends(get_server),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    repo = _repo(server)
    _project_or_404(repo, project_id, user)
    bindings = repo.list_project_configuration_bindings(
        project_id,
        config_type=config_type,
        limit=limit + 1,
        offset=offset,
    )
    return {
        "bindings": bindings[:limit],
        "has_more": len(bindings) > limit,
        "limit": limit,
        "offset": offset,
    }
