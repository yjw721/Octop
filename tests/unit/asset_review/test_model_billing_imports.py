from __future__ import annotations

import hashlib
import sqlite3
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


def test_billing_reconciliation_matches_exact_request_id_and_records_variance(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="billing-feed",
        model_provider_name="platform-provider", mapping_version="v1",
        field_map={
            "external_record_key": "id", "provider_request_id": "request_id",
            "model_ref": "model", "operation": "operation", "occurred_at": "timestamp",
            "currency": "currency", "amount": "amount", "input_tokens": "input",
            "output_tokens": "output",
        },
    )
    repo.record_model_invocation(
        project_id=project_id, report_id=None, actor_user_id=owner_id,
        model_ref="platform-provider/model-a", operation="chapter_generation",
        provider_request_id="request-123", status="succeeded", latency_ms=10,
        input_tokens=100, output_tokens=50, total_tokens=150,
        pricing_version="price-v1", pricing_currency="USD",
        pricing_snapshot={"version": "price-v1"}, pricing_effective_at=1,
        input_cost="0.01", output_cost="0.02", total_cost="0.03",
        pricing_status="estimated",
    )
    records = [{
        "id": "billing-row-1", "request_id": "request-123",
        "model": "platform-provider/model-a", "operation": "chapter_generation",
        "timestamp": 1800000000, "currency": "USD", "amount": "0.035",
        "input": 100, "output": 50,
    }]
    import hashlib, json
    digest = hashlib.sha256(json.dumps(records, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    staged = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="billing.json", source_sha256=digest, records=records,
    )
    result = repo.reconcile_billing_import(
        project_id=project_id, import_id=staged["import_id"], actor_user_id=owner_id,
    )
    assert result["counts"]["matched"] == 1
    line = repo.list_billing_import_lines(
        project_id=project_id, import_id=staged["import_id"], limit=10,
    )["items"][0]
    assert line["match_status"] == "matched"
    assert line["discrepancy"]["cost_comparison"]["variance"] == "0.005"
    assert repo.list_billing_reconciliation_events(
        project_id=project_id, import_id=staged["import_id"],
    )["total"] == 1
    pool.close()


def test_billing_reconciliation_does_not_guess_without_request_id(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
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
        "id": "billing-row-no-id", "model": "platform-provider/model-a",
        "operation": "chapter_generation", "timestamp": 1800000000,
        "currency": "USD", "amount": "0.03",
    }]
    import hashlib, json
    digest = hashlib.sha256(json.dumps(records, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    staged = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="billing.json", source_sha256=digest, records=records,
    )
    result = repo.reconcile_billing_import(
        project_id=project_id, import_id=staged["import_id"], actor_user_id=owner_id,
    )
    assert result["counts"]["unmatched"] == 1
    line = repo.list_billing_import_lines(
        project_id=project_id, import_id=staged["import_id"], limit=10,
    )["items"][0]
    assert line["discrepancy"]["reason"] == "provider_request_id_missing"
    pool.close()


def test_billing_reconciliation_marks_duplicate_request_ids_ambiguous(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="billing-feed",
        model_provider_name="platform-provider", mapping_version="v1",
        field_map={
            "external_record_key": "id", "provider_request_id": "request_id",
            "model_ref": "model", "operation": "operation", "occurred_at": "timestamp",
            "currency": "currency", "amount": "amount",
        },
    )
    for _ in range(2):
        repo.record_model_invocation(
            project_id=project_id, report_id=None, actor_user_id=owner_id,
            model_ref="platform-provider/model-a", operation="generation",
            provider_request_id="duplicate-request", status="succeeded", latency_ms=1,
        )
    records = [{
        "id": "row-ambiguous", "request_id": "duplicate-request",
        "model": "platform-provider/model-a", "operation": "generation",
        "timestamp": 1800000000, "currency": "USD", "amount": "0.1",
    }]
    import hashlib, json
    digest = hashlib.sha256(json.dumps(records, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    staged = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="billing.json", source_sha256=digest, records=records,
    )
    result = repo.reconcile_billing_import(
        project_id=project_id, import_id=staged["import_id"], actor_user_id=owner_id,
    )
    assert result["counts"]["ambiguous"] == 1
    line = repo.list_billing_import_lines(
        project_id=project_id, import_id=staged["import_id"], limit=10,
    )["items"][0]
    assert line["match_status"] == "ambiguous"
    assert line["matched_invocation_id"] is None
    assert len(line["candidate_invocations"]) == 2
    assert {item["provider_request_id"] for item in line["candidate_invocations"]} == {"duplicate-request"}
    assert all(item["model_ref"] == "platform-provider/model-a" for item in line["candidate_invocations"])
    pool.close()


def test_human_billing_review_confirms_explicit_invocation_and_audits_rationale(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="feed",
        model_provider_name="provider", mapping_version="v1",
        field_map={"external_record_key": "id", "provider_request_id": "request_id",
                   "model_ref": "model", "operation": "operation",
                   "currency": "currency", "amount": "amount"},
    )
    invocations = []
    for model in ("provider/model-a", "provider/model-b"):
        invocations.append(repo.record_model_invocation(
            project_id=project_id, report_id=None, actor_user_id=owner_id,
            model_ref=model, operation="generation", provider_request_id="shared-request",
            status="succeeded", latency_ms=1,
        ))
    records = [{
        "id": "human-review-row", "request_id": "shared-request",
        "model": "provider/model-a", "operation": "generation",
        "currency": "USD", "amount": "0.1",
    }]
    digest = hashlib.sha256(__import__("json").dumps(
        records, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    staged = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="feed.json", source_sha256=digest, records=records,
    )
    repo.reconcile_billing_import(
        project_id=project_id, import_id=staged["import_id"], actor_user_id=owner_id,
    )
    line = repo.list_billing_import_lines(
        project_id=project_id, import_id=staged["import_id"], limit=10,
    )["items"][0]
    assert line["match_status"] == "ambiguous"
    reviewed = repo.review_billing_import_line(
        project_id=project_id, import_id=staged["import_id"], line_id=line["line_id"],
        actor_user_id=owner_id, decision="confirm", invocation_id=invocations[0]["invocation_id"],
        rationale="供应商原始明细与模型调用追踪记录核对一致",
    )
    assert reviewed["match_status"] == "matched"
    assert reviewed["matched_invocation_id"] == invocations[0]["invocation_id"]
    events = repo.list_billing_reconciliation_events(
        project_id=project_id, import_id=staged["import_id"], line_id=line["line_id"],
    )
    assert events["total"] == 2
    assert events["items"][0]["event_type"] == "manual_match_confirmed"
    assert events["items"][0]["details"]["rationale"] == "供应商原始明细与模型调用追踪记录核对一致"
    pool.close()


def test_human_billing_review_rejects_line_without_invocation_link(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="feed",
        model_provider_name="provider", mapping_version="v1",
        field_map={"external_record_key": "id", "currency": "currency", "amount": "amount"},
    )
    records = [{"id": "reject-row", "currency": "USD", "amount": "0.1"}]
    digest = hashlib.sha256(__import__("json").dumps(
        records, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    staged = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="feed.json", source_sha256=digest, records=records,
    )
    repo.reconcile_billing_import(
        project_id=project_id, import_id=staged["import_id"], actor_user_id=owner_id,
    )
    line = repo.list_billing_import_lines(
        project_id=project_id, import_id=staged["import_id"], limit=10,
    )["items"][0]
    reviewed = repo.review_billing_import_line(
        project_id=project_id, import_id=staged["import_id"], line_id=line["line_id"],
        actor_user_id=owner_id, decision="reject", rationale="经人工核实，该行不属于平台模型调用",
    )
    assert reviewed["match_status"] == "ignored"
    assert reviewed["matched_invocation_id"] is None
    pool.close()


def test_billing_mapping_lifecycle_is_append_only_and_idempotent(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    field_map = {
        "external_record_key": "id",
        "model_ref": "model",
        "operation": "operation",
        "occurred_at": "timestamp",
        "currency": "currency",
        "amount": "amount",
    }
    created = repo.save_billing_mapping_profile(
        project_id=project_id,
        actor_user_id=owner_id,
        provider_key="provider.lifecycle",
        mapping_version="v1",
        field_map=field_map,
    )
    mapping_id = created["mapping_id"]
    repo.save_billing_mapping_profile(
        project_id=project_id,
        actor_user_id=owner_id,
        provider_key="provider.lifecycle",
        mapping_version="v1",
        field_map=field_map,
        enabled=False,
    )
    repo.save_billing_mapping_profile(
        project_id=project_id,
        actor_user_id=owner_id,
        provider_key="provider.lifecycle",
        mapping_version="v1",
        field_map=field_map,
        enabled=False,
    )
    repo.save_billing_mapping_profile(
        project_id=project_id,
        actor_user_id=owner_id,
        provider_key="provider.lifecycle",
        mapping_version="v1",
        field_map=field_map,
        enabled=True,
    )

    history = repo.list_billing_mapping_profile_events(
        project_id=project_id, mapping_id=mapping_id, limit=10
    )
    assert history["total"] == 4
    assert [item["event_type"] for item in reversed(history["items"])] == [
        "created", "disabled", "enabled"
    ]
    assert [item["to_enabled"] for item in reversed(history["items"])] == [
        True, False, True
    ]
    assert history["items"][1]["from_enabled"] is True
    assert repo.get_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping_id
    )["enabled"] is True
    event_id = history["items"][0]["event_id"]
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with pool.transaction() as conn:
            conn.execute(
                "UPDATE asset_review_billing_mapping_events SET event_type = 'created' "
                "WHERE event_id = ?",
                (event_id,),
            )
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with pool.transaction() as conn:
            conn.execute(
                "DELETE FROM asset_review_billing_mapping_events WHERE event_id = ?",
                (event_id,),
            )
    pool.close()


def test_billing_mapping_must_pass_full_file_validation_before_publish(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="provider.validate",
        mapping_version="v1",
        field_map={
            "external_record_key": "id",
            "model_ref": "model",
            "operation": "operation",
            "occurred_at": "timestamp",
            "currency": "currency",
            "amount": "amount",
        },
        enabled=False,
    )
    mapping_id = mapping["mapping_id"]
    with pytest.raises(ValueError, match="latest full-file validation"):
        repo.publish_billing_mapping_profile(
            project_id=project_id, mapping_id=mapping_id, actor_user_id=owner_id
        )

    invalid_records = [
        {"id": "row-1", "model": "model/a", "operation": "generation",
         "timestamp": 1800000000, "currency": "USD", "amount": "0.12"},
        {"id": "row-2", "model": "model/b", "operation": "generation",
         "timestamp": "not-a-timestamp", "currency": "US", "amount": "-1"},
    ]
    invalid_digest = hashlib.sha256(b"invalid-source").hexdigest()
    failed = repo.validate_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping_id, actor_user_id=owner_id,
        source_filename="invalid.csv", source_sha256=invalid_digest,
        records=invalid_records,
    )
    assert failed["validation_status"] == "failed"
    assert failed["record_count"] == 2
    assert failed["valid_count"] == 1
    assert failed["invalid_count"] == 1
    with pytest.raises(ValueError, match="latest full-file validation"):
        repo.publish_billing_mapping_profile(
            project_id=project_id, mapping_id=mapping_id, actor_user_id=owner_id
        )

    valid_records = [
        {"id": "row-1", "model": "model/a", "operation": "generation",
         "timestamp": 1800000000, "currency": "USD", "amount": "0.12"},
        {"id": "row-2", "model": "model/b", "operation": "generation",
         "timestamp": 1800000001, "currency": "USD", "amount": "0.23"},
    ]
    passed = repo.validate_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping_id, actor_user_id=owner_id,
        source_filename="valid.csv", source_sha256=hashlib.sha256(b"valid-source").hexdigest(),
        records=valid_records,
    )
    assert passed["validation_status"] == "passed"
    assert passed["valid_count"] == 2
    stale_failure = repo.validate_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping_id, actor_user_id=owner_id,
        source_filename="later-invalid.csv", source_sha256=hashlib.sha256(b"later-invalid").hexdigest(),
        records=invalid_records,
    )
    assert stale_failure["validation_status"] == "failed"
    with pytest.raises(ValueError, match="latest full-file validation"):
        repo.publish_billing_mapping_profile(
            project_id=project_id, mapping_id=mapping_id, actor_user_id=owner_id
        )
    latest_pass = repo.validate_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping_id, actor_user_id=owner_id,
        source_filename="latest-valid.csv", source_sha256=hashlib.sha256(b"latest-valid").hexdigest(),
        records=valid_records,
    )
    assert latest_pass["validation_status"] == "passed"
    published = repo.publish_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping_id, actor_user_id=owner_id
    )
    assert published["enabled"] is True
    disabled = repo.disable_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping_id, actor_user_id=owner_id
    )
    assert disabled["enabled"] is False
    republished = repo.publish_billing_mapping_profile(
        project_id=project_id, mapping_id=mapping_id, actor_user_id=owner_id
    )
    assert republished["enabled"] is True
    with pytest.raises(ValueError, match="published mapping profiles cannot be revalidated"):
        repo.validate_billing_mapping_profile(
            project_id=project_id, mapping_id=mapping_id, actor_user_id=owner_id,
            source_filename="after-publish.csv",
            source_sha256=hashlib.sha256(b"after-publish").hexdigest(),
            records=valid_records,
        )
    history = repo.list_billing_mapping_profile_events(
        project_id=project_id, mapping_id=mapping_id, limit=10
    )
    assert [item["event_type"] for item in reversed(history["items"])] == [
        "created", "enabled", "disabled", "enabled"
    ]
    validations = repo.list_billing_mapping_validations(
        project_id=project_id, mapping_id=mapping_id, limit=10
    )
    assert validations["total"] == 4
    assert [item["validation_status"] for item in validations["items"]] == [
        "passed", "failed", "passed", "failed"
    ]
    validation_id = validations["items"][0]["validation_id"]
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with pool.transaction() as conn:
            conn.execute(
                "UPDATE asset_review_billing_mapping_validations "
                "SET validation_status = 'failed' WHERE validation_id = ?",
                (validation_id,),
            )
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with pool.transaction() as conn:
            conn.execute(
                "DELETE FROM asset_review_billing_mapping_validations "
                "WHERE validation_id = ?",
                (validation_id,),
            )
    pool.close()


