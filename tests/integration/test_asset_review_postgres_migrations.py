"""Live PostgreSQL migration coverage for the Asset Review schema."""

from __future__ import annotations

import os
from uuid import uuid4

import psycopg
import pytest

from octop.infra.db.migrate import _apply_postgresql_migration, _discover


def test_asset_review_postgres_migrations_033_through_046() -> None:
    dsn = os.getenv("OCTOP_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("OCTOP_TEST_POSTGRES_DSN is not configured")

    schema = f"asset_review_migration_{uuid4().hex}"
    with psycopg.connect(dsn, autocommit=True) as conn:
        try:
            conn.execute(f'CREATE SCHEMA "{schema}"')
            conn.execute(f'SET search_path TO "{schema}"')
            conn.execute("CREATE TABLE users (id BIGINT PRIMARY KEY)")
            conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
            conn.execute("INSERT INTO _schema_version (version) VALUES (32)")
            conn.execute("INSERT INTO users (id) VALUES (1)")

            migrations = [
                (version, path) for version, path in _discover("postgresql") if 33 <= version <= 46
            ]
            assert [version for version, _ in migrations] == list(range(33, 47))

            for version_number, path in migrations:
                if version_number == 44:
                    conn.execute(
                        "INSERT INTO asset_review_projects "
                        "(project_id, owner_user_id, name, project_type, created_at, updated_at) "
                        "VALUES ('legacy-project', 1, 'legacy', 'valuation', 1, 1)"
                    )
                if version_number == 41:
                    conn.execute(
                        "INSERT INTO asset_review_standard_packages "
                        "(package_id, owner_user_id, name, source_filename, source_sha256, "
                        "source_storage_key, created_by, created_at) "
                        "VALUES ('legacy-package', 1, 'legacy', 'legacy.xlsx', %s, 'legacy', 1, 1)",
                        ("b" * 64,),
                    )
                    conn.execute(
                        "INSERT INTO asset_review_standard_items "
                        "(item_id, package_id, sheet_name, row_number, item_key, "
                        "payload_json, review_state, created_at) "
                        "VALUES ('legacy-item', 'legacy-package', '02_数据字典', 5, "
                        "'legacy-field', %s, 'confirmed', 1)",
                        ('{"标准字段编码（Field Code）":"PG_LEGACY"}',),
                    )
                with conn.transaction():
                    _apply_postgresql_migration(conn, path.read_text(encoding="utf-8"))

            version = conn.execute("SELECT version FROM _schema_version").fetchone()[0]
            assert version == 46

            # A restored database can have an older watermark than its physical
            # schema; the later Asset Review migrations must be replay-safe.
            replay_migrations = {
                version_number: path
                for version_number, path in migrations
                if version_number in {41, 42, 43, 44, 45, 46}
            }
            for version_number in (41, 42, 43, 44, 45, 46):
                with conn.transaction():
                    _apply_postgresql_migration(
                        conn, replay_migrations[version_number].read_text(encoding="utf-8")
                    )
            assert conn.execute("SELECT version FROM _schema_version").fetchone()[0] == 46

            legacy = conn.execute(
                "SELECT sheet_role, canonical_field_code FROM asset_review_standard_items "
                "WHERE item_id = 'legacy-item'"
            ).fetchone()
            assert legacy == ("dictionary", "PG_LEGACY")

            delete_rule = conn.execute(
                "SELECT confdeltype FROM pg_constraint "
                "WHERE conrelid = 'asset_review_standard_events'::regclass "
                "AND conname = 'asset_review_standard_events_item_id_fkey'"
            ).fetchone()
            assert delete_rule is not None
            assert delete_rule[0] == "r"

            workflow_tables = {
                row[0]
                for row in conn.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = %s",
                    (schema,),
                ).fetchall()
            }
            assert "asset_review_report_workflow_events" in workflow_tables
            assert "asset_review_report_issues" in workflow_tables
            assert "asset_review_report_issue_events" in workflow_tables
            assert "asset_review_project_members" in workflow_tables
            assert "asset_review_project_member_events" in workflow_tables
            assert "asset_review_workflow_runs" in workflow_tables
            assert "asset_review_workflow_nodes" in workflow_tables
            assert "asset_review_workflow_events" in workflow_tables
            assert "asset_review_model_invocations" in workflow_tables
            invocation_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'asset_review_model_invocations'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "model_ref", "prompt_sha256", "response_sha256", "latency_ms",
                "input_tokens", "output_tokens", "total_tokens", "error_category",
            }.issubset(invocation_columns)
            workflow_node_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'asset_review_workflow_nodes'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "retry_delay_seconds", "lease_token", "lease_expires_at", "heartbeat_at"
            }.issubset(workflow_node_columns)
            owner_membership = conn.execute(
                "SELECT role FROM asset_review_project_members "
                "WHERE project_id = 'legacy-project' AND user_id = 1"
            ).fetchone()
            assert owner_membership == ("project_owner",)

            conn.execute(
                "INSERT INTO asset_review_standard_packages "
                "(package_id, owner_user_id, name, source_filename, source_sha256, "
                "source_storage_key, created_by, created_at) "
                "VALUES ('package-a', 1, 'standards', 'standards.xlsx', %s, 'source', 1, 1)",
                ("a" * 64,),
            )
            conn.execute(
                "INSERT INTO asset_review_standard_items "
                "(item_id, package_id, sheet_name, sheet_role, canonical_field_code, "
                "row_number, item_key, payload_json, review_state, created_at) "
                "VALUES ('item-a', 'package-a', 'Rules', 'professional_rule', '', "
                "1, 'RULE-1', '{}', 'confirmed', 1)"
            )
            conn.execute(
                "INSERT INTO asset_review_standard_events "
                "(event_id, item_id, from_state, to_state, comment, actor_user_id, created_at) "
                "VALUES ('event-a', 'item-a', 'pending', 'confirmed', 'reviewed', 1, 2)"
            )

            with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
                conn.execute("DELETE FROM asset_review_standard_items WHERE item_id = 'item-a'")

            event_count = conn.execute(
                "SELECT COUNT(*) FROM asset_review_standard_events WHERE item_id = 'item-a'"
            ).fetchone()[0]
            assert event_count == 1
        finally:
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
