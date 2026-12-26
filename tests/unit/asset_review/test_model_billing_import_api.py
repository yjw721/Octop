from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import (
    BillingImportWrite,
    BillingMappingWrite,\n    BillingLineReviewWrite,\n    review_project_billing_import_line,
    create_project_billing_import,
    list_project_billing_import_lines,
    reconcile_project_billing_import,
    save_project_billing_mapping_profile,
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