def test_billing_import_batch_persists_file_states_and_sheet_scoped_deduplication(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id,
        actor_user_id=owner_id,
        provider_key="provider.batch",
        mapping_version="v1",
        field_map={
            "external_record_key": "id",
            "model_ref": "model",
            "operation": "operation",
            "occurred_at": "timestamp",
            "currency": "currency",
            "amount": "amount",
        },
        enabled=True,
    )
    batch = repo.create_billing_import_batch(
        project_id=project_id,
        mapping_id=mapping["mapping_id"],
        created_by=owner_id,
        items=[
            {"source_filename": "usage.xlsx", "source_sheet_name": "Usage"},
            {"source_filename": "usage.xlsx", "source_sheet_name": "Credits"},
        ],
    )
    assert batch["status"] == "pending"
    assert batch["total_files"] == 2
    assert len(batch["items"]) == 2

    first, second = batch["items"]
    repo.update_billing_import_batch_item(
        project_id=project_id, batch_id=batch["batch_id"],
        batch_item_id=first["batch_item_id"], status="processing",
    )
    partial = repo.update_billing_import_batch_item(
        project_id=project_id, batch_id=batch["batch_id"],
        batch_item_id=first["batch_item_id"], status="failed",
        error_message="worksheet parse failed",
    )
    assert partial["status"] == "processing"
    assert partial["failed_files"] == 1
    assert partial["items"][0]["attempt_count"] == 1
    assert partial["items"][0]["error_message"] == "worksheet parse failed"

    repo.update_billing_import_batch_item(
        project_id=project_id, batch_id=batch["batch_id"],
        batch_item_id=second["batch_item_id"], status="failed",
        error_message="invalid workbook",
    )
    completed = repo.get_billing_import_batch(
        project_id=project_id, batch_id=batch["batch_id"],
    )
    assert completed is not None
    assert completed["status"] == "failed"
    assert completed["failed_files"] == 2
    assert repo.list_billing_import_batches(project_id=project_id)["total"] == 1

    records = [{
        "id": "row-1", "model": "provider/model", "operation": "generate",
        "timestamp": 1800000000, "currency": "USD", "amount": "0.1",
    }]
    digest = hashlib.sha256(b"same-workbook").hexdigest()
    usage = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="usage.xlsx", source_sha256=digest, source_sheet_name="Usage",
        records=records,
    )
    credits = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="usage.xlsx", source_sha256=digest, source_sheet_name="Credits",
        records=records,
    )
    usage_duplicate = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="renamed.xlsx", source_sha256=digest, source_sheet_name="Usage",
        records=records,
    )
    assert usage["import_id"] != credits["import_id"]
    assert usage_duplicate["import_id"] == usage["import_id"]
    pool.close()


