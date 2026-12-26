from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.requests import Request
from fastapi import HTTPException

from octop.api.routers.asset_review import (
    BillingImportWrite,
    BillingImportBatchWrite,
    BillingMappingWrite,
    BillingLineReviewWrite,
    review_project_billing_import_line,
    create_project_billing_import,
    create_project_billing_import_batch,
    retry_project_billing_import_batch_item,
    recover_stale_project_billing_import_batch_items,
    create_project_billing_file_import,
    preview_project_billing_file_mapping,
    inspect_project_billing_workbook,
    list_project_billing_mapping_profile_events,
    validate_project_billing_mapping_profile,
    publish_project_billing_mapping_profile,
    disable_project_billing_mapping_profile,
    list_project_billing_mapping_validations,
    list_project_billing_import_lines,
    reconcile_project_billing_import,
    save_project_billing_mapping_profile,
    summarize_project_billing_analytics,
    export_project_billing_import,
    list_project_unmatched_model_invocations,
    generate_project_billing_review_tasks,
    bulk_assign_project_billing_review_tasks,
    BillingReviewTaskBulkAssign,
    list_project_billing_review_tasks,
    get_project_billing_review_task_detail,
    update_project_billing_review_task,
    list_project_billing_review_task_events,
    create_project_billing_review_task_note,
    list_project_billing_review_task_notes,
    BillingReviewTaskNoteWrite,
    upload_project_billing_review_task_evidence,
    list_project_billing_review_task_evidence,
    download_project_billing_review_task_evidence,
    BillingReviewTaskGenerate,
    BillingReviewTaskWrite,
    BillingSlaPolicyWrite,
    BillingSlaNotificationRuleWrite,
    BillingTaskExtensionRequestWrite,
    BillingNotificationReplayWrite,
    BillingTaskExtensionDecisionWrite,
    save_project_billing_sla_policy,
    save_project_billing_sla_notification_rule,
    list_project_billing_sla_notification_rules,
    list_project_billing_sla_notification_rule_revisions,
    evaluate_project_billing_sla_notifications,
    list_project_billing_notifications,
    list_project_billing_notification_events,
    get_project_billing_notification_delivery_summary,
    get_asset_review_notification_worker_health,
    list_notification_worker_health,
    replay_project_billing_notification,
    list_project_billing_sla_policies,
    list_project_billing_sla_policy_revisions,
    list_project_overdue_billing_review_tasks,
    summarize_project_billing_review_sla,
    create_project_billing_task_extension_request,
    list_project_billing_task_extension_requests,
    decide_project_billing_task_extension_request,
    list_project_billing_task_extension_events,
)
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int) -> User:
    return User(
        id=user_id,
        username=f"billing-api-user-{user_id}",
        role="user",
        display_name=None,
    )


@pytest.mark.asyncio
async def test_billing_import_api_enforces_project_scope_and_manager_writes(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "model-billing-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="billing-api-owner", password_hash="hash", role="user"
    )
    outsider_id = users.create(
        username="billing-api-outsider", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Billing API project",
        project_type="configurable",
    )
    project_id = str(project["project_id"])
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    mapping_result = await save_project_billing_mapping_profile(
        project_id=project_id,
        body=BillingMappingWrite(
            provider_key="provider.custom",
            model_provider_name="local-provider",
            mapping_version="v1",
            field_map={
                "external_record_key": "id",
                "model_ref": "model",
                "operation": "operation",
                "occurred_at": "timestamp",
                "currency": "currency",
                "amount": "amount",
            },
        ),
        server=server,
        user=_user(owner_id),
    )
    mapping = mapping_result["mapping"]
    assert mapping["enabled"] is False
    with pytest.raises(HTTPException) as direct_publish_denied:
        await save_project_billing_mapping_profile(
            project_id=project_id,
            body=BillingMappingWrite(
                provider_key="provider.bypass", mapping_version="v1",
                field_map={
                    "external_record_key": "id", "model_ref": "model",
                    "operation": "operation", "occurred_at": "timestamp",
                    "currency": "currency", "amount": "amount",
                },
                enabled=True,
            ),
            server=server, user=_user(owner_id),
        )
    assert direct_publish_denied.value.status_code == 422
    validation_records = [{
        "id": "validation-row", "model": "local/model", "operation": "generation",
        "timestamp": 1800000000, "currency": "USD", "amount": "0.10",
    }]
    repo.validate_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping["mapping_id"], actor_user_id=owner_id,
        source_filename="validation.json", source_sha256=hashlib.sha256(b"validation").hexdigest(),
        records=validation_records,
    )
    mapping = repo.publish_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping["mapping_id"], actor_user_id=owner_id,
    )
    with pytest.raises(HTTPException) as mapping_denied:
        await save_project_billing_mapping_profile(
            project_id=project_id,
            body=BillingMappingWrite(
                provider_key="provider.custom",
                mapping_version="v2",
                field_map={
                    "external_record_key": "id",
                    "model_ref": "model",
                    "operation": "operation",
                    "occurred_at": "timestamp",
                    "currency": "currency",
                    "amount": "amount",
                },
            ),
            server=server,
            user=_user(outsider_id),
        )
    assert mapping_denied.value.status_code == 404

    body = BillingImportWrite(
        mapping_id=mapping["mapping_id"],
        source_filename="billing.json",
        records=[{
            "id": "record-1",
            "model": "local/model",
            "operation": "generation",
            "timestamp": 1800000000,
            "currency": "USD",
            "amount": "0.10",
        }],
    )
    result = await create_project_billing_import(
        project_id=project_id,
        body=body,
        server=server,
        user=_user(owner_id),
    )
    import_id = result["import"]["import_id"]
    repeated = await create_project_billing_import(
        project_id=project_id,
        body=body,
        server=server,
        user=_user(owner_id),
    )
    assert repeated["import"]["import_id"] == import_id
    lines = await list_project_billing_import_lines(
        project_id=project_id,
        import_id=import_id,
        match_status="pending",
        limit=10,
        offset=0,
        server=server,
        user=_user(owner_id),
    )
    assert lines["total"] == 1
    assert lines["items"][0]["external_record_key"] == "record-1"

    with pytest.raises(HTTPException) as denied:
        await create_project_billing_import(
            project_id=project_id,
            body=body,
            server=server,
            user=_user(outsider_id),
        )
    assert denied.value.status_code == 404
    pool.close()


