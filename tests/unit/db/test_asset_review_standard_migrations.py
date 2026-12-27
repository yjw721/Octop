"""Regression checks for cross-dialect Asset Review standard migrations."""

from __future__ import annotations

from pathlib import Path

_MIGRATIONS = Path(__file__).resolve().parents[3] / "src/octop/infra/db/migrations"


def test_postgres_standard_role_migration_uses_valid_idempotent_column_syntax() -> None:
    sql = (_MIGRATIONS / "041_asset_review_standard_item_roles.pg.sql").read_text(
        encoding="utf-8"
    )
    assert "ADD COLUMN IF NOT EXISTS IF NOT EXISTS" not in sql
    assert sql.count("ADD COLUMN IF NOT EXISTS") == 2


def test_standard_import_fingerprint_migrations_match_across_dialects() -> None:
    sqlite_sql = (
        _MIGRATIONS / "071_asset_review_standard_import_fingerprint.sql"
    ).read_text(encoding="utf-8")
    postgres_sql = (
        _MIGRATIONS / "071_asset_review_standard_import_fingerprint.pg.sql"
    ).read_text(encoding="utf-8")
    for sql in (sqlite_sql, postgres_sql):
        assert "import_fingerprint TEXT NOT NULL DEFAULT ''" in sql
        assert "version_number INTEGER NOT NULL DEFAULT 0" in sql
        assert "owner_user_id, version_number" in sql
        assert "idx_asset_review_standard_packages_single_active" in sql
        assert "WHERE status = 'active'" in sql
        assert "owner_user_id, import_fingerprint" in sql
        assert "WHERE import_fingerprint <> ''" in sql
        assert "UPDATE _schema_version SET version = 71" in sql


def test_standard_rule_technical_state_migrations_are_idempotent_and_indexed() -> None:
    sqlite_sql = (
        _MIGRATIONS / "072_asset_review_standard_rule_technical_state.sql"
    ).read_text(encoding="utf-8")
    postgres_sql = (
        _MIGRATIONS / "072_asset_review_standard_rule_technical_state.pg.sql"
    ).read_text(encoding="utf-8")
    for sql in (sqlite_sql, postgres_sql):
        assert "technical_state TEXT NOT NULL DEFAULT 'not_applicable'" in sql
        assert "CHECK (technical_state IN ('not_applicable', 'pending', 'passed', 'failed'))" in sql
        assert "('cel_rule', 'calculation_rule')" in sql
        assert "idx_asset_review_standard_items_technical_state" in sql
        assert "UPDATE _schema_version SET version = 72" in sql


def test_project_standard_binding_migrations_are_append_only() -> None:
    sqlite_sql = (
        _MIGRATIONS / "073_asset_review_project_standard_bindings.sql"
    ).read_text(encoding="utf-8")
    postgres_sql = (
        _MIGRATIONS / "073_asset_review_project_standard_bindings.pg.sql"
    ).read_text(encoding="utf-8")
    assert "ON DELETE RESTRICT" in sqlite_sql
    assert "binding_sequence INTEGER NOT NULL" in sqlite_sql
    assert "BEFORE UPDATE" in sqlite_sql
    assert "BEFORE DELETE" in sqlite_sql
    assert "ON DELETE RESTRICT" in postgres_sql
    assert "BEFORE UPDATE OR DELETE" in postgres_sql
    assert "UPDATE _schema_version SET version = 73" in sqlite_sql
    assert "UPDATE _schema_version SET version = 73" in postgres_sql