def test_billing_import_batch_retry_and_stale_recovery(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id,
        provider_key="provider.recovery", mapping_version="v1",
        field_map={"external_record_key": "id", "model_ref": "model",
                   "operation": "operation", "occurred_at": "timestamp",
                   "currency": "currency", "amount": "amount"},
        enabled=True,
    )
    batch = repo.create_billing_import_batch(
        project_id=project_id, mapping_id=mapping["mapping_id"], created_by=owner_id,
        items=[{"source_filename": "recovery.csv", "source_sheet_name": ""}],
    )
    item = batch["items"][0]
    repo.update_billing_import_batch_item(
        project_id=project_id, batch_id=batch["batch_id"],
        batch_item_id=item["batch_item_id"], status="processing",
    )
    repo.update_billing_import_batch_item(
        project_id=project_id, batch_id=batch["batch_id"],
        batch_item_id=item["batch_item_id"], status="failed",
        error_message="temporary parser failure",
    )
    retried = repo.retry_billing_import_batch_item(
        project_id=project_id, batch_id=batch["batch_id"],
        batch_item_id=item["batch_item_id"],
    )
    assert retried["items"][0]["status"] == "pending"
    assert retried["failed_files"] == 0
    assert retried["items"][0]["attempt_count"] == 1
    repo.update_billing_import_batch_item(
        project_id=project_id, batch_id=batch["batch_id"],
        batch_item_id=item["batch_item_id"], status="processing",
    )
    recovered = repo.recover_stale_billing_import_batch_items(
        project_id=project_id, stale_before=2**31, batch_id=batch["batch_id"],
    )
    assert recovered["recovered_count"] == 1
    refreshed = repo.get_billing_import_batch(project_id=project_id, batch_id=batch["batch_id"])
    assert refreshed is not None
    assert refreshed["items"][0]["status"] == "pending"
    assert refreshed["items"][0]["attempt_count"] == 2
    assert "lease timeout" in refreshed["items"][0]["error_message"]
    pool.close()