@pytest.mark.asyncio
async def test_billing_mapping_api_persists_explicit_model_provider_name(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "model-billing-provider-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="billing-provider-owner", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(owner_user_id=owner_id, name="Provider association", project_type="configurable")
    result = await save_project_billing_mapping_profile(
        project_id=str(project["project_id"]),
        body=BillingMappingWrite(
            provider_key="billing-export-source", model_provider_name="platform-provider",
            mapping_version="v1",
            field_map={
                "external_record_key": "id", "model_ref": "model", "operation": "operation",
                "occurred_at": "timestamp", "currency": "currency", "amount": "amount",
            },
        ),
        server=SimpleNamespace(services=SimpleNamespace(db=pool)),
        user=_user(owner_id),
    )
    assert result["mapping"]["mapping"]["model_provider_name"] == "platform-provider"
    pool.close()


@pytest.mark.asyncio
async def test_billing_reconciliation_api_returns_safe_unmatched_classification(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "model-billing-reconcile-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="billing-reconcile-owner", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(owner_user_id=owner_id, name="Reconcile API", project_type="configurable")
    project_id = str(project["project_id"])
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="billing-feed",
        model_provider_name="platform-provider", mapping_version="v1",
        field_map={
            "external_record_key": "id", "provider_request_id": "request_id",
            "model_ref": "model", "operation": "operation", "occurred_at": "timestamp",
            "currency": "currency", "amount": "amount",
        },
    )
    records = [{
        "id": "row-1", "request_id": "missing-request", "model": "platform-provider/model",
        "operation": "generation", "timestamp": 1800000000, "currency": "USD", "amount": "0.1",
    }]
    import hashlib, json
    digest = hashlib.sha256(json.dumps(records, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    staged = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="billing.json", source_sha256=digest, records=records,
    )
    result = await reconcile_project_billing_import(
        project_id=project_id, import_id=staged["import_id"],
        server=SimpleNamespace(services=SimpleNamespace(db=pool)), user=_user(owner_id),
    )
    assert result["counts"]["unmatched"] == 1
    pool.close()


@pytest.mark.asyncio
async def test_billing_line_review_api_records_manual_confirmation(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "billing-line-review-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="billing-review-api-owner", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(owner_user_id=owner_id, name="Manual review API", project_type="configurable")
    project_id = str(project["project_id"])
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="feed",
        model_provider_name="provider", mapping_version="v1",
        field_map={"external_record_key": "id", "currency": "currency", "amount": "amount"},
    )
    records = [{"id": "api-review-row", "currency": "USD", "amount": "0.1"}]
    import hashlib, json
    digest = hashlib.sha256(json.dumps(records, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    staged = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="feed.json", source_sha256=digest, records=records,
    )
    repo.reconcile_billing_import(
        project_id=project_id, import_id=staged["import_id"], actor_user_id=owner_id,
    )
    line = repo.list_billing_import_lines(project_id=project_id, import_id=staged["import_id"], limit=10)["items"][0]
    invocation = repo.record_model_invocation(
        project_id=project_id, report_id=None, actor_user_id=owner_id,
        model_ref="provider/model", operation="generation", status="succeeded", latency_ms=1,
    )
    result = await review_project_billing_import_line(
        project_id=project_id, import_id=staged["import_id"], line_id=line["line_id"],
        body=BillingLineReviewWrite(
            decision="confirm", invocation_id=invocation["invocation_id"],
            rationale="核对原始调用记录",
        ),
        server=SimpleNamespace(services=SimpleNamespace(db=pool)), user=_user(owner_id),
    )
    assert result["match_status"] == "matched"
    pool.close()


@pytest.mark.asyncio
async def test_billing_file_import_api_parses_csv_and_uses_selected_mapping(tmp_path: Path) -> None:
    from starlette.requests import Request

    pool = SqlitePool(tmp_path / "billing-file-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="billing-file-owner", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="CSV billing import", project_type="configurable"
    )
    project_id = str(project["project_id"])
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="custom-feed",
        mapping_version="v1",
        field_map={
            "external_record_key": "Record ID", "model_ref": "Model",
            "operation": "Operation", "occurred_at": "Timestamp",
            "currency": "Currency", "amount": "Amount",
        },
    )
    payload = b"Record ID,Model,Operation,Timestamp,Currency,Amount\nr-1,m/model,generate,1800000000,USD,0.1\n"
    delivered = False

    async def receive():
        nonlocal delivered
        if delivered:
            return {"type": "http.request", "body": b"", "more_body": False}
        delivered = True
        return {"type": "http.request", "body": payload, "more_body": False}

    request = Request(
        {"type": "http", "method": "POST", "path": "/", "headers": []},
        receive,
    )
    result = await create_project_billing_file_import(
        project_id=project_id, request=request, mapping_id=mapping["mapping_id"],
        filename="provider-export.csv", sheet_name=None,
        server=SimpleNamespace(services=SimpleNamespace(db=pool)), user=_user(owner_id),
    )
    assert result["parsed_record_count"] == 1
    lines = repo.list_billing_import_lines(
        project_id=project_id, import_id=result["import"]["import_id"], limit=10,
    )
    assert lines["items"][0]["external_record_key"] == "r-1"
    pool.close()


@pytest.mark.asyncio
async def test_billing_workbook_inspection_api_returns_sheets_without_staging_import(
    tmp_path: Path,
) -> None:
    from io import BytesIO
    from openpyxl import Workbook
    from starlette.requests import Request

    pool = SqlitePool(tmp_path / "billing-workbook-inspection.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="billing-sheet-owner", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(owner_user_id=owner_id, name="Workbook inspection", project_type="configurable")
    workbook = Workbook()
    workbook.active.title = "Usage"
    workbook.active.append(["id", "amount"])
    workbook.active.append(["row-1", 0.1])
    workbook.create_sheet("Credits").append(["id", "amount"])
    stream = BytesIO()
    workbook.save(stream)
    payload = stream.getvalue()
    delivered = False

    async def receive():
        nonlocal delivered
        if delivered:
            return {"type": "http.request", "body": b"", "more_body": False}
        delivered = True
        return {"type": "http.request", "body": payload, "more_body": False}

    request = Request({"type": "http", "method": "POST", "path": "/", "headers": []}, receive)
    result = await inspect_project_billing_workbook(
        project_id=str(project["project_id"]), request=request, filename="usage.xlsx",
        server=SimpleNamespace(services=SimpleNamespace(db=pool)), user=_user(owner_id),
    )
    assert result["requires_selection"] is True
    assert [sheet["name"] for sheet in result["worksheets"]] == ["Usage", "Credits"]
    assert repo.list_billing_imports(project_id=str(project["project_id"]), limit=10, offset=0)["total"] == 0
    pool.close()


@pytest.mark.asyncio
async def test_billing_file_import_api_rejects_unsupported_extension(tmp_path: Path) -> None:
    from starlette.requests import Request

    pool = SqlitePool(tmp_path / "billing-file-invalid-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="billing-file-invalid-owner", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Invalid billing file", project_type="configurable"
    )
    mapping = repo.save_billing_mapping_profile(
        project_id=str(project["project_id"]), actor_user_id=owner_id,
        provider_key="feed", mapping_version="v1",
        field_map={"external_record_key": "id", "currency": "currency", "amount": "amount"},
    )

    async def receive():
        return {"type": "http.request", "body": b"data", "more_body": False}

    request = Request(
        {"type": "http", "method": "POST", "path": "/", "headers": []}, receive,
    )
    with pytest.raises(HTTPException) as invalid_file:
        await create_project_billing_file_import(
            project_id=str(project["project_id"]), request=request,
            mapping_id=mapping["mapping_id"], filename="billing.json", sheet_name=None,
            server=SimpleNamespace(services=SimpleNamespace(db=pool)), user=_user(owner_id),
        )
    assert invalid_file.value.status_code == 422
    pool.close()


@pytest.mark.asyncio
async def test_billing_file_mapping_preview_does_not_persist_import(tmp_path: Path) -> None:
    from starlette.requests import Request

    pool = SqlitePool(tmp_path / "billing-preview.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="billing-preview-owner", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Billing preview", project_type="configurable"
    )
    project_id = str(project["project_id"])
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="preview-feed",
        mapping_version="v1",
        field_map={
            "external_record_key": "Record ID", "model_ref": "Model",
            "operation": "Operation", "occurred_at": "Timestamp",
            "currency": "Currency", "amount": "Amount",
        },
    )
    payload = b"Record ID,Model,Operation,Timestamp,Currency,Amount\nr-1,m/model,generate,1800000000,USD,0.1\n"
    delivered = False

    async def receive():
        nonlocal delivered
        if delivered:
            return {"type": "http.request", "body": b"", "more_body": False}
        delivered = True
        return {"type": "http.request", "body": payload, "more_body": False}

    request = Request(
        {"type": "http", "method": "POST", "path": "/", "headers": []}, receive,
    )
    result = await preview_project_billing_file_mapping(
        project_id=project_id, request=request, mapping_id=mapping["mapping_id"],
        filename="preview.csv", sheet_name=None, sample_limit=10,
        server=SimpleNamespace(services=SimpleNamespace(db=pool)), user=_user(owner_id),
    )
    assert result["persisted"] is False
    assert result["total_record_count"] == 1
    assert result["samples"][0]["normalized"]["model_ref"] == "m/model"
    assert repo.list_billing_imports(project_id=project_id, limit=10, offset=0)["total"] == 0
    pool.close()


@pytest.mark.asyncio
async def test_billing_mapping_lifecycle_history_is_project_scoped(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "billing-mapping-events-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="billing-mapping-events-owner", password_hash="hash", role="user"
    )
    outsider_id = users.create(
        username="billing-mapping-events-outsider", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Mapping lifecycle", project_type="configurable"
    )
    project_id = str(project["project_id"])
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id,
        actor_user_id=owner_id,
        provider_key="provider.audit",
        mapping_version="v1",
        field_map={
            "external_record_key": "id",
            "model_ref": "model",
            "operation": "operation",
            "occurred_at": "timestamp",
            "currency": "currency",
            "amount": "amount",
        },
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    history = await list_project_billing_mapping_profile_events(
        project_id=project_id,
        mapping_id=mapping["mapping_id"],
        limit=10,
        offset=0,
        server=server,
        user=_user(owner_id),
    )
    assert history["total"] == 1
    assert history["items"][0]["event_type"] == "created"

    with pytest.raises(HTTPException) as denied:
        await list_project_billing_mapping_profile_events(
            project_id=project_id,
            mapping_id=mapping["mapping_id"],
            limit=10,
            offset=0,
            server=server,
            user=_user(outsider_id),
        )
    assert denied.value.status_code == 404
    pool.close()


@pytest.mark.asyncio
async def test_billing_mapping_validation_api_records_full_file_and_publish_requires_pass(
    tmp_path: Path,
) -> None:
    from starlette.requests import Request

    pool = SqlitePool(tmp_path / "billing-mapping-validation-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="billing-mapping-validation-owner", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Mapping validation API", project_type="configurable"
    )
    project_id = str(project["project_id"])
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="provider.api-validation",
        mapping_version="v1",
        field_map={
            "external_record_key": "id", "model_ref": "model", "operation": "operation",
            "occurred_at": "timestamp", "currency": "currency", "amount": "amount",
        },
        enabled=False,
    )
    payload = (
        b"id,model,operation,timestamp,currency,amount\n"
        b"row-1,model/a,generation,1800000000,USD,0.12\n"
        b"row-2,model/b,generation,1800000001,USD,0.23\n"
    )
    delivered = False

    async def receive():
        nonlocal delivered
        if delivered:
            return {"type": "http.request", "body": b"", "more_body": False}
        delivered = True
        return {"type": "http.request", "body": payload, "more_body": False}

    request = Request(
        {"type": "http", "method": "POST", "path": "/", "headers": []}, receive,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    validation = await validate_project_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping["mapping_id"], request=request,
        filename="provider.csv", sheet_name=None, server=server, user=_user(owner_id),
    )
    assert validation["validation"]["validation_status"] == "passed"
    assert validation["validation"]["record_count"] == 2
    assert repo.list_billing_imports(project_id=project_id, limit=10, offset=0)["total"] == 0
    history = await list_project_billing_mapping_validations(
        project_id=project_id, mapping_id=mapping["mapping_id"], limit=10, offset=0,
        server=server, user=_user(owner_id),
    )
    assert history["total"] == 1
    published = await publish_project_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping["mapping_id"],
        server=server, user=_user(owner_id),
    )
    assert published["mapping"]["enabled"] is True
    disabled = await disable_project_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping["mapping_id"],
        server=server, user=_user(owner_id),
    )
    assert disabled["mapping"]["enabled"] is False
    republished = await publish_project_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping["mapping_id"],
        server=server, user=_user(owner_id),
    )
    assert republished["mapping"]["enabled"] is True
    pool.close()


