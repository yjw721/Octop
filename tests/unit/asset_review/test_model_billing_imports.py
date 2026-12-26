from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo


def _setup(tmp_path: Path):
    pool = SqlitePool(tmp_path / "model-billing-imports.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="billing-import-owner", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Billing import project",
        project_type="configurable",
    )
    return pool, repo, owner_id, str(project["project_id"])


def test_billing_mapping_and_import_are_configurable_and_idempotent(
    tmp_path: Path,
) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id,
        actor_user_id=owner_id,
        provider_key="provider.custom",
        model_provider_name="local-provider",
        mapping_version="2026-01",
        field_map={
            "external_record_key": "record.id",
            "provider_request_id": "request.id",
            "model_ref": "model",
            "operation": "usage.operation",
            "occurred_at": "timestamp",
            "currency": "billing.currency",
            "amount": "billing.amount",
            "input_tokens": "usage.input",
            "output_tokens": "usage.output",
        },
    )
    assert mapping["mapping"]["field_map"]["model_ref"] == "model"
    assert mapping["mapping"]["model_provider_name"] == "local-provider"

    rows = [{
        "record": {"id": "line-001"},
        "request": {"id": "req-001"},
        "model": "local/model-a",
        "usage": {"operation": "chapter_generation", "input": "100", "output": 50},
        "timestamp": 1_800_000_000,
        "billing": {"currency": "USD", "amount": "0.012500"},
    }, {
        "record": {"id": "line-002"},
        "model": "local/model-b",
        "usage": {"operation": "validation"},
        "timestamp": "invalid",
        "billing": {"currency": "US", "amount": "-1"},
    }]
    source_digest = hashlib.sha256(b"provider billing export v1").hexdigest()
    imported = repo.create_billing_import(
        project_id=project_id,
        mapping_id=mapping["mapping_id"],
        imported_by=owner_id,
        source_filename="billing-export.json",
        source_sha256=source_digest,
        records=rows,
    )
    assert imported["status"] == "staged"
    assert imported["record_count"] == 2
    assert imported["valid_count"] == 1
    assert imported["invalid_count"] == 1

    lines = repo.list_billing_import_lines(
        project_id=project_id, import_id=imported["import_id"], limit=10
    )
    assert lines["total"] == 2
    valid, invalid = lines["items"]
    assert valid["match_status"] == "pending"
    assert valid["model_ref"] == "local/model-a"
    assert valid["input_tokens"] == 100
    assert valid["amount"] == "0.012500"
    assert valid["provider_request_id"] == "req-001"
    assert invalid["match_status"] == "ignored"
    assert len(invalid["validation_errors"]) == 3

    duplicate = repo.create_billing_import(
        project_id=project_id,
        mapping_id=mapping["mapping_id"],
        imported_by=owner_id,
        source_filename="renamed-export.json",
        source_sha256=source_digest,
        records=rows,
    )
    assert duplicate["import_id"] == imported["import_id"]
    assert repo.list_billing_imports(project_id=project_id)["total"] == 1
    pool.close()


def test_billing_mapping_rejects_incomplete_or_unsafe_field_maps(
    tmp_path: Path,
) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    with pytest.raises(ValueError, match="required normalized fields"):
        repo.save_billing_mapping_profile(
            project_id=project_id,
            actor_user_id=owner_id,
            provider_key="provider.custom",
            mapping_version="v1",
            field_map={"model_ref": "model"},
        )
    with pytest.raises(ValueError, match="unsupported normalized fields"):
        repo.save_billing_mapping_profile(
            project_id=project_id,
            actor_user_id=owner_id,
            provider_key="provider.custom",
            mapping_version="v1",
            field_map={
                "external_record_key": "id",
                "model_ref": "model",
                "operation": "operation",
                "occurred_at": "timestamp",
                "currency": "currency",
                "amount": "amount",
                "prompt": "prompt",
            },
        )
    pool.close()


def test_billing_import_validates_digest_and_record_count(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id,
        actor_user_id=owner_id,
        provider_key="provider.custom",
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
    with pytest.raises(ValueError, match="64-character hexadecimal"):
        repo.create_billing_import(
            project_id=project_id,
            mapping_id=mapping["mapping_id"],
            imported_by=owner_id,
            source_filename="export.json",
            source_sha256="not-a-digest",
            records=[{}],
        )
    pool.close()


def test_billing_mapping_versions_are_immutable_and_duplicate_keys_are_quarantined(
    tmp_path: Path,
) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    field_map = {
        "external_record_key": "id",
        "model_ref": "model",
        "operation": "operation",
        "occurred_at": "timestamp",
        "currency": "currency",
        "amount": "amount",
    }
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id,
        actor_user_id=owner_id,
        provider_key="provider.immutable",
        mapping_version="v1",
        field_map=field_map,
    )
    with pytest.raises(ValueError, match="immutable"):
        repo.save_billing_mapping_profile(
            project_id=project_id,
            actor_user_id=owner_id,
            provider_key="provider.immutable",
            mapping_version="v1",
            field_map={**field_map, "model_ref": "renamed_model"},
        )

    rows = [
        {"id": "same-key", "model": "model-a", "operation": "generate",
         "timestamp": 1800000000, "currency": "USD", "amount": "0.1"},
        {"id": "same-key", "model": "model-b", "operation": "generate",
         "timestamp": 1800000001, "currency": "USD", "amount": "0.2"},
        {"id": "unique-key", "model": "model-c", "operation": "generate",
         "timestamp": 1800000002, "currency": "USD", "amount": "0.3"},
    ]
    digest = hashlib.sha256(b"duplicate-records").hexdigest()
    imported = repo.create_billing_import(
        project_id=project_id,
        mapping_id=mapping["mapping_id"],
        imported_by=owner_id,
        source_filename="duplicate-keys.json",
        source_sha256=digest,
        records=rows,
    )
    assert imported["valid_count"] == 2
    assert imported["invalid_count"] == 1
    lines = repo.list_billing_import_lines(
        project_id=project_id, import_id=imported["import_id"], limit=10
    )
    assert [line["match_status"] for line in lines["items"]] == [
        "pending", "ignored", "pending"
    ]
    assert "duplicated" in lines["items"][1]["validation_errors"][0]
    pool.close()


def test_billing_mapping_provider_association_is_part_of_immutable_version(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    field_map = {
        "external_record_key": "id", "model_ref": "model", "operation": "operation",
        "occurred_at": "timestamp", "currency": "currency", "amount": "amount",
    }
    repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="billing-source",
        mapping_version="v1", field_map=field_map, model_provider_name="platform-provider-a",
    )
    with pytest.raises(ValueError, match="immutable"):
        repo.save_billing_mapping_profile(
            project_id=project_id, actor_user_id=owner_id, provider_key="billing-source",
            mapping_version="v1", field_map=field_map, model_provider_name="platform-provider-b",
        )
    pool.close()