def test_billing_analytics_is_project_scoped_currency_safe_and_filterable(
    tmp_path: Path,
) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id,
        actor_user_id=owner_id,
        provider_key="provider.analytics",
        mapping_version="analytics-v1",
        field_map={
            "external_record_key": "id",
            "model_ref": "model",
            "operation": "operation",
            "occurred_at": "timestamp",
            "currency": "currency",
            "amount": "amount",
        },
        enabled=True,
    )
    records = [
        {"id": "usd-1", "model": "model-a", "operation": "generate",
         "timestamp": 1800000000, "currency": "USD", "amount": "12.50"},
        {"id": "eur-1", "model": "model-a", "operation": "generate",
         "timestamp": 1800000001, "currency": "EUR", "amount": "7.25"},
        {"id": "usd-2", "model": "model-b", "operation": "embed",
         "timestamp": 1800000002, "currency": "USD", "amount": "2.00"},
    ]
    imported = repo.create_billing_import(
        project_id=project_id,
        mapping_id=mapping["mapping_id"],
        imported_by=owner_id,
        source_filename="analytics.csv",
        source_sha256=hashlib.sha256(b"analytics").hexdigest(),
        records=records,
    )

    summary = repo.summarize_billing_imports(project_id=project_id)
    assert summary["total_lines"] == 3
    assert summary["match_status_counts"]["pending"] == 3
    assert summary["billing_only_line_count"] == 3
    assert [item["currency"] for item in summary["by_currency"]] == ["EUR", "USD"]
    assert summary["by_currency"][0]["billed_amount"] == "7.25"
    assert summary["by_currency"][1]["billed_amount"] == "14.50"
    assert summary["comparison_policy"]["currency_isolation"] is True
    assert summary["comparison_policy"]["missing_cost_is_not_zero"] is True

    filtered = repo.summarize_billing_imports(
        project_id=project_id,
        import_id=imported["import_id"],
        model_ref="model-a",
        currency="USD",
        created_after=1799999999,
        created_before=1800000001,
    )
    assert filtered["total_lines"] == 1
    assert filtered["by_provider_model_currency"][0]["billed_amount"] == "12.50"
    with pytest.raises(ValueError, match="earlier"):
        repo.summarize_billing_imports(
            project_id=project_id, created_after=10, created_before=10
        )
    pool.close()