@pytest.mark.asyncio
async def test_billing_import_batch_api_tracks_success_and_file_failure(tmp_path: Path) -> None:
    from starlette.requests import Request

    pool = SqlitePool(tmp_path / "billing-batch-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="billing-batch-owner", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Persistent billing batch", project_type="configurable",
    )
    project_id = str(project["project_id"])
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="batch-feed",
        mapping_version="v1",
        field_map={
            "external_record_key": "Record ID", "model_ref": "Model",
            "operation": "Operation", "occurred_at": "Timestamp",
            "currency": "Currency", "amount": "Amount",
        },
        enabled=True,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    created = await create_project_billing_import_batch(
        project_id=project_id,
        body=BillingImportBatchWrite(
            mapping_id=mapping["mapping_id"],
            items=[
                {"source_filename": "good.csv", "source_sheet_name": ""},
                {"source_filename": "bad.txt", "source_sheet_name": ""},
            ],
        ),
        server=server,
        user=_user(owner_id),
    )
    batch = created["batch"]
    good, bad = batch["items"]
    payload = b"Record ID,Model,Operation,Timestamp,Currency,Amount\nr-1,m/model,generate,1800000000,USD,0.1\n"
    delivered = False

    async def receive_good():
        nonlocal delivered
        if delivered:
            return {"type": "http.request", "body": b"", "more_body": False}
        delivered = True
        return {"type": "http.request", "body": payload, "more_body": False}

    good_request = Request(
        {"type": "http", "method": "POST", "path": "/", "headers": []}, receive_good,
    )
    good_result = await create_project_billing_file_import(
        project_id=project_id, request=good_request, mapping_id=mapping["mapping_id"],
        filename="good.csv", sheet_name=None, batch_id=batch["batch_id"],
        batch_item_id=good["batch_item_id"], server=server, user=_user(owner_id),
    )
    assert good_result["parsed_record_count"] == 1

    async def receive_bad():
        return {"type": "http.request", "body": b"not a csv", "more_body": False}

    bad_request = Request(
        {"type": "http", "method": "POST", "path": "/", "headers": []}, receive_bad,
    )
    with pytest.raises(HTTPException) as failure:
        await create_project_billing_file_import(
            project_id=project_id, request=bad_request, mapping_id=mapping["mapping_id"],
            filename="bad.txt", sheet_name=None, batch_id=batch["batch_id"],
            batch_item_id=bad["batch_item_id"], server=server, user=_user(owner_id),
        )
    assert failure.value.status_code == 422
    persisted = repo.get_billing_import_batch(project_id=project_id, batch_id=batch["batch_id"])
    assert persisted is not None
    assert persisted["status"] == "partial"
    assert persisted["succeeded_files"] == 1
    assert persisted["failed_files"] == 1
    assert persisted["items"][0]["import_id"] == good_result["import"]["import_id"]
    assert persisted["items"][1]["status"] == "failed"
    assert persisted["items"][1]["error_message"]
    retried = await retry_project_billing_import_batch_item(
        project_id=project_id, batch_id=batch["batch_id"],
        batch_item_id=bad["batch_item_id"], server=server, user=_user(owner_id),
    )
    assert retried["batch"]["items"][1]["status"] == "pending"
    recovered = await recover_stale_project_billing_import_batch_items(
        project_id=project_id, stale_after_seconds=60, batch_id=batch["batch_id"],
        server=server, user=_user(owner_id),
    )
    assert recovered["recovered_count"] == 0
    pool.close()


