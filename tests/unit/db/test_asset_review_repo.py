"""Persistence tests for asset-review project facts."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from octop.infra.asset_review.configuration_service import ConfigurationService
from octop.infra.asset_review.configuration_snapshot import build_configuration_snapshot
from octop.infra.asset_review.configuration_validation import ConfigurationSchemaRegistry
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo


@pytest.fixture
def db(tmp_path: Path) -> SqlitePool:
    pool = SqlitePool(tmp_path / "asset-review.db")
    run_migrations(pool)
    return pool


@pytest.fixture
def owner_id(db: SqlitePool) -> int:
    return UserRepo(db).create(username="asset-review-owner", password_hash="hash", role="user")


def test_asset_review_migration_creates_tables(db: SqlitePool) -> None:
    with db.connect() as conn:
        tables = {
            row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        version = conn.execute("SELECT version FROM _schema_version").fetchone()[0]
    assert {
        "asset_review_projects",
        "asset_review_fact_versions",
        "asset_review_fact_reviews",
        "asset_review_documents",
        "asset_review_standard_packages",
        "asset_review_standard_items",
        "asset_review_standard_events",
        "asset_review_standard_package_events",
        "asset_review_report_templates",
        "asset_review_template_variables",
        "asset_review_template_events",
        "asset_review_reports",
        "asset_review_report_sections",
        "asset_review_chapter_drafts",
        "asset_review_chapter_draft_events",
        "asset_review_report_workflow_events",
        "asset_review_report_issues",
        "asset_review_report_issue_events",
        "asset_review_project_members",
        "asset_review_project_member_events",
        "asset_review_workflow_runs",
        "asset_review_workflow_nodes",
        "asset_review_workflow_events",
        "asset_review_model_invocations",
        "asset_review_workflow_recovery_approvals",
        "asset_review_workflow_recovery_approval_events",
        "asset_review_workflow_side_effects",
        "asset_review_workflow_side_effect_events",
        "asset_review_configuration_revisions",
        "asset_review_configuration_events",
        "asset_review_project_config_bindings",
        "asset_review_configuration_validation_runs",
    }.issubset(tables)
    assert version == 72
    with db.connect() as conn:
        immutable_triggers = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            )
        }
    assert {
        "trg_asset_review_configuration_events_no_update",
        "trg_asset_review_configuration_events_no_delete",
        "trg_asset_review_configuration_revisions_no_content_update",
        "trg_asset_review_configuration_revisions_no_delete",
        "trg_asset_review_project_config_bindings_no_update",
        "trg_asset_review_project_config_bindings_no_delete",
        "trg_asset_review_configuration_validation_runs_no_update",
        "trg_asset_review_configuration_validation_runs_no_delete",
    }.issubset(immutable_triggers)
    with db.connect() as conn:
        workflow_node_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(asset_review_workflow_nodes)")
        }
        item_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(asset_review_standard_items)")
        }
        binding_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(asset_review_project_config_bindings)"
            )
        }
    assert {"sheet_role", "canonical_field_code"}.issubset(item_columns)
    assert {
        "schema_revision_id",
        "schema_snapshot_json",
        "schema_sha256",
        "validation_run_id",
    }.issubset(binding_columns)
    assert {
        "lease_token",
        "lease_expires_at",
        "heartbeat_at",
        "retry_delay_seconds",
        "recovery_policy_json",
    }.issubset(workflow_node_columns)

    # Re-running startup migrations must be idempotent.
    run_migrations(db)
    with db.connect() as conn:
        assert conn.execute("SELECT version FROM _schema_version").fetchone()[0] == 72

    # Simulate a database restored at v39 and verify both later upgrades.
    with db.connect() as conn:
        conn.execute("DROP TABLE asset_review_standard_package_events")
        conn.execute("DROP INDEX idx_asset_review_standard_items_role")
        conn.execute("ALTER TABLE asset_review_standard_items DROP COLUMN canonical_field_code")
        conn.execute("ALTER TABLE asset_review_standard_items DROP COLUMN sheet_role")
        conn.execute("UPDATE _schema_version SET version = 39")
    run_migrations(db)
    with db.connect() as conn:
        upgraded_version = conn.execute("SELECT version FROM _schema_version").fetchone()[0]
        upgraded_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' "
            "AND name = 'asset_review_standard_package_events'"
        ).fetchone()
    assert upgraded_version == 72
    assert upgraded_table is not None


def test_asset_review_migrations_replay_when_watermark_lags_physical_schema(
    db: SqlitePool,
) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE _schema_version SET version = 40")

    run_migrations(db)

    with db.connect() as conn:
        version = conn.execute("SELECT version FROM _schema_version").fetchone()[0]
        report_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(asset_review_reports)")
        }
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    assert version == 72
    assert {
        "workflow_status",
        "reviewer_user_id",
        "submitted_by",
        "finalized_by",
    }.issubset(report_columns)
    assert {
        "asset_review_standard_package_events",
        "asset_review_report_workflow_events",
        "asset_review_report_issues",
        "asset_review_report_issue_events",
        "asset_review_project_members",
        "asset_review_project_member_events",
    }.issubset(tables)


def test_project_fact_versioning_and_review_history(db: SqlitePool, owner_id: int) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="商誉减值测试项目",
        project_type="goodwill_impairment",
        valuation_subject="测试资产组",
        metadata={"template_code": "GOODWILL-01"},
    )
    assert project["metadata"]["template_code"] == "GOODWILL-01"

    first = repo.create_fact_version(
        project_id=project["project_id"],
        field_code="CARRYING_AMOUNT",
        subject_key="CGU-A",
        period_key="2025-12-31",
        value="1200000",
        unit="CNY",
        source_document_id=None,
        source_locator={"sheet": "资产组明细", "row": 8},
        created_by=owner_id,
    )
    second = repo.create_fact_version(
        project_id=project["project_id"],
        field_code="CARRYING_AMOUNT",
        subject_key="CGU-A",
        period_key="2025-12-31",
        value="1250000",
        unit="CNY",
        source_document_id=None,
        source_locator={"sheet": "资产组明细", "row": 9},
        created_by=owner_id,
        fact_key=first["fact_key"],
    )
    assert second["version"] == 2
    assert second["fact_version_id"] != first["fact_version_id"]

    with pytest.raises(ValueError, match="identity unchanged"):
        repo.create_fact_version(
            project_id=project["project_id"],
            field_code="OTHER_FIELD",
            subject_key="CGU-A",
            period_key="2025-12-31",
            value="1250000",
            unit="CNY",
            source_document_id=None,
            source_locator={},
            created_by=owner_id,
            fact_key=first["fact_key"],
        )
    with pytest.raises(ValueError, match="only the current fact version"):
        repo.review_fact(
            fact_version_id=first["fact_version_id"],
            decision="confirmed",
            comment="stale version must not be reviewed",
            reviewed_by=owner_id,
        )

    reviewed = repo.review_fact(
        fact_version_id=second["fact_version_id"],
        decision="confirmed",
        comment="已与原始资料核对",
        reviewed_by=owner_id,
    )
    assert reviewed is not None
    assert reviewed["status"] == "confirmed"
    assert reviewed["review_comment"] == "已与原始资料核对"

    current = repo.list_current_facts(project["project_id"])
    assert len(current) == 1
    assert current[0]["version"] == 2
    assert current[0]["value"] == "1250000"
    assert current[0]["status"] == "confirmed"


def test_project_document_metadata_and_fact_source_scope(db: SqlitePool, owner_id: int) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Source-linked project",
        project_type="custom",
    )
    document = repo.create_document(
        project_id=project["project_id"],
        filename="source.csv",
        media_type="text/csv",
        byte_size=10,
        sha256="a" * 64,
        storage_key="opaque/source.bin",
        created_by=owner_id,
        document_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
    )
    assert document["document_id"] == "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    assert len(repo.list_documents(project["project_id"])) == 1

    fact = repo.create_fact_version(
        project_id=project["project_id"],
        field_code="SOURCE_TOTAL",
        subject_key="",
        period_key="2025",
        value=100,
        unit="CNY",
        source_document_id=document["document_id"],
        source_locator={"row": 2},
        created_by=owner_id,
    )
    assert fact["source_document_id"] == document["document_id"]

    with pytest.raises(ValueError, match="same project"):
        repo.create_fact_version(
            project_id="another-project",
            field_code="SOURCE_TOTAL",
            subject_key="",
            period_key="2025",
            value=100,
            unit="CNY",
            source_document_id=document["document_id"],
            source_locator={"row": 2},
            created_by=owner_id,
        )


def test_referenced_project_document_cannot_be_deleted(db: SqlitePool, owner_id: int) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Protected source project",
        project_type="custom",
    )
    document = repo.create_document(
        project_id=project["project_id"],
        filename="source.csv",
        media_type="text/csv",
        byte_size=10,
        sha256="b" * 64,
        storage_key="opaque/source.bin",
        created_by=owner_id,
        document_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
    )
    repo.create_fact_version(
        project_id=project["project_id"],
        field_code="SOURCE_TOTAL",
        subject_key="",
        period_key="2025",
        value=100,
        unit="CNY",
        source_document_id=document["document_id"],
        source_locator={"row": 2},
        created_by=owner_id,
    )
    with pytest.raises(ValueError, match="referenced by project facts"):
        repo.delete_document(document["document_id"])


def test_standard_workbook_package_review_and_activation(db: SqlitePool, owner_id: int) -> None:
    repo = AssetReviewRepo(db)
    package = repo.create_standard_package(
        package_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
        owner_user_id=owner_id,
        name="机构标准 V2.2",
        source_filename="institution.xlsx",
        source_sha256="c" * 64,
        source_storage_key="01ARZ3NDEKTSV4RRFFQ69G5FAV/source.bin",
        summary={"item_count": 2},
        items=[
            {
                "sheet_name": "02_数据字典",
                "sheet_role": "dictionary",
                "canonical_field_code": "VALUATION_DATE",
                "row_number": 7,
                "item_key": "字段编码=VALUATION_DATE",
                "payload": {"字段编码": "VALUATION_DATE"},
                "responsibility": ["评估机构填写"],
                "source_status": "待机构确认",
            },
            {
                "sheet_name": "05_CEL审核规则",
                "row_number": 7,
                "item_key": "规则ID=RULE-001",
                "payload": {"规则ID": "RULE-001"},
                "responsibility": ["评估机构填写"],
                "source_status": "草拟",
            },
        ],
        created_by=owner_id,
    )
    assert package["status"] == "draft"
    assert package["item_count"] == 2
    assert package["pending_count"] == 2

    items = repo.list_standard_package_items(package["package_id"])
    assert len(items) == 2
    assert items[0]["review_state"] == "pending"
    with pytest.raises(ValueError, match="at least one dictionary field"):
        repo.activate_standard_package(package["package_id"], activated_by=owner_id)

    confirmed = repo.review_standard_item(
        item_id=items[0]["item_id"],
        decision="confirmed",
        comment="专业负责人确认字段口径",
        reviewed_by=owner_id,
    )
    assert confirmed is not None
    assert confirmed["review_state"] == "confirmed"
    active = repo.activate_standard_package(package["package_id"], activated_by=owner_id)
    assert active is not None
    assert active["status"] == "active"
    assert active["confirmed_count"] == 1
    assert active["confirmed_dictionary_count"] == 1
    lifecycle_events = repo.list_standard_package_events(package["package_id"])
    assert [event["event_type"] for event in lifecycle_events] == ["activated", "imported"]
    assert lifecycle_events[0]["actor_user_id"] == owner_id
    assert active["confirmed_dictionary_count"] == 1
    with pytest.raises(ValueError, match="only draft standard packages"):
        repo.review_standard_item(
            item_id=items[1]["item_id"],
            decision="confirmed",
            comment="must not mutate a published package",
            reviewed_by=owner_id,
        )

    with db.connect() as conn:
        event_count = conn.execute(
            "SELECT COUNT(*) FROM asset_review_standard_events WHERE item_id = ?",
            (items[0]["item_id"],),
        ).fetchone()[0]
    assert event_count == 1


def test_standard_package_activation_rejects_tampered_profile_snapshot(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    snapshot = build_configuration_snapshot(
        {"sheet_roles": {"dictionary": ["Field Catalog"]}},
        schema_version=1,
    )
    package = repo.create_standard_package(
        package_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
        owner_user_id=owner_id,
        name="Versioned standard package",
        source_filename="institution.xlsx",
        source_sha256="d" * 64,
        source_storage_key="standard/source.bin",
        summary={
            "item_count": 1,
            "profile_schema_version": snapshot["schema_version"],
            "profile_snapshot": snapshot["configuration"],
            "profile_sha256": snapshot["sha256"],
        },
        items=[
            {
                "sheet_name": "Field Catalog",
                "sheet_role": "dictionary",
                "canonical_field_code": "FIELD_A",
                "row_number": 2,
                "item_key": "字段编码=FIELD_A",
                "payload": {"Canonical Code": "FIELD_A"},
            }
        ],
        created_by=owner_id,
    )
    item = repo.list_standard_package_items(package["package_id"])[0]
    repo.review_standard_item(
        item_id=item["item_id"],
        decision="confirmed",
        comment="专业确认",
        reviewed_by=owner_id,
    )
    with db.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_standard_packages SET summary_json = ? WHERE package_id = ?",
            (
                json.dumps(
                    {
                        "item_count": 1,
                        "profile_schema_version": 1,
                        "profile_snapshot": {"sheet_roles": {"dictionary": ["Tampered"]}},
                        "profile_sha256": snapshot["sha256"],
                    }
                ),
                package["package_id"],
            ),
        )

    with pytest.raises(ValueError, match="profile snapshot is invalid"):
        repo.activate_standard_package(package["package_id"], activated_by=owner_id)


def test_template_publication_requires_active_standard_package(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Template without standard package",
        project_type="goodwill_impairment",
    )
    document = repo.create_document(
        project_id=project["project_id"],
        filename="template.docx",
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        byte_size=100,
        sha256="c" * 64,
        storage_key="template/no-package.docx",
        created_by=owner_id,
        document_id="01ARZ3NDEKTSV4RRFFQ69G5FAY",
    )
    template = repo.create_report_template(
        project_id=project["project_id"],
        source_document_id=document["document_id"],
        template_code="NO-PACKAGE",
        name="未绑定标准包模板",
        business_type="goodwill_impairment",
        report_type="valuation_report",
        source_sha256=document["sha256"],
        structure={},
        variables=[],
        created_by=owner_id,
    )

    with pytest.raises(ValueError, match="active institution standard package"):
        repo.publish_report_template(
            template_id=template["template_id"],
            published_by=owner_id,
        )

    unchanged = repo.get_report_template(template["template_id"])
    assert unchanged is not None
    assert unchanged["status"] == "draft"
    assert unchanged["standard_package_id"] is None


def test_report_template_version_mapping_and_publication(db: SqlitePool, owner_id: int) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="商誉减值测试",
        project_type="goodwill_impairment",
    )
    package_id = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    repo.create_standard_package(
        package_id=package_id,
        owner_user_id=owner_id,
        name="已确认字段字典",
        source_filename="dictionary.xlsx",
        source_sha256="d" * 64,
        source_storage_key=f"{package_id}/source.bin",
        summary={"item_count": 1},
        items=[
            {
                "sheet_name": "02_数据字典",
                "sheet_role": "dictionary",
                "canonical_field_code": "VALUATION_DATE",
                "row_number": 7,
                "item_key": "字段编码=VALUATION_DATE",
                "payload": {
                    "标准字段编码（Field Code）": "VALUATION_DATE",
                    "字段中文名称": "评估基准日",
                },
                "responsibility": ["评估机构填写"],
            }
        ],
        created_by=owner_id,
    )
    dictionary_item = repo.list_standard_package_items(package_id)[0]
    repo.review_standard_item(
        item_id=dictionary_item["item_id"],
        decision="confirmed",
        comment="专业确认",
        reviewed_by=owner_id,
    )
    repo.activate_standard_package(package_id, activated_by=owner_id)

    document = repo.create_document(
        project_id=project["project_id"],
        filename="goodwill-report.docx",
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        byte_size=100,
        sha256="e" * 64,
        storage_key="template/source.bin",
        created_by=owner_id,
        document_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
    )
    first = repo.create_report_template(
        project_id=project["project_id"],
        source_document_id=document["document_id"],
        template_code="GOODWILL-REPORT",
        name="商誉减值测试报告",
        business_type="goodwill_impairment",
        report_type="valuation_report",
        source_sha256=document["sha256"],
        structure={"headings": [{"text": "评估结论"}]},
        variables=[
            {"name": "valuation_date", "occurrence_count": 2, "locations": []},
            {"name": "legacy_note", "occurrence_count": 1, "locations": []},
        ],
        created_by=owner_id,
    )
    assert first["version"] == 1
    with pytest.raises(ValueError, match="all template variables"):
        repo.publish_report_template(template_id=first["template_id"], published_by=owner_id)
    with pytest.raises(ValueError, match="active professionally confirmed dictionary"):
        repo.map_report_template_variable(
            template_id=first["template_id"],
            variable_name="valuation_date",
            mapping_status="mapped",
            field_code="UNCONFIRMED_FIELD",
            comment="",
            reviewed_by=owner_id,
        )
    mapped = repo.map_report_template_variable(
        template_id=first["template_id"],
        variable_name="valuation_date",
        mapping_status="mapped",
        field_code=" VALUATION_DATE ",
        comment="精确字段编码匹配后由专业人员确认",
        reviewed_by=owner_id,
    )
    assert mapped is not None
    assert mapped["mapping_status"] == "mapped"
    ignored = repo.map_report_template_variable(
        template_id=first["template_id"],
        variable_name="legacy_note",
        mapping_status="ignored",
        field_code=None,
        comment="历史固定说明，不作为动态字段",
        reviewed_by=owner_id,
    )
    assert ignored is not None
    published = repo.publish_report_template(
        template_id=first["template_id"], published_by=owner_id
    )
    assert published is not None
    assert published["status"] == "published"
    assert published["standard_package_id"] == package_id

    second = repo.create_report_template(
        project_id=project["project_id"],
        source_document_id=document["document_id"],
        template_code="GOODWILL-REPORT",
        name="商誉减值测试报告修订版",
        business_type="goodwill_impairment",
        report_type="valuation_report",
        source_sha256=document["sha256"],
        structure={},
        variables=[],
        created_by=owner_id,
    )
    assert second["version"] == 2
    published_second = repo.publish_report_template(
        template_id=second["template_id"], published_by=owner_id
    )
    assert published_second is not None
    assert published_second["status"] == "published"
    retired_first = repo.get_report_template(first["template_id"])
    assert retired_first is not None
    assert retired_first["status"] == "retired"
    first_events = repo.list_report_template_events(first["template_id"])
    second_events = repo.list_report_template_events(second["template_id"])
    assert any(event["event_type"] == "variable_mapping_reviewed" for event in first_events)
    assert [event["event_type"] for event in second_events] == ["published", "created"]
    assert all(isinstance(event["payload"], dict) for event in first_events + second_events)

    report = repo.create_report_draft(
        report_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
        project_id=project["project_id"],
        template_id=second["template_id"],
        template_version=second["version"],
        standard_package_id=package_id,
        subject_key="CGU-A",
        period_key="2025-12-31",
        file_storage_key="reports/sample.docx",
        file_sha256="b" * 64,
        byte_size=128,
        facts_snapshot=[{"field_code": "VALUATION_DATE", "value": "2025-12-31"}],
        generation_summary={"report_state": "draft"},
        sections=[
            {
                "section_code": "C1",
                "section_name": "基本事项",
                "ordinal": 1,
                "generation_mode": "manual",
                "required_field_codes": ["VALUATION_DATE"],
                "available_field_codes": ["VALUATION_DATE"],
                "missing_field_codes": [],
                "content": "",
                "status": "pending_content",
            }
        ],
        created_by=owner_id,
    )
    assert report["version"] == 1
    assert report["sections"][0]["section_name"] == "基本事项"
    assert len(repo.list_reports(project["project_id"])) == 1
    chapter = repo.create_chapter_draft(
        report_id=report["report_id"],
        section_code="C1",
        content_markdown="评估对象为测试资产组。",
        citations=[{"fact_version_id": "FACT-1", "field_code": "VALUATION_DATE"}],
        missing_data=["尚缺少权属资料"],
        warnings=["价值结论待评估人员确认"],
        model_ref="local/model",
        prompt_version="chapter-v1",
        input_snapshot={"fact_version_ids": ["FACT-1"]},
        created_by=owner_id,
        idempotency_key="workflow-node-execution-1",
    )
    assert chapter["version"] == 1
    duplicate_execution = repo.create_chapter_draft(
        report_id=report["report_id"],
        section_code="C1",
        content_markdown="不应覆盖首次持久化的章节内容。",
        citations=[],
        missing_data=[],
        warnings=[],
        model_ref="local/model",
        prompt_version="chapter-v1",
        input_snapshot={"fact_version_ids": ["DIFFERENT"]},
        created_by=owner_id,
        idempotency_key="workflow-node-execution-1",
    )
    assert duplicate_execution["draft_id"] == chapter["draft_id"]
    assert duplicate_execution["version"] == chapter["version"]
    assert duplicate_execution["content_markdown"] == chapter["content_markdown"]
    assert duplicate_execution["input_snapshot"]["generation_idempotency_key"] == (
        "workflow-node-execution-1"
    )
    chapter_events = repo.list_chapter_draft_events(chapter["draft_id"])
    assert chapter_events[0]["event_type"] == "generated"
    revised = repo.create_chapter_draft(
        report_id=report["report_id"],
        section_code="C1",
        content_markdown="评估对象为经核实的测试资产组。",
        citations=chapter["citations"],
        missing_data=[],
        warnings=[],
        model_ref="human/edited",
        prompt_version="chapter-v1",
        input_snapshot={"revision_of": chapter["draft_id"], "revision_reason": "补充核实"},
        created_by=owner_id,
    )
    assert revised["version"] == 2
    revised_events = repo.list_chapter_draft_events(revised["draft_id"])
    assert revised_events[0]["event_type"] == "revised"
    with pytest.raises(ValueError, match="only the latest chapter draft"):
        repo.review_chapter_draft(
            draft_id=chapter["draft_id"],
            decision="accepted",
            comment="已核对",
            reviewed_by=owner_id,
        )
    accepted = repo.review_chapter_draft(
        draft_id=revised["draft_id"],
        decision="accepted",
        comment="已核对引用事实及原始资料",
        reviewed_by=owner_id,
    )
    assert accepted is not None and accepted["status"] == "accepted"
    with pytest.raises(ValueError, match="reviewed report sections can only be revised during rectification"):
        repo.create_chapter_draft(
            report_id=report["report_id"],
            section_code="C1",
            content_markdown="覆盖已审核章节的内容。",
            citations=[],
            missing_data=[],
            warnings=[],
            model_ref="local/model",
            prompt_version="chapter-v1",
            input_snapshot={},
            created_by=owner_id,
        )
    reviewed_report = repo.get_report(report["report_id"])
    assert reviewed_report["sections"][0]["status"] == "reviewed"
    assert [
        event["event_type"] for event in repo.list_chapter_draft_events(revised["draft_id"])
    ] == [
        "revised",
        "accepted",
    ]
    with pytest.raises(ValueError, match="only pending chapter drafts"):
        repo.review_chapter_draft(
            draft_id=revised["draft_id"],
            decision="rejected",
            comment="不能二次审核",
            reviewed_by=owner_id,
        )
    with pytest.raises(ValueError, match="referenced by a report template"):
        repo.delete_document(document["document_id"])


def test_standard_package_lifecycle_events_prevent_package_deletion(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    package = repo.create_standard_package(
        package_id="01ARZ3NDEKTSV4RRFFQ69G5FAW",
        owner_user_id=owner_id,
        name="Institution standards",
        source_filename="standards.xlsx",
        source_sha256="a" * 64,
        source_storage_key="standards/source.xlsx",
        summary={},
        items=[],
        created_by=owner_id,
    )

    with db.connect() as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "DELETE FROM asset_review_standard_packages WHERE package_id = ?",
            (package["package_id"],),
        )

    assert repo.get_standard_package(package["package_id"]) is not None
    events = repo.list_standard_package_events(package["package_id"])
    assert [event["event_type"] for event in events] == ["imported"]


def test_v40_upgrade_backfills_legacy_sheet_roles_and_field_codes(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    package = repo.create_standard_package(
        package_id="01ARZ3NDEKTSV4RRFFQ69G5FAY",
        owner_user_id=owner_id,
        name="Legacy institution standards",
        source_filename="legacy.xlsx",
        source_sha256="d" * 64,
        source_storage_key="legacy/source.xlsx",
        summary={},
        items=[],
        created_by=owner_id,
    )
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO asset_review_standard_items "
            "(item_id, package_id, sheet_name, row_number, item_key, payload_json, "
            "responsibility_json, source_status, review_state, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "01ARZ3NDEKTSV4RRFFQ69G5FAZ",
                package["package_id"],
                "02_数据字典",
                7,
                "legacy-field",
                json.dumps({"标准字段编码（Field Code）": "LEGACY_FIELD"}),
                "[]",
                "",
                "confirmed",
                1,
            ),
        )
        conn.execute("DROP INDEX idx_asset_review_standard_items_role")
        conn.execute("ALTER TABLE asset_review_standard_items DROP COLUMN canonical_field_code")
        conn.execute("ALTER TABLE asset_review_standard_items DROP COLUMN sheet_role")
        conn.execute("UPDATE _schema_version SET version = 40")

    run_migrations(db)

    with db.connect() as conn:
        row = conn.execute(
            "SELECT sheet_role, canonical_field_code "
            "FROM asset_review_standard_items WHERE item_id = ?",
            ("01ARZ3NDEKTSV4RRFFQ69G5FAZ",),
        ).fetchone()
        version = conn.execute("SELECT version FROM _schema_version").fetchone()[0]

    assert version == 72
    assert row["sheet_role"] == "dictionary"
    assert row["canonical_field_code"] == "LEGACY_FIELD"


def test_standard_item_review_history_prevents_item_deletion(db: SqlitePool, owner_id: int) -> None:
    repo = AssetReviewRepo(db)
    package = repo.create_standard_package(
        package_id="01ARZ3NDEKTSV4RRFFQ69G5FAY",
        owner_user_id=owner_id,
        name="Audit retention standards",
        source_filename="standards.xlsx",
        source_sha256="e" * 64,
        source_storage_key="audit/source.xlsx",
        summary={},
        items=[
            {
                "sheet_name": "Institution Rules",
                "sheet_role": "professional_rule",
                "row_number": 4,
                "item_key": "RULE-RETENTION",
                "payload": {"rule_code": "RULE-RETENTION"},
                "responsibility": [],
                "source_status": "",
            }
        ],
        created_by=owner_id,
    )
    item = repo.list_standard_package_items(package["package_id"])[0]
    repo.review_standard_item(
        item_id=item["item_id"],
        decision="confirmed",
        comment="已完成专业审核",
        reviewed_by=owner_id,
    )

    with pytest.raises(sqlite3.IntegrityError), db.connect() as conn:
        conn.execute(
            "DELETE FROM asset_review_standard_items WHERE item_id = ?",
            (item["item_id"],),
        )

    events = repo.list_standard_item_events(item["item_id"])
    assert len(events) == 1
    assert events[0]["to_state"] == "confirmed"


def test_report_review_workflow_requires_distinct_reviewer_and_resolved_issues(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    reviewer_id = UserRepo(db).create(
        username="asset-review-independent-reviewer",
        password_hash="hash",
        role="user",
    )
    outsider_id = UserRepo(db).create(
        username="asset-review-workflow-outsider",
        password_hash="hash",
        role="user",
    )
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Report workflow project",
        project_type="goodwill_impairment",
    )
    repo.add_project_member(
        project_id=str(project["project_id"]),
        user_id=reviewer_id,
        role="independent_reviewer",
        added_by=owner_id,
    )
    document = repo.create_document(
        project_id=project["project_id"],
        filename="workflow-template.docx",
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        byte_size=100,
        sha256="f" * 64,
        storage_key="workflow/template.docx",
        created_by=owner_id,
        document_id="01ARZ3NDEKTSV4RRFFQ69G5FAY",
    )
    template = repo.create_report_template(
        project_id=project["project_id"],
        source_document_id=document["document_id"],
        template_code="WORKFLOW",
        name="Workflow template",
        business_type="goodwill_impairment",
        report_type="valuation_report",
        source_sha256=document["sha256"],
        structure={},
        variables=[],
        created_by=owner_id,
    )
    report = repo.create_report_draft(
        report_id="01ARZ3NDEKTSV4RRFFQ69G5FAZ",
        project_id=project["project_id"],
        template_id=template["template_id"],
        template_version=template["version"],
        standard_package_id=None,
        subject_key=None,
        period_key=None,
        file_storage_key="workflow/report.docx",
        file_sha256="a" * 64,
        byte_size=128,
        facts_snapshot=[],
        generation_summary={"report_state": "draft"},
        sections=[
            {
                "section_code": "C1",
                "section_name": "基本事项",
                "ordinal": 1,
                "generation_mode": "manual",
                "required_field_codes": [],
                "available_field_codes": [],
                "missing_field_codes": [],
                "content": "已完成人工审核",
                "status": "reviewed",
            }
        ],
        created_by=owner_id,
    )

    with pytest.raises(ValueError, match="only report participants"):
        repo.create_report_issue(
            report_id=report["report_id"],
            title="Unauthorized issue",
            description="An unrelated user must not create this issue.",
            severity="low",
            created_by=outsider_id,
        )
    with pytest.raises(ValueError, match="assignee must be a report participant"):
        repo.create_report_issue(
            report_id=report["report_id"],
            title="Invalid assignment",
            description="An unrelated user must not be assigned.",
            severity="low",
            created_by=owner_id,
            assigned_to=outsider_id,
        )
    issue = repo.create_report_issue(
        report_id=report["report_id"],
        section_code="C1",
        title="补充权属资料",
        description="当前章节缺少权属证明材料。",
        severity="critical",
        created_by=owner_id,
        assigned_to=None,
    )
    with pytest.raises(ValueError, match="issues must be resolved"):
        repo.submit_report_for_review(
            report_id=report["report_id"],
            reviewer_user_id=reviewer_id,
            submitted_by=owner_id,
        )

    responded = repo.update_report_issue(
        issue_id=issue["issue_id"],
        decision="respond",
        response_text="已补充并核对权属证明材料。",
        comment="",
        actor_user_id=owner_id,
    )
    assert responded is not None and responded["status"] == "responded"
    resolved = repo.update_report_issue(
        issue_id=issue["issue_id"],
        decision="resolve",
        response_text="",
        comment="复核补充材料后问题已解决。",
        actor_user_id=owner_id,
    )
    assert resolved is not None and resolved["status"] == "resolved"

    with pytest.raises(ValueError, match="only the project owner can submit"):
        repo.submit_report_for_review(
            report_id=report["report_id"],
            reviewer_user_id=reviewer_id,
            submitted_by=outsider_id,
        )
    with pytest.raises(ValueError, match="must have the independent_reviewer"):
        repo.submit_report_for_review(
            report_id=report["report_id"],
            reviewer_user_id=outsider_id,
            submitted_by=owner_id,
        )
    with pytest.raises(ValueError, match="cannot be the independent reviewer"):
        repo.submit_report_for_review(
            report_id=report["report_id"],
            reviewer_user_id=owner_id,
            submitted_by=owner_id,
        )
    submitted = repo.submit_report_for_review(
        report_id=report["report_id"],
        reviewer_user_id=reviewer_id,
        submitted_by=owner_id,
        comment="报告初稿已完成，申请独立审核。",
    )
    assert submitted is not None and submitted["workflow_status"] == "submitted"

    with pytest.raises(ValueError, match="assigned reviewer"):
        repo.review_report_submission(
            report_id=report["report_id"],
            decision="approve",
            comment="",
            reviewed_by=owner_id,
        )
    approved = repo.review_report_submission(
        report_id=report["report_id"],
        decision="approve",
        comment="章节内容、证据及问题整改均已复核。",
        reviewed_by=reviewer_id,
    )
    assert approved is not None and approved["workflow_status"] == "approved"
    with pytest.raises(ValueError, match="approved or finalized"):
        repo.create_report_issue(
            report_id=report["report_id"],
            title="Late issue",
            description="This must not be added after approval.",
            severity="major",
            created_by=reviewer_id,
        )

    finalized = repo.finalize_report(
        report_id=report["report_id"],
        finalized_by=owner_id,
        comment="批准出具。",
    )
    assert finalized is not None
    assert finalized["workflow_status"] == "finalized"
    assert finalized["status"] == "finalized"
    assert [
        event["event_type"] for event in repo.list_report_workflow_events(report["report_id"])
    ] == [
        "finalized",
        "approve",
        "submitted",
    ]
    assert [event["event_type"] for event in repo.list_report_issue_events(issue["issue_id"])] == [
        "resolve",
        "respond",
        "created",
    ]


def test_project_membership_roles_are_audited_and_scoped(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    users = UserRepo(db)
    preparer_id = users.create(
        username="asset-review-project-preparer",
        password_hash="hash",
        role="user",
    )
    reviewer_id = users.create(
        username="asset-review-project-reviewer",
        password_hash="hash",
        role="user",
    )
    outsider_id = users.create(
        username="asset-review-project-outsider",
        password_hash="hash",
        role="user",
    )
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Project member roles",
        project_type="goodwill_impairment",
    )
    project_id = str(project["project_id"])

    assert repo.get_project_member_role(project_id, owner_id) == "project_owner"
    assert repo.get_project_member_role(project_id, outsider_id) is None
    assert repo.list_projects(user_id=outsider_id) == []

    preparer = repo.add_project_member(
        project_id=project_id,
        user_id=preparer_id,
        role="preparer",
        added_by=owner_id,
    )
    assert preparer["role"] == "preparer"
    assert repo.get_project_member_role(project_id, preparer_id) == "preparer"
    assert [item["project_id"] for item in repo.list_projects(user_id=preparer_id)] == [
        project_id
    ]

    changed = repo.update_project_member_role(
        project_id=project_id,
        user_id=preparer_id,
        role="professional_reviewer",
        changed_by=owner_id,
    )
    assert changed is not None and changed["role"] == "professional_reviewer"

    repo.add_project_member(
        project_id=project_id,
        user_id=reviewer_id,
        role="independent_reviewer",
        added_by=owner_id,
    )
    assert repo.get_project_member_role(project_id, reviewer_id) == "independent_reviewer"

    with pytest.raises(ValueError, match="owner role cannot be changed"):
        repo.update_project_member_role(
            project_id=project_id,
            user_id=owner_id,
            role="viewer",
            changed_by=owner_id,
        )
    with pytest.raises(ValueError, match="owner cannot be removed"):
        repo.remove_project_member(
            project_id=project_id, user_id=owner_id, removed_by=owner_id
        )

    assert repo.remove_project_member(
        project_id=project_id, user_id=reviewer_id, removed_by=owner_id
    )
    assert repo.get_project_member_role(project_id, reviewer_id) is None
    assert [item["action"] for item in repo.list_project_member_events(project_id)] == [
        "removed",
        "added",
        "role_changed",
        "added",
    ]



def test_model_invocation_audit_persists_metadata_without_prompt_or_response(db, owner_id) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Invocation audit project",
        project_type="configurable",
    )
    project_id = str(project["project_id"])
    invocation = repo.record_model_invocation(
        project_id=project_id,
        report_id=None,
        actor_user_id=owner_id,
        model_ref="local-provider/model-from-config",
        operation="chapter_generation",
        prompt_version="profile@version",
        prompt_sha256="a" * 64,
        response_sha256="b" * 64,
        status="succeeded",
        latency_ms=1250,
        input_tokens=120,
        output_tokens=80,
        total_tokens=200,
    )
    assert invocation["status"] == "succeeded"
    assert invocation["latency_ms"] == 1250
    assert invocation["total_tokens"] == 200
    assert "prompt" not in invocation
    assert "response" not in invocation

    listed = repo.list_model_invocations(project_id=project_id)
    assert [item["invocation_id"] for item in listed] == [invocation["invocation_id"]]
    assert listed[0]["prompt_sha256"] == "a" * 64


def test_model_invocation_audit_rejects_invalid_status_and_latency(db, owner_id) -> None:
    repo = AssetReviewRepo(db)
    with pytest.raises(ValueError, match="unsupported model invocation status"):
        repo.record_model_invocation(
            project_id=None,
            report_id=None,
            actor_user_id=owner_id,
            model_ref="provider/model",
            operation="chapter_generation",
            status="pending",
            latency_ms=1,
        )
    with pytest.raises(ValueError, match="latency_ms cannot be negative"):
        repo.record_model_invocation(
            project_id=None,
            report_id=None,
            actor_user_id=owner_id,
            model_ref="provider/model",
            operation="chapter_generation",
            status="failed",
            latency_ms=-1,
        )


def test_manual_single_node_retry_allows_only_one_concurrent_request(db, owner_id) -> None:
    from concurrent.futures import ThreadPoolExecutor

    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Concurrent retry project",
        project_type="configurable",
    )
    run = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "concurrent-manual-retry",
            "nodes": [{"node_id": "only-node", "agent_type": "test-agent"}],
        },
        input_data={},
        created_by=owner_id,
        project_id=str(project["project_id"]),
    )
    run_id = str(run["run_id"])
    with db.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_workflow_nodes SET status = 'failed', attempts = 2, "
            "error_text = 'provider unavailable', finished_at = 100 WHERE run_id = ?",
            (run_id,),
        )
        conn.execute(
            "UPDATE asset_review_workflow_runs SET status = 'failed', finished_at = 100 "
            "WHERE run_id = ?",
            (run_id,),
        )

    def request_retry() -> str:
        try:
            repo.retry_failed_single_node_workflow_run(
                run_id=run_id, actor_user_id=owner_id
            )
        except ValueError:
            return "conflict"
        return "retried"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(lambda _: request_retry(), range(2)))

    assert sorted(outcomes) == ["conflict", "retried"]
    recovered = repo.get_workflow_run(run_id)
    assert recovered is not None
    assert recovered["status"] == "queued"
    assert len(recovered["nodes"]) == 1
    assert recovered["nodes"][0]["status"] == "pending"
    retry_events = [
        event
        for event in recovered["events"]
        if event["event_type"] in {
            "node_manual_retry_requested",
            "workflow_manual_retry_requested",
        }
    ]
    assert len(retry_events) == 2


def test_workflow_node_recovery_policy_is_persisted_and_round_tripped(
    db: SqlitePool,
    owner_id: int,
) -> None:
    repo = AssetReviewRepo(db)
    run = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "policy-persistence",
            "nodes": [
                {
                    "node_id": "write-chapter",
                    "agent_type": "chapter-writer",
                    "recovery_policy": {
                        "side_effect_class": "idempotent_write",
                        "idempotency_strategy": "node-execution-id",
                        "idempotency_scope": "report-section",
                    },
                }
            ],
        },
        input_data={},
        created_by=owner_id,
    )

    assert run["nodes"][0]["recovery_policy"] == {
        "side_effect_class": "idempotent_write",
        "idempotency_strategy": "node-execution-id",
        "idempotency_scope": "report-section",
    }
    with db.connect() as conn:
        row = conn.execute(
            "SELECT recovery_policy_json FROM asset_review_workflow_nodes WHERE run_id = ?",
            (run["run_id"],),
        ).fetchone()
    assert row is not None
    assert json.loads(row["recovery_policy_json"]) == run["nodes"][0]["recovery_policy"]


def _create_idempotent_side_effect_workflow(repo, owner_id):
    run = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "side-effect-ledger",
            "nodes": [
                {
                    "node_id": "provider-write",
                    "agent_type": "provider-agent",
                    "recovery_policy": {
                        "side_effect_class": "idempotent_write",
                        "idempotency_strategy": "provider-key",
                        "idempotency_scope": "valuation-project",
                    },
                }
            ],
        },
        input_data={},
        created_by=owner_id,
    )
    return run, run["nodes"][0]["node_execution_id"]


def test_workflow_side_effect_ledger_requires_idempotent_policy_and_is_durable(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    run, node_execution_id = _create_idempotent_side_effect_workflow(repo, owner_id)
    request_hash = "a" * 64
    prepared = repo.prepare_workflow_side_effect(
        run_id=run["run_id"],
        node_execution_id=node_execution_id,
        effect_key="valuation-api:submit",
        effect_type="valuation_submit",
        provider_ref="valuation-provider-config",
        provider_idempotency_key="stable-provider-key-001",
        request_sha256=request_hash,
    )
    assert prepared["status"] == "prepared"
    assert prepared["dispatch_permitted"] is False
    assert prepared["ready_for_submission"] is True

    duplicate = repo.prepare_workflow_side_effect(
        run_id=run["run_id"],
        node_execution_id=node_execution_id,
        effect_key="valuation-api:submit",
        effect_type="valuation_submit",
        provider_ref="valuation-provider-config",
        provider_idempotency_key="stable-provider-key-001",
        request_sha256=request_hash,
    )
    assert duplicate["effect_id"] == prepared["effect_id"]
    assert duplicate["dispatch_permitted"] is False
    assert duplicate["ready_for_submission"] is True
    assert len(repo.list_workflow_side_effects(run_id=run["run_id"])[0]["events"]) == 1

    with pytest.raises(ValueError, match="different request contract"):
        repo.prepare_workflow_side_effect(
            run_id=run["run_id"],
            node_execution_id=node_execution_id,
            effect_key="valuation-api:submit",
            effect_type="valuation_submit",
            provider_ref="valuation-provider-config",
            provider_idempotency_key="stable-provider-key-001",
            request_sha256="b" * 64,
        )


def test_workflow_side_effect_ledger_consumes_dispatch_once_and_tracks_unknown(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    run, node_execution_id = _create_idempotent_side_effect_workflow(repo, owner_id)
    prepared = repo.prepare_workflow_side_effect(
        run_id=run["run_id"],
        node_execution_id=node_execution_id,
        effect_key="document-store:upload",
        effect_type="document_upload",
        provider_ref="document-store",
        provider_idempotency_key="document-upload-key",
        request_sha256="c" * 64,
    )
    submitted = repo.mark_workflow_side_effect_submitted(
        effect_id=prepared["effect_id"], actor="worker-1"
    )
    assert submitted["status"] == "submitted"
    assert submitted["dispatch_permitted"] is True

    with pytest.raises(ValueError, match="not in prepared state"):
        repo.mark_workflow_side_effect_submitted(effect_id=prepared["effect_id"])

    unknown = repo.finish_workflow_side_effect(
        effect_id=prepared["effect_id"],
        status="unknown",
        actor="worker-1",
        error_category="provider_timeout_ambiguous",
    )
    assert unknown["status"] == "unknown"
    assert unknown["dispatch_permitted"] is False

    replay = repo.prepare_workflow_side_effect(
        run_id=run["run_id"],
        node_execution_id=node_execution_id,
        effect_key="document-store:upload",
        effect_type="document_upload",
        provider_ref="document-store",
        provider_idempotency_key="document-upload-key",
        request_sha256="c" * 64,
    )
    assert replay["status"] == "unknown"
    assert replay["dispatch_permitted"] is False
    listed = repo.list_workflow_side_effects(run_id=run["run_id"])
    assert [event["event_type"] for event in listed[0]["events"]] == [
        "prepared",
        "submitted",
        "unknown",
    ]


def test_workflow_side_effect_ledger_rejects_non_idempotent_node(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    run = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "unsafe-side-effect",
            "nodes": [
                {
                    "node_id": "provider-write",
                    "agent_type": "provider-agent",
                    "recovery_policy": {"side_effect_class": "non_idempotent_write"},
                }
            ],
        },
        input_data={},
        created_by=owner_id,
    )
    with pytest.raises(ValueError, match="complete idempotent_write recovery policy"):
        repo.prepare_workflow_side_effect(
            run_id=run["run_id"],
            node_execution_id=run["nodes"][0]["node_execution_id"],
            effect_key="effect",
            effect_type="write",
            provider_ref="provider",
            provider_idempotency_key="key",
            request_sha256="d" * 64,
        )


def test_workflow_side_effect_ledger_rejects_invalid_hashes_and_outcomes(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    run, node_execution_id = _create_idempotent_side_effect_workflow(repo, owner_id)
    with pytest.raises(ValueError, match="request_sha256"):
        repo.prepare_workflow_side_effect(
            run_id=run["run_id"],
            node_execution_id=node_execution_id,
            effect_key="effect",
            effect_type="write",
            provider_ref="provider",
            provider_idempotency_key="key",
            request_sha256="invalid",
        )
    with pytest.raises(ValueError, match="terminal status"):
        repo.finish_workflow_side_effect(effect_id="missing", status="prepared")


def test_workflow_side_effect_ledger_prevents_provider_key_reuse(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    run, node_execution_id = _create_idempotent_side_effect_workflow(repo, owner_id)
    repo.prepare_workflow_side_effect(
        run_id=run["run_id"],
        node_execution_id=node_execution_id,
        effect_key="provider-call-a",
        effect_type="valuation_submit",
        provider_ref="provider-config",
        provider_idempotency_key="provider-global-key",
        request_sha256="e" * 64,
    )
    with pytest.raises(ValueError, match="already assigned"):
        repo.prepare_workflow_side_effect(
            run_id=run["run_id"],
            node_execution_id=node_execution_id,
            effect_key="provider-call-b",
            effect_type="valuation_submit",
            provider_ref="provider-config",
            provider_idempotency_key="provider-global-key",
            request_sha256="f" * 64,
        )


def test_workflow_side_effect_dispatch_claim_is_single_winner(
    db: SqlitePool, owner_id: int
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    repo = AssetReviewRepo(db)
    run, node_execution_id = _create_idempotent_side_effect_workflow(repo, owner_id)
    prepared = repo.prepare_workflow_side_effect(
        run_id=run["run_id"],
        node_execution_id=node_execution_id,
        effect_key="concurrent-provider-call",
        effect_type="valuation_submit",
        provider_ref="provider-config",
        provider_idempotency_key="concurrent-provider-key",
        request_sha256="1" * 64,
    )

    def claim() -> str:
        try:
            result = repo.mark_workflow_side_effect_submitted(
                effect_id=prepared["effect_id"], actor="worker"
            )
        except ValueError:
            return "lost"
        return "won" if result["dispatch_permitted"] else "lost"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(lambda _: claim(), range(2)))
    assert sorted(outcomes) == ["lost", "won"]
    events = repo.list_workflow_side_effects(run_id=run["run_id"])[0]["events"]
    assert [event["event_type"] for event in events] == ["prepared", "submitted"]


def test_workflow_side_effect_provider_confirmation_resolves_unknown(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    run, node_execution_id = _create_idempotent_side_effect_workflow(repo, owner_id)
    prepared = repo.prepare_workflow_side_effect(
        run_id=run["run_id"],
        node_execution_id=node_execution_id,
        effect_key="provider-operation",
        effect_type="valuation_submit",
        provider_ref="valuation-provider",
        provider_idempotency_key="stable-provider-operation",
        request_sha256="9" * 64,
    )
    repo.mark_workflow_side_effect_submitted(effect_id=prepared["effect_id"])
    repo.finish_workflow_side_effect(
        effect_id=prepared["effect_id"],
        status="unknown",
        error_category="provider_timeout_ambiguous",
    )
    resolved = repo.finish_workflow_side_effect(
        effect_id=prepared["effect_id"],
        status="succeeded",
        actor="provider-reconciliation",
        external_reference="provider-operation-456",
        response_sha256="8" * 64,
    )
    assert resolved["status"] == "succeeded"
    assert resolved["external_reference"] == "provider-operation-456"
    events = repo.list_workflow_side_effects(run_id=run["run_id"])[0]["events"]
    assert [event["event_type"] for event in events] == [
        "prepared",
        "submitted",
        "unknown",
        "succeeded",
    ]


def test_model_invocation_summary_aggregates_status_usage_and_filters(db, owner_id) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Invocation summary project",
        project_type="configurable",
    )
    project_id = str(project["project_id"])
    common = {
        "project_id": project_id,
        "report_id": None,
        "actor_user_id": owner_id,
        "model_ref": "local-provider/model-a",
        "operation": "chapter_generation",
    }
    repo.record_model_invocation(
        **common, status="succeeded", latency_ms=100,
        input_tokens=10, output_tokens=20, total_tokens=30,
        created_at=100, finished_at=101,
    )
    repo.record_model_invocation(
        **{**common, "model_ref": "remote-provider/model-b"},
        status="failed", latency_ms=300, created_at=200, finished_at=201,
        error_category="provider_error",
    )
    repo.record_model_invocation(
        **common, status="timed_out", latency_ms=500,
        created_at=300, finished_at=301,
        error_category="timeout_outcome_unknown",
    )
    summary = repo.summarize_model_invocations(project_id=project_id)
    assert summary["invocation_count"] == 3
    assert summary["succeeded_count"] == 1
    assert summary["failed_count"] == 1
    assert summary["timed_out_count"] == 1
    assert summary["input_tokens"] == 10
    assert summary["output_tokens"] == 20
    assert summary["total_tokens"] == 30
    assert summary["usage_reported_count"] == 1
    assert summary["average_latency_ms"] == 300
    assert len(summary["by_model"]) == 2
    assert summary["by_operation"][0]["operation"] == "chapter_generation"
    bounded = repo.summarize_model_invocations(
        project_id=project_id, created_after=200, created_before=301
    )
    assert bounded["invocation_count"] == 2
    assert bounded["total_tokens"] == 0


def test_model_invocation_summary_rejects_invalid_time_window(db, owner_id) -> None:
    repo = AssetReviewRepo(db)
    with pytest.raises(ValueError, match="created_after must be earlier"):
        repo.summarize_model_invocations(
            project_id="project", created_after=100, created_before=100
        )


def test_model_invocation_cost_snapshot_is_immutable_and_currency_grouped(db, owner_id) -> None:
    from decimal import Decimal
    repo = AssetReviewRepo(db)
    project = repo.create_project(owner_user_id=owner_id, name="Cost trace", project_type="configurable")
    common = {
        "project_id": str(project["project_id"]), "report_id": None, "actor_user_id": owner_id,
        "model_ref": "local/model-a", "operation": "chapter_generation", "status": "succeeded",
        "latency_ms": 10, "input_tokens": 1000, "output_tokens": 500, "total_tokens": 1500,
        "pricing_version": "2026-12", "pricing_currency": "USD",
        "pricing_snapshot": {"input_per_million": "2.5", "output_per_million": "10"},
        "pricing_effective_at": 100, "input_cost": "0.00250000", "output_cost": "0.00500000",
        "cached_input_cost": "0.00000000", "total_cost": "0.00750000",
        "pricing_status": "estimated",
    }
    first = repo.record_model_invocation(**common, created_at=110, finished_at=111)
    repo.record_model_invocation(
        **{**common, "pricing_currency": "EUR", "pricing_version": "eur-v1", "total_cost": "0.00900000"},
        created_at=120, finished_at=121,
    )
    fetched = repo.get_model_invocation(first["invocation_id"])
    assert fetched["pricing_snapshot"]["input_per_million"] == "2.5"
    summary = repo.summarize_model_invocation_costs(project_id=str(project["project_id"]))
    assert {item["currency"] for item in summary["estimated_by_currency"]} == {"USD", "EUR"}
    assert len(summary["estimated_by_currency"]) == 2
    assert summary["pricing_status_counts"]["estimated"] == 2
    assert Decimal(summary["estimated_by_currency"][0]["total_cost"]) > 0


def test_model_invocation_cost_missing_pricing_is_not_zero(db, owner_id) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(owner_user_id=owner_id, name="Unpriced calls", project_type="configurable")
    repo.record_model_invocation(
        project_id=str(project["project_id"]), report_id=None, actor_user_id=owner_id,
        model_ref="provider/model", operation="chapter_generation", status="succeeded",
        latency_ms=1, input_tokens=5, output_tokens=6, total_tokens=11,
        pricing_status="pricing_unavailable",
    )
    summary = repo.summarize_model_invocation_costs(project_id=str(project["project_id"]))
    assert summary["estimated_by_currency"] == []
    assert summary["pricing_status_counts"]["pricing_unavailable"] == 1


def test_configuration_revision_lifecycle_and_project_snapshot_are_immutable(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Configuration binding",
        project_type="configurable",
    )
    first = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="report_template",
        config_key="goodwill_impairment",
        configuration={"sections": ["overview"], "field_codes": ["FIELD_A"]},
        schema_version=1,
        created_by=owner_id,
    )
    assert first["version"] == 1
    assert first["status"] == "draft"
    first = repo.transition_configuration_revision(
        first["revision_id"], target_status="testing", actor_user_id=owner_id
    )
    failed_run = repo.record_configuration_validation(
        first["revision_id"],
        validator_version="asset-review-config-validator/1",
        passed=False,
        diagnostics=[{"code": "missing_required_field", "severity": "error"}],
        executed_by=owner_id,
    )
    assert failed_run["status"] == "failed"
    with pytest.raises(ValueError, match="passing validation run"):
        repo.transition_configuration_revision(
            first["revision_id"], target_status="pending_approval", actor_user_id=owner_id
        )
    passed_run = repo.record_configuration_validation(
        first["revision_id"],
        validator_version="asset-review-config-validator/1",
        passed=True,
        diagnostics=[],
        executed_by=owner_id,
    )
    assert passed_run["status"] == "passed"
    first = repo.transition_configuration_revision(
        first["revision_id"], target_status="pending_approval", actor_user_id=owner_id
    )
    first = repo.transition_configuration_revision(
        first["revision_id"], target_status="published", actor_user_id=owner_id
    )
    binding = repo.bind_project_configuration(
        project_id=project["project_id"],
        revision_id=first["revision_id"],
        bound_by=owner_id,
    )
    assert binding["configuration_snapshot"]["field_codes"] == ["FIELD_A"]

    second = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="report_template",
        config_key="goodwill_impairment",
        configuration={
            "sections": ["overview", "valuation"],
            "field_codes": ["FIELD_A", "FIELD_B"],
        },
        schema_version=1,
        created_by=owner_id,
    )
    assert second["version"] == 2
    second = repo.transition_configuration_revision(
        second["revision_id"], target_status="testing", actor_user_id=owner_id
    )
    repo.record_configuration_validation(
        second["revision_id"],
        validator_version="asset-review-config-validator/1",
        passed=True,
        diagnostics=[],
        executed_by=owner_id,
    )
    second = repo.transition_configuration_revision(
        second["revision_id"], target_status="pending_approval", actor_user_id=owner_id
    )
    second = repo.transition_configuration_revision(
        second["revision_id"], target_status="published", actor_user_id=owner_id
    )

    old_revision = repo.get_configuration_revision(first["revision_id"])
    assert old_revision["status"] == "retired"
    historical_binding = repo.get_project_configuration_binding(binding["binding_id"])
    assert historical_binding["configuration_snapshot"]["field_codes"] == ["FIELD_A"]
    assert historical_binding["revision_id"] == first["revision_id"]
    assert len(repo.list_configuration_events(first["revision_id"])) >= 4
    assert [run["status"] for run in repo.list_configuration_validation_runs(
        first["revision_id"]
    )] == ["passed", "failed"]
    assert [item["version"] for item in repo.list_configuration_revisions(
        owner_user_id=owner_id, config_type="report_template", config_key="goodwill_impairment"
    )] == [2, 1]
    assert len(repo.list_project_configuration_bindings(project["project_id"])) == 1


def test_configuration_revision_rejects_invalid_transitions_and_unpublished_binding(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Draft config",
        project_type="configurable",
    )
    revision = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="validation_rule",
        config_key="rule-set",
        configuration={"rules": []},
        schema_version=1,
        created_by=owner_id,
    )
    with pytest.raises(ValueError, match="invalid configuration transition"):
        repo.transition_configuration_revision(
            revision["revision_id"], target_status="published", actor_user_id=owner_id
        )
    with pytest.raises(ValueError, match="only published"):
        repo.bind_project_configuration(
            project_id=project["project_id"],
            revision_id=revision["revision_id"],
            bound_by=owner_id,
        )
    service = ConfigurationService(repo, ConfigurationSchemaRegistry())
    with pytest.raises(ValueError, match="published or retired"):
        service.rollback_to_revision(
            revision["revision_id"], created_by=owner_id
        )


def test_configuration_revision_rejects_non_object_content_and_unknown_owner(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    with pytest.raises(ValueError, match="content must be an object"):
        repo.create_configuration_revision(
            owner_user_id=owner_id,
            config_type="field_dictionary",
            config_key="dictionary",
            configuration=[],
            schema_version=1,
            created_by=owner_id,
        )
    with pytest.raises(ValueError, match="owner does not exist"):
        repo.create_configuration_revision(
            owner_user_id=999999,
            config_type="field_dictionary",
            config_key="dictionary",
            configuration={},
            schema_version=1,
            created_by=owner_id,
        )


def test_configuration_service_validates_publishes_and_rolls_back_as_new_revision(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    registry = ConfigurationSchemaRegistry()
    registry.register(
        config_type="business_profile",
        schema_version=1,
        validator_version="business-profile-validator/1",
        validator=lambda value: (
            []
            if isinstance(value.get("business_type"), str)
            and value["business_type"].strip()
            else [{"code": "business_type_required", "severity": "error"}]
        ),
    )
    service = ConfigurationService(repo, registry)
    revision = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="business_profile",
        config_key="goodwill",
        configuration={"business_type": "goodwill_impairment"},
        schema_version=1,
        created_by=owner_id,
    )
    service.start_testing(revision["revision_id"], actor_user_id=owner_id)
    validation = service.validate_revision(
        revision["revision_id"], executed_by=owner_id
    )
    assert validation["status"] == "passed"
    pending = service.submit_for_approval(
        revision["revision_id"],
        actor_user_id=owner_id,
        comment="automated validation passed",
    )
    assert pending["status"] == "pending_approval"
    published = service.publish(
        revision["revision_id"],
        approver_user_id=owner_id,
    )
    assert published["status"] == "published"

    rollback = service.rollback_to_revision(
        revision["revision_id"],
        created_by=owner_id,
    )
    assert rollback["version"] == 2
    assert rollback["status"] == "draft"
    assert rollback["configuration"] == revision["configuration"]
    rollback_event = repo.list_configuration_events(rollback["revision_id"])[0]
    assert rollback_event["payload"]["derived_from_revision_id"] == revision["revision_id"]


def test_configuration_service_does_not_allow_unregistered_schema_to_pass(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    service = ConfigurationService(repo, ConfigurationSchemaRegistry())
    revision = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="unregistered_configuration",
        config_key="config",
        configuration={},
        schema_version=1,
        created_by=owner_id,
    )
    service.start_testing(revision["revision_id"], actor_user_id=owner_id)
    validation = service.validate_revision(
        revision["revision_id"], executed_by=owner_id
    )
    assert validation["status"] == "failed"
    with pytest.raises(ValueError, match="passing validation run"):
        service.submit_for_approval(
            revision["revision_id"], actor_user_id=owner_id
        )


def test_configuration_revision_and_project_binding_detect_tampering(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Tamper detection",
        project_type="configurable",
    )
    revision = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="field_dictionary",
        config_key="fields",
        configuration={"fields": ["FIELD_A"]},
        schema_version=1,
        created_by=owner_id,
    )
    repo.transition_configuration_revision(
        revision["revision_id"], target_status="testing", actor_user_id=owner_id
    )
    repo.record_configuration_validation(
        revision["revision_id"],
        validator_version="field-validator/1",
        passed=True,
        diagnostics=[],
        executed_by=owner_id,
    )
    repo.transition_configuration_revision(
        revision["revision_id"], target_status="pending_approval", actor_user_id=owner_id
    )
    repo.transition_configuration_revision(
        revision["revision_id"], target_status="published", actor_user_id=owner_id
    )
    binding = repo.bind_project_configuration(
        project_id=project["project_id"],
        revision_id=revision["revision_id"],
        bound_by=owner_id,
    )
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with db.transaction() as conn:
            conn.execute(
                "UPDATE asset_review_project_config_bindings "
                "SET configuration_snapshot_json = ? WHERE binding_id = ?",
                (json.dumps({"fields": ["FIELD_TAMPERED"]}), binding["binding_id"]),
            )
    # Simulate out-of-band database tampering to prove read-time digest verification.
    with db.transaction() as conn:
        conn.execute(
            "DROP TRIGGER trg_asset_review_project_config_bindings_no_update"
        )
        conn.execute(
            "UPDATE asset_review_project_config_bindings "
            "SET configuration_snapshot_json = ? WHERE binding_id = ?",
            (json.dumps({"fields": ["FIELD_TAMPERED"]}), binding["binding_id"]),
        )
    with pytest.raises(ValueError, match="snapshot integrity check failed"):
        repo.get_project_configuration_binding(binding["binding_id"])


def test_configuration_validation_cannot_be_recorded_after_approval(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    revision = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="review_rule",
        config_key="rules",
        configuration={"rules": []},
        schema_version=1,
        created_by=owner_id,
    )
    repo.transition_configuration_revision(
        revision["revision_id"], target_status="testing", actor_user_id=owner_id
    )
    repo.record_configuration_validation(
        revision["revision_id"],
        validator_version="review-rule-validator/1",
        passed=True,
        diagnostics=[],
        executed_by=owner_id,
    )
    repo.transition_configuration_revision(
        revision["revision_id"], target_status="pending_approval", actor_user_id=owner_id
    )
    with pytest.raises(ValueError, match="only allowed before approval"):
        repo.record_configuration_validation(
            revision["revision_id"],
            validator_version="review-rule-validator/1",
            passed=True,
            diagnostics=[],
            executed_by=owner_id,
        )


def test_configuration_audit_events_and_validation_runs_are_immutable(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    revision = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="workflow_profile",
        config_key="report_review",
        configuration={"steps": ["prepare", "review"]},
        schema_version=1,
        created_by=owner_id,
    )
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with db.transaction() as conn:
            conn.execute(
                "UPDATE asset_review_configuration_revisions "
                "SET configuration_json = ? WHERE revision_id = ?",
                (json.dumps({"steps": ["tampered"]}), revision["revision_id"]),
            )
    repo.transition_configuration_revision(
        revision["revision_id"], target_status="testing", actor_user_id=owner_id
    )
    run = repo.record_configuration_validation(
        revision["revision_id"],
        validator_version="workflow-validator/1",
        passed=True,
        diagnostics=[],
        executed_by=owner_id,
    )
    event = repo.list_configuration_events(revision["revision_id"])[0]

    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with db.transaction() as conn:
            conn.execute(
                "UPDATE asset_review_configuration_events SET event_type = 'tampered' "
                "WHERE event_id = ?",
                (event["event_id"],),
            )
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with db.transaction() as conn:
            conn.execute(
                "DELETE FROM asset_review_configuration_validation_runs "
                "WHERE validation_id = ?",
                (run["validation_id"],),
            )


def test_published_schema_enables_new_business_type_without_code_changes(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    service = ConfigurationService(repo, ConfigurationSchemaRegistry())
    schema_revision = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="configuration_schema",
        config_key="custom_valuation_type",
        configuration={
            "target_config_type": "custom_valuation_type",
            "target_schema_version": 1,
            "json_schema": {
                "type": "object",
                "required": ["asset_name", "valuation_date"],
                "additionalProperties": False,
                "properties": {
                    "asset_name": {"type": "string", "minLength": 1},
                    "valuation_date": {
                        "type": "string",
                        "pattern": "^20[0-9]{2}-[0-9]{2}-[0-9]{2}$",
                    },
                },
            },
        },
        schema_version=1,
        created_by=owner_id,
    )
    service.start_testing(schema_revision["revision_id"], actor_user_id=owner_id)
    schema_validation = service.validate_revision(
        schema_revision["revision_id"], executed_by=owner_id
    )
    assert schema_validation["status"] == "passed"
    service.submit_for_approval(
        schema_revision["revision_id"], actor_user_id=owner_id
    )
    service.publish(schema_revision["revision_id"], approver_user_id=owner_id)

    invalid = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="custom_valuation_type",
        config_key="project_facts",
        configuration={"asset_name": "", "valuation_date": "not-a-date"},
        schema_version=1,
        created_by=owner_id,
    )
    service.start_testing(invalid["revision_id"], actor_user_id=owner_id)
    failed = service.validate_revision(invalid["revision_id"], executed_by=owner_id)
    assert failed["status"] == "failed"
    assert {item["code"] for item in failed["diagnostics"]} >= {
        "minLength_violated",
        "pattern_violated",
    }

    valid = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="custom_valuation_type",
        config_key="project_facts",
        configuration={
            "asset_name": "Industrial property",
            "valuation_date": "2026-12-27",
        },
        schema_version=1,
        created_by=owner_id,
    )
    service.start_testing(valid["revision_id"], actor_user_id=owner_id)
    passed = service.validate_revision(valid["revision_id"], executed_by=owner_id)
    assert passed["status"] == "passed"
    assert passed["validator_version"].startswith("json-schema/")


def test_dynamic_schema_contract_requires_target_schema_version_increment(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    base = {
        "target_config_type": "custom_business_type",
        "target_schema_version": 1,
        "json_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
        },
    }
    service = ConfigurationService(repo, ConfigurationSchemaRegistry())
    first_schema = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="configuration_schema",
        config_key="custom_business_type",
        configuration=base,
        schema_version=1,
        created_by=owner_id,
    )
    service.start_testing(first_schema["revision_id"], actor_user_id=owner_id)
    service.validate_revision(first_schema["revision_id"], executed_by=owner_id)
    service.submit_for_approval(first_schema["revision_id"], actor_user_id=owner_id)
    service.publish(first_schema["revision_id"], approver_user_id=owner_id)
    changed = {
        **base,
        "json_schema": {
            "type": "object",
            "required": ["name"],
            "properties": {"name": {"type": "string"}},
        },
    }
    with pytest.raises(ValueError, match="requires a new target_schema_version"):
        repo.create_configuration_revision(
            owner_user_id=owner_id,
            config_type="configuration_schema",
            config_key="custom_business_type",
            configuration=changed,
            schema_version=1,
            created_by=owner_id,
        )
    next_version = {
        **changed,
        "target_schema_version": 2,
    }
    revision = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="configuration_schema",
        config_key="custom_business_type",
        configuration=next_version,
        schema_version=1,
        created_by=owner_id,
    )
    assert revision["version"] == 2
    service.start_testing(revision["revision_id"], actor_user_id=owner_id)
    service.validate_revision(revision["revision_id"], executed_by=owner_id)
    service.submit_for_approval(revision["revision_id"], actor_user_id=owner_id)
    service.publish(revision["revision_id"], approver_user_id=owner_id)

    original_schema = repo.get_configuration_revision(first_schema["revision_id"])
    assert original_schema["status"] == "published"
    assert repo.get_published_configuration_schema(
        owner_user_id=owner_id,
        config_type="custom_business_type",
        schema_version=1,
    ) is not None
    assert repo.get_published_configuration_schema(
        owner_user_id=owner_id,
        config_type="custom_business_type",
        schema_version=2,
    ) is not None


def test_project_binding_pins_exact_schema_revision_and_validation_run(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    service = ConfigurationService(repo, ConfigurationSchemaRegistry())
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Pinned schema project",
        project_type="configurable",
    )
    schema = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="configuration_schema",
        config_key="dynamic_asset",
        configuration={
            "target_config_type": "dynamic_asset",
            "target_schema_version": 1,
            "json_schema": {
                "type": "object",
                "required": ["asset_name"],
                "properties": {"asset_name": {"type": "string"}},
            },
        },
        schema_version=1,
        created_by=owner_id,
    )
    service.start_testing(schema["revision_id"], actor_user_id=owner_id)
    service.validate_revision(schema["revision_id"], executed_by=owner_id)
    service.submit_for_approval(schema["revision_id"], actor_user_id=owner_id)
    service.publish(schema["revision_id"], approver_user_id=owner_id)

    configuration = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="dynamic_asset",
        config_key="asset_record",
        configuration={"asset_name": "Warehouse"},
        schema_version=1,
        created_by=owner_id,
    )
    service.start_testing(configuration["revision_id"], actor_user_id=owner_id)
    validation = service.validate_revision(
        configuration["revision_id"], executed_by=owner_id
    )
    service.submit_for_approval(
        configuration["revision_id"], actor_user_id=owner_id
    )
    service.publish(configuration["revision_id"], approver_user_id=owner_id)

    binding = repo.bind_project_configuration(
        project_id=project["project_id"],
        revision_id=configuration["revision_id"],
        bound_by=owner_id,
    )
    assert binding["schema_revision_id"] == schema["revision_id"]
    assert binding["schema_snapshot"]["required"] == ["asset_name"]
    assert binding["schema_sha256"]
    assert binding["validation_run_id"] == validation["validation_id"]
    current_binding = repo.get_project_configuration_binding_by_key(
        project["project_id"],
        config_type="dynamic_asset",
        config_key="asset_record",
    )
    assert current_binding["binding_id"] == binding["binding_id"]

    schema_v2 = repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="configuration_schema",
        config_key="dynamic_asset",
        configuration={
            "target_config_type": "dynamic_asset",
            "target_schema_version": 2,
            "json_schema": {
                "type": "object",
                "required": ["asset_name", "valuation_date"],
                "properties": {
                    "asset_name": {"type": "string"},
                    "valuation_date": {"type": "string"},
                },
            },
        },
        schema_version=1,
        created_by=owner_id,
    )
    service.start_testing(schema_v2["revision_id"], actor_user_id=owner_id)
    service.validate_revision(schema_v2["revision_id"], executed_by=owner_id)
    service.submit_for_approval(schema_v2["revision_id"], actor_user_id=owner_id)
    service.publish(schema_v2["revision_id"], approver_user_id=owner_id)

    historical_binding = repo.get_project_configuration_binding(binding["binding_id"])
    assert historical_binding["schema_revision_id"] == schema["revision_id"]
    assert historical_binding["schema_snapshot"]["required"] == ["asset_name"]


def test_configuration_revision_pagination_rejects_invalid_bounds(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    with pytest.raises(ValueError, match="limit must be between 1 and 501"):
        repo.list_configuration_revisions(limit=0)
    with pytest.raises(ValueError, match="limit must be between 1 and 501"):
        repo.list_configuration_revisions(limit=502)
    with pytest.raises(ValueError, match="limit must be between 1 and 501"):
        repo.list_configuration_revisions(limit=True)
    with pytest.raises(ValueError, match="offset cannot be negative"):
        repo.list_configuration_revisions(limit=10, offset=-1)
    with pytest.raises(ValueError, match="offset cannot be negative"):
        repo.list_configuration_revisions(offset=-1)

    for index in range(3):
        repo.create_configuration_revision(
            owner_user_id=owner_id,
            config_type="field_dictionary",
            config_key=f"pagination-{index}",
            configuration={"index": index},
            schema_version=1,
            created_by=owner_id,
        )
    page = repo.list_configuration_revisions(
        owner_user_id=owner_id,
        limit=2,
        offset=1,
    )
    assert len(page) == 2
    assert [item["config_key"] for item in page] == [
        "pagination-1",
        "pagination-0",
    ]
    unbounded_offset = repo.list_configuration_revisions(
        owner_user_id=owner_id,
        offset=1,
    )
    assert [item["config_key"] for item in unbounded_offset] == [
        "pagination-1",
        "pagination-0",
    ]

def test_configuration_revision_filters_and_project_binding_pagination(
    db: SqlitePool, owner_id: int
) -> None:
    repo = AssetReviewRepo(db)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Configuration pagination",
        project_type="configurable",
    )
    published_ids: list[str] = []
    for index in range(3):
        revision = repo.create_configuration_revision(
            owner_user_id=owner_id,
            config_type="field_dictionary",
            config_key=f"published-{index}",
            configuration={"index": index},
            schema_version=1,
            created_by=owner_id,
        )
        repo.transition_configuration_revision(
            revision["revision_id"], target_status="testing", actor_user_id=owner_id
        )
        repo.record_configuration_validation(
            revision["revision_id"],
            validator_version="test-validator/1",
            passed=True,
            diagnostics=[],
            executed_by=owner_id,
        )
        repo.transition_configuration_revision(
            revision["revision_id"],
            target_status="pending_approval",
            actor_user_id=owner_id,
        )
        repo.transition_configuration_revision(
            revision["revision_id"],
            target_status="published",
            actor_user_id=owner_id,
        )
        repo.bind_project_configuration(
            project_id=project["project_id"],
            revision_id=revision["revision_id"],
            bound_by=owner_id,
        )
        published_ids.append(revision["revision_id"])

    repo.create_configuration_revision(
        owner_user_id=owner_id,
        config_type="configuration_schema",
        config_key="schema_only",
        configuration={
            "target_config_type": "custom_type",
            "target_schema_version": 1,
            "json_schema": {"type": "object"},
        },
        schema_version=1,
        created_by=owner_id,
    )
    filtered = repo.list_configuration_revisions(
        owner_user_id=owner_id,
        status="published",
        exclude_config_type="configuration_schema",
        limit=10,
    )
    assert len(filtered) == 3
    assert all(item["status"] == "published" for item in filtered)
    assert all(item["config_type"] != "configuration_schema" for item in filtered)

    first_page = repo.list_project_configuration_bindings(
        project["project_id"], limit=2, offset=0
    )
    second_page = repo.list_project_configuration_bindings(
        project["project_id"], limit=2, offset=2
    )
    assert len(first_page) == 2
    assert len(second_page) == 1
    assert {
        item["binding_id"] for item in first_page + second_page
    } == {item["binding_id"] for item in repo.list_project_configuration_bindings(
        project["project_id"]
    )}
    with pytest.raises(ValueError, match="limit must be between 1 and 501"):
        repo.list_project_configuration_bindings(project["project_id"], limit=0)
    with pytest.raises(ValueError, match="limit must be between 1 and 501"):
        repo.list_project_configuration_bindings(project["project_id"], limit=True)
    with pytest.raises(ValueError, match="offset cannot be negative"):
        repo.list_project_configuration_bindings(project["project_id"], limit=2, offset=-1)

def test_configuration_publish_serializes_competing_revisions(
    db: SqlitePool, owner_id: int
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    repo = AssetReviewRepo(db)
    revisions = []
    for index in range(2):
        revision = repo.create_configuration_revision(
            owner_user_id=owner_id,
            config_type="report_template",
            config_key="concurrent_publish",
            configuration={"revision_payload": index},
            schema_version=1,
            created_by=owner_id,
        )
        repo.transition_configuration_revision(
            revision["revision_id"], target_status="testing", actor_user_id=owner_id
        )
        repo.record_configuration_validation(
            revision["revision_id"],
            validator_version="concurrency-test/1",
            passed=True,
            diagnostics=[],
            executed_by=owner_id,
        )
        repo.transition_configuration_revision(
            revision["revision_id"],
            target_status="pending_approval",
            actor_user_id=owner_id,
        )
        revisions.append(revision["revision_id"])

    with ThreadPoolExecutor(max_workers=2) as executor:
        published = list(
            executor.map(
                lambda revision_id: repo.transition_configuration_revision(
                    revision_id,
                    target_status="published",
                    actor_user_id=owner_id,
                ),
                revisions,
            )
        )

    assert len(published) == 2
    for item in published:
        assert item is not None
    states = []
    for revision_id in revisions:
        current = repo.get_configuration_revision(revision_id)
        assert current is not None
        states.append(current["status"])
    assert states.count("published") == 1
    assert states.count("retired") == 1
