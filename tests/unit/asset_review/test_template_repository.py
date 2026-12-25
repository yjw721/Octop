from __future__ import annotations

from pathlib import Path

import pytest

from octop.infra.asset_review.projects import AssetReviewProjectRepository
from octop.infra.asset_review.templates import AssetReviewTemplateRepository
from octop.infra.db.pool import SqlitePool


def _database(tmp_path: Path) -> SqlitePool:
    db = SqlitePool(tmp_path / "asset-review-templates.db")
    migrations = Path(__file__).resolve().parents[3] / "src/octop/infra/db/migrations"
    with db.connect() as conn:
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO _schema_version(version) VALUES (32)")
        conn.execute("INSERT INTO users(id) VALUES (1), (2)")
        conn.executescript((migrations / "033_asset_review.sql").read_text(encoding="utf-8"))
        conn.executescript((migrations / "035_asset_review_template_fields.sql").read_text(encoding="utf-8"))
    return db


def test_dictionary_fields_are_project_scoped_and_versioned(tmp_path: Path) -> None:
    db = _database(tmp_path)
    try:
        projects = AssetReviewProjectRepository(db)
        project_a = projects.create(owner_user_id=1, values={"name": "商誉减值测试项目"})
        project_b = projects.create(owner_user_id=2, values={"name": "另一项目"})
        repo = AssetReviewTemplateRepository(db)

        first = repo.create_dictionary_field(
            project_id=project_a["project_id"], user_id=1,
            values={"field_code": "GOODWILL_BOOK_BALANCE", "field_name": "商誉账面余额",
                    "data_type": "Decimal", "unit": "元", "nullable": False,
                    "source_document_id": "dict-source", "source_sheet": "02_数据字典", "source_row": 9},
        )
        second = repo.create_dictionary_field(
            project_id=project_a["project_id"], user_id=1,
            values={"field_code": "GOODWILL_BOOK_BALANCE", "field_name": "商誉账面余额（修订）",
                    "data_type": "Decimal", "unit": "万元", "nullable": False,
                    "source_document_id": "dict-source", "source_sheet": "02_数据字典", "source_row": 9},
        )
        other = repo.create_dictionary_field(
            project_id=project_b["project_id"], user_id=2,
            values={"field_code": "GOODWILL_BOOK_BALANCE", "field_name": "其他项目商誉余额"},
        )

        assert first["version_no"] == 1
        assert second["version_no"] == 2
        assert second["unit"] == "万元"
        assert second["source_document_id"] == "dict-source"
        assert second["source_sheet"] == "02_数据字典"
        assert second["source_row"] == 9
        assert other["version_no"] == 1
        assert [item["field_name"] for item in repo.list_dictionary_fields(project_a["project_id"], 1)] == [
            "商誉账面余额（修订）"
        ]
        assert repo.list_dictionary_fields(project_a["project_id"], 2) is None
    finally:
        db.close()