@pytest.mark.asyncio
async def test_billing_analytics_api_enforces_project_scope_and_filters(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "billing-analytics-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="billing-analytics-owner", password_hash="hash", role="user")
    outsider_id = users.create(username="billing-analytics-outsider", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Billing analytics", project_type="configurable",
    )
    project_id = str(project["project_id"])
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="provider.analytics",
        mapping_version="v1",
        field_map={
            "external_record_key": "id", "model_ref": "model", "operation": "operation",
            "occurred_at": "timestamp", "currency": "currency", "amount": "amount",
        },
        enabled=True,
    )
    repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="analytics.csv", source_sha256=hashlib.sha256(b"analytics-api").hexdigest(),
        records=[{
            "id": "row-1", "model": "model/a", "operation": "generation",
            "timestamp": 1800000000, "currency": "USD", "amount": "1.25",
        }],
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    summary = await summarize_project_billing_analytics(
        project_id=project_id, provider_key="provider.analytics", currency="USD",
        server=server, user=_user(owner_id),
    )
    assert summary["total_lines"] == 1
    assert summary["by_currency"][0]["billed_amount"] == "1.25"
    with pytest.raises(HTTPException) as denied:
        await summarize_project_billing_analytics(
            project_id=project_id, server=server, user=_user(outsider_id),
        )
    assert denied.value.status_code == 404
    pool.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("export_type,expected_header", [
    ("raw", "record_index,external_record_key,raw_record"),
    ("normalized", "record_index,external_record_key,provider_request_id,model_ref"),
    ("reconciliation", "match_status,matched_invocation_id,discrepancy"),
])
async def test_billing_import_csv_exports_are_project_scoped_and_spreadsheet_safe(
    tmp_path: Path, export_type: str, expected_header: str,
) -> None:
    pool = SqlitePool(tmp_path / f"billing-export-{export_type}.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username=f"billing-export-owner-{export_type}", password_hash="hash", role="user")
    outsider_id = users.create(username=f"billing-export-outsider-{export_type}", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Billing export", project_type="configurable",
    )
    project_id = str(project["project_id"])
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="provider.export",
        mapping_version="v1",
        field_map={
            "external_record_key": "id", "model_ref": "model", "operation": "operation",
            "occurred_at": "timestamp", "currency": "currency", "amount": "amount",
        },
        enabled=True,
    )
    imported = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="export.csv", source_sha256=hashlib.sha256(export_type.encode()).hexdigest(),
        records=[{
            "id": "row-export", "model": "model/a", "operation": "generation",
            "timestamp": 1800000000, "currency": "USD", "amount": "=1+1",
        }],
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool, config=SimpleNamespace(max_billing_export_rows=100)))
    response = await export_project_billing_import(
        project_id=project_id, import_id=imported["import_id"],
        export_type=export_type, server=server, user=_user(owner_id),
    )
    body = b"".join([chunk async for chunk in response.body_iterator]).decode("utf-8-sig")
    assert expected_header in body
    if export_type == "raw":
        assert "'=1+1" in body
    with pytest.raises(HTTPException) as denied:
        await export_project_billing_import(
            project_id=project_id, import_id=imported["import_id"],
            export_type=export_type, server=server, user=_user(outsider_id),
        )
    assert denied.value.status_code == 404
    pool.close()


