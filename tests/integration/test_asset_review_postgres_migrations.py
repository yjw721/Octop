"""Live PostgreSQL migration coverage for the Asset Review schema."""

from __future__ import annotations

import os
from uuid import uuid4

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from octop.infra.asset_review.configuration_service import ConfigurationService
from octop.infra.asset_review.configuration_validation import ConfigurationSchemaRegistry
from octop.infra.db.migrate import _apply_postgresql_migration, _discover
from octop.infra.db.pool import PostgresPool
from octop.infra.db.repos.asset_review import AssetReviewRepo


def test_asset_review_postgres_migrations_033_through_079() -> None:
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
                (version, path) for version, path in _discover("postgresql") if 33 <= version <= 79
            ]
            assert [version for version, _ in migrations] == list(range(33, 80))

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
                    conn.execute(
                        "UPDATE _schema_version SET version = %s",
                        (version_number,),
                    )

            version = conn.execute("SELECT version FROM _schema_version").fetchone()[0]
            assert version == 79

            document_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'asset_review_documents'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "parse_status",
                "parse_claim_token",
                "parse_claimed_at",
            }.issubset(document_columns)

            template_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'asset_review_report_templates'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "template_id",
                "project_id",
                "source_document_id",
                "standard_package_id",
                "template_code",
                "business_type",
                "report_type",
                "version",
                "source_sha256",
                "structure_json",
                "status",
                "published_at",
            }.issubset(template_columns)
            variable_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'asset_review_template_variables'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "variable_id",
                "template_id",
                "variable_name",
                "mapping_status",
                "field_code",
                "mapping_comment",
                "reviewed_by",
                "reviewed_at",
            }.issubset(variable_columns)
            template_indexes = [
                row[0]
                for row in conn.execute(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE schemaname = %s AND tablename = 'asset_review_report_templates'",
                    (schema,),
                ).fetchall()
            ]
            assert any(
                "UNIQUE" in definition.upper()
                and "project_id, template_code, version" in definition
                for definition in template_indexes
            )
            template_foreign_keys = conn.execute(
                "SELECT COUNT(*) FROM pg_constraint "
                "WHERE conrelid = 'asset_review_report_templates'::regclass AND contype = 'f'"
            ).fetchone()[0]
            assert template_foreign_keys >= 4


            policy_revision_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'asset_review_billing_sla_policy_revisions'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "revision_id", "project_id", "policy_id", "task_type",
                "duration_seconds", "enabled", "action", "actor_user_id", "created_at",
            }.issubset(policy_revision_columns)
            policy_revision_trigger = conn.execute(
                "SELECT COUNT(*) FROM pg_trigger "
                "WHERE tgrelid = 'asset_review_billing_sla_policy_revisions'::regclass "
                "AND tgname = 'trg_asset_review_billing_sla_policy_revisions_no_update'"
            ).fetchone()[0]
            assert policy_revision_trigger == 1

            notification_tables = {
                row[0]
                for row in conn.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = %s",
                    (schema,),
                ).fetchall()
            }
            assert {
                "asset_review_billing_sla_notification_rules",
                "asset_review_billing_sla_notification_rule_revisions",
                "asset_review_billing_notification_outbox",
                "asset_review_billing_notification_events",
            }.issubset(notification_tables)
            worker_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s "
                    "AND table_name = 'asset_review_billing_notification_workers'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "worker_id", "status", "host_name", "process_id", "started_at",
                "heartbeat_at", "stopped_at", "metrics_json", "error_category", "updated_at",
            }.issubset(worker_columns)
            worker_indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = %s "
                    "AND tablename = 'asset_review_billing_notification_workers'",
                    (schema,),
                ).fetchall()
            }
            assert "idx_asset_review_billing_notification_workers_heartbeat" in worker_indexes

            worker_instance_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s "
                    "AND table_name = 'asset_review_billing_notification_workers'",
                    (schema,),
                ).fetchall()
            }
            assert "instance_token" in worker_instance_columns
            worker_instance_indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = %s "
                    "AND tablename = 'asset_review_billing_notification_workers'",
                    (schema,),
                ).fetchall()
            }
            assert "idx_asset_review_billing_notification_workers_instance" in worker_instance_indexes

            notification_event_trigger = conn.execute(
                "SELECT COUNT(*) FROM pg_trigger "
                "WHERE tgrelid = 'asset_review_billing_notification_events'::regclass "
                "AND tgname = 'trg_asset_review_billing_notification_events_immutable'"
            ).fetchone()[0]
            assert notification_event_trigger == 1
            notification_rule_revision_trigger = conn.execute(
                "SELECT COUNT(*) FROM pg_trigger "
                "WHERE tgrelid = 'asset_review_billing_sla_notification_rule_revisions'::regclass "
                "AND tgname = 'trg_asset_review_billing_sla_notification_rule_revisions_immutable'"
            ).fetchone()[0]
            assert notification_rule_revision_trigger == 1

            evidence_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s "
                    "AND table_name = 'asset_review_billing_review_task_evidence'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "evidence_id", "project_id", "task_id", "uploaded_by", "filename",
                "media_type", "byte_size", "sha256", "storage_key", "description",
                "created_at",
            }.issubset(evidence_columns)
            evidence_trigger = conn.execute(
                "SELECT COUNT(*) FROM pg_trigger "
                "WHERE tgrelid = 'asset_review_billing_review_task_evidence'::regclass "
                "AND tgname = 'trg_asset_review_billing_task_evidence_no_update'"
            ).fetchone()[0]
            assert evidence_trigger == 1

            note_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s "
                    "AND table_name = 'asset_review_billing_review_task_notes'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "note_id", "project_id", "task_id", "parent_note_id", "note_type",
                "content", "created_by", "created_at",
            }.issubset(note_columns)
            note_trigger = conn.execute(
                "SELECT COUNT(*) FROM pg_trigger "
                "WHERE tgrelid = 'asset_review_billing_review_task_notes'::regclass "
                "AND tgname = 'trg_asset_review_billing_task_notes_no_update'"
            ).fetchone()[0]
            assert note_trigger == 1
            note_link_trigger = conn.execute(
                "SELECT COUNT(*) FROM pg_trigger "
                "WHERE tgrelid = 'asset_review_billing_review_task_note_evidence'::regclass "
                "AND tgname = 'trg_asset_review_billing_note_evidence_no_update'"
            ).fetchone()[0]
            assert note_link_trigger == 1


            sla_policy_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'asset_review_billing_sla_policies'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "policy_id", "project_id", "task_type", "duration_seconds",
                "enabled", "created_by", "created_at", "updated_at",
            }.issubset(sla_policy_columns)
            task_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'asset_review_billing_review_tasks'",
                    (schema,),
                ).fetchall()
            }
            assert {"task_type", "sla_policy_id", "due_at"}.issubset(task_columns)
            extension_events_trigger = conn.execute(
                "SELECT COUNT(*) FROM pg_trigger "
                "WHERE tgrelid = 'asset_review_billing_task_extension_events'::regclass "
                "AND tgname = 'trg_asset_review_billing_task_extension_events_no_update'"
            ).fetchone()[0]
            assert extension_events_trigger == 1

            # A restored database can have an older watermark than its physical
            # schema; the later Asset Review migrations must be replay-safe.
            replay_migrations = {
                version_number: path
                for version_number, path in migrations
                if version_number in {41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 66, 67, 68, 69, 70}
            }
            for version_number in (41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 66, 67, 68, 69, 70):
                with conn.transaction():
                    _apply_postgresql_migration(
                        conn, replay_migrations[version_number].read_text(encoding="utf-8")
                    )
                    conn.execute(
                        "UPDATE _schema_version SET version = %s",
                        (version_number,),
                    )
            assert conn.execute("SELECT version FROM _schema_version").fetchone()[0] == 69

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

            mapping_delete_rule = conn.execute(
                "SELECT confdeltype FROM pg_constraint "
                "WHERE conrelid = 'asset_review_billing_mapping_events'::regclass "
                "AND conname = 'asset_review_billing_mapping_events_mapping_id_fkey'"
            ).fetchone()
            assert mapping_delete_rule is not None
            assert mapping_delete_rule[0] == "r"
            immutable_trigger = conn.execute(
                "SELECT tgname FROM pg_trigger "
                "WHERE tgrelid = 'asset_review_billing_mapping_events'::regclass "
                "AND tgname = 'trg_asset_review_billing_mapping_events_immutable' "
                "AND NOT tgisinternal"
            ).fetchone()
            assert immutable_trigger is not None
            validation_trigger = conn.execute(
                "SELECT tgname FROM pg_trigger "
                "WHERE tgrelid = 'asset_review_billing_mapping_validations'::regclass "
                "AND tgname = 'trg_asset_review_billing_mapping_validations_immutable' "
                "AND NOT tgisinternal"
            ).fetchone()
            assert validation_trigger is not None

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
            assert "asset_review_workflow_recovery_approvals" in workflow_tables
            assert "asset_review_workflow_recovery_approval_events" in workflow_tables
            assert "asset_review_workflow_side_effects" in workflow_tables
            assert "asset_review_workflow_side_effect_events" in workflow_tables
            assert "asset_review_configuration_revisions" in workflow_tables
            assert "asset_review_configuration_events" in workflow_tables
            assert "asset_review_project_config_bindings" in workflow_tables
            assert "asset_review_configuration_validation_runs" in workflow_tables
            binding_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s "
                    "AND table_name = 'asset_review_project_config_bindings'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "schema_revision_id",
                "schema_snapshot_json",
                "schema_sha256",
                "validation_run_id",
            }.issubset(binding_columns)
            configuration_triggers = {
                row[0]
                for row in conn.execute(
                    "SELECT tgname FROM pg_trigger "
                    "WHERE NOT tgisinternal AND tgrelid IN ("
                    "'asset_review_configuration_events'::regclass, "
                    "'asset_review_project_config_bindings'::regclass, "
                    "'asset_review_configuration_validation_runs'::regclass)"
                ).fetchall()
            }
            assert {
                "trg_asset_review_configuration_events_immutable",
                "trg_asset_review_configuration_revisions_immutable",
                "trg_asset_review_project_config_bindings_immutable",
                "trg_asset_review_configuration_validation_runs_immutable",
            }.issubset(configuration_triggers)
            assert "asset_review_billing_mapping_events" in workflow_tables
            assert "asset_review_billing_mapping_validations" in workflow_tables
            assert "asset_review_billing_import_batches" in workflow_tables
            assert "asset_review_billing_import_batch_items" in workflow_tables
            billing_import_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'asset_review_billing_imports'",
                    (schema,),
                ).fetchall()
            }
            assert "source_sheet_name" in billing_import_columns
            batch_item_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'asset_review_billing_import_batch_items'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "batch_item_id", "batch_id", "item_index", "source_filename",
                "source_sheet_name", "status", "source_sha256", "import_id",
                "parsed_record_count", "error_message", "attempt_count",
            }.issubset(batch_item_columns)
            assert "asset_review_billing_import_batches" in workflow_tables
            assert "asset_review_billing_import_batch_items" in workflow_tables
            billing_import_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'asset_review_billing_imports'",
                    (schema,),
                ).fetchall()
            }
            assert "source_sheet_name" in billing_import_columns
            batch_item_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = 'asset_review_billing_import_batch_items'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "batch_item_id", "batch_id", "item_index", "source_filename",
                "source_sheet_name", "status", "source_sha256", "import_id",
                "parsed_record_count", "error_message", "attempt_count",
            }.issubset(batch_item_columns)
            side_effect_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s "
                    "AND table_name = 'asset_review_workflow_side_effects'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "effect_id",
                "run_id",
                "node_execution_id",
                "effect_key",
                "provider_idempotency_key",
                "request_sha256",
                "status",
                "external_reference",
                "response_sha256",
            }.issubset(side_effect_columns)
            recovery_columns = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = %s "
                    "AND table_name = 'asset_review_workflow_recovery_approvals'",
                    (schema,),
                ).fetchall()
            }
            assert {
                "approval_id", "run_id", "requested_by", "rationale", "analysis_json",
                "status", "decided_by", "decided_at", "decision_comment",
            }.issubset(recovery_columns)
            conn.execute(
                "INSERT INTO asset_review_workflow_runs "
                "(run_id, workflow_id, created_by, config_json, input_json, status, "
                "created_at, updated_at) "
                "VALUES ('recovery-run', 'recovery-test', 1, '{}', '{}', 'failed', 1, 1)"
            )
            conn.execute(
                "INSERT INTO asset_review_workflow_recovery_approvals "
                "(approval_id, run_id, requested_by, requested_at, rationale, "
                "analysis_json, status, updated_at) "
                "VALUES ('recovery-approval-a', 'recovery-run', 1, 1, 'review', '{}', "
                "'pending', 1)"
            )
            with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
                conn.execute(
                    "INSERT INTO asset_review_workflow_recovery_approvals "
                    "(approval_id, run_id, requested_by, requested_at, rationale, "
                    "analysis_json, status, updated_at) "
                    "VALUES ('recovery-approval-b', 'recovery-run', 1, 2, 'duplicate', '{}', "
                    "'pending', 2)"
                )
            conn.execute(
                "INSERT INTO asset_review_workflow_recovery_approval_events "
                "(event_id, approval_id, run_id, event_type, actor_user_id, comment, created_at) "
                "VALUES ('recovery-event-a', 'recovery-approval-a', 'recovery-run', "
                "'requested', 1, 'review', 1)"
            )
            with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
                conn.execute(
                    "DELETE FROM asset_review_workflow_recovery_approvals "
                    "WHERE approval_id = 'recovery-approval-a'"
                )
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
                "cached_input_tokens", "pricing_version", "pricing_currency",
                "pricing_snapshot_json", "pricing_effective_at", "input_cost",
                "output_cost", "cached_input_cost", "total_cost", "pricing_status",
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
                "retry_delay_seconds",
                "lease_token",
                "lease_expires_at",
                "heartbeat_at",
                "recovery_policy_json",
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

            pg_pool = PostgresPool(
                make_conninfo(dsn, options=f"-c search_path={schema}"),
                min_size=1,
                max_size=2,
            )
            try:
                repository = AssetReviewRepo(pg_pool)
                service = ConfigurationService(
                    repository,
                    ConfigurationSchemaRegistry(),
                )
                project = repository.create_project(
                    owner_user_id=1,
                    name="PostgreSQL configuration project",
                    project_type="configurable",
                )
                schema_revision = repository.create_configuration_revision(
                    owner_user_id=1,
                    config_type="configuration_schema",
                    config_key="pg_dynamic_type",
                    configuration={
                        "target_config_type": "pg_dynamic_type",
                        "target_schema_version": 1,
                        "json_schema": {
                            "type": "object",
                            "required": ["asset_name"],
                            "properties": {"asset_name": {"type": "string"}},
                        },
                    },
                    schema_version=1,
                    created_by=1,
                )
                service.start_testing(
                    schema_revision["revision_id"], actor_user_id=1
                )
                service.validate_revision(
                    schema_revision["revision_id"], executed_by=1
                )
                service.submit_for_approval(
                    schema_revision["revision_id"], actor_user_id=1
                )
                service.publish(
                    schema_revision["revision_id"], approver_user_id=1
                )
                configuration = repository.create_configuration_revision(
                    owner_user_id=1,
                    config_type="pg_dynamic_type",
                    config_key="record",
                    configuration={"asset_name": "Factory"},
                    schema_version=1,
                    created_by=1,
                )
                service.start_testing(
                    configuration["revision_id"], actor_user_id=1
                )
                validation = service.validate_revision(
                    configuration["revision_id"], executed_by=1
                )
                service.submit_for_approval(
                    configuration["revision_id"], actor_user_id=1
                )
                service.publish(
                    configuration["revision_id"], approver_user_id=1
                )
                binding = repository.bind_project_configuration(
                    project_id=project["project_id"],
                    revision_id=configuration["revision_id"],
                    bound_by=1,
                )
                assert binding["schema_snapshot"]["required"] == ["asset_name"]
                assert binding["validation_run_id"] == validation["validation_id"]
                assert repository.get_project_configuration_binding_by_key(
                    project["project_id"],
                    config_type="pg_dynamic_type",
                    config_key="record",
                )["binding_id"] == binding["binding_id"]
            finally:
                pg_pool.close()
        finally:
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