def test_template_mapping_update_requires_project_field_and_writes_audit(tmp_path: Path) -> None:
    db = _database(tmp_path)
    try:
        projects = AssetReviewProjectRepository(db)
        project = projects.create(owner_user_id=1, values={"name": "商誉减值测试项目"})
        repo = AssetReviewTemplateRepository(db)
        repo.create_dictionary_field(
            project_id=project["project_id"], user_id=1,
            values={"field_code": "VALUATION_DATE", "field_name": "评估基准日", "data_type": "Date"},
        )
        with db.transaction() as conn:
            conn.execute(
                """INSERT INTO ar_report_templates
                   (template_id, project_id, template_name, asset_category, status,
                    created_by_user_id, created_at, updated_at)
                   VALUES ('tpl-1', ?, '商誉减值报告', '商誉减值测试', 'draft', 1, 1, 1)""",
                (project["project_id"],),
            )
            conn.execute(
                """INSERT INTO ar_report_template_versions
                   (template_version_id, template_id, version_no, structure_json,
                    field_mapping_json, validation_rules_json, created_by_user_id, created_at)
                   VALUES ('tplv-1', 'tpl-1', 1, '{}', '{}', '[]', 1, 1)"""
            )
            conn.execute(
                """INSERT INTO ar_template_field_mappings
                   (mapping_record_id, template_version_id, field_code, placeholder_key,
                    source_location_json, extraction_strategy, required,
                    human_review_required, confirmation_status, created_at)
                   VALUES ('map-1', 'tplv-1', 'SUGGESTED_VALUATION_DATE',
                           'valuation_date', '{}', 'manual_or_ai', 1, 1, 'pending', 1)"""
            )
            conn.execute(
                """INSERT INTO ar_template_field_mappings
                   (mapping_record_id, template_version_id, field_code, placeholder_key,
                    source_location_json, extraction_strategy, required,
                    human_review_required, confirmation_status, created_at)
                   VALUES ('map-2', 'tplv-1', 'SUGGESTED_GOODWILL_BALANCE',
                           'goodwill_book_balance', '{}', 'manual_or_ai', 0, 1, 'pending', 1)"""
            )

        result = repo.update_mapping(
            project_id=project["project_id"], template_id="tpl-1", user_id=1,
            placeholder_key="valuation_date", field_code="VALUATION_DATE",
            confirmation_status="confirmed",
        )
        assert result["confirmation_status"] == "confirmed"
        template = repo.get_for_user(project["project_id"], "tpl-1", 1)
        assert template is not None
        assert next(item for item in template["field_mapping"]["mappings"] if item["placeholder_key"] == "valuation_date")["field_code"] == "VALUATION_DATE"
        assert template["field_mapping"]["mapped_count"] == 1
        assert template["field_mapping"]["unmapped_count"] == 1

        with db.connect() as conn:
            audit = conn.execute(
                """SELECT action FROM ar_audit_logs
                   WHERE project_id = ? ORDER BY created_at DESC LIMIT 1""",
                (project["project_id"],),
            ).fetchone()
        assert audit["action"] == "template.mapping_updated"

        with pytest.raises(LookupError):
            repo.update_mapping(
                project_id=project["project_id"], template_id="tpl-1", user_id=1,
                placeholder_key="valuation_date", field_code="NOT_IN_DICTIONARY",
            )
    finally:
        db.close()


def test_dictionary_creation_rejects_read_only_project_member(tmp_path: Path) -> None:
    db = _database(tmp_path)
    try:
        projects = AssetReviewProjectRepository(db)
        project = projects.create(owner_user_id=1, values={"name": "协作项目"})
        projects.upsert_member_for_owner(project["project_id"], 1, 2, "viewer")
        repo = AssetReviewTemplateRepository(db)
        with pytest.raises(PermissionError):
            repo.create_dictionary_field(
                project_id=project["project_id"], user_id=2,
                values={"field_code": "FIELD_01", "field_name": "只读用户不应新增"},
            )
    finally:
        db.close()