def test_list_unbilled_model_invocations_is_project_scoped_and_filterable(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    first = repo.record_model_invocation(
        project_id=project_id, report_id=None, actor_user_id=owner_id,
        model_ref="provider/model-a", operation="generation",
        provider_request_id="request-a", status="succeeded", latency_ms=12,
        input_tokens=10, output_tokens=20, pricing_status="estimated",
        pricing_currency="USD", total_cost="0.005",
    )
    repo.record_model_invocation(
        project_id=project_id, report_id=None, actor_user_id=owner_id,
        model_ref="provider/model-b", operation="embedding",
        provider_request_id="request-b", status="succeeded", latency_ms=8,
        created_at=1800000100,
    )
    result = repo.list_unbilled_model_invocations(
        project_id=project_id, model_ref="provider/model-a",
        created_after=0, created_before=2000000000, limit=10,
    )
    assert result["total"] == 1
    assert result["items"][0]["model_ref"] == "provider/model-a"
    assert result["items"][0]["provider_request_id"] == "request-a"
    assert result["items"][0]["pricing_status"] == "estimated"
    assert result["scope"] == "project"
    with pytest.raises(ValueError, match="earlier"):
        repo.list_unbilled_model_invocations(
            project_id=project_id, created_after=20, created_before=20,
        )
    pool.close()



def test_bulk_assign_billing_review_tasks_is_atomic_and_idempotent(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="bulk-task-feed",
        model_provider_name="provider", mapping_version="v1",
        field_map={"external_record_key": "id", "provider_request_id": "request_id",
                   "model_ref": "model", "operation": "operation",
                   "currency": "currency", "amount": "amount"},
    )
    for latency in (1, 2):
        repo.record_model_invocation(
            project_id=project_id, report_id=None, actor_user_id=owner_id,
            model_ref="provider/model-a", operation="generation",
            provider_request_id="bulk-request", status="succeeded", latency_ms=latency,
        )
    records = [
        {"id": f"bulk-row-{index}", "request_id": "bulk-request",
         "model": "provider/model-a", "operation": "generation",
         "currency": "USD", "amount": "0.1"}
        for index in (1, 2)
    ]
    digest = hashlib.sha256(__import__("json").dumps(
        records, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    staged = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="bulk-tasks.json", source_sha256=digest, records=records,
    )
    repo.reconcile_billing_import(
        project_id=project_id, import_id=staged["import_id"], actor_user_id=owner_id,
    )
    repo.generate_billing_review_tasks(
        project_id=project_id, actor_user_id=owner_id, import_id=staged["import_id"],
    )
    task_ids = [
        item["task_id"] for item in repo.list_billing_review_tasks(
            project_id=project_id, import_id=staged["import_id"],
        )["items"]
    ]
    assert len(task_ids) == 2
    first = repo.bulk_assign_billing_review_tasks(
        project_id=project_id, actor_user_id=owner_id,
        task_ids=task_ids, assigned_to=owner_id, comment="批量分配",
    )
    second = repo.bulk_assign_billing_review_tasks(
        project_id=project_id, actor_user_id=owner_id,
        task_ids=task_ids, assigned_to=owner_id, comment="重复提交",
    )
    assert first == {"updated": 2, "unchanged": 0, "total": 2}
    assert second == {"updated": 0, "unchanged": 2, "total": 2}
    tasks = repo.list_billing_review_tasks(project_id=project_id, import_id=staged["import_id"])["items"]
    assert all(task["status"] == "assigned" and task["assigned_to"] == owner_id for task in tasks)
    repo.update_billing_review_task(
        project_id=project_id, task_id=task_ids[0], actor_user_id=owner_id,
        status="cancelled", comment="取消任务以验证批量分配保护",
    )
    with pytest.raises(ValueError, match="completed or cancelled"):
        repo.bulk_assign_billing_review_tasks(
            project_id=project_id, actor_user_id=owner_id,
            task_ids=[task_ids[0]], assigned_to=owner_id,
        )
    pool.close()


def test_billing_review_task_queue_is_idempotent_assignable_and_auditable(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="task-feed",
        model_provider_name="provider", mapping_version="v1",
        field_map={"external_record_key": "id", "provider_request_id": "request_id",
                   "model_ref": "model", "operation": "operation",
                   "currency": "currency", "amount": "amount"},
    )
    invocation = repo.record_model_invocation(
        project_id=project_id, report_id=None, actor_user_id=owner_id,
        model_ref="provider/model-a", operation="generation",
        provider_request_id="duplicate-request", status="succeeded", latency_ms=1,
    )
    repo.record_model_invocation(
        project_id=project_id, report_id=None, actor_user_id=owner_id,
        model_ref="provider/model-a", operation="generation",
        provider_request_id="duplicate-request", status="succeeded", latency_ms=2,
    )
    records = [{"id": "task-row", "request_id": "duplicate-request",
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
    first = repo.generate_billing_review_tasks(
        project_id=project_id, actor_user_id=owner_id, import_id=staged["import_id"],
    )
    second = repo.generate_billing_review_tasks(
        project_id=project_id, actor_user_id=owner_id, import_id=staged["import_id"],
    )
    assert first == {"created": 1, "total": 1}
    assert second == {"created": 0, "total": 1}
    task = repo.list_billing_review_tasks(
        project_id=project_id, import_id=staged["import_id"],
    )["items"][0]
    assert task["status"] == "open"
    assert task["match_status"] == "ambiguous"
    detail = repo.get_billing_review_task_detail(
        project_id=project_id, task_id=task["task_id"],
    )
    assert detail is not None
    assert detail["billing_line"]["raw_record"]["id"] == "task-row"
    assert detail["billing_line"]["normalized_record"]["provider_request_id"] == "duplicate-request"
    assert len(detail["billing_line"]["candidate_invocations"]) == 2
    with pytest.raises(ValueError, match="manually confirmed or rejected"):
        repo.update_billing_review_task(
            project_id=project_id, task_id=task["task_id"],
            actor_user_id=owner_id, status="completed",
        )
    assigned = repo.update_billing_review_task(
        project_id=project_id, task_id=task["task_id"],
        actor_user_id=owner_id, assigned_to=owner_id, update_assignee=True,
    )
    assert assigned["status"] == "assigned"
    reviewed = repo.review_billing_import_line(
        project_id=project_id, import_id=staged["import_id"],
        line_id=task["line_id"], actor_user_id=owner_id,
        decision="confirm", invocation_id=invocation["invocation_id"],
        rationale="核对供应商请求 ID 与平台调用记录",
    )
    assert reviewed["match_status"] == "matched"
    completed = repo.update_billing_review_task(
        project_id=project_id, task_id=task["task_id"],
        actor_user_id=owner_id, status="completed",
        comment="人工复核完成",
    )
    assert completed["status"] == "completed"
    history = repo.list_billing_review_task_events(
        project_id=project_id, task_id=task["task_id"],
    )
    assert history["total"] == 4
    assert {event["event_type"] for event in history["items"]} == {
        "created", "assigned", "status_changed",
    }
    with pool.connect() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE asset_review_billing_review_task_events SET comment = 'tampered' "
                "WHERE task_id = ?", (task["task_id"],),
            )
    evidence_id = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    evidence_bytes = b"review evidence"
    evidence = repo.create_billing_review_task_evidence(
        project_id=project_id,
        task_id=task["task_id"],
        evidence_id=evidence_id,
        uploaded_by=owner_id,
        filename="provider-invoice.pdf",
        media_type="application/pdf",
        byte_size=len(evidence_bytes),
        sha256=hashlib.sha256(evidence_bytes).hexdigest(),
        storage_key=f"{evidence_id}/source.bin",
        description="供应商账单原件",
    )
    assert evidence["sha256"] == hashlib.sha256(evidence_bytes).hexdigest()
    listed_evidence = repo.list_billing_review_task_evidence(
        project_id=project_id, task_id=task["task_id"],
    )
    assert listed_evidence["total"] == 1
    assert listed_evidence["items"][0]["filename"] == "provider-invoice.pdf"
    assert repo.get_billing_review_task_evidence(
        project_id=project_id, task_id=task["task_id"], evidence_id=evidence_id,
    )["storage_key"] == f"{evidence_id}/source.bin"
    note = repo.create_billing_review_task_note(
        project_id=project_id, task_id=task["task_id"], note_id="note-1",
        created_by=owner_id, note_type="review", content="请核对账单金额与调用记录",
        evidence_ids=[evidence_id],
    )
    assert note["content"] == "请核对账单金额与调用记录"
    assert note["evidence"][0]["evidence_id"] == evidence_id
    reply = repo.create_billing_review_task_note(
        project_id=project_id, task_id=task["task_id"], note_id="note-2",
        created_by=owner_id, note_type="reply", content="已核对，金额存在差异",
        parent_note_id="note-1",
    )
    assert reply["parent_note_id"] == "note-1"
    notes = repo.list_billing_review_task_notes(
        project_id=project_id, task_id=task["task_id"],
    )
    assert notes["total"] == 2
    assert {item["note_id"] for item in notes["items"]} == {"note-1", "note-2"}
    assert next(item for item in notes["items"] if item["note_id"] == "note-1")["evidence"][0]["filename"] == "provider-invoice.pdf"
    with pytest.raises(LookupError, match="evidence files"):
        repo.create_billing_review_task_note(
            project_id=project_id, task_id=task["task_id"], note_id="note-cross",
            created_by=owner_id, note_type="review", content="引用其他任务证据",
            evidence_ids=["missing-evidence"],
        )
    with pool.connect() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE asset_review_billing_review_task_evidence "
                "SET description = 'tampered' WHERE evidence_id = ?",
                (evidence_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "DELETE FROM asset_review_billing_review_task_evidence WHERE evidence_id = ?",
                (evidence_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE asset_review_billing_review_task_notes "
                "SET content = 'overwritten' WHERE note_id = 'note-1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "DELETE FROM asset_review_billing_review_task_note_evidence "
                "WHERE note_id = 'note-1' AND evidence_id = ?",
                (evidence_id,),
            )
    pool.close()


def test_billing_review_sla_schema_is_configurable_and_extension_events_are_immutable(
    tmp_path: Path,
) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    with pool.connect() as conn:
        task_columns = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(asset_review_billing_review_tasks)").fetchall()
        }
        assert {"task_type", "sla_policy_id", "due_at"}.issubset(task_columns)
        policy_columns = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(asset_review_billing_sla_policies)").fetchall()
        }
        assert {
            "policy_id", "project_id", "task_type", "duration_seconds", "enabled",
        }.issubset(policy_columns)
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE constraint failed"):
            conn.execute(
                "INSERT INTO asset_review_billing_sla_policies "
                "(policy_id, project_id, task_type, duration_seconds, enabled, created_by, created_at, updated_at) "
                "VALUES ('policy-a', ?, 'custom-review-type', 3600, 1, ?, 1, 1)",
                (project_id, owner_id),
            )
            conn.execute(
                "INSERT INTO asset_review_billing_sla_policies "
                "(policy_id, project_id, task_type, duration_seconds, enabled, created_by, created_at, updated_at) "
                "VALUES ('policy-b', ?, 'custom-review-type', 7200, 1, ?, 1, 1)",
                (project_id, owner_id),
            )
    pool.close()


def test_billing_review_sla_policy_deadline_extension_and_overdue_queue(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id, actor_user_id=owner_id, provider_key="sla-test-feed",
        model_provider_name="provider", mapping_version="v1",
        field_map={"external_record_key": "id", "provider_request_id": "request_id",
                   "model_ref": "model", "operation": "operation",
                   "currency": "currency", "amount": "amount"},
    )
    for latency in (1, 2):
        repo.record_model_invocation(
            project_id=project_id, report_id=None, actor_user_id=owner_id,
            model_ref="provider/model-a", operation="generation",
            provider_request_id="sla-ambiguous-request", status="succeeded", latency_ms=latency,
        )
    records = [{"id": "sla-task-row", "request_id": "sla-ambiguous-request",
                "model": "provider/model-a", "operation": "generation",
                "currency": "USD", "amount": "0.1"}]
    digest = hashlib.sha256(__import__("json").dumps(
        records, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    staged = repo.create_billing_import(
        project_id=project_id, mapping_id=mapping["mapping_id"], imported_by=owner_id,
        source_filename="sla-tasks.json", source_sha256=digest, records=records,
    )
    repo.reconcile_billing_import(
        project_id=project_id, import_id=staged["import_id"], actor_user_id=owner_id,
    )
    policy = repo.save_billing_sla_policy(
        project_id=project_id, actor_user_id=owner_id,
        task_type="custom-review", duration_seconds=60,
    )
    generated = repo.generate_billing_review_tasks(
        project_id=project_id, actor_user_id=owner_id,
        import_id=staged["import_id"], task_type="custom-review",
    )
    assert generated == {"created": 1, "total": 1, "sla_assigned": 1}
    task = repo.list_billing_review_tasks(
        project_id=project_id, import_id=staged["import_id"],
    )["items"][0]
    assert task["task_type"] == "custom-review"
    assert task["sla_policy_id"] == policy["policy_id"]
    assert task["due_at"] is not None
    overdue = repo.list_overdue_billing_review_tasks(
        project_id=project_id, as_of=int(task["due_at"]) + 1,
    )
    assert overdue["total"] == 1
    assert overdue["items"][0]["sla_state"] == "overdue"
    summary = repo.summarize_billing_review_sla(
        project_id=project_id, as_of=int(task["due_at"]) + 1,
    )
    assert summary["overall"]["total_tasks"] == 1
    assert summary["overall"]["sla_tasks"] == 1
    assert summary["overall"]["active_overdue"] == 1
    assert summary["overall"]["on_time_rate"] is None
    assert summary["by_task_type"][0]["key"] == "custom-review"
    with pytest.raises(ValueError, match="created_after"):
        repo.summarize_billing_review_sla(
            project_id=project_id, created_after=20, created_before=10,
        )
    extension = repo.create_billing_task_extension_request(
        project_id=project_id, task_id=task["task_id"], requested_by=owner_id,
        requested_due_at=int(task["due_at"]) + 3600, rationale="补充核验所需资料",
    )
    assert extension["status"] == "pending"
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE constraint failed"):
        repo.create_billing_task_extension_request(
            project_id=project_id, task_id=task["task_id"], requested_by=owner_id,
            requested_due_at=int(task["due_at"]) + 7200, rationale="重复申请",
        )
    decided = repo.decide_billing_task_extension_request(
        project_id=project_id, request_id=extension["request_id"],
        decided_by=owner_id, decision="approved", comment="同意延期",
    )
    assert decided["status"] == "approved"
    updated_task = repo.get_billing_review_task(
        project_id=project_id, task_id=task["task_id"],
    )
    assert updated_task["due_at"] == int(task["due_at"]) + 3600
    assert repo.list_billing_task_extension_events(
        project_id=project_id, task_id=task["task_id"],
    )["total"] == 2
    repo.review_billing_import_line(
        project_id=project_id, import_id=staged["import_id"], line_id=task["line_id"],
        actor_user_id=owner_id, decision="reject", rationale="账单记录经人工核验后忽略",
    )
    repo.update_billing_review_task(
        project_id=project_id, task_id=task["task_id"], actor_user_id=owner_id,
        status="completed", comment="复核完成",
    )
    completed_summary = repo.summarize_billing_review_sla(project_id=project_id)
    assert completed_summary["overall"]["completed_tasks"] == 1
    assert completed_summary["overall"]["completed_on_time"] == 1
    assert completed_summary["overall"]["completed_late"] == 0
    assert completed_summary["overall"]["average_processing_seconds"] is not None
    revised = repo.save_billing_sla_policy(
        project_id=project_id, actor_user_id=owner_id,
        task_type="custom-review", duration_seconds=120, enabled=False,
    )
    assert revised["policy_id"] == policy["policy_id"]
    revisions = repo.list_billing_sla_policy_revisions(
        project_id=project_id, policy_id=policy["policy_id"],
    )
    assert revisions["total"] == 2
    with pool.connect() as conn:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE asset_review_billing_sla_policy_revisions SET duration_seconds = 1 "
                "WHERE policy_id = ?", (policy["policy_id"],),
            )
    pool.close()



def test_sla_notification_rules_outbox_deduplication_and_retry_history(
    tmp_path: Path,
) -> None:
    pool, repo, owner_id, project_id = _setup(tmp_path)
    mapping = repo.save_billing_mapping_profile(
        project_id=project_id,
        actor_user_id=owner_id,
        provider_key="billing-notification-test",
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
    records = [{
        "id": "notification-line-1",
        "model": "provider/model-a",
        "operation": "usage",
        "timestamp": 100,
        "currency": "USD",
        "amount": "0.10",
    }]
    source_digest = hashlib.sha256(b"notification-billing-record").hexdigest()
    imported = repo.create_billing_import(
        project_id=project_id,
        mapping_id=mapping["mapping_id"],
        imported_by=owner_id,
        source_filename="notification.csv",
        source_sha256=source_digest,
        records=records,
    )
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_billing_import_lines SET match_status = 'unmatched' "
            "WHERE project_id = ? AND import_id = ?",
            (project_id, imported["import_id"]),
        )

    repo.save_billing_sla_policy(
        project_id=project_id,
        actor_user_id=owner_id,
        task_type="custom_review",
        duration_seconds=3600,
    )
    generated = repo.generate_billing_review_tasks(
        project_id=project_id,
        actor_user_id=owner_id,
        import_id=imported["import_id"],
        task_type="custom_review",
    )
    assert generated["created"] == 1
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_billing_review_tasks SET assigned_to = ?, "
            "status = 'assigned', due_at = 10000 "
            "WHERE project_id = ? AND import_id = ?",
            (owner_id, project_id, imported["import_id"]),
        )
        task = conn.execute(
            "SELECT task_id FROM asset_review_billing_review_tasks "
            "WHERE project_id = ? AND import_id = ?",
            (project_id, imported["import_id"]),
        ).fetchone()

    rule = repo.save_billing_sla_notification_rule(
        project_id=project_id,
        actor_user_id=owner_id,
        task_type="custom_review",
        trigger_type="before_due",
        threshold_seconds=60,
        escalation_level=0,
        recipient_strategy="assignee",
        channel_key="test.inbox",
        config={"template_key": "sla.reminder"},
    )
    assert rule["config"] == {"template_key": "sla.reminder"}
    revised = repo.save_billing_sla_notification_rule(
        project_id=project_id,
        actor_user_id=owner_id,
        rule_id=rule["rule_id"],
        task_type="custom_review",
        trigger_type="before_due",
        threshold_seconds=120,
        escalation_level=1,
        recipient_strategy="assignee",
        channel_key="test.inbox",
        config={"template_key": "sla.escalation"},
    )
    assert revised["escalation_level"] == 1
    revisions = repo.list_billing_sla_notification_rule_revisions(
        project_id=project_id, rule_id=rule["rule_id"],
    )
    assert revisions["total"] == 2
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with pool.transaction() as conn:
            conn.execute(
                "UPDATE asset_review_billing_sla_notification_rule_revisions "
                "SET action = 'created' WHERE project_id = ? AND rule_id = ?",
                (project_id, rule["rule_id"]),
            )

    queued = repo.enqueue_due_billing_sla_notifications(
        project_id=project_id, as_of=9880,
    )
    assert queued["created"] == 1
    duplicate = repo.enqueue_due_billing_sla_notifications(
        project_id=project_id, as_of=9880,
    )
    assert duplicate["created"] == 0

    assert repo.claim_billing_notifications(
        worker_id="unregistered-channel-worker", now=9881,
        channel_keys=("unregistered.channel",),
    ) == []
    claimed = repo.claim_billing_notifications(
        worker_id="notification-worker-a", now=9881, lease_seconds=30,
        channel_keys=("test.inbox",),
    )
    assert len(claimed) == 1
    notification_id = claimed[0]["notification_id"]
    failed = repo.finish_billing_notification(
        notification_id=notification_id,
        worker_id="notification-worker-a",
        succeeded=False,
        error="provider temporarily unavailable",
        error_category="rate_limited",
        retry_after_seconds=5,
        max_attempts=2,
        now=9882,
    )
    assert failed["status"] == "failed"
    retried = repo.claim_billing_notifications(
        worker_id="notification-worker-b", now=9887, lease_seconds=30,
    )
    assert len(retried) == 1
    dead = repo.finish_billing_notification(
        notification_id=notification_id,
        worker_id="notification-worker-b",
        succeeded=False,
        error="provider still unavailable",
        retry_after_seconds=5,
        max_attempts=2,
        now=9888,
    )
    assert dead["status"] == "dead"
    events = repo.list_billing_notification_events(
        project_id=project_id, notification_id=notification_id,
    )
    assert [item["event_type"] for item in events["items"]] == [
        "queued", "claimed", "failed", "retried", "dead_lettered",
    ]
    assert events["items"][2]["detail"] == {
        "error": "provider temporarily unavailable",
        "error_category": "rate_limited",
        "retryable": True,
    }

    replayed = repo.replay_dead_billing_notification(
        project_id=project_id, notification_id=notification_id,
        actor_user_id=owner_id, rationale="渠道凭据已更新并完成连通性检查", now=9889,
    )
    assert replayed["status"] == "pending"
    assert replayed["attempt_count"] == 0
    assert replayed["available_at"] == 9889
    assert replayed["dedupe_key"] != claimed[0]["dedupe_key"]
    replay_events = repo.list_billing_notification_events(
        project_id=project_id, notification_id=notification_id,
    )
    replay_event = replay_events["items"][-1]
    assert replay_event["event_type"] == "retried"
    assert replay_event["attempt_number"] == 2
    assert replay_event["detail"] == {
        "action": "manual_dead_letter_replay",
        "actor_user_id": owner_id,
        "previous_attempt_count": 2,
        "previous_dedupe_key": claimed[0]["dedupe_key"],
        "dedupe_key": replayed["dedupe_key"],
        "rationale": "渠道凭据已更新并完成连通性检查",
    }
    replay_claim = repo.claim_billing_notifications(
        worker_id="notification-worker-d", now=9889, lease_seconds=30,
    )
    assert len(replay_claim) == 1
    permanent = repo.finish_billing_notification(
        notification_id=notification_id, worker_id="notification-worker-d",
        succeeded=False, error="recipient address rejected",
        error_category="invalid_recipient", retryable=False,
        retry_after_seconds=0, max_attempts=5, now=9890,
    )
    assert permanent["status"] == "dead"
    permanent_events = repo.list_billing_notification_events(
        project_id=project_id, notification_id=notification_id,
    )
    assert permanent_events["items"][-1]["detail"] == {
        "error": "recipient address rejected",
        "error_category": "invalid_recipient",
        "retryable": False,
    }
    with pytest.raises(ValueError, match="only dead-letter"):
        repo.replay_dead_billing_notification(
            project_id=project_id, notification_id=notification_id,
            actor_user_id=owner_id, rationale="重复恢复", now=9890,
        )
    # Restore the terminal fixture so subsequent assertions can exercise a
    # separate deadline-change cancellation path without consuming this replay.
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_billing_notification_outbox SET status = 'dead', "
            "attempt_count = 2, last_error = 'provider still unavailable', "
            "available_at = 9888, updated_at = 9888 "
            "WHERE project_id = ? AND notification_id = ?",
            (project_id, notification_id),
        )
        conn.execute(
            "UPDATE asset_review_billing_review_tasks SET due_at = 10001 "
            "WHERE project_id = ? AND task_id = ?",
            (project_id, task["task_id"]),
        )
    with pytest.raises(ValueError, match="deadline is no longer current"):
        repo.replay_dead_billing_notification(
            project_id=project_id, notification_id=notification_id,
            actor_user_id=owner_id, rationale="任务截止时间已经变化", now=9891,
        )
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_billing_review_tasks SET due_at = 10000 "
            "WHERE project_id = ? AND task_id = ?",
            (project_id, task["task_id"]),
        )

    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_billing_review_tasks SET due_at = 11000 "
            "WHERE project_id = ? AND task_id = ?",
            (project_id, task["task_id"]),
        )
    rescheduled = repo.enqueue_due_billing_sla_notifications(
        project_id=project_id, as_of=10880,
    )
    assert rescheduled["created"] == 1
    processing = repo.claim_billing_notifications(
        worker_id="notification-worker-c", now=10881, lease_seconds=30,
    )
    assert len(processing) == 1
    processing_id = processing[0]["notification_id"]
    assert repo.renew_billing_notification_lease(
        notification_id=processing_id, worker_id="notification-worker-c",
        lease_seconds=30, now=10882,
    ) is True
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_billing_review_tasks SET status = 'completed' "
            "WHERE project_id = ? AND task_id = ?",
            (project_id, task["task_id"]),
        )
    assert repo.renew_billing_notification_lease(
        notification_id=processing_id, worker_id="notification-worker-c",
        lease_seconds=30, now=10882,
    ) is False
    assert repo.validate_billing_notification_before_delivery(
        notification_id=processing_id, worker_id="notification-worker-c", now=10882,
    ) is False
    cancelled = repo.list_billing_notifications(
        project_id=project_id, task_id=task["task_id"], status="cancelled",
    )
    assert cancelled["total"] == 1
    cancelled_events = repo.list_billing_notification_events(
        project_id=project_id, notification_id=processing_id,
    )
    assert cancelled_events["items"][-1]["event_type"] == "cancelled"
    assert cancelled_events["items"][-1]["detail"]["reason"] == (
        "task_state_or_deadline_changed_during_delivery"
    )
    summary = repo.summarize_billing_notification_delivery(
        project_id=project_id, channel_key="test.inbox", task_type="custom_review",
    )
    assert summary["total_notifications"] == 2
    assert summary["dead"] == 1
    assert summary["cancelled"] == 1
    assert summary["terminal_delivery_count"] == 1
    assert summary["delivery_failure_rate"] == 1.0
    assert summary["by_channel"][0]["channel_key"] == "test.inbox"
    with pytest.raises(ValueError, match="created_before"):
        repo.summarize_billing_notification_delivery(
            project_id=project_id, created_after=200, created_before=100,
        )
    pool.close()