@pytest.mark.asyncio
async def test_unmatched_model_invocation_api_is_project_scoped(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "unmatched-invocation-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="unmatched-api-owner", password_hash="hash", role="user")
    outsider_id = users.create(username="unmatched-api-outsider", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Unmatched calls", project_type="configurable",
    )
    project_id = str(project["project_id"])
    repo.record_model_invocation(
        project_id=project_id, report_id=None, actor_user_id=owner_id,
        model_ref="provider/model-a", operation="generation",
        provider_request_id="request-a", status="succeeded", latency_ms=12,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    result = await list_project_unmatched_model_invocations(
        project_id=project_id, model_ref="provider/model-a",
        server=server, user=_user(owner_id),
    )
    assert result["total"] == 1
    assert result["items"][0]["provider_request_id"] == "request-a"
    with pytest.raises(HTTPException) as denied:
        await list_project_unmatched_model_invocations(
            project_id=project_id, server=server, user=_user(outsider_id),
        )
    assert denied.value.status_code == 404
    pool.close()


@pytest.mark.asyncio
async def test_billing_review_task_api_enforces_project_membership_and_assignment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = SqlitePool(tmp_path / "billing-review-task-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="review-task-owner", password_hash="hash", role="user")
    assignee_id = users.create(username="review-task-assignee", password_hash="hash", role="user")
    outsider_id = users.create(username="review-task-outsider", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Review task project", project_type="configurable",
    )
    project_id = str(project["project_id"])
    repo.add_project_member(
        project_id=project_id, user_id=assignee_id, role="preparer", added_by=owner_id,
    )
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="task-api-feed",
        model_provider_name="provider", mapping_version="v1",
        field_map={"external_record_key": "id", "provider_request_id": "request_id",
                   "model_ref": "model", "operation": "operation",
                   "currency": "currency", "amount": "amount"},
    )
    repo.record_model_invocation(
        project_id=project_id, report_id=None, actor_user_id=owner_id,
        model_ref="provider/model-a", operation="generation",
        provider_request_id="task-api-request", status="succeeded", latency_ms=1,
    )
    repo.record_model_invocation(
        project_id=project_id, report_id=None, actor_user_id=owner_id,
        model_ref="provider/model-a", operation="generation",
        provider_request_id="task-api-request", status="succeeded", latency_ms=2,
    )
    records = [{"id": "task-api-row", "request_id": "task-api-request",
                "model": "provider/model-a", "operation": "generation",
                "currency": "USD", "amount": "0.1"}]
    digest = hashlib.sha256(__import__("json").dumps(
        records, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    staged = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="tasks.json", source_sha256=digest, records=records,
    )
    repo.reconcile_billing_import(
        project_id=project_id, import_id=staged["import_id"], actor_user_id=owner_id,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    generated = await generate_project_billing_review_tasks(
        project_id=project_id,
        body=BillingReviewTaskGenerate(import_id=staged["import_id"]),
        server=server, user=_user(owner_id),
    )
    assert generated == {"created": 1, "total": 1}
    listed = await list_project_billing_review_tasks(
        project_id=project_id, status="open", server=server, user=_user(assignee_id),
    )
    assert listed["total"] == 1
    task_id = listed["items"][0]["task_id"]
    detail = await get_project_billing_review_task_detail(
        project_id=project_id, task_id=task_id, server=server, user=_user(assignee_id),
    )
    assert detail["billing_line"]["raw_record"]["id"] == "task-api-row"
    assert len(detail["billing_line"]["candidate_invocations"]) == 2
    with pytest.raises(HTTPException) as detail_denied:
        await get_project_billing_review_task_detail(
            project_id=project_id, task_id=task_id, server=server, user=_user(outsider_id),
        )
    assert detail_denied.value.status_code == 404
    bulk_result = await bulk_assign_project_billing_review_tasks(
        project_id=project_id,
        body=BillingReviewTaskBulkAssign(task_ids=[task_id], assigned_to=assignee_id),
        server=server, user=_user(owner_id),
    )
    assert bulk_result == {"updated": 1, "unchanged": 0, "total": 1}
    assigned = await update_project_billing_review_task(
        project_id=project_id, task_id=task_id,
        body=BillingReviewTaskWrite(assigned_to=assignee_id),
        server=server, user=_user(owner_id),
    )
    assert assigned["status"] == "assigned"
    updated = await update_project_billing_review_task(
        project_id=project_id, task_id=task_id,
        body=BillingReviewTaskWrite(status="in_progress", comment="开始核查"),
        server=server, user=_user(assignee_id),
    )
    assert updated["status"] == "in_progress"
    events = await list_project_billing_review_task_events(
        project_id=project_id, task_id=task_id, server=server, user=_user(assignee_id),
    )
    assert events["total"] == 4
    created_note = await create_project_billing_review_task_note(
        project_id=project_id, task_id=task_id,
        body=BillingReviewTaskNoteWrite(
            note_type="review", content="请补充模型调用与账单的差异解释",
        ),
        server=server, user=_user(assignee_id),
    )
    note_id = created_note["note"]["note_id"]
    assert created_note["note"]["created_by"] == assignee_id
    listed_notes = await list_project_billing_review_task_notes(
        project_id=project_id, task_id=task_id, server=server, user=_user(owner_id),
    )
    assert listed_notes["total"] == 1
    assert listed_notes["items"][0]["note_id"] == note_id
    with pytest.raises(HTTPException) as decision_denied:
        await create_project_billing_review_task_note(
            project_id=project_id, task_id=task_id,
            body=BillingReviewTaskNoteWrite(
                note_type="decision", content="最终复核决定",
            ),
            server=server, user=_user(assignee_id),
        )
    assert decision_denied.value.status_code == 403
    with pytest.raises(HTTPException) as denied:
        await list_project_billing_review_tasks(
            project_id=project_id, server=server, user=_user(outsider_id),
        )
    assert denied.value.status_code == 404
    with pytest.raises(HTTPException) as forbidden:
        await update_project_billing_review_task(
            project_id=project_id, task_id=task_id,
            body=BillingReviewTaskWrite(status="open"),
            server=server, user=_user(outsider_id),
        )
    assert forbidden.value.status_code == 404
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_STORAGE_DIR", str(tmp_path / "private-evidence"))
    payload = b"provider invoice evidence"
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "scheme": "http", "path": "/", "raw_path": b"/",
        "query_string": b"", "headers": [], "client": ("test", 1), "server": ("test", 80),
    }

    async def receive():
        return {"type": "http.request", "body": payload, "more_body": False}

    upload_request = Request(scope, receive)
    uploaded = await upload_project_billing_review_task_evidence(
        project_id=project_id, task_id=task_id, request=upload_request,
        filename_header="provider-invoice.pdf",
        description_header="供应商原始账单",
        server=server, user=_user(assignee_id),
    )
    evidence = uploaded["evidence"]
    assert evidence["filename"] == "provider-invoice.pdf"
    assert evidence["description"] == "供应商原始账单"
    assert evidence["sha256"] == hashlib.sha256(payload).hexdigest()
    evidence_list = await list_project_billing_review_task_evidence(
        project_id=project_id, task_id=task_id, server=server, user=_user(assignee_id),
    )
    assert evidence_list["total"] == 1
    download = await download_project_billing_review_task_evidence(
        project_id=project_id, task_id=task_id, evidence_id=evidence["evidence_id"],
        server=server, user=_user(assignee_id),
    )
    assert download.filename == "provider-invoice.pdf"
    with pytest.raises(HTTPException) as evidence_denied:
        await list_project_billing_review_task_evidence(
            project_id=project_id, task_id=task_id, server=server, user=_user(outsider_id),
        )
    assert evidence_denied.value.status_code == 404
    pool.close()


@pytest.mark.asyncio
async def test_billing_sla_api_enforces_manager_configuration_and_extension_approval(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "billing-sla-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="sla-api-owner", password_hash="hash", role="user")
    assignee_id = users.create(username="sla-api-assignee", password_hash="hash", role="user")
    outsider_id = users.create(username="sla-api-outsider", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="SLA API project", project_type="configurable",
    )
    project_id = str(project["project_id"])
    repo.add_project_member(
        project_id=project_id, user_id=assignee_id, role="preparer", added_by=owner_id,
    )
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="sla-api-feed",
        model_provider_name="provider", mapping_version="v1",
        field_map={"external_record_key": "id", "provider_request_id": "request_id",
                   "model_ref": "model", "operation": "operation",
                   "currency": "currency", "amount": "amount"},
    )
    for latency in (1, 2):
        repo.record_model_invocation(
            project_id=project_id, report_id=None, actor_user_id=owner_id,
            model_ref="provider/model-a", operation="generation",
            provider_request_id="sla-api-request", status="succeeded", latency_ms=latency,
        )
    records = [{"id": "sla-api-row", "request_id": "sla-api-request",
                "model": "provider/model-a", "operation": "generation",
                "currency": "USD", "amount": "0.1"}]
    digest = hashlib.sha256(__import__("json").dumps(
        records, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    staged = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="sla-api.json", source_sha256=digest, records=records,
    )
    repo.reconcile_billing_import(
        project_id=project_id, import_id=staged["import_id"], actor_user_id=owner_id,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    with pytest.raises(HTTPException) as denied_policy:
        await save_project_billing_sla_policy(
            project_id=project_id,
            body=BillingSlaPolicyWrite(task_type="api-review", duration_seconds=60),
            server=server, user=_user(assignee_id),
        )
    assert denied_policy.value.status_code == 403
    policy = await save_project_billing_sla_policy(
        project_id=project_id,
        body=BillingSlaPolicyWrite(task_type="api-review", duration_seconds=60),
        server=server, user=_user(owner_id),
    )
    assert policy["task_type"] == "api-review"
    assert (await list_project_billing_sla_policies(
        project_id=project_id, server=server, user=_user(assignee_id),
    ))["items"][0]["policy_id"] == policy["policy_id"]
    generated = await generate_project_billing_review_tasks(
        project_id=project_id,
        body=BillingReviewTaskGenerate(import_id=staged["import_id"], task_type="api-review"),
        server=server, user=_user(owner_id),
    )
    assert generated["sla_assigned"] == 1
    task = repo.list_billing_review_tasks(project_id=project_id, import_id=staged["import_id"])["items"][0]
    repo.update_billing_review_task(
        project_id=project_id, task_id=task["task_id"], actor_user_id=owner_id,
        assigned_to=assignee_id, update_assignee=True,
    )
    overdue = await list_project_overdue_billing_review_tasks(
        project_id=project_id, as_of=int(task["due_at"]) + 1,
        server=server, user=_user(assignee_id),
    )
    assert overdue["total"] == 1
    summary = await summarize_project_billing_review_sla(
        project_id=project_id, assigned_to=assignee_id,
        as_of=int(task["due_at"]) + 1,
        server=server, user=_user(assignee_id),
    )
    assert summary["overall"]["total_tasks"] == 1
    assert summary["overall"]["active_overdue"] == 1
    assert summary["by_assignee"][0]["key"] == str(assignee_id)
    with pytest.raises(HTTPException) as invalid_sla_range:
        await summarize_project_billing_review_sla(
            project_id=project_id, created_after=200, created_before=100,
            server=server, user=_user(assignee_id),
        )
    assert invalid_sla_range.value.status_code == 422
    request = await create_project_billing_task_extension_request(
        project_id=project_id, task_id=task["task_id"],
        body=BillingTaskExtensionRequestWrite(
            requested_due_at=int(task["due_at"]) + 3600, rationale="补充材料待收集",
        ),
        server=server, user=_user(assignee_id),
    )
    assert request["status"] == "pending"
    with pytest.raises(HTTPException) as denied_decision:
        await decide_project_billing_task_extension_request(
            project_id=project_id, request_id=request["request_id"],
            body=BillingTaskExtensionDecisionWrite(decision="approved"),
            server=server, user=_user(assignee_id),
        )
    assert denied_decision.value.status_code == 403
    decided = await decide_project_billing_task_extension_request(
        project_id=project_id, request_id=request["request_id"],
        body=BillingTaskExtensionDecisionWrite(decision="approved", comment="批准延期"),
        server=server, user=_user(owner_id),
    )
    assert decided["status"] == "approved"
    history = await list_project_billing_task_extension_events(
        project_id=project_id, task_id=task["task_id"],
        server=server, user=_user(assignee_id),
    )
    assert history["total"] == 2
    revisions = await list_project_billing_sla_policy_revisions(
        project_id=project_id, policy_id=policy["policy_id"],
        server=server, user=_user(assignee_id),
    )
    assert revisions["total"] == 1
    with pytest.raises(HTTPException) as outsider_denied:
        await list_project_billing_task_extension_requests(
            project_id=project_id, server=server, user=_user(outsider_id),
        )
    assert outsider_denied.value.status_code == 404
    pool.close()


@pytest.mark.asyncio
async def test_billing_sla_notification_api_is_project_scoped_and_manager_controlled(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "billing-sla-notification-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="sla-notify-owner", password_hash="hash", role="user")
    assignee_id = users.create(username="sla-notify-assignee", password_hash="hash", role="user")
    outsider_id = users.create(username="sla-notify-outsider", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="SLA notification project", project_type="configurable",
    )
    project_id = str(project["project_id"])
    repo.add_project_member(
        project_id=project_id, user_id=assignee_id, role="preparer", added_by=owner_id,
    )
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="sla-notify-feed",
        mapping_version="v1",
        field_map={"external_record_key": "id", "model_ref": "model",
                   "operation": "operation", "currency": "currency", "amount": "amount"},
    )
    records = [{"id": "sla-notify-row", "model": "provider/model-a",
                "operation": "generation", "currency": "USD", "amount": "0.1"}]
    digest = hashlib.sha256(__import__("json").dumps(
        records, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    staged = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="sla-notify.json", source_sha256=digest, records=records,
    )
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_billing_import_lines SET match_status = 'unmatched' "
            "WHERE project_id = ? AND import_id = ?",
            (project_id, staged["import_id"]),
        )
    repo.save_billing_sla_policy(
        project_id=project_id, actor_user_id=owner_id,
        task_type="notify-review", duration_seconds=3600,
    )
    repo.generate_billing_review_tasks(
        project_id=project_id, actor_user_id=owner_id,
        import_id=staged["import_id"], task_type="notify-review",
    )
    task = repo.list_billing_review_tasks(
        project_id=project_id, import_id=staged["import_id"],
    )["items"][0]
    repo.update_billing_review_task(
        project_id=project_id, task_id=task["task_id"], actor_user_id=owner_id,
        assigned_to=assignee_id, update_assignee=True,
    )
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_billing_review_tasks SET due_at = 10000 "
            "WHERE project_id = ? AND task_id = ?",
            (project_id, task["task_id"]),
        )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    body = BillingSlaNotificationRuleWrite(
        task_type="notify-review", trigger_type="before_due",
        threshold_seconds=120, escalation_level=0,
        recipient_strategy="assignee", channel_key="test.inbox",
        config={"template_key": "review.reminder"},
    )
    with pytest.raises(HTTPException) as denied_write:
        await save_project_billing_sla_notification_rule(
            project_id=project_id, body=body, server=server, user=_user(assignee_id),
        )
    assert denied_write.value.status_code == 403
    rule = await save_project_billing_sla_notification_rule(
        project_id=project_id, body=body, server=server, user=_user(owner_id),
    )
    assert rule["task_type"] == "notify-review"
    listed = await list_project_billing_sla_notification_rules(
        project_id=project_id, server=server, user=_user(assignee_id),
    )
    assert listed["total"] == 1
    revisions = await list_project_billing_sla_notification_rule_revisions(
        project_id=project_id, rule_id=rule["rule_id"],
        server=server, user=_user(assignee_id),
    )
    assert revisions["total"] == 1
    with pytest.raises(HTTPException) as denied_evaluate:
        await evaluate_project_billing_sla_notifications(
            project_id=project_id, as_of=9880, server=server, user=_user(assignee_id),
        )
    assert denied_evaluate.value.status_code == 403
    evaluated = await evaluate_project_billing_sla_notifications(
        project_id=project_id, as_of=9880, server=server, user=_user(owner_id),
    )
    assert evaluated["created"] == 1
    notifications = await list_project_billing_notifications(
        project_id=project_id, server=server, user=_user(assignee_id),
    )
    assert notifications["total"] == 1
    notification_id = notifications["items"][0]["notification_id"]
    events = await list_project_billing_notification_events(
        project_id=project_id, notification_id=notification_id,
        server=server, user=_user(assignee_id),
    )
    assert events["total"] == 1
    created_at = notifications["items"][0]["created_at"]
    claimed = repo.claim_billing_notifications(
        worker_id="notification-api-worker", now=created_at + 1,
        channel_keys=("test.inbox",),
    )
    assert len(claimed) == 1
    repo.finish_billing_notification(
        notification_id=notification_id, worker_id="notification-api-worker",
        succeeded=True, now=created_at + 2,
    )
    delivery_summary = await get_project_billing_notification_delivery_summary(
        project_id=project_id, channel_key="test.inbox",
        task_type="notify-review", server=server, user=_user(assignee_id),
    )
    assert delivery_summary["sent"] == 1
    assert delivery_summary["delivery_success_rate"] == 1.0
    assert delivery_summary["by_channel"][0]["channel_key"] == "test.inbox"
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_billing_notification_outbox SET status = 'dead', "
            "sent_at = NULL, attempt_count = 3 WHERE project_id = ? AND notification_id = ?",
            (project_id, notification_id),
        )
    with pytest.raises(HTTPException) as assignee_replay_denied:
        await replay_project_billing_notification(
            project_id=project_id, notification_id=notification_id,
            body=BillingNotificationReplayWrite(rationale="渠道配置已修复"),
            server=server, user=_user(assignee_id),
        )
    assert assignee_replay_denied.value.status_code == 403
    replayed = await replay_project_billing_notification(
        project_id=project_id, notification_id=notification_id,
        body=BillingNotificationReplayWrite(rationale="渠道配置已修复并验证"),
        server=server, user=_user(owner_id),
    )
    assert replayed["status"] == "pending"
    replay_history = repo.list_billing_notification_events(
        project_id=project_id, notification_id=notification_id,
    )
    assert replay_history["items"][-1]["detail"]["actor_user_id"] == owner_id
    with pytest.raises(HTTPException) as outsider_denied:
        await list_project_billing_notifications(
            project_id=project_id, server=server, user=_user(outsider_id),
        )
    assert outsider_denied.value.status_code == 404
    pool.close()


@pytest.mark.asyncio
async def test_notification_worker_health_is_admin_only_and_sanitized() -> None:
    class Worker:
        running = True
        worker_id = "notify-worker-a"
        metrics = {
            "iterations": 8, "claimed": 3, "sent": 2, "failed": 1,
            "provider_errors_by_category": {"rate_limited": 1},
            "running": True, "worker_id": "notify-worker-a",
        }

    server = SimpleNamespace(
        asset_review_notification_worker_health={
            "status": "running", "worker_id": "notify-worker-a",
            "provider_channels": ["internal.chat"],
            "metrics": Worker.metrics,
        }
    )
    with pytest.raises(HTTPException) as denied:
        await get_asset_review_notification_worker_health(server=server, user=_user(42))
    assert denied.value.status_code == 403

    admin = User(id=1, username="health-admin", role="admin", display_name=None)
    result = await get_asset_review_notification_worker_health(server=server, user=admin)
    assert result["status"] == "running"
    assert result["worker_id"] == "notify-worker-a"
    assert result["provider_channels"] == ["internal.chat"]
    assert result["metrics"]["sent"] == 2
    assert "credentials" not in result


@pytest.mark.asyncio
async def test_persisted_notification_worker_health_endpoint_is_admin_only(
    tmp_path: Path, monkeypatch,
) -> None:
    pool = SqlitePool(tmp_path / "notification-worker-health.sqlite3")
    run_migrations(pool)
    repo = AssetReviewRepo(pool)
    repo.record_billing_notification_worker_state(
        worker_id="notification-worker-a", status="running",
        metrics={"sent": 7, "failed": 2}, host_name="worker-a", process_id=321,
        now=100,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_STALE_AFTER_SECONDS", "30")

    with pytest.raises(HTTPException) as denied:
        await list_notification_worker_health(server=server, user=_user(42))
    assert denied.value.status_code == 403

    admin = User(id=1, username="health-admin", role="admin", display_name=None)
    result = await list_notification_worker_health(server=server, user=admin)

    assert result["stale_after_seconds"] == 30
    assert result["workers"][0]["worker_id"] == "notification-worker-a"
    assert result["workers"][0]["health_status"] == "stale"
    assert result["workers"][0]["metrics"]["sent"] == 7
    assert "instance_token" not in result["workers"][0]
    pool.close()