def test_chapter_mapping_is_template_scoped_and_checks_dictionary_references(tmp_path: Path) -> None:
    db = _database(tmp_path)
    try:
        projects = AssetReviewProjectRepository(db)
        project = projects.create(owner_user_id=1, values={"name": "商誉减值测试项目"})
        repo = AssetReviewTemplateRepository(db)
        repo.create_dictionary_field(
            project_id=project["project_id"], user_id=1,
            values={"field_code": "GOODWILL_BOOK_BALANCE", "field_name": "商誉账面余额"},
        )
        with db.transaction() as conn:
            conn.execute(
                """INSERT INTO ar_report_templates
                   (template_id, project_id, template_name, asset_category, status,
                    created_by_user_id, created_at, updated_at)
                   VALUES ('tpl-chapter', ?, '商誉减值报告', '商誉减值测试', 'draft', 1, 1, 1)""",
                (project["project_id"],),
            )
            conn.execute(
                """INSERT INTO ar_report_template_versions
                   (template_version_id, template_id, version_no, structure_json,
                    field_mapping_json, validation_rules_json, created_by_user_id, created_at)
                   VALUES ('tplv-chapter', 'tpl-chapter', 1, '{}', '{}', '[]', 1, 1)"""
            )
        result = repo.replace_chapter_mappings(
            project_id=project["project_id"], template_id="tpl-chapter", user_id=1,
            chapter_mappings=[{
                "chapter_code": "GW-01",
                "chapter_name": "商誉及相关资产组概况",
                "chapter_attribute": "必备",
                "required_field_codes": ["GOODWILL_BOOK_BALANCE"],
                "evidence_source": "经审计财务资料",
                "generation_mode": "辅助生成",
            }],
        )
        assert result["chapter_mapping_status"] == "matched"
        template = repo.get_for_user(project["project_id"], "tpl-chapter", 1)
        assert template is not None
        assert template["structure"]["structure"]["chapter_mappings"][0]["chapter_code"] == "GW-01"

        with pytest.raises(ValueError):
            repo.replace_chapter_mappings(
                project_id=project["project_id"], template_id="tpl-chapter", user_id=1,
                chapter_mappings=[{
                    "chapter_code": "GW-02", "chapter_name": "现金流预测",
                    "required_field_codes": ["NOT_DEFINED"],
                }],
            )
    finally:
        db.close()



def test_template_publish_requires_confirmed_fields_mappings_and_chapters(tmp_path: Path) -> None:
    db = _database(tmp_path)
    try:
        projects = AssetReviewProjectRepository(db)
        project = projects.create(owner_user_id=1, values={"name": "模板发布验证项目"})
        repo = AssetReviewTemplateRepository(db)
        repo.create_dictionary_field(
            project_id=project["project_id"], user_id=1,
            values={"field_code": "VALUATION_DATE", "field_name": "评估基准日",
                    "data_type": "Date", "confirmation_status": "confirmed"},
        )
        with db.transaction() as conn:
            conn.execute(
                """INSERT INTO ar_report_templates
                   (template_id, project_id, template_name, asset_category, status,
                    created_by_user_id, created_at, updated_at)
                   VALUES ('tpl-publish', ?, '报告模板', '通用评估', 'draft', 1, 1, 1)""",
                (project["project_id"],),
            )
            conn.execute(
                """INSERT INTO ar_report_template_versions
                   (template_version_id, template_id, version_no, structure_json,
                    field_mapping_json, validation_rules_json, created_by_user_id, created_at)
                   VALUES ('tplv-publish', 'tpl-publish', 1,
                           '{"chapter_mappings":[{"chapter_code":"C1","chapter_name":"基本事项","required_field_codes":["VALUATION_DATE"]}]}',
                           '{"mappings":[{"placeholder_key":"valuation_date","field_code":"VALUATION_DATE","confirmation_status":"confirmed"}]}',
                           '[]', 1, 1)"""
            )
            conn.execute(
                """INSERT INTO ar_template_field_mappings
                   (mapping_record_id, template_version_id, field_code, placeholder_key,
                    source_location_json, extraction_strategy, required,
                    human_review_required, confirmation_status, created_at)
                   VALUES ('map-publish', 'tplv-publish', 'VALUATION_DATE',
                           'valuation_date', '{}', 'manual_or_ai', 1, 1, 'confirmed', 1)"""
            )

        validation = repo.validate_for_publish(
            project_id=project["project_id"], template_id="tpl-publish", user_id=1
        )
        assert validation is not None
        assert validation["publishable"] is True
        published = repo.publish_template(
            project_id=project["project_id"], template_id="tpl-publish", user_id=1
        )
        assert published["status"] == "published"
        with db.connect() as conn:
            row = conn.execute(
                "SELECT status FROM ar_report_templates WHERE template_id = 'tpl-publish'"
            ).fetchone()
            version = conn.execute(
                "SELECT published_at FROM ar_report_template_versions WHERE template_version_id = 'tplv-publish'"
            ).fetchone()
        assert row["status"] == "published"
        assert version["published_at"] is not None
    finally:
        db.close()