def test_billing_notification_worker_heartbeat_is_durable_and_staleness_is_derived(db) -> None:
    repo = AssetReviewRepo(db)
    first = repo.record_billing_notification_worker_state(
        worker_id="notification-worker-a", status="running",
        metrics={"sent": 3, "failed": 1}, host_name="worker-host", process_id=123,
        now=100,
    )
    assert first["status"] == "running"
    assert first["metrics"] == {"failed": 1, "sent": 3}
    assert first["started_at"] == 100
    refreshed = repo.record_billing_notification_worker_state(
        worker_id="notification-worker-a", status="running",
        metrics={"sent": 4}, host_name="worker-host", process_id=123,
        now=120,
    )
    assert refreshed["started_at"] == 100
    assert refreshed["heartbeat_at"] == 120
    assert refreshed["instance_token"] == "legacy"
    with pytest.raises(RuntimeError, match="owned by another active instance"):
        repo.record_billing_notification_worker_state(
            worker_id="notification-worker-a", instance_token="replica-two",
            status="running", metrics={"sent": 0}, host_name="worker-host",
            process_id=124, stale_after_seconds=30, now=140,
        )
    assert repo.list_billing_notification_workers(stale_after_seconds=30, now=140)[0][
        "health_status"
    ] == "running"
    assert repo.list_billing_notification_workers(stale_after_seconds=10, now=140)[0][
        "health_status"
    ] == "stale"
    # A new process may take over only after the prior heartbeat is stale.
    restarted = repo.record_billing_notification_worker_state(
        worker_id="notification-worker-a", instance_token="replica-two",
        status="running", metrics={"sent": 0}, host_name="worker-host",
        process_id=124, stale_after_seconds=30, now=151,
    )
    assert restarted["started_at"] == 151
    assert restarted["instance_token"] == "replica-two"
    # A late heartbeat from the fenced-out process cannot overwrite the new owner.
    with pytest.raises(RuntimeError, match="owned by another active instance"):
        repo.record_billing_notification_worker_state(
            worker_id="notification-worker-a", instance_token="legacy",
            status="running", metrics={"sent": 99}, host_name="worker-host",
            process_id=123, stale_after_seconds=30, now=152,
        )
    stopped = repo.record_billing_notification_worker_state(
        worker_id="notification-worker-a", instance_token="replica-two",
        status="stopped", metrics={"sent": 0}, host_name="worker-host",
        process_id=124, now=160,
    )
    assert stopped["stopped_at"] == 160
    restarted_again = repo.record_billing_notification_worker_state(
        worker_id="notification-worker-a", instance_token="replica-three",
        status="running", metrics={"sent": 0}, host_name="worker-host",
        process_id=125, now=200,
    )
    assert restarted_again["started_at"] == 200
    assert restarted_again["stopped_at"] is None
