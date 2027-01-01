"""Persistent project and versioned fact repository for asset review."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import Any

from octop.infra.asset_review.billing_notification_errors import (
    BillingNotificationWorkerIdentityConflict,
)
from octop.infra.asset_review.configuration_snapshot import (
    build_configuration_snapshot,
    verify_configuration_snapshot,
)
from octop.infra.db.pool import DatabasePool
from octop.infra.db.repos._base import now_ts
from octop.infra.utils.ulid import new_ulid

_DOCUMENT_PARSE_CLAIM_LEASE_SECONDS = 7200


def _decode_json_value(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, str):
        return json.loads(value)
    return value


class AssetReviewRepo:
    """Stores project-scoped appraisal facts and append-only review decisions."""

    def __init__(self, db: DatabasePool) -> None:
        self._db = db

    @staticmethod
    def _dict(row: Any) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    @staticmethod
    def _insert_configuration_event(
        conn: Any,
        *,
        revision_id: str,
        event_type: str,
        from_status: str,
        to_status: str,
        payload: dict[str, Any],
        actor_user_id: int,
        created_at: int,
    ) -> None:
        conn.execute(
            "INSERT INTO asset_review_configuration_events "
            "(event_id, revision_id, event_type, from_status, to_status, payload_json, "
            "actor_user_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                new_ulid(),
                revision_id,
                event_type,
                from_status,
                to_status,
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                actor_user_id,
                created_at,
            ),
        )

    def create_configuration_revision(
        self,
        *,
        owner_user_id: int,
        config_type: str,
        config_key: str,
        configuration: dict[str, Any],
        schema_version: int,
        created_by: int,
        derived_from_revision_id: str | None = None,
    ) -> dict[str, Any]:
        normalized_type = str(config_type).strip() if isinstance(config_type, str) else ""
        normalized_key = str(config_key).strip() if isinstance(config_key, str) else ""
        if not normalized_type or not normalized_key:
            raise ValueError("configuration type and key must be non-empty strings")
        if not isinstance(configuration, dict):
            raise ValueError("configuration content must be an object")
        snapshot = build_configuration_snapshot(
            configuration,
            schema_version=schema_version,
        )
        revision_id = new_ulid()
        ts = now_ts()
        with self._db.transaction() as conn:
            owner_sql = "SELECT id FROM users WHERE id = ?"
            if self._db.dialect == "postgresql":
                owner_sql += " FOR UPDATE"
            owner = conn.execute(owner_sql, (owner_user_id,)).fetchone()
            if owner is None:
                raise ValueError("configuration owner does not exist")
            if derived_from_revision_id is not None:
                source = conn.execute(
                    "SELECT owner_user_id, config_type, config_key "
                    "FROM asset_review_configuration_revisions WHERE revision_id = ?",
                    (derived_from_revision_id,),
                ).fetchone()
                if (
                    source is None
                    or int(source["owner_user_id"]) != owner_user_id
                    or str(source["config_type"]) != normalized_type
                    or str(source["config_key"]) != normalized_key
                ):
                    raise ValueError(
                        "rollback source must belong to the same configuration object"
                    )
            if normalized_type == "configuration_schema":
                target_type = snapshot["configuration"].get("target_config_type")
                target_schema_version = snapshot["configuration"].get(
                    "target_schema_version"
                )
                if target_type != normalized_key:
                    raise ValueError(
                        "configuration schema key must match target_config_type"
                    )
                existing_schemas = conn.execute(
                    "SELECT configuration_json, configuration_sha256 "
                    "FROM asset_review_configuration_revisions "
                    "WHERE owner_user_id = ? AND config_type = ? AND config_key = ?",
                    (owner_user_id, normalized_type, normalized_key),
                ).fetchall()
                for existing_schema in existing_schemas:
                    existing_content = _decode_json_value(
                        existing_schema["configuration_json"], {}
                    )
                    if existing_content.get("target_schema_version") == target_schema_version:
                        if existing_schema["configuration_sha256"] != snapshot["sha256"]:
                            raise ValueError(
                                "changing a published schema requires a new target_schema_version"
                            )
            current = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS current_version "
                "FROM asset_review_configuration_revisions "
                "WHERE owner_user_id = ? AND config_type = ? AND config_key = ?",
                (owner_user_id, normalized_type, normalized_key),
            ).fetchone()
            version = int(current["current_version"] or 0) + 1
            conn.execute(
                "INSERT INTO asset_review_configuration_revisions "
                "(revision_id, owner_user_id, config_type, config_key, version, status, "
                "schema_version, configuration_json, configuration_sha256, "
                "created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?)",
                (
                    revision_id,
                    owner_user_id,
                    normalized_type,
                    normalized_key,
                    version,
                    snapshot["schema_version"],
                    json.dumps(snapshot["configuration"], ensure_ascii=False, sort_keys=True),
                    snapshot["sha256"],
                    created_by,
                    ts,
                ),
            )
            self._insert_configuration_event(
                conn,
                revision_id=revision_id,
                event_type="created",
                from_status="",
                to_status="draft",
                payload={
                    "version": version,
                    "schema_version": schema_version,
                    "derived_from_revision_id": derived_from_revision_id,
                },
                actor_user_id=created_by,
                created_at=ts,
            )
        result = self.get_configuration_revision(revision_id)
        if result is None:
            raise RuntimeError("configuration revision insert failed")
        return result

    @staticmethod
    def _configuration_revision_from_row(row: Any) -> dict[str, Any]:
        result = dict(row)
        try:
            configuration = _decode_json_value(result.pop("configuration_json"), {})
        except (TypeError, ValueError) as exc:
            raise ValueError("stored configuration revision is invalid") from exc
        snapshot = {
            "schema_version": result["schema_version"],
            "configuration": configuration,
            "sha256": result["configuration_sha256"],
        }
        if not verify_configuration_snapshot(snapshot):
            raise ValueError("stored configuration revision integrity check failed")
        result["configuration"] = configuration
        return result

    def get_configuration_revision(self, revision_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_configuration_revisions WHERE revision_id = ?",
                (revision_id,),
            ).fetchone()
        return self._configuration_revision_from_row(row) if row is not None else None

    def get_published_configuration_schema(
        self,
        *,
        owner_user_id: int,
        config_type: str,
        schema_version: int,
    ) -> dict[str, Any] | None:
        """Resolve the latest published JSON schema for a business type and schema version."""
        schema_revisions = self.list_configuration_revisions(
            owner_user_id=owner_user_id,
            config_type="configuration_schema",
            config_key=config_type,
        )
        for revision in schema_revisions:
            if revision["status"] != "published":
                continue
            configuration = revision["configuration"]
            if (
                isinstance(configuration, dict)
                and configuration.get("target_config_type") == config_type
                and configuration.get("target_schema_version") == schema_version
                and isinstance(configuration.get("json_schema"), dict)
            ):
                return {
                    "revision_id": revision["revision_id"],
                    "version": revision["version"],
                    "validator_version": (
                        f"json-schema/{revision['revision_id']}/v{revision['version']}"
                    ),
                    "schema": configuration["json_schema"],
                }
        return None

    def list_configuration_revisions(
        self,
        *,
        owner_user_id: int | None = None,
        config_type: str | None = None,
        config_key: str | None = None,
        status: str | None = None,
        exclude_config_type: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM asset_review_configuration_revisions WHERE 1 = 1"
        params: list[Any] = []
        if owner_user_id is not None:
            sql += " AND owner_user_id = ?"
            params.append(owner_user_id)
        if config_type is not None:
            sql += " AND config_type = ?"
            params.append(config_type)
        if config_key is not None:
            sql += " AND config_key = ?"
            params.append(config_key)
        if status is not None:
            sql += " AND status = ?"
            params.append(status)
        if exclude_config_type is not None:
            sql += " AND config_type != ?"
            params.append(exclude_config_type)
        sql += " ORDER BY owner_user_id, config_type, config_key, version DESC"
        if limit is not None:
            if type(limit) is not int or limit < 1 or limit > 501:
                raise ValueError("configuration revision limit must be between 1 and 501")
            if type(offset) is not int or offset < 0:
                raise ValueError("configuration revision offset cannot be negative")
            sql += " LIMIT ? OFFSET ?"
            params.extend((limit, offset))
        else:
            if type(offset) is not int or offset < 0:
                raise ValueError("configuration revision offset cannot be negative")
            if offset:
                sql += " LIMIT 9223372036854775807 OFFSET ?"
                params.append(offset)
        with self._db.connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._configuration_revision_from_row(row) for row in rows]

    def list_configuration_events(self, revision_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_configuration_events "
                "WHERE revision_id = ? ORDER BY created_at DESC, event_id DESC",
                (revision_id,),
            ).fetchall()
        events = []
        for row in rows:
            event = dict(row)
            try:
                event["payload"] = _decode_json_value(event.pop("payload_json"), {})
            except (TypeError, ValueError) as exc:
                raise ValueError("configuration event payload is invalid") from exc
            events.append(event)
        return events

    def record_configuration_validation(
        self,
        revision_id: str,
        *,
        validator_version: str,
        passed: bool,
        diagnostics: list[dict[str, Any]],
        executed_by: int,
    ) -> dict[str, Any]:
        if not isinstance(validator_version, str) or not validator_version.strip():
            raise ValueError("configuration validator version must be non-empty")
        if type(passed) is not bool:
            raise ValueError("configuration validation result must be boolean")
        if not isinstance(diagnostics, list) or any(
            not isinstance(item, dict) for item in diagnostics
        ):
            raise ValueError("configuration validation diagnostics must be a list of objects")
        try:
            diagnostics_json = json.dumps(
                diagnostics,
                ensure_ascii=False,
                sort_keys=True,
                allow_nan=False,
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "configuration validation diagnostics must be finite JSON data"
            ) from exc
        validation_id = new_ulid()
        ts = now_ts()
        with self._db.transaction() as conn:
            revision_sql = (
                "SELECT status, schema_version, configuration_json, configuration_sha256 "
                "FROM asset_review_configuration_revisions WHERE revision_id = ?"
            )
            if self._db.dialect == "postgresql":
                revision_sql += " FOR UPDATE"
            revision = conn.execute(revision_sql, (revision_id,)).fetchone()
            if revision is None:
                raise ValueError("configuration revision not found")
            if revision["status"] not in {"draft", "testing"}:
                raise ValueError("configuration validation is only allowed before approval")
            try:
                configuration = _decode_json_value(revision["configuration_json"], {})
            except (TypeError, ValueError) as exc:
                raise ValueError("stored configuration revision is invalid") from exc
            if not verify_configuration_snapshot(
                {
                    "schema_version": revision["schema_version"],
                    "configuration": configuration,
                    "sha256": revision["configuration_sha256"],
                }
            ):
                raise ValueError("stored configuration revision integrity check failed")
            conn.execute(
                "INSERT INTO asset_review_configuration_validation_runs "
                "(validation_id, revision_id, configuration_sha256, validator_version, "
                "status, diagnostics_json, executed_by, executed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    validation_id,
                    revision_id,
                    revision["configuration_sha256"],
                    validator_version.strip(),
                    "passed" if passed else "failed",
                    diagnostics_json,
                    executed_by,
                    ts,
                ),
            )
        result = self.get_configuration_validation_run(validation_id)
        if result is None:
            raise RuntimeError("configuration validation run insert failed")
        return result

    def get_configuration_validation_run(
        self, validation_id: str
    ) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_configuration_validation_runs "
                "WHERE validation_id = ?",
                (validation_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        try:
            result["diagnostics"] = _decode_json_value(result.pop("diagnostics_json"), [])
        except (TypeError, ValueError) as exc:
            raise ValueError("configuration validation diagnostics are invalid") from exc
        return result

    def list_configuration_validation_runs(
        self, revision_id: str
    ) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT validation_id FROM asset_review_configuration_validation_runs "
                "WHERE revision_id = ? ORDER BY executed_at DESC, validation_id DESC",
                (revision_id,),
            ).fetchall()
        runs = []
        for row in rows:
            run = self.get_configuration_validation_run(str(row["validation_id"]))
            if run is not None:
                runs.append(run)
        return runs

    def transition_configuration_revision(
        self,
        revision_id: str,
        *,
        target_status: str,
        actor_user_id: int,
        comment: str = "",
    ) -> dict[str, Any] | None:
        allowed_transitions = {
            "draft": {"testing"},
            "testing": {"draft", "pending_approval"},
            "pending_approval": {"testing", "published"},
            "published": {"retired"},
        }
        ts = now_ts()
        with self._db.transaction() as conn:
            revision_sql = (
                "SELECT owner_user_id, config_type, config_key, status, schema_version, "
                "configuration_json, configuration_sha256 "
                "FROM asset_review_configuration_revisions WHERE revision_id = ?"
            )
            if self._db.dialect == "postgresql":
                revision_sql += " FOR UPDATE"
            revision = conn.execute(revision_sql, (revision_id,)).fetchone()
            if revision is None:
                return None
            previous_status = str(revision["status"])
            if target_status not in allowed_transitions.get(previous_status, set()):
                raise ValueError(
                    f"invalid configuration transition: {previous_status} -> {target_status}"
                )
            if previous_status == "testing" and target_status == "pending_approval":
                latest_validation = conn.execute(
                    "SELECT configuration_sha256, status "
                    "FROM asset_review_configuration_validation_runs "
                    "WHERE revision_id = ? ORDER BY executed_at DESC, validation_id DESC LIMIT 1",
                    (revision_id,),
                ).fetchone()
                if (
                    latest_validation is None
                    or latest_validation["status"] != "passed"
                    or latest_validation["configuration_sha256"]
                    != revision["configuration_sha256"]
                ):
                    raise ValueError(
                        "a passing validation run for the current configuration is required"
                    )
            try:
                configuration = _decode_json_value(revision["configuration_json"], {})
            except (TypeError, ValueError) as exc:
                raise ValueError("stored configuration revision is invalid") from exc
            if not verify_configuration_snapshot(
                {
                    "schema_version": revision["schema_version"],
                    "configuration": configuration,
                    "sha256": revision["configuration_sha256"],
                }
            ):
                raise ValueError("stored configuration revision integrity check failed")
            if target_status == "published":
                if self._db.dialect == "postgresql":
                    conn.execute(
                        "SELECT id FROM users WHERE id = ? FOR UPDATE",
                        (revision["owner_user_id"],),
                    ).fetchone()
                previous_rows = conn.execute(
                    "SELECT revision_id, configuration_json "
                    "FROM asset_review_configuration_revisions "
                    "WHERE owner_user_id = ? AND config_type = ? AND config_key = ? "
                    "AND status = 'published' AND revision_id <> ?",
                    (
                        revision["owner_user_id"],
                        revision["config_type"],
                        revision["config_key"],
                        revision_id,
                    ),
                ).fetchall()
                previous = []
                for old_row in previous_rows:
                    if revision["config_type"] == "configuration_schema":
                        old_configuration = _decode_json_value(
                            old_row["configuration_json"], {}
                        )
                        if (
                            old_configuration.get("target_schema_version")
                            != configuration.get("target_schema_version")
                        ):
                            continue
                    previous.append(old_row)
                    conn.execute(
                        "UPDATE asset_review_configuration_revisions "
                        "SET status = 'retired', retired_at = ? "
                        "WHERE revision_id = ? AND status = 'published'",
                        (ts, old_row["revision_id"]),
                    )
                for old in previous:
                    self._insert_configuration_event(
                        conn,
                        revision_id=str(old["revision_id"]),
                        event_type="superseded",
                        from_status="published",
                        to_status="retired",
                        payload={"superseded_by": revision_id},
                        actor_user_id=actor_user_id,
                        created_at=ts,
                    )
            published_fields = ""
            if target_status == "published":
                published_fields = ", published_by = ?, published_at = ?"
            elif target_status == "retired":
                published_fields = ", retired_at = ?"
            params: list[Any] = [target_status]
            if target_status == "published":
                params.extend([actor_user_id, ts])
            elif target_status == "retired":
                params.append(ts)
            params.append(revision_id)
            conn.execute(
                "UPDATE asset_review_configuration_revisions SET status = ?"
                + published_fields
                + " WHERE revision_id = ?",
                tuple(params),
            )
            self._insert_configuration_event(
                conn,
                revision_id=revision_id,
                event_type=target_status,
                from_status=previous_status,
                to_status=target_status,
                payload={"comment": comment},
                actor_user_id=actor_user_id,
                created_at=ts,
            )
        return self.get_configuration_revision(revision_id)

    def bind_project_configuration(
        self,
        *,
        project_id: str,
        revision_id: str,
        bound_by: int,
    ) -> dict[str, Any]:
        binding_id = new_ulid()
        ts = now_ts()
        with self._db.transaction() as conn:
            project_sql = (
                "SELECT project_id, owner_user_id FROM asset_review_projects WHERE project_id = ?"
            )
            if self._db.dialect == "postgresql":
                project_sql += " FOR SHARE"
            project = conn.execute(project_sql, (project_id,)).fetchone()
            if project is None:
                raise ValueError("project not found")
            revision_sql = (
                "SELECT owner_user_id, config_type, config_key, status, schema_version, "
                "configuration_json, configuration_sha256 "
                "FROM asset_review_configuration_revisions WHERE revision_id = ?"
            )
            if self._db.dialect == "postgresql":
                revision_sql += " FOR SHARE"
            revision = conn.execute(revision_sql, (revision_id,)).fetchone()
            if revision is None or revision["status"] != "published":
                raise ValueError("only published configuration revisions can be bound")
            if int(revision["owner_user_id"]) != int(project["owner_user_id"]):
                raise ValueError("configuration owner must match project owner")
            try:
                configuration = _decode_json_value(revision["configuration_json"], {})
            except (TypeError, ValueError) as exc:
                raise ValueError("stored configuration revision is invalid") from exc
            snapshot = {
                "schema_version": revision["schema_version"],
                "configuration": configuration,
                "sha256": revision["configuration_sha256"],
            }
            if not verify_configuration_snapshot(snapshot):
                raise ValueError("stored configuration revision integrity check failed")
            validation = conn.execute(
                "SELECT validation_id, validator_version FROM "
                "asset_review_configuration_validation_runs "
                "WHERE revision_id = ? AND configuration_sha256 = ? AND status = 'passed' "
                "ORDER BY executed_at DESC, validation_id DESC LIMIT 1",
                (revision_id, revision["configuration_sha256"]),
            ).fetchone()
            if validation is None:
                raise ValueError("a passing validation run is required before project binding")
            schema_revision_id = None
            schema_snapshot_json = None
            schema_sha256 = None
            if str(validation["validator_version"]).startswith("json-schema/"):
                validator_parts = str(validation["validator_version"]).split("/")
                if (
                    len(validator_parts) != 3
                    or not validator_parts[1]
                    or not validator_parts[2].startswith("v")
                ):
                    raise ValueError("configuration schema validator evidence is malformed")
                schema_revision_id = validator_parts[1]
                schema_revision = conn.execute(
                    "SELECT owner_user_id, config_type, config_key, status, version, schema_version, "
                    "configuration_json, configuration_sha256 "
                    "FROM asset_review_configuration_revisions WHERE revision_id = ?",
                    (schema_revision_id,),
                ).fetchone()
                if (
                    schema_revision is None
                    or int(schema_revision["owner_user_id"]) != int(project["owner_user_id"])
                    or schema_revision["config_type"] != "configuration_schema"
                    or schema_revision["config_key"] != revision["config_type"]
                    or schema_revision["status"] not in {"published", "retired"}
                    or validator_parts[2] != f"v{schema_revision['version']}"
                ):
                    raise ValueError("validated configuration schema revision is unavailable")
                schema_configuration = _decode_json_value(
                    schema_revision["configuration_json"], {}
                )
                if not verify_configuration_snapshot(
                    {
                        "schema_version": schema_revision["schema_version"],
                        "configuration": schema_configuration,
                        "sha256": schema_revision["configuration_sha256"],
                    }
                ):
                    raise ValueError("validated configuration schema integrity check failed")
                if schema_configuration.get("target_schema_version") != revision["schema_version"]:
                    raise ValueError("validated configuration schema version does not match")
                schema_payload = schema_configuration.get("json_schema")
                if not isinstance(schema_payload, dict):
                    raise ValueError("validated configuration schema content is invalid")
                schema_snapshot = build_configuration_snapshot(
                    schema_payload,
                    schema_version=int(revision["schema_version"]),
                )
                schema_snapshot_json = json.dumps(
                    schema_snapshot["configuration"],
                    ensure_ascii=False,
                    sort_keys=True,
                )
                schema_sha256 = schema_snapshot["sha256"]
            conn.execute(
                "INSERT INTO asset_review_project_config_bindings "
                "(binding_id, project_id, revision_id, config_type, config_key, schema_version, "
                "configuration_snapshot_json, configuration_sha256, schema_revision_id, "
                "schema_snapshot_json, schema_sha256, validation_run_id, bound_by, bound_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    binding_id,
                    project_id,
                    revision_id,
                    revision["config_type"],
                    revision["config_key"],
                    revision["schema_version"],
                    json.dumps(configuration, ensure_ascii=False, sort_keys=True),
                    revision["configuration_sha256"],
                    schema_revision_id,
                    schema_snapshot_json,
                    schema_sha256,
                    validation["validation_id"],
                    bound_by,
                    ts,
                ),
            )
        return self.get_project_configuration_binding(binding_id) or {}

    def get_project_configuration_binding(self, binding_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_project_config_bindings WHERE binding_id = ?",
                (binding_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        try:
            configuration = _decode_json_value(result.pop("configuration_snapshot_json"), {})
        except (TypeError, ValueError) as exc:
            raise ValueError("project configuration snapshot is invalid") from exc
        if not verify_configuration_snapshot(
            {
                "schema_version": result["schema_version"],
                "configuration": configuration,
                "sha256": result["configuration_sha256"],
            }
        ):
            raise ValueError("project configuration snapshot integrity check failed")
        result["configuration_snapshot"] = configuration
        validation_run_id = result.get("validation_run_id")
        validation_run = None
        if validation_run_id is not None:
            with self._db.connect() as conn:
                validation_run = conn.execute(
                    "SELECT revision_id, configuration_sha256, status, validator_version "
                    "FROM asset_review_configuration_validation_runs "
                    "WHERE validation_id = ?",
                    (validation_run_id,),
                ).fetchone()
            if (
                validation_run is None
                or validation_run["revision_id"] != result["revision_id"]
                or validation_run["configuration_sha256"] != result["configuration_sha256"]
                or validation_run["status"] != "passed"
            ):
                raise ValueError("project configuration validation evidence is invalid")
        schema_snapshot_value = _decode_json_value(
            result.pop("schema_snapshot_json", None),
            None,
        )
        schema_sha256 = result.get("schema_sha256")
        schema_revision_id = result.get("schema_revision_id")
        if schema_snapshot_value is None:
            if schema_sha256 is not None or schema_revision_id is not None:
                raise ValueError("project configuration schema snapshot metadata is incomplete")
            if (
                validation_run is not None
                and str(validation_run["validator_version"]).startswith("json-schema/")
            ):
                raise ValueError("project configuration schema revision evidence is missing")
        else:
            if validation_run is None:
                raise ValueError("project configuration schema snapshot has no validation evidence")
            if not str(validation_run["validator_version"]).startswith(
                f"json-schema/{schema_revision_id}/v"
            ):
                raise ValueError("project configuration schema revision evidence is inconsistent")
            if not isinstance(schema_snapshot_value, dict) or not isinstance(
                schema_sha256, str
            ) or not isinstance(schema_revision_id, str):
                raise ValueError("project configuration schema snapshot metadata is invalid")
            if not verify_configuration_snapshot(
                {
                    "schema_version": result["schema_version"],
                    "configuration": schema_snapshot_value,
                    "sha256": schema_sha256,
                }
            ):
                raise ValueError("project configuration schema snapshot integrity check failed")
        result["schema_snapshot"] = schema_snapshot_value
        return result

    def get_project_configuration_binding_by_key(
        self,
        project_id: str,
        *,
        config_type: str,
        config_key: str,
    ) -> dict[str, Any] | None:
        """Resolve the most recently bound immutable revision for a project key."""
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT binding_id FROM asset_review_project_config_bindings "
                "WHERE project_id = ? AND config_type = ? AND config_key = ? "
                "ORDER BY bound_at DESC, binding_id DESC LIMIT 1",
                (project_id, config_type, config_key),
            ).fetchone()
        if row is None:
            return None
        return self.get_project_configuration_binding(str(row["binding_id"]))

    def list_project_configuration_bindings(
        self,
        project_id: str,
        *,
        config_type: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT binding_id FROM asset_review_project_config_bindings "
            "WHERE project_id = ?"
        )
        params: list[Any] = [project_id]
        if config_type is not None:
            sql += " AND config_type = ?"
            params.append(config_type)
        sql += " ORDER BY bound_at DESC, binding_id DESC"
        if limit is not None:
            if type(limit) is not int or limit < 1 or limit > 501:
                raise ValueError("project configuration binding limit must be between 1 and 501")
            if type(offset) is not int or offset < 0:
                raise ValueError("project configuration binding offset cannot be negative")
            sql += " LIMIT ? OFFSET ?"
            params.extend((limit, offset))
        else:
            if type(offset) is not int or offset < 0:
                raise ValueError("project configuration binding offset cannot be negative")
            if offset:
                sql += " LIMIT 9223372036854775807 OFFSET ?"
                params.append(offset)
        with self._db.connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        bindings = []
        for row in rows:
            binding = self.get_project_configuration_binding(str(row["binding_id"]))
            if binding is not None:
                bindings.append(binding)
        return bindings

    def get_project_standard_package_binding(
        self, binding_id: str
    ) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT b.*, p.name AS package_name, p.status AS package_status, "
                "p.owner_user_id AS package_owner_user_id "
                "FROM asset_review_project_standard_bindings b "
                "JOIN asset_review_standard_packages p ON p.package_id = b.package_id "
                "WHERE b.binding_id = ?",
                (binding_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        snapshot = _decode_json_value(result.pop("snapshot_json"), {})
        if (
            not verify_configuration_snapshot(snapshot)
            or snapshot.get("sha256") != result["snapshot_sha256"]
        ):
            raise ValueError("project standard package binding snapshot integrity check failed")
        configuration = snapshot["configuration"]
        if (
            configuration.get("project_id") != result["project_id"]
            or configuration.get("package_id") != result["package_id"]
            or configuration.get("package_version_number") != result["package_version_number"]
            or configuration.get("source_sha256") != result["source_sha256"]
            or configuration.get("profile_sha256") != result["profile_sha256"]
        ):
            raise ValueError("project standard package binding snapshot metadata is inconsistent")
        result["package_snapshot"] = configuration
        result["snapshot_schema_version"] = snapshot["schema_version"]
        return result

    def get_current_project_standard_package_binding(
        self, project_id: str
    ) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT binding_id FROM asset_review_project_standard_bindings "
                "WHERE project_id = ? ORDER BY binding_sequence DESC LIMIT 1",
                (project_id,),
            ).fetchone()
        if row is None:
            return None
        return self.get_project_standard_package_binding(str(row["binding_id"]))

    def list_project_standard_package_bindings(
        self, project_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 501:
            raise ValueError("project standard binding limit must be between 1 and 501")
        if type(offset) is not int or offset < 0:
            raise ValueError("project standard binding offset cannot be negative")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT binding_id FROM asset_review_project_standard_bindings "
                "WHERE project_id = ? ORDER BY binding_sequence DESC "
                "LIMIT ? OFFSET ?",
                (project_id, limit, offset),
            ).fetchall()
        bindings = []
        for row in rows:
            binding = self.get_project_standard_package_binding(str(row["binding_id"]))
            if binding is not None:
                bindings.append(binding)
        return bindings

    def count_project_standard_package_bindings(self, project_id: str) -> int:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_project_standard_bindings "
                "WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        return int(row["total"])

    def _create_project_standard_package_binding(
        self,
        project_id: str,
        package_id: str,
        *,
        bound_by: int,
        binding_action: str,
        rollback_target_binding_id: str | None,
        allow_archived: bool,
    ) -> dict[str, Any]:
        if binding_action not in {"bind", "rollback"}:
            raise ValueError("invalid project standard package binding action")
        if (binding_action == "rollback") != (rollback_target_binding_id is not None):
            raise ValueError("project standard package rollback target is invalid")

        binding_id = new_ulid()
        bound_at = now_ts()
        existing_binding_id: str | None = None
        with self._db.transaction() as conn:
            lock_suffix = " FOR UPDATE" if self._db.dialect == "postgresql" else ""
            project = conn.execute(
                "SELECT project_id, owner_user_id FROM asset_review_projects "
                "WHERE project_id = ?" + lock_suffix,
                (project_id,),
            ).fetchone()
            if project is None:
                raise ValueError("project not found")
            package = conn.execute(
                "SELECT package_id, owner_user_id, name, source_filename, source_sha256, "
                "version_number, status, summary_json FROM asset_review_standard_packages "
                "WHERE package_id = ?" + lock_suffix,
                (package_id,),
            ).fetchone()
            if package is None:
                raise ValueError("standard package not found")
            if int(package["owner_user_id"]) != int(project["owner_user_id"]):
                raise ValueError("standard package belongs to a different institution")
            current = conn.execute(
                "SELECT binding_id, package_id FROM asset_review_project_standard_bindings "
                "WHERE project_id = ? ORDER BY binding_sequence DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            if current is not None and current["package_id"] == package_id:
                existing_binding_id = str(current["binding_id"])
            else:
                sequence_row = conn.execute(
                    "SELECT COALESCE(MAX(binding_sequence), 0) + 1 AS next_sequence "
                    "FROM asset_review_project_standard_bindings WHERE project_id = ?",
                    (project_id,),
                ).fetchone()
                binding_sequence = int(sequence_row["next_sequence"])
                if not allow_archived and package["status"] != "active":
                    raise ValueError("only an active standard package can be bound to a project")
                summary = _decode_json_value(package["summary_json"], {})
                if not isinstance(summary, dict):
                    raise ValueError("standard package summary is invalid")
                item_count_row = conn.execute(
                    "SELECT COUNT(*) AS total FROM asset_review_standard_items "
                    "WHERE package_id = ?",
                    (package_id,),
                ).fetchone()
                profile_sha256 = str(summary.get("profile_sha256") or "")
                configuration = {
                    "project_id": project_id,
                    "package_id": package_id,
                    "package_name": str(package["name"]),
                    "package_version_number": int(package["version_number"]),
                    "source_filename": str(package["source_filename"]),
                    "source_sha256": str(package["source_sha256"]),
                    "profile_sha256": profile_sha256,
                    "profile_schema_version": summary.get("profile_schema_version"),
                    "item_count": int(item_count_row["total"]),
                    "summary": {
                        key: summary.get(key)
                        for key in (
                            "role_coverage",
                            "reference_graph",
                            "reference_edge_count",
                            "technical_rule_count",
                            "technical_rule_pending_count",
                            "warning_count",
                            "error_count",
                            "blocking_error_count",
                            "diagnostics_truncated",
                        )
                    },
                }
                snapshot = build_configuration_snapshot(configuration, schema_version=1)
                conn.execute(
                    "INSERT INTO asset_review_project_standard_bindings "
                    "(binding_id, project_id, binding_sequence, package_id, "
                    "package_version_number, "
                    "source_sha256, profile_sha256, snapshot_json, snapshot_sha256, "
                    "binding_action, rollback_target_binding_id, bound_by, bound_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        binding_id,
                        project_id,
                        binding_sequence,
                        package_id,
                        int(package["version_number"]),
                        str(package["source_sha256"]),
                        profile_sha256,
                        json.dumps(snapshot, ensure_ascii=False, sort_keys=True),
                        snapshot["sha256"],
                        binding_action,
                        rollback_target_binding_id,
                        bound_by,
                        bound_at,
                    ),
                )
                existing_binding_id = binding_id
                conn.execute(
                    "UPDATE asset_review_reports SET is_stale = TRUE, "
                    "stale_reason = '项目机构标准包绑定发生变化，报告快照需重新核验', "
                    "stale_at = ? WHERE project_id = ? AND workflow_status IN "
                    "('drafting', 'rectification', 'submitted', 'in_review', 'approved')",
                    (bound_at, project_id),
                )
        return self.get_project_standard_package_binding(existing_binding_id) or {}

    def bind_project_standard_package(
        self, project_id: str, package_id: str, *, bound_by: int
    ) -> dict[str, Any]:
        return self._create_project_standard_package_binding(
            project_id,
            package_id,
            bound_by=bound_by,
            binding_action="bind",
            rollback_target_binding_id=None,
            allow_archived=False,
        )

    def rollback_project_standard_package_binding(
        self,
        project_id: str,
        target_binding_id: str,
        *,
        rolled_back_by: int,
    ) -> dict[str, Any]:
        target = self.get_project_standard_package_binding(target_binding_id)
        if target is None or target["project_id"] != project_id:
            raise ValueError("project standard package binding history was not found")
        return self._create_project_standard_package_binding(
            project_id,
            str(target["package_id"]),
            bound_by=rolled_back_by,
            binding_action="rollback",
            rollback_target_binding_id=target_binding_id,
            allow_archived=True,
        )

    def create_project(
        self,
        *,
        owner_user_id: int,
        name: str,
        project_type: str,
        valuation_subject: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        project_id = new_ulid()
        ts = now_ts()
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO asset_review_projects "
                "(project_id, owner_user_id, name, project_type, valuation_subject, "
                "status, metadata_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?)",
                (
                    project_id,
                    owner_user_id,
                    name,
                    project_type,
                    valuation_subject,
                    json.dumps(metadata or {}, ensure_ascii=False),
                    ts,
                    ts,
                ),
            )
            conn.execute(
                "INSERT INTO asset_review_project_members "
                "(project_id, user_id, role, added_by, created_at) "
                "VALUES (?, ?, 'project_owner', ?, ?)",
                (project_id, owner_user_id, owner_user_id, ts),
            )
        row = self.get_project(project_id)
        if row is None:
            raise RuntimeError("asset review project insert failed")
        return row

    def list_projects(self, *, user_id: int, is_admin: bool = False) -> list[dict[str, Any]]:
        sql = (
            "SELECT DISTINCT p.* FROM asset_review_projects p "
            "LEFT JOIN asset_review_project_members m ON m.project_id = p.project_id"
        )
        params: tuple[Any, ...] = ()
        if not is_admin:
            sql += " WHERE p.owner_user_id = ? OR m.user_id = ?"
            params = (user_id, user_id)
        sql += " ORDER BY p.updated_at DESC, p.project_id"
        with self._db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        items = [dict(row) for row in rows]
        for item in items:
            item["metadata"] = _decode_json_value(item.pop("metadata_json"), {})
        return items

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_projects WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        result = self._dict(row)
        if result is not None:
            result["metadata"] = _decode_json_value(result.pop("metadata_json"), {})
        return result

    _PROJECT_MEMBER_ROLES = {
        "preparer",
        "professional_reviewer",
        "independent_reviewer",
        "viewer",
    }

    def list_project_members(self, project_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT m.project_id, m.user_id, m.role, m.added_by, m.created_at, "
                "u.username, u.display_name, u.email, u.disabled "
                "FROM asset_review_project_members m JOIN users u ON u.id = m.user_id "
                "WHERE m.project_id = ? ORDER BY CASE m.role WHEN 'project_owner' THEN 0 "
                "WHEN 'preparer' THEN 1 WHEN 'professional_reviewer' THEN 2 "
                "WHEN 'independent_reviewer' THEN 3 ELSE 4 END, u.username",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_project_member(self, project_id: str, user_id: int) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT project_id, user_id, role, added_by, created_at "
                "FROM asset_review_project_members WHERE project_id = ? AND user_id = ?",
                (project_id, user_id),
            ).fetchone()
        return self._dict(row)

    def add_project_member(
        self, *, project_id: str, user_id: int, role: str, added_by: int
    ) -> dict[str, Any]:
        if role not in self._PROJECT_MEMBER_ROLES:
            raise ValueError("unsupported project member role")
        ts = now_ts()
        with self._db.transaction() as conn:
            project_sql = "SELECT owner_user_id FROM asset_review_projects WHERE project_id = ?"
            if self._db.dialect == "postgresql":
                project_sql += " FOR UPDATE"
            project = conn.execute(project_sql, (project_id,)).fetchone()
            if project is None:
                raise ValueError("project not found")
            if int(project["owner_user_id"]) == user_id:
                raise ValueError("project owner already has the owner role")
            user = conn.execute(
                "SELECT id, disabled FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            if user is None or bool(user["disabled"]):
                raise ValueError("project member must be an active user")
            conn.execute(
                "INSERT INTO asset_review_project_members "
                "(project_id, user_id, role, added_by, created_at) VALUES (?, ?, ?, ?, ?)",
                (project_id, user_id, role, added_by, ts),
            )
            conn.execute(
                "INSERT INTO asset_review_project_member_events "
                "(event_id, project_id, user_id, action, from_role, to_role, actor_user_id, "
                "created_at) VALUES (?, ?, ?, 'added', '', ?, ?, ?)",
                (new_ulid(), project_id, user_id, role, added_by, ts),
            )
        member = self.get_project_member(project_id, user_id)
        if member is None:
            raise RuntimeError("project member insert failed")
        return member

    def update_project_member_role(
        self, *, project_id: str, user_id: int, role: str, changed_by: int
    ) -> dict[str, Any] | None:
        if role not in self._PROJECT_MEMBER_ROLES:
            raise ValueError("unsupported project member role")
        with self._db.transaction() as conn:
            project_sql = "SELECT owner_user_id FROM asset_review_projects WHERE project_id = ?"
            if self._db.dialect == "postgresql":
                project_sql += " FOR UPDATE"
            project = conn.execute(project_sql, (project_id,)).fetchone()
            if project is None:
                return None
            if int(project["owner_user_id"]) == user_id:
                raise ValueError("project owner role cannot be changed")
            current = conn.execute(
                "SELECT role FROM asset_review_project_members "
                "WHERE project_id = ? AND user_id = ?",
                (project_id, user_id),
            ).fetchone()
            if current is None:
                return None
            previous_role = str(current["role"])
            if previous_role == "independent_reviewer" and role != "independent_reviewer":
                pending_assignments = conn.execute(
                    "SELECT COUNT(*) AS total FROM asset_review_reports "
                    "WHERE project_id = ? AND reviewer_user_id = ? "
                    "AND workflow_status IN ('submitted', 'in_review', 'rectification')",
                    (project_id, user_id),
                ).fetchone()
                if int(pending_assignments["total"] or 0):
                    raise ValueError(
                        "independent reviewer has active report assignments; reassign or complete them first"
                    )
            if previous_role != role:
                conn.execute(
                    "UPDATE asset_review_project_members SET role = ? "
                    "WHERE project_id = ? AND user_id = ?",
                    (role, project_id, user_id),
                )
                conn.execute(
                    "INSERT INTO asset_review_project_member_events "
                    "(event_id, project_id, user_id, action, from_role, to_role, actor_user_id, "
                    "created_at) VALUES (?, ?, ?, 'role_changed', ?, ?, ?, ?)",
                    (new_ulid(), project_id, user_id, previous_role, role, changed_by, now_ts()),
                )
        return self.get_project_member(project_id, user_id)

    def remove_project_member(
        self, *, project_id: str, user_id: int, removed_by: int
    ) -> bool:
        with self._db.transaction() as conn:
            project_sql = "SELECT owner_user_id FROM asset_review_projects WHERE project_id = ?"
            if self._db.dialect == "postgresql":
                project_sql += " FOR UPDATE"
            project = conn.execute(project_sql, (project_id,)).fetchone()
            if project is None:
                return False
            if int(project["owner_user_id"]) == user_id:
                raise ValueError("project owner cannot be removed from project")
            current = conn.execute(
                "SELECT role FROM asset_review_project_members "
                "WHERE project_id = ? AND user_id = ?",
                (project_id, user_id),
            ).fetchone()
            if current is None:
                return False
            if str(current["role"]) == "independent_reviewer":
                pending_assignments = conn.execute(
                    "SELECT COUNT(*) AS total FROM asset_review_reports "
                    "WHERE project_id = ? AND reviewer_user_id = ? "
                    "AND workflow_status IN ('submitted', 'in_review', 'rectification')",
                    (project_id, user_id),
                ).fetchone()
                if int(pending_assignments["total"] or 0):
                    raise ValueError(
                        "independent reviewer has active report assignments; reassign or complete them first"
                    )
            conn.execute(
                "DELETE FROM asset_review_project_members WHERE project_id = ? AND user_id = ?",
                (project_id, user_id),
            )
            conn.execute(
                "INSERT INTO asset_review_project_member_events "
                "(event_id, project_id, user_id, action, from_role, to_role, actor_user_id, "
                "created_at) VALUES (?, ?, ?, 'removed', ?, '', ?, ?)",
                (new_ulid(), project_id, user_id, str(current["role"]), removed_by, now_ts()),
            )
            return True

    def list_project_member_events(self, project_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_project_member_events "
                "WHERE project_id = ? ORDER BY id DESC LIMIT 500",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_project_member_role(self, project_id: str, user_id: int) -> str | None:
        if (project := self.get_project(project_id)) is None:
            return None
        if int(project["owner_user_id"]) == user_id:
            return "project_owner"
        member = self.get_project_member(project_id, user_id)
        return str(member["role"]) if member is not None else None

    @staticmethod
    def _mark_project_reports_stale(
        conn: Any, *, project_id: str, reason: str, changed_at: int
    ) -> None:
        conn.execute(
            "UPDATE asset_review_reports SET is_stale = TRUE, stale_reason = ?, "
            "stale_at = ? WHERE project_id = ? AND workflow_status IN "
            "('drafting', 'rectification', 'submitted', 'in_review', 'approved')",
            (reason, changed_at, project_id),
        )

    def create_fact_proposal(
        self,
        *,
        project_id: str,
        source_document_id: str,
        standard_binding_id: str,
        proposal_fingerprint: str,
        field_code: str,
        candidate_value: Any,
        subject_key: str,
        period_key: str,
        unit: str,
        matched_alias: str,
        confidence: float,
        source_locator: dict[str, Any],
        source_text: str,
        created_by: int,
        currency: str = "",
        consolidation_scope: str = "",
        source_priority: int = 0,
        scope_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Persist an idempotent, evidence-linked extraction proposal."""
        if not 0 <= confidence <= 1:
            raise ValueError("proposal confidence must be between zero and one")
        proposal_id = new_ulid()
        ts = now_ts()
        with self._db.transaction() as conn:
            document = conn.execute(
                "SELECT project_id, parse_status FROM asset_review_documents "
                "WHERE document_id = ?",
                (source_document_id,),
            ).fetchone()
            binding = conn.execute(
                "SELECT project_id FROM asset_review_project_standard_bindings "
                "WHERE binding_id = ?",
                (standard_binding_id,),
            ).fetchone()
            if (
                document is None
                or str(document["project_id"]) != project_id
                or document["parse_status"] != "parsed"
            ):
                raise ValueError("proposal source must be a parsed document in the project")
            if binding is None or str(binding["project_id"]) != project_id:
                raise ValueError("proposal standard binding must belong to the project")
            conn.execute(
                "INSERT INTO asset_review_fact_proposals "
                "(proposal_id, project_id, source_document_id, standard_binding_id, "
                "proposal_fingerprint, field_code, candidate_value_json, subject_key, "
                "period_key, unit, currency, consolidation_scope, source_priority, "
                "scope_metadata_json, matched_alias, confidence, source_locator_json, "
                "source_text, status, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?) "
                "ON CONFLICT(project_id, proposal_fingerprint) DO NOTHING",
                (
                    proposal_id, project_id, source_document_id, standard_binding_id,
                    proposal_fingerprint, field_code,
                    json.dumps(candidate_value, ensure_ascii=False, allow_nan=False),
                    subject_key, period_key, unit, currency, consolidation_scope,
                    source_priority,
                    json.dumps(scope_metadata or {}, ensure_ascii=False, sort_keys=True),
                    matched_alias, confidence,
                    json.dumps(source_locator, ensure_ascii=False, sort_keys=True),
                    source_text, created_by, ts,
                ),
            )
            row = conn.execute(
                "SELECT proposal_id, status FROM asset_review_fact_proposals "
                "WHERE project_id = ? AND proposal_fingerprint = ?",
                (project_id, proposal_fingerprint),
            ).fetchone()
            if row is None:
                raise RuntimeError("fact proposal insert could not be resolved")
            if str(row["proposal_id"]) == proposal_id:
                conn.execute(
                    "INSERT INTO asset_review_fact_proposal_events "
                    "(event_id, proposal_id, event_type, from_status, to_status, "
                    "payload_json, actor_user_id, created_at) "
                    "VALUES (?, ?, 'created', '', 'pending', ?, ?, ?)",
                    (
                        new_ulid(), proposal_id,
                        json.dumps(
                            {"field_code": field_code, "source_document_id": source_document_id},
                            ensure_ascii=False, sort_keys=True,
                        ),
                        created_by, ts,
                    ),
                )
            resolved_id = str(row["proposal_id"])
        return self.get_fact_proposal(resolved_id) or {}

    def get_fact_proposal(self, proposal_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_fact_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        with self._db.connect() as conn:
            revision = conn.execute(
                "SELECT * FROM asset_review_fact_proposal_revisions "
                "WHERE proposal_id = ? ORDER BY revision_number DESC LIMIT 1",
                (proposal_id,),
            ).fetchone()
        if revision is not None:
            revision_data = dict(revision)
            result["revision_number"] = revision_data["revision_number"]
            for key in (
                "candidate_value_json",
                "subject_key",
                "period_key",
                "unit",
                "currency",
                "consolidation_scope",
                "source_priority",
                "scope_metadata_json",
            ):
                result[key] = revision_data[key]
            result["revision_rationale"] = revision_data["rationale"]
        else:
            result["revision_number"] = 0
            result["revision_rationale"] = ""
        result["candidate_value"] = _decode_json_value(
            result.pop("candidate_value_json"), None
        )
        result["source_locator"] = _decode_json_value(
            result.pop("source_locator_json"), {}
        )
        result["scope_metadata"] = _decode_json_value(
            result.pop("scope_metadata_json"), {}
        )
        return result

    def revise_fact_proposal(
        self,
        proposal_id: str,
        *,
        candidate_value: Any,
        subject_key: str,
        period_key: str,
        unit: str,
        currency: str,
        consolidation_scope: str,
        source_priority: int,
        scope_metadata: dict[str, Any],
        rationale: str,
        actor_user_id: int,
    ) -> dict[str, Any] | None:
        """Append a professional correction while keeping the original proposal immutable."""
        if not rationale.strip():
            raise ValueError("proposal revision rationale is required")
        if not 0 <= source_priority <= 1000:
            raise ValueError("source priority must be between zero and one thousand")
        ts = now_ts()
        with self._db.transaction() as conn:
            proposal_sql = (
                "SELECT status FROM asset_review_fact_proposals WHERE proposal_id = ?"
            )
            if self._db.dialect == "postgresql":
                proposal_sql += " FOR UPDATE"
            proposal = conn.execute(proposal_sql, (proposal_id,)).fetchone()
            if proposal is None:
                return None
            if proposal["status"] != "pending":
                raise ValueError("only pending fact proposals can be revised")
            latest = conn.execute(
                "SELECT COALESCE(MAX(revision_number), 0) AS current_revision "
                "FROM asset_review_fact_proposal_revisions WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
            revision_number = int(latest["current_revision"]) + 1
            conn.execute(
                "INSERT INTO asset_review_fact_proposal_revisions "
                "(revision_id, proposal_id, revision_number, candidate_value_json, "
                "subject_key, period_key, unit, currency, consolidation_scope, "
                "source_priority, scope_metadata_json, rationale, actor_user_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_ulid(),
                    proposal_id,
                    revision_number,
                    json.dumps(candidate_value, ensure_ascii=False, allow_nan=False),
                    subject_key,
                    period_key,
                    unit,
                    currency,
                    consolidation_scope,
                    source_priority,
                    json.dumps(scope_metadata, ensure_ascii=False, sort_keys=True),
                    rationale.strip(),
                    actor_user_id,
                    ts,
                ),
            )
        return self.get_fact_proposal(proposal_id)

    def list_fact_proposal_revisions(self, proposal_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_fact_proposal_revisions "
                "WHERE proposal_id = ? ORDER BY revision_number DESC",
                (proposal_id,),
            ).fetchall()
        revisions = []
        for row in rows:
            revision = dict(row)
            revision["candidate_value"] = _decode_json_value(
                revision.pop("candidate_value_json"), None
            )
            revision["scope_metadata"] = _decode_json_value(
                revision.pop("scope_metadata_json"), {}
            )
            revisions.append(revision)
        return revisions

    def list_fact_proposals(
        self, project_id: str, *, status: str | None = None
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT proposal_id FROM asset_review_fact_proposals "
            "WHERE project_id = ?"
        )
        params: list[Any] = [project_id]
        if status is not None:
            if status not in {"pending", "confirmed", "rejected"}:
                raise ValueError("invalid fact proposal status")
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC, proposal_id"
        with self._db.connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [
            proposal
            for row in rows
            if (proposal := self.get_fact_proposal(str(row["proposal_id"]))) is not None
        ]

    def review_fact_proposal(
        self,
        proposal_id: str,
        *,
        decision: str,
        comment: str,
        reviewed_by: int,
    ) -> dict[str, Any] | None:
        """Confirm into a reviewed fact or reject, atomically recording the decision."""
        if decision not in {"confirmed", "rejected"}:
            raise ValueError("invalid fact proposal decision")
        ts = now_ts()
        with self._db.transaction() as conn:
            proposal_sql = (
                "SELECT * FROM asset_review_fact_proposals WHERE proposal_id = ?"
            )
            if self._db.dialect == "postgresql":
                proposal_sql += " FOR UPDATE"
            proposal = conn.execute(proposal_sql, (proposal_id,)).fetchone()
            if proposal is None:
                return None
            if proposal["status"] != "pending":
                raise ValueError("only pending fact proposals can be reviewed")
            revision = conn.execute(
                "SELECT * FROM asset_review_fact_proposal_revisions "
                "WHERE proposal_id = ? ORDER BY revision_number DESC LIMIT 1",
                (proposal_id,),
            ).fetchone()
            effective = revision or proposal
            fact_version_id = None
            if decision == "confirmed":
                source_sql = (
                    "SELECT project_id FROM asset_review_documents WHERE document_id = ?"
                )
                if self._db.dialect == "postgresql":
                    source_sql += " FOR KEY SHARE"
                source = conn.execute(
                    source_sql, (proposal["source_document_id"],)
                ).fetchone()
                if source is None or str(source["project_id"]) != str(proposal["project_id"]):
                    raise ValueError("proposal source document no longer belongs to project")
                fact_version_id = new_ulid()
                fact_key = new_ulid()
                value = _decode_json_value(effective["candidate_value_json"], None)
                conn.execute(
                    "INSERT INTO asset_review_fact_versions "
                    "(fact_version_id, project_id, fact_key, version, field_code, "
                    "subject_key, period_key, value_json, unit, currency, "
                    "consolidation_scope, source_priority, scope_metadata_json, "
                    "source_document_id, source_locator_json, created_by, created_at) "
                    "VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        fact_version_id, proposal["project_id"], fact_key,
                        proposal["field_code"], effective["subject_key"],
                        effective["period_key"],
                        json.dumps(value, ensure_ascii=False, allow_nan=False),
                        effective["unit"], effective["currency"],
                        effective["consolidation_scope"], effective["source_priority"],
                        effective["scope_metadata_json"], proposal["source_document_id"],
                        proposal["source_locator_json"], reviewed_by, ts,
                    ),
                )
                conn.execute(
                    "INSERT INTO asset_review_fact_reviews "
                    "(review_id, fact_version_id, decision, comment, reviewed_by, reviewed_at) "
                    "VALUES (?, ?, 'confirmed', ?, ?, ?)",
                    (new_ulid(), fact_version_id, comment, reviewed_by, ts),
                )
                self._mark_project_reports_stale(
                    conn,
                    project_id=str(proposal["project_id"]),
                    reason="抽取提案确认产生新事实，报告事实快照需重新核验",
                    changed_at=ts,
                )
            conn.execute(
                "UPDATE asset_review_fact_proposals SET status = ?, fact_version_id = ?, "
                "reviewed_by = ?, review_comment = ?, reviewed_at = ? "
                "WHERE proposal_id = ? AND status = 'pending'",
                (decision, fact_version_id, reviewed_by, comment, ts, proposal_id),
            )
            conn.execute(
                "INSERT INTO asset_review_fact_proposal_events "
                "(event_id, proposal_id, event_type, from_status, to_status, "
                "payload_json, actor_user_id, created_at) "
                "VALUES (?, ?, ?, 'pending', ?, ?, ?, ?)",
                (
                    new_ulid(), proposal_id, decision, decision,
                    json.dumps(
                        {"comment": comment, "fact_version_id": fact_version_id},
                        ensure_ascii=False, sort_keys=True,
                    ),
                    reviewed_by, ts,
                ),
            )
        return self.get_fact_proposal(proposal_id)

    def list_fact_proposal_events(self, proposal_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_fact_proposal_events "
                "WHERE proposal_id = ? ORDER BY id DESC",
                (proposal_id,),
            ).fetchall()
        events = []
        for row in rows:
            event = dict(row)
            event["payload"] = _decode_json_value(event.pop("payload_json"), {})
            events.append(event)
        return events

    def create_fact_version(
        self,
        *,
        project_id: str,
        field_code: str,
        subject_key: str,
        period_key: str,
        value: Any,
        unit: str,
        source_document_id: str | None,
        source_locator: dict[str, Any] | None,
        created_by: int,
        fact_key: str | None = None,
        currency: str = "",
        consolidation_scope: str = "",
        source_priority: int = 0,
        scope_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        fact_key = fact_key or new_ulid()
        version_id = new_ulid()
        ts = now_ts()
        with self._db.transaction() as conn:
            if source_document_id is not None:
                source_sql = "SELECT project_id FROM asset_review_documents WHERE document_id = ?"
                if self._db.dialect == "postgresql":
                    source_sql += " FOR KEY SHARE"
                source = conn.execute(source_sql, (source_document_id,)).fetchone()
                if source is None or str(source["project_id"]) != project_id:
                    raise ValueError("source document must belong to the same project")

            latest_sql = (
                "SELECT version, field_code, subject_key, period_key, currency, "
                "consolidation_scope FROM asset_review_fact_versions "
                "WHERE project_id = ? AND fact_key = ? ORDER BY version DESC LIMIT 1"
            )
            if self._db.dialect == "postgresql":
                latest_sql += " FOR UPDATE"
            latest = conn.execute(latest_sql, (project_id, fact_key)).fetchone()
            if latest is None:
                version = 1
            else:
                dimensions = (
                    str(latest["field_code"]),
                    str(latest["subject_key"]),
                    str(latest["period_key"]),
                    str(latest["currency"] or ""),
                    str(latest["consolidation_scope"] or ""),
                )
                requested = (
                    field_code,
                    subject_key,
                    period_key,
                    currency,
                    consolidation_scope,
                )
                if dimensions != requested:
                    raise ValueError(
                        "a fact revision must keep field, subject, period, currency and consolidation identity unchanged"
                    )
                version = int(latest["version"]) + 1

            conn.execute(
                "INSERT INTO asset_review_fact_versions "
                "(fact_version_id, project_id, fact_key, version, field_code, subject_key, "
                "period_key, value_json, unit, currency, consolidation_scope, "
                "source_priority, scope_metadata_json, source_document_id, "
                "source_locator_json, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    version_id,
                    project_id,
                    fact_key,
                    version,
                    field_code,
                    subject_key,
                    period_key,
                    json.dumps(value, ensure_ascii=False),
                    unit,
                    currency,
                    consolidation_scope,
                    source_priority,
                    json.dumps(scope_metadata or {}, ensure_ascii=False, sort_keys=True),
                    source_document_id,
                    json.dumps(source_locator or {}, ensure_ascii=False),
                    created_by,
                    ts,
                ),
            )
            self._mark_project_reports_stale(
                conn,
                project_id=project_id,
                reason="事实版本新增，报告事实快照需重新核验",
                changed_at=ts,
            )
        return self.get_fact_version(version_id) or {}

    def get_fact_version(self, fact_version_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT v.*, r.decision AS review_decision, r.comment AS review_comment, "
                "r.reviewed_by, r.reviewed_at FROM asset_review_fact_versions v "
                "LEFT JOIN asset_review_fact_reviews r ON r.id = ("
                "SELECT MAX(r2.id) FROM asset_review_fact_reviews r2 "
                "WHERE r2.fact_version_id = v.fact_version_id) "
                "WHERE v.fact_version_id = ?",
                (fact_version_id,),
            ).fetchone()
        return self._decode_fact(row)

    @staticmethod
    def _decode_fact(row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        result = dict(row)
        result["value"] = json.loads(result.pop("value_json"))
        result["source_locator"] = json.loads(result.pop("source_locator_json") or "{}")
        result["scope_metadata"] = _decode_json_value(
            result.pop("scope_metadata_json"), {}
        )
        result["status"] = result.pop("review_decision") or "pending"
        return result

    def list_current_facts(self, project_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT v.*, r.decision AS review_decision, r.comment AS review_comment, "
                "r.reviewed_by, r.reviewed_at FROM asset_review_fact_versions v "
                "LEFT JOIN asset_review_fact_reviews r ON r.id = ("
                "SELECT MAX(r2.id) FROM asset_review_fact_reviews r2 "
                "WHERE r2.fact_version_id = v.fact_version_id) "
                "WHERE v.project_id = ? AND v.version = ("
                "SELECT MAX(v2.version) FROM asset_review_fact_versions v2 "
                "WHERE v2.project_id = v.project_id AND v2.fact_key = v.fact_key) "
                "ORDER BY v.field_code, v.subject_key, v.period_key",
                (project_id,),
            ).fetchall()
        return [self._decode_fact(row) or {} for row in rows]

    def create_document(
        self,
        *,
        project_id: str,
        filename: str,
        media_type: str,
        byte_size: int,
        sha256: str,
        storage_key: str,
        created_by: int,
        document_id: str | None = None,
    ) -> dict[str, Any]:
        document_id = document_id or new_ulid()
        ts = now_ts()
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO asset_review_documents "
                "(document_id, project_id, filename, media_type, byte_size, sha256, "
                "storage_key, parse_status, parse_error, block_count, extracted_key, "
                "created_by, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', '', 0, NULL, ?, ?, ?)",
                (
                    document_id,
                    project_id,
                    filename,
                    media_type,
                    byte_size,
                    sha256,
                    storage_key,
                    created_by,
                    ts,
                    ts,
                ),
            )
        return self.get_document(document_id) or {}

    def get_document(self, document_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_documents WHERE document_id = ?",
                (document_id,),
            ).fetchone()
        return self._dict(row)

    def list_documents(self, project_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_documents WHERE project_id = ? "
                "ORDER BY created_at DESC, document_id",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def claim_document_parse(
        self,
        document_id: str,
        *,
        retry_parsed: bool = False,
        lease_seconds: int = _DOCUMENT_PARSE_CLAIM_LEASE_SECONDS,
    ) -> dict[str, str] | None:
        """Claim a document parse with a lease and fencing token."""
        if (
            not isinstance(lease_seconds, int)
            or isinstance(lease_seconds, bool)
            or not 60 <= lease_seconds <= 86400
        ):
            raise ValueError(
                "document parse lease must be between 60 and 86400 seconds"
            )
        now = now_ts()
        with self._db.transaction() as conn:
            select_sql = (
                "SELECT parse_status, parse_claim_token, parse_claimed_at "
                "FROM asset_review_documents WHERE document_id = ?"
            )
            if self._db.dialect == "postgresql":
                select_sql += " FOR UPDATE"
            row = conn.execute(select_sql, (document_id,)).fetchone()
            if row is None:
                return None
            status = str(row["parse_status"] or "pending")
            if status == "parsed" and not retry_parsed:
                return {"state": "parsed"}
            if status not in {"pending", "failed", "parsed"}:
                raise ValueError(f"unsupported document parse state: {status}")

            current_token = row["parse_claim_token"]
            claimed_at = row["parse_claimed_at"]
            if current_token and claimed_at is not None:
                if now - int(claimed_at) < lease_seconds:
                    return {"state": "parsing"}

            token = new_ulid()
            conn.execute(
                "UPDATE asset_review_documents SET parse_claim_token = ?, "
                "parse_claimed_at = ?, updated_at = ? WHERE document_id = ?",
                (token, now, now, document_id),
            )
            return {"state": "claimed", "token": token}

    def update_document_parse(
        self,
        *,
        document_id: str,
        status: str,
        error: str = "",
        block_count: int = 0,
        extracted_key: str | None = None,
        claim_token: str | None = None,
    ) -> bool:
        with self._db.transaction() as conn:
            if claim_token is None:
                result = conn.execute(
                    "UPDATE asset_review_documents SET parse_status = ?, parse_error = ?, "
                    "block_count = ?, extracted_key = ?, updated_at = ? "
                    "WHERE document_id = ?",
                    (
                        status,
                        error,
                        block_count,
                        extracted_key,
                        now_ts(),
                        document_id,
                    ),
                )
            else:
                result = conn.execute(
                    "UPDATE asset_review_documents SET parse_status = ?, parse_error = ?, "
                    "block_count = ?, extracted_key = ?, parse_claim_token = NULL, "
                    "parse_claimed_at = NULL, updated_at = ? "
                    "WHERE document_id = ? AND parse_claim_token = ?",
                    (
                        status,
                        error,
                        block_count,
                        extracted_key,
                        now_ts(),
                        document_id,
                        claim_token,
                    ),
                )
            return result.rowcount == 1

    def delete_document(self, document_id: str) -> dict[str, Any] | None:
        with self._db.transaction() as conn:
            select_sql = "SELECT * FROM asset_review_documents WHERE document_id = ?"
            if self._db.dialect == "postgresql":
                select_sql += " FOR UPDATE"
            row = conn.execute(select_sql, (document_id,)).fetchone()
            if row is None:
                return None
            payload = dict(row)
            claim_token = payload.get("parse_claim_token")
            claimed_at = payload.get("parse_claimed_at")
            if (
                claim_token
                and claimed_at is not None
                and now_ts() - int(claimed_at)
                < _DOCUMENT_PARSE_CLAIM_LEASE_SECONDS
            ):
                raise ValueError("document parsing is currently in progress")
            referenced = conn.execute(
                "SELECT 1 FROM asset_review_fact_versions WHERE source_document_id = ? LIMIT 1",
                (document_id,),
            ).fetchone()
            if referenced is not None:
                raise ValueError("document is referenced by project facts")
            template_reference = conn.execute(
                "SELECT 1 FROM asset_review_report_templates WHERE source_document_id = ? LIMIT 1",
                (document_id,),
            ).fetchone()
            if template_reference is not None:
                raise ValueError("document is referenced by a report template")
            conn.execute(
                "DELETE FROM asset_review_documents WHERE document_id = ?",
                (document_id,),
            )
        return payload

    def review_fact(
        self,
        *,
        fact_version_id: str,
        decision: str,
        comment: str,
        reviewed_by: int,
    ) -> dict[str, Any] | None:
        ts = now_ts()
        with self._db.transaction() as conn:
            fact_sql = (
                "SELECT project_id, fact_key, version FROM asset_review_fact_versions "
                "WHERE fact_version_id = ?"
            )
            if self._db.dialect == "postgresql":
                fact_sql += " FOR UPDATE"
            fact = conn.execute(fact_sql, (fact_version_id,)).fetchone()
            if fact is None:
                return None

            latest_sql = (
                "SELECT version FROM asset_review_fact_versions "
                "WHERE project_id = ? AND fact_key = ? "
                "ORDER BY version DESC LIMIT 1"
            )
            if self._db.dialect == "postgresql":
                latest_sql += " FOR UPDATE"
            latest = conn.execute(latest_sql, (fact["project_id"], fact["fact_key"])).fetchone()
            if latest is None or int(fact["version"]) != int(latest["version"]):
                raise ValueError("only the current fact version can be reviewed")

            conn.execute(
                "INSERT INTO asset_review_fact_reviews "
                "(review_id, fact_version_id, decision, comment, reviewed_by, reviewed_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (new_ulid(), fact_version_id, decision, comment, reviewed_by, ts),
            )
            self._mark_project_reports_stale(
                conn,
                project_id=str(fact["project_id"]),
                reason="事实确认状态变更，报告事实快照需重新核验",
                changed_at=ts,
            )
        return self.get_fact_version(fact_version_id)

    def create_report_template(
        self,
        *,
        project_id: str,
        source_document_id: str,
        template_code: str,
        name: str,
        business_type: str,
        report_type: str,
        source_sha256: str,
        structure: dict[str, Any],
        variables: list[dict[str, Any]],
        created_by: int,
    ) -> dict[str, Any]:
        template_id = new_ulid()
        ts = now_ts()
        with self._db.transaction() as conn:
            project_sql = (
                "SELECT owner_user_id, project_type FROM asset_review_projects WHERE project_id = ?"
            )
            if self._db.dialect == "postgresql":
                project_sql += " FOR UPDATE"
            project = conn.execute(project_sql, (project_id,)).fetchone()
            if project is None:
                raise ValueError("project not found")
            document = conn.execute(
                "SELECT project_id, filename, sha256 FROM asset_review_documents WHERE document_id = ?",
                (source_document_id,),
            ).fetchone()
            if document is None or str(document["project_id"]) != project_id:
                raise ValueError("template source document must belong to the same project")
            if not str(document["filename"]).casefold().endswith(".docx"):
                raise ValueError("report template source must be a DOCX document")
            if str(document["sha256"]) != source_sha256:
                raise ValueError("template source document integrity metadata mismatch")
            if business_type != str(project["project_type"]):
                raise ValueError("template business type must match the project type")
            version_row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS current_version "
                "FROM asset_review_report_templates WHERE project_id = ? AND template_code = ?",
                (project_id, template_code),
            ).fetchone()
            version = int(version_row["current_version"]) + 1
            conn.execute(
                "INSERT INTO asset_review_report_templates "
                "(template_id, project_id, source_document_id, template_code, name, "
                "business_type, report_type, version, source_sha256, structure_json, "
                "status, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)",
                (
                    template_id,
                    project_id,
                    source_document_id,
                    template_code,
                    name,
                    business_type,
                    report_type,
                    version,
                    source_sha256,
                    json.dumps(structure, ensure_ascii=False),
                    created_by,
                    ts,
                ),
            )
            for variable in variables:
                conn.execute(
                    "INSERT INTO asset_review_template_variables "
                    "(variable_id, template_id, variable_name, occurrence_count, locations_json) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        new_ulid(),
                        template_id,
                        variable["name"],
                        int(variable.get("occurrence_count") or 1),
                        json.dumps(variable.get("locations") or [], ensure_ascii=False),
                    ),
                )
            conn.execute(
                "INSERT INTO asset_review_template_events "
                "(event_id, template_id, event_type, payload_json, actor_user_id, created_at) "
                "VALUES (?, ?, 'created', ?, ?, ?)",
                (
                    new_ulid(),
                    template_id,
                    json.dumps(
                        {
                            "source_document_id": source_document_id,
                            "variable_count": len(variables),
                        },
                        ensure_ascii=False,
                    ),
                    created_by,
                    ts,
                ),
            )
        return self.get_report_template(template_id) or {}

    def list_report_templates(self, project_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT t.*, "
                "(SELECT COUNT(*) FROM asset_review_template_variables v WHERE v.template_id = t.template_id) AS variable_count, "
                "(SELECT COUNT(*) FROM asset_review_template_variables v WHERE v.template_id = t.template_id AND v.mapping_status = 'pending') AS pending_count "
                "FROM asset_review_report_templates t WHERE t.project_id = ? "
                "ORDER BY t.template_code, t.version DESC",
                (project_id,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["structure"] = json.loads(item.pop("structure_json") or "{}")
            result.append(item)
        return result

    def get_report_template(self, template_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT t.*, "
                "(SELECT COUNT(*) FROM asset_review_template_variables v WHERE v.template_id = t.template_id) AS variable_count, "
                "(SELECT COUNT(*) FROM asset_review_template_variables v WHERE v.template_id = t.template_id AND v.mapping_status = 'pending') AS pending_count "
                "FROM asset_review_report_templates t WHERE t.template_id = ?",
                (template_id,),
            ).fetchone()
            variables = conn.execute(
                "SELECT * FROM asset_review_template_variables WHERE template_id = ? ORDER BY variable_name",
                (template_id,),
            ).fetchall()
        if row is None:
            return None
        result = dict(row)
        result["structure"] = json.loads(result.pop("structure_json") or "{}")
        result["variables"] = []
        for variable in variables:
            item = dict(variable)
            item["locations"] = json.loads(item.pop("locations_json") or "[]")
            result["variables"].append(item)
        return result

    def list_report_template_events(self, template_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_template_events "
                "WHERE template_id = ? ORDER BY id DESC LIMIT 500",
                (template_id,),
            ).fetchall()
        events = []
        for row in rows:
            event = dict(row)
            event["payload"] = _decode_json_value(event.pop("payload_json"), {})
            events.append(event)
        return events

    def _has_confirmed_dictionary_field(
        self,
        conn: Any,
        owner_user_id: int,
        field_code: str,
        package_id: str | None = None,
    ) -> bool:
        sql = (
            "SELECT package_id FROM asset_review_standard_packages "
            "WHERE owner_user_id = ? AND status = 'active'"
        )
        params: tuple[Any, ...] = (owner_user_id,)
        if package_id is not None:
            sql += " AND package_id = ?"
            params = (owner_user_id, package_id)
        packages = conn.execute(sql, params).fetchall()
        for package in packages:
            row = conn.execute(
                "SELECT 1 FROM asset_review_standard_items "
                "WHERE package_id = ? AND sheet_role = 'dictionary' "
                "AND review_state = 'confirmed' AND canonical_field_code = ? LIMIT 1",
                (package["package_id"], field_code),
            ).fetchone()
            if row is not None:
                return True
        return False

    def map_report_template_variable(
        self,
        *,
        template_id: str,
        variable_name: str,
        mapping_status: str,
        field_code: str | None,
        comment: str,
        reviewed_by: int,
    ) -> dict[str, Any] | None:
        if mapping_status not in {"mapped", "ignored"}:
            raise ValueError("mapping status must be mapped or ignored")
        normalized_field_code = str(field_code or "").strip()
        if mapping_status == "mapped" and not normalized_field_code:
            raise ValueError("mapped variables require a field code")
        ts = now_ts()
        with self._db.transaction() as conn:
            template_sql = (
                "SELECT t.status, t.project_id, t.template_code, p.owner_user_id "
                "FROM asset_review_report_templates t "
                "JOIN asset_review_projects p ON p.project_id = t.project_id "
                "WHERE t.template_id = ?"
            )
            if self._db.dialect == "postgresql":
                template_sql += " FOR UPDATE OF t"
            template = conn.execute(template_sql, (template_id,)).fetchone()
            if template is None:
                return None
            if template["status"] != "draft":
                raise ValueError("only draft templates can change variable mappings")
            if self._db.dialect == "postgresql":
                conn.execute(
                    "SELECT id FROM users WHERE id = ? FOR UPDATE",
                    (template["owner_user_id"],),
                ).fetchone()
            variable = conn.execute(
                "SELECT variable_id, mapping_status, field_code "
                "FROM asset_review_template_variables WHERE template_id = ? AND variable_name = ?",
                (template_id, variable_name),
            ).fetchone()
            if variable is None:
                return None
            if mapping_status == "mapped" and not self._has_confirmed_dictionary_field(
                conn, int(template["owner_user_id"]), normalized_field_code
            ):
                raise ValueError(
                    "field code must exist in the active professionally confirmed dictionary"
                )
            previous = str(variable["mapping_status"])
            conn.execute(
                "UPDATE asset_review_template_variables SET mapping_status = ?, field_code = ?, "
                "mapping_comment = ?, reviewed_by = ?, reviewed_at = ? WHERE variable_id = ?",
                (
                    mapping_status,
                    normalized_field_code if mapping_status == "mapped" else None,
                    comment,
                    reviewed_by,
                    ts,
                    variable["variable_id"],
                ),
            )
            conn.execute(
                "UPDATE asset_review_reports SET is_stale = TRUE, "
                "stale_reason = '报告模板字段映射发生变化，报告快照需重新核验', "
                "stale_at = ? WHERE template_id = ? AND workflow_status IN "
                "('drafting', 'rectification', 'submitted', 'in_review', 'approved')",
                (ts, template_id),
            )
            conn.execute(
                "INSERT INTO asset_review_template_events "
                "(event_id, template_id, variable_id, event_type, payload_json, actor_user_id, created_at) "
                "VALUES (?, ?, ?, 'variable_mapping_reviewed', ?, ?, ?)",
                (
                    new_ulid(),
                    template_id,
                    variable["variable_id"],
                    json.dumps(
                        {
                            "from_status": previous,
                            "to_status": mapping_status,
                            "field_code": normalized_field_code
                            if mapping_status == "mapped"
                            else None,
                            "comment": comment,
                        },
                        ensure_ascii=False,
                    ),
                    reviewed_by,
                    ts,
                ),
            )
        template = self.get_report_template(template_id)
        if template is None:
            return None
        return next(
            (item for item in template["variables"] if item["variable_name"] == variable_name), None
        )

    def publish_report_template(
        self, *, template_id: str, published_by: int
    ) -> dict[str, Any] | None:
        ts = now_ts()
        with self._db.transaction() as conn:
            template_sql = (
                "SELECT t.status, t.project_id, t.template_code, p.owner_user_id "
                "FROM asset_review_report_templates t "
                "JOIN asset_review_projects p ON p.project_id = t.project_id "
                "WHERE t.template_id = ?"
            )
            if self._db.dialect == "postgresql":
                template_sql += " FOR UPDATE OF t"
            template = conn.execute(template_sql, (template_id,)).fetchone()
            if template is None:
                return None
            if template["status"] != "draft":
                raise ValueError("only draft templates can be published")
            if self._db.dialect == "postgresql":
                conn.execute(
                    "SELECT id FROM users WHERE id = ? FOR UPDATE",
                    (template["owner_user_id"],),
                ).fetchone()
            variables = conn.execute(
                "SELECT mapping_status, field_code FROM asset_review_template_variables WHERE template_id = ?",
                (template_id,),
            ).fetchall()
            pending = [row for row in variables if row["mapping_status"] == "pending"]
            if pending:
                raise ValueError("all template variables must be mapped or explicitly ignored")
            active_package = conn.execute(
                "SELECT package_id FROM asset_review_standard_packages "
                "WHERE owner_user_id = ? AND status = 'active' LIMIT 1",
                (template["owner_user_id"],),
            ).fetchone()
            if active_package is None:
                raise ValueError(
                    "an active institution standard package is required to publish a template"
                )
            active_package_id = str(active_package["package_id"])
            for variable in variables:
                if variable[
                    "mapping_status"
                ] == "mapped" and not self._has_confirmed_dictionary_field(
                    conn,
                    int(template["owner_user_id"]),
                    str(variable["field_code"] or ""),
                    active_package_id,
                ):
                    raise ValueError(
                        "mapped field code is no longer in the active confirmed dictionary"
                    )
            previous_versions = conn.execute(
                "SELECT template_id FROM asset_review_report_templates "
                "WHERE project_id = ? AND template_code = ? AND status = 'published'",
                (template["project_id"], template["template_code"]),
            ).fetchall()
            for previous in previous_versions:
                previous_id = str(previous["template_id"])
                conn.execute(
                    "UPDATE asset_review_report_templates SET status = 'retired' WHERE template_id = ?",
                    (previous_id,),
                )
                conn.execute(
                    "INSERT INTO asset_review_template_events "
                    "(event_id, template_id, event_type, payload_json, actor_user_id, created_at) "
                    "VALUES (?, ?, 'retired_by_new_version', ?, ?, ?)",
                    (
                        new_ulid(),
                        previous_id,
                        json.dumps({"replaced_by": template_id}, ensure_ascii=False),
                        published_by,
                        ts,
                    ),
                )
            conn.execute(
                "UPDATE asset_review_report_templates SET status = 'published', "
                "standard_package_id = ?, published_by = ?, published_at = ? WHERE template_id = ?",
                (active_package_id, published_by, ts, template_id),
            )
            conn.execute(
                "INSERT INTO asset_review_template_events "
                "(event_id, template_id, event_type, payload_json, actor_user_id, created_at) "
                "VALUES (?, ?, 'published', '{}', ?, ?)",
                (new_ulid(), template_id, published_by, ts),
            )
        return self.get_report_template(template_id)

    def create_standard_package(
        self,
        *,
        package_id: str,
        owner_user_id: int,
        name: str,
        source_filename: str,
        source_sha256: str,
        source_storage_key: str,
        summary: dict[str, Any],
        items: list[dict[str, Any]],
        created_by: int,
        import_fingerprint: str = "",
    ) -> dict[str, Any]:
        if import_fingerprint:
            existing = self.get_standard_package_by_fingerprint(
                owner_user_id=owner_user_id, import_fingerprint=import_fingerprint
            )
            if existing is not None:
                return existing
        ts = now_ts()
        try:
            with self._db.transaction() as conn:
                if self._db.dialect == "postgresql":
                    conn.execute(
                        "SELECT id FROM users WHERE id = ? FOR UPDATE",
                        (owner_user_id,),
                    ).fetchone()
                version_row = conn.execute(
                    "SELECT COALESCE(MAX(version_number), 0) + 1 AS next_version "
                    "FROM asset_review_standard_packages WHERE owner_user_id = ?",
                    (owner_user_id,),
                ).fetchone()
                version_number = int(version_row["next_version"])
                conn.execute(
                    "INSERT INTO asset_review_standard_packages "
                    "(package_id, owner_user_id, name, source_filename, source_sha256, "
                    "source_storage_key, status, summary_json, created_by, created_at, "
                    "import_fingerprint, version_number) "
                    "VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?)",
                    (
                        package_id,
                        owner_user_id,
                        name,
                        source_filename,
                        source_sha256,
                        source_storage_key,
                        json.dumps(summary, ensure_ascii=False),
                        created_by,
                        ts,
                        import_fingerprint,
                        version_number,
                    ),
                )
                self._insert_standard_package_event(
                    conn,
                    package_id=package_id,
                    event_type="imported",
                    from_status=None,
                    to_status="draft",
                    payload={"source_filename": source_filename, "source_sha256": source_sha256},
                    actor_user_id=created_by,
                    created_at=ts,
                )
                for item in items:
                    conn.execute(
                        "INSERT INTO asset_review_standard_items "
                        "(item_id, package_id, sheet_name, sheet_role, canonical_field_code, "
                        "row_number, item_key, payload_json, responsibility_json, source_status, "
                        "review_state, technical_state, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
                        (
                            new_ulid(),
                            package_id,
                            item["sheet_name"],
                            item.get("sheet_role") or "",
                            item.get("canonical_field_code") or "",
                            item["row_number"],
                            item["item_key"],
                            json.dumps(item["payload"], ensure_ascii=False),
                            json.dumps(item.get("responsibility") or [], ensure_ascii=False),
                            item.get("source_status", ""),
                            (
                                "pending"
                                if item.get("sheet_role") in {"cel_rule", "calculation_rule"}
                                else "not_applicable"
                            ),
                            ts,
                        ),
                    )
        except Exception:
            if import_fingerprint:
                existing = self.get_standard_package_by_fingerprint(
                    owner_user_id=owner_user_id, import_fingerprint=import_fingerprint
                )
                if existing is not None:
                    return existing
            raise
        return self.get_standard_package(package_id) or {}

    def get_standard_package_by_fingerprint(
        self, *, owner_user_id: int, import_fingerprint: str
    ) -> dict[str, Any] | None:
        if not import_fingerprint:
            return None
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT package_id FROM asset_review_standard_packages "
                "WHERE owner_user_id = ? AND import_fingerprint = ?",
                (owner_user_id, import_fingerprint),
            ).fetchone()
        return self.get_standard_package(str(row["package_id"])) if row else None

    @staticmethod
    def _insert_standard_package_event(
        conn: Any,
        *,
        package_id: str,
        event_type: str,
        from_status: str | None,
        to_status: str,
        payload: dict[str, Any],
        actor_user_id: int,
        created_at: int,
    ) -> None:
        conn.execute(
            "INSERT INTO asset_review_standard_package_events "
            "(event_id, package_id, event_type, from_status, to_status, payload_json, "
            "actor_user_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                new_ulid(),
                package_id,
                event_type,
                from_status or "",
                to_status,
                json.dumps(payload, ensure_ascii=False),
                actor_user_id,
                created_at,
            ),
        )

    def list_standard_package_events(self, package_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_standard_package_events "
                "WHERE package_id = ? ORDER BY id DESC",
                (package_id,),
            ).fetchall()
        events = []
        for row in rows:
            event = dict(row)
            event["payload"] = _decode_json_value(event.pop("payload_json"), {})
            events.append(event)
        return events

    def list_standard_packages(
        self, *, user_id: int, is_admin: bool = False
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT p.*, "
            "(SELECT COUNT(*) FROM asset_review_standard_items i "
            "WHERE i.package_id = p.package_id) AS item_count, "
            "(SELECT COUNT(*) FROM asset_review_standard_items i "
            "WHERE i.package_id = p.package_id AND i.review_state = 'confirmed') "
            "AS confirmed_count, "
            "(SELECT COUNT(*) FROM asset_review_standard_items i "
            "WHERE i.package_id = p.package_id AND i.sheet_role = 'dictionary' "
            "AND i.review_state = 'confirmed') AS confirmed_dictionary_count, "
            "(SELECT COUNT(*) FROM asset_review_standard_items i "
            "WHERE i.package_id = p.package_id AND i.review_state = 'pending') "
            "AS pending_count, "
            "(SELECT COUNT(*) FROM asset_review_standard_items i "
            "WHERE i.package_id = p.package_id AND i.review_state = 'rejected') "
            "AS rejected_count, "
            "(SELECT COUNT(*) FROM asset_review_standard_items i "
            "WHERE i.package_id = p.package_id AND i.technical_state = 'pending') "
            "AS technical_pending_count, "
            "(SELECT COUNT(*) FROM asset_review_standard_items i "
            "WHERE i.package_id = p.package_id AND i.technical_state = 'failed') "
            "AS technical_failed_count, "
            "(SELECT COUNT(*) FROM asset_review_standard_items i "
            "WHERE i.package_id = p.package_id AND i.technical_state = 'passed') "
            "AS technical_passed_count "
            "FROM asset_review_standard_packages p"
        )
        params: tuple[Any, ...] = ()
        if not is_admin:
            sql += " WHERE p.owner_user_id = ?"
            params = (user_id,)
        sql += " ORDER BY p.created_at DESC, p.package_id"
        with self._db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["summary"] = json.loads(item.pop("summary_json") or "{}")
            result.append(item)
        return result

    def list_standard_packages_page(
        self,
        *,
        user_id: int,
        is_admin: bool = False,
        limit: int = 100,
        offset: int = 0,
        status: str | None = None,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("invalid standard package pagination")
        if status is not None and status not in {"draft", "active", "archived"}:
            raise ValueError("invalid standard package status filter")
        clauses: list[str] = []
        params_list: list[Any] = []
        if not is_admin:
            clauses.append("owner_user_id = ?")
            params_list.append(user_id)
        if status is not None:
            clauses.append("status = ?")
            params_list.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params = tuple(params_list)
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT package_id FROM asset_review_standard_packages"
                + where
                + " ORDER BY created_at DESC, package_id LIMIT ? OFFSET ?",
                (*params, limit + 1, offset),
            ).fetchall()
            total_row = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_standard_packages" + where,
                params,
            ).fetchone()
        items = [
            package
            for row in rows[:limit]
            if (package := self.get_standard_package(str(row["package_id"]))) is not None
        ]
        return {
            "items": items,
            "total": int(total_row["total"] if total_row is not None else 0),
            "has_more": len(rows) > limit,
            "limit": limit,
            "offset": offset,
        }

    def get_standard_package(self, package_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT p.*, "
                "(SELECT COUNT(*) FROM asset_review_standard_items i "
                "WHERE i.package_id = p.package_id) AS item_count, "
                "(SELECT COUNT(*) FROM asset_review_standard_items i "
                "WHERE i.package_id = p.package_id AND i.review_state = 'confirmed') "
                "AS confirmed_count, "
                "(SELECT COUNT(*) FROM asset_review_standard_items i "
                "WHERE i.package_id = p.package_id AND i.sheet_role = 'dictionary' "
                "AND i.review_state = 'confirmed') AS confirmed_dictionary_count, "
                "(SELECT COUNT(*) FROM asset_review_standard_items i "
                "WHERE i.package_id = p.package_id AND i.review_state = 'pending') "
                "AS pending_count, "
                "(SELECT COUNT(*) FROM asset_review_standard_items i "
                "WHERE i.package_id = p.package_id AND i.review_state = 'rejected') "
                "AS rejected_count, "
                "(SELECT COUNT(*) FROM asset_review_standard_items i "
                "WHERE i.package_id = p.package_id AND i.technical_state = 'pending') "
                "AS technical_pending_count, "
                "(SELECT COUNT(*) FROM asset_review_standard_items i "
                "WHERE i.package_id = p.package_id AND i.technical_state = 'failed') "
                "AS technical_failed_count, "
                "(SELECT COUNT(*) FROM asset_review_standard_items i "
                "WHERE i.package_id = p.package_id AND i.technical_state = 'passed') "
                "AS technical_passed_count "
                "FROM asset_review_standard_packages p WHERE p.package_id = ?",
                (package_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["summary"] = json.loads(result.pop("summary_json") or "{}")
        return result

    def list_standard_package_items(
        self,
        package_id: str,
        *,
        sheet_name: str | None = None,
        sheet_role: str | None = None,
        limit: int = 5000,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM asset_review_standard_items WHERE package_id = ?"
        params: list[Any] = [package_id]
        if sheet_name:
            sql += " AND sheet_name = ?"
            params.append(sheet_name)
        if sheet_role:
            sql += " AND sheet_role = ?"
            params.append(sheet_role)
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("invalid standard package item pagination")
        sql += " ORDER BY sheet_name, row_number LIMIT ? OFFSET ?"
        params.extend((limit, offset))
        with self._db.connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item.pop("payload_json") or "{}")
            item["responsibility"] = json.loads(item.pop("responsibility_json") or "[]")
            result.append(item)
        return result

    def count_standard_package_items(
        self, package_id: str, *, sheet_name: str | None = None, sheet_role: str | None = None
    ) -> int:
        where = ["package_id = ?"]
        params: list[Any] = [package_id]
        if sheet_name:
            where.append("sheet_name = ?")
            params.append(sheet_name)
        if sheet_role:
            where.append("sheet_role = ?")
            params.append(sheet_role)
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_standard_items WHERE "
                + " AND ".join(where),
                tuple(params),
            ).fetchone()
        return int(row["total"] if row is not None else 0)

    def list_executable_standard_rules(
        self, package_id: str, *, limit: int = 500, offset: int = 0
    ) -> list[dict[str, Any]]:
        """Return only active-package rules that have passed technical validation."""
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("invalid executable standard rule pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT i.* FROM asset_review_standard_items i "
                "JOIN asset_review_standard_packages p ON p.package_id = i.package_id "
                "WHERE i.package_id = ? AND p.status = 'active' "
                "AND i.sheet_role IN ('cel_rule', 'calculation_rule') "
                "AND i.technical_state = 'passed' "
                "ORDER BY i.sheet_role, i.row_number LIMIT ? OFFSET ?",
                (package_id, limit, offset),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["payload"] = _decode_json_value(item.pop("payload_json"), {})
            item["responsibility"] = _decode_json_value(
                item.pop("responsibility_json"), []
            )
            result.append(item)
        return result

    def list_project_executable_standard_rules(
        self, project_id: str, *, limit: int = 500, offset: int = 0
    ) -> list[dict[str, Any]]:
        """Resolve a project's pinned standard version and return only tested rules."""
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("invalid project executable rule pagination")
        binding = self.get_current_project_standard_package_binding(project_id)
        if binding is None:
            return []
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT i.* FROM asset_review_standard_items i "
                "WHERE i.package_id = ? "
                "AND i.sheet_role IN ('cel_rule', 'calculation_rule') "
                "AND i.technical_state = 'passed' "
                "ORDER BY i.sheet_role, i.row_number LIMIT ? OFFSET ?",
                (binding["package_id"], limit, offset),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["payload"] = _decode_json_value(item.pop("payload_json"), {})
            item["responsibility"] = _decode_json_value(
                item.pop("responsibility_json"), []
            )
            item["project_id"] = project_id
            item["package_id"] = binding["package_id"]
            item["package_version_number"] = binding["package_version_number"]
            result.append(item)
        return result

    def compare_standard_packages(
        self, base_package_id: str, target_package_id: str, *, sample_limit: int = 200
    ) -> dict[str, Any]:
        if not 1 <= sample_limit <= 500:
            raise ValueError("invalid standard package comparison sample limit")

        def load(package_id: str) -> dict[tuple[str, str], dict[str, Any]]:
            with self._db.connect() as conn:
                rows = conn.execute(
                    "SELECT sheet_role, item_key, canonical_field_code, payload_json, "
                    "source_status, row_number, sheet_name "
                    "FROM asset_review_standard_items WHERE package_id = ? "
                    "ORDER BY sheet_role, item_key, row_number",
                    (package_id,),
                ).fetchall()
            result: dict[tuple[str, str], dict[str, Any]] = {}
            for row in rows:
                key = (str(row["sheet_role"] or ""), str(row["item_key"]))
                result[key] = {
                    "sheet_role": key[0],
                    "item_key": key[1],
                    "canonical_field_code": str(row["canonical_field_code"] or ""),
                    "payload": _decode_json_value(row["payload_json"], {}),
                    "source_status": str(row["source_status"] or ""),
                    "row_number": int(row["row_number"]),
                    "sheet_name": str(row["sheet_name"]),
                }
            return result

        base = load(base_package_id)
        target = load(target_package_id)
        added_keys = target.keys() - base.keys()
        removed_keys = base.keys() - target.keys()
        shared_keys = base.keys() & target.keys()
        added = [target[key] for key in sorted(added_keys)]
        removed = [base[key] for key in sorted(removed_keys)]
        changed = []
        unchanged_count = 0
        for key in sorted(shared_keys):
            before = base[key]
            after = target[key]
            comparable_before = (
                before["canonical_field_code"],
                before["payload"],
                before["source_status"],
            )
            comparable_after = (
                after["canonical_field_code"],
                after["payload"],
                after["source_status"],
            )
            if comparable_before == comparable_after:
                unchanged_count += 1
            else:
                changed.append({"before": before, "after": after})
        return {
            "base_package_id": base_package_id,
            "target_package_id": target_package_id,
            "base_item_count": len(base),
            "target_item_count": len(target),
            "added_count": len(added),
            "removed_count": len(removed),
            "changed_count": len(changed),
            "unchanged_count": unchanged_count,
            "added": added[:sample_limit],
            "removed": removed[:sample_limit],
            "changed": changed[:sample_limit],
            "truncated": (
                len(added) > sample_limit
                or len(removed) > sample_limit
                or len(changed) > sample_limit
            ),
        }

    def get_standard_item(self, item_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_standard_items WHERE item_id = ?",
                (item_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["payload"] = json.loads(result.pop("payload_json") or "{}")
        result["responsibility"] = json.loads(result.pop("responsibility_json") or "[]")
        return result

    def list_standard_item_events(self, item_id: str) -> list[dict[str, Any]]:
        """Return append-only review decisions for one standard item."""
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_standard_events "
                "WHERE item_id = ? ORDER BY created_at, id",
                (item_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def review_standard_item(
        self,
        *,
        item_id: str,
        decision: str,
        comment: str,
        reviewed_by: int,
    ) -> dict[str, Any] | None:
        if decision not in {"confirmed", "rejected"}:
            raise ValueError("review decision must be confirmed or rejected")
        if decision == "rejected" and not comment.strip():
            raise ValueError("a rejection comment is required")
        ts = now_ts()
        with self._db.transaction() as conn:
            sql = (
                "SELECT i.review_state, p.status AS package_status "
                "FROM asset_review_standard_items i "
                "JOIN asset_review_standard_packages p ON p.package_id = i.package_id "
                "WHERE i.item_id = ?"
            )
            if self._db.dialect == "postgresql":
                sql += " FOR UPDATE"
            row = conn.execute(sql, (item_id,)).fetchone()
            if row is None:
                return None
            if row["package_status"] != "draft":
                raise ValueError("only draft standard packages can be reviewed")
            previous = str(row["review_state"])
            conn.execute(
                "UPDATE asset_review_standard_items SET review_state = ?, review_comment = ?, "
                "reviewed_by = ?, reviewed_at = ? WHERE item_id = ?",
                (decision, comment, reviewed_by, ts, item_id),
            )
            conn.execute(
                "INSERT INTO asset_review_standard_events "
                "(event_id, item_id, from_state, to_state, comment, actor_user_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (new_ulid(), item_id, previous, decision, comment, reviewed_by, ts),
            )
        return self.get_standard_item(item_id)

    def review_standard_items(
        self,
        *,
        package_id: str,
        item_ids: list[str],
        decision: str,
        comment: str,
        reviewed_by: int,
    ) -> list[dict[str, Any]]:
        if decision not in {"confirmed", "rejected"}:
            raise ValueError("review decision must be confirmed or rejected")
        if decision == "rejected" and not comment.strip():
            raise ValueError("a rejection comment is required")
        normalized_ids = [str(item_id).strip() for item_id in item_ids]
        if not normalized_ids or len(normalized_ids) > 200:
            raise ValueError("batch review must include between 1 and 200 item IDs")
        if any(not item_id for item_id in normalized_ids):
            raise ValueError("batch review item IDs must be non-empty")
        if len(set(normalized_ids)) != len(normalized_ids):
            raise ValueError("batch review item IDs must be unique")
        placeholders = ", ".join("?" for _ in normalized_ids)
        ts = now_ts()
        with self._db.transaction() as conn:
            package_sql = (
                "SELECT status FROM asset_review_standard_packages WHERE package_id = ?"
            )
            if self._db.dialect == "postgresql":
                package_sql += " FOR UPDATE"
            package = conn.execute(package_sql, (package_id,)).fetchone()
            if package is None:
                raise LookupError("standard package not found")
            if package["status"] != "draft":
                raise ValueError("only draft standard packages can be reviewed")
            item_sql = (
                "SELECT item_id, review_state FROM asset_review_standard_items "
                f"WHERE package_id = ? AND item_id IN ({placeholders})"
            )
            if self._db.dialect == "postgresql":
                item_sql += " FOR UPDATE"
            rows = conn.execute(item_sql, (package_id, *normalized_ids)).fetchall()
            if len(rows) != len(normalized_ids):
                raise LookupError("one or more standard items were not found in this package")
            for row in rows:
                previous = str(row["review_state"])
                if previous == decision:
                    continue
                conn.execute(
                    "UPDATE asset_review_standard_items SET review_state = ?, "
                    "review_comment = ?, reviewed_by = ?, reviewed_at = ? WHERE item_id = ?",
                    (decision, comment, reviewed_by, ts, row["item_id"]),
                )
                conn.execute(
                    "INSERT INTO asset_review_standard_events "
                    "(event_id, item_id, from_state, to_state, comment, actor_user_id, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        new_ulid(),
                        row["item_id"],
                        previous,
                        decision,
                        comment,
                        reviewed_by,
                        ts,
                    ),
                )
        return [
            item
            for item_id in normalized_ids
            if (item := self.get_standard_item(item_id)) is not None
        ]

    def activate_standard_package(
        self, package_id: str, *, activated_by: int
    ) -> dict[str, Any] | None:
        ts = now_ts()
        with self._db.transaction() as conn:
            package_sql = (
                "SELECT owner_user_id, status, summary_json "
                "FROM asset_review_standard_packages WHERE package_id = ?"
            )
            if self._db.dialect == "postgresql":
                package_sql += " FOR UPDATE"
            package = conn.execute(package_sql, (package_id,)).fetchone()
            if package is None:
                return None
            try:
                package_summary = json.loads(package["summary_json"] or "{}")
            except (TypeError, ValueError) as exc:
                raise ValueError("standard package configuration metadata is invalid") from exc
            if not isinstance(package_summary, dict):
                raise ValueError("standard package configuration metadata is invalid")
            try:
                blocking_error_count = int(package_summary.get("blocking_error_count", 0))
            except (TypeError, ValueError) as exc:
                raise ValueError("standard package import diagnostics are invalid") from exc
            if blocking_error_count < 0:
                raise ValueError("standard package import diagnostics are invalid")
            if blocking_error_count:
                raise ValueError(
                    "standard package has blocking import diagnostics; correct the workbook "
                    "and import a new package before activation"
                )
            snapshot_keys = {
                "profile_schema_version",
                "profile_snapshot",
                "profile_sha256",
            }
            present_snapshot_keys = snapshot_keys.intersection(package_summary)
            if present_snapshot_keys and (
                present_snapshot_keys != snapshot_keys
                or not verify_configuration_snapshot(
                    {
                        "schema_version": package_summary.get("profile_schema_version"),
                        "configuration": package_summary.get("profile_snapshot"),
                        "sha256": package_summary.get("profile_sha256"),
                    }
                )
            ):
                raise ValueError("standard package import profile snapshot is invalid")
            if self._db.dialect == "postgresql":
                # Serialize activations across different packages owned by the
                # same institution; locking only the target package permits two
                # concurrent activations to leave two active packages.
                conn.execute(
                    "SELECT id FROM users WHERE id = ? FOR UPDATE",
                    (package["owner_user_id"],),
                ).fetchone()
            if package["status"] != "draft":
                raise ValueError("only draft standard packages can be activated")
            review_counts = conn.execute(
                "SELECT review_state, COUNT(*) AS total "
                "FROM asset_review_standard_items WHERE package_id = ? "
                "GROUP BY review_state",
                (package_id,),
            ).fetchall()
            counts = {str(row["review_state"]): int(row["total"]) for row in review_counts}
            if counts.get("pending", 0):
                raise ValueError(
                    f"all standard items must be reviewed before activation; "
                    f"{counts['pending']} item(s) are still pending"
                )
            if counts.get("rejected", 0):
                raise ValueError(
                    f"rejected standard items must be corrected and re-imported; "
                    f"{counts['rejected']} item(s) remain rejected"
                )
            dictionary_rows = conn.execute(
                "SELECT canonical_field_code FROM asset_review_standard_items "
                "WHERE package_id = ? AND sheet_role = 'dictionary' "
                "AND review_state = 'confirmed' ORDER BY row_number",
                (package_id,),
            ).fetchall()
            if not dictionary_rows:
                raise ValueError("at least one dictionary field must be professionally confirmed")
            seen_field_codes: set[str] = set()
            for row in dictionary_rows:
                field_code = str(row["canonical_field_code"] or "").strip()
                if not field_code:
                    raise ValueError(
                        "every confirmed dictionary row must have a canonical field code"
                    )
                normalized_code = field_code.casefold()
                if normalized_code in seen_field_codes:
                    raise ValueError("confirmed dictionary field codes must be unique")
                seen_field_codes.add(normalized_code)
            previous_packages = conn.execute(
                "SELECT package_id FROM asset_review_standard_packages "
                "WHERE owner_user_id = ? AND status = 'active'",
                (package["owner_user_id"],),
            ).fetchall()
            conn.execute(
                "UPDATE asset_review_standard_packages SET status = 'archived' "
                "WHERE owner_user_id = ? AND status = 'active'",
                (package["owner_user_id"],),
            )
            for previous in previous_packages:
                self._insert_standard_package_event(
                    conn,
                    package_id=str(previous["package_id"]),
                    event_type="archived",
                    from_status="active",
                    to_status="archived",
                    payload={"superseded_by": package_id},
                    actor_user_id=activated_by,
                    created_at=ts,
                )
            conn.execute(
                "UPDATE asset_review_standard_packages SET status = 'active', activated_at = ? "
                "WHERE package_id = ?",
                (ts, package_id),
            )
            self._insert_standard_package_event(
                conn,
                package_id=package_id,
                event_type="activated",
                from_status="draft",
                to_status="active",
                payload={
                    "archived_package_ids": [str(row["package_id"]) for row in previous_packages]
                },
                actor_user_id=activated_by,
                created_at=ts,
            )
        return self.get_standard_package(package_id)

    def create_report_draft(
        self,
        *,
        report_id: str,
        project_id: str,
        template_id: str,
        template_version: int,
        standard_package_id: str | None,
        subject_key: str | None,
        period_key: str | None,
        file_storage_key: str,
        file_sha256: str,
        byte_size: int,
        facts_snapshot: list[dict[str, Any]],
        generation_summary: dict[str, Any],
        sections: list[dict[str, Any]],
        created_by: int,
        currency: str = "",
        consolidation_scope: str = "",
    ) -> dict[str, Any]:
        ts = now_ts()
        with self._db.transaction() as conn:
            lock_sql = "SELECT template_id FROM asset_review_report_templates WHERE template_id = ? AND project_id = ?"
            if self._db.dialect == "postgresql":
                lock_sql += " FOR UPDATE"
            locked = conn.execute(lock_sql, (template_id, project_id)).fetchone()
            if locked is None:
                raise ValueError("report template not found for project")
            current = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS current_version FROM asset_review_reports WHERE project_id = ? AND template_id = ?",
                (project_id, template_id),
            ).fetchone()
            version = int(current["current_version"]) + 1
            conn.execute(
                "INSERT INTO asset_review_reports (report_id, project_id, template_id, "
                "template_version, standard_package_id, version, status, subject_key, "
                "period_key, currency, consolidation_scope, file_storage_key, file_sha256, "
                "byte_size, facts_snapshot_json, generation_summary_json, created_by, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    report_id,
                    project_id,
                    template_id,
                    template_version,
                    standard_package_id,
                    version,
                    subject_key,
                    period_key,
                    currency,
                    consolidation_scope,
                    file_storage_key,
                    file_sha256,
                    byte_size,
                    json.dumps(facts_snapshot, ensure_ascii=False),
                    json.dumps(generation_summary, ensure_ascii=False),
                    created_by,
                    ts,
                ),
            )
            for section in sections:
                conn.execute(
                    "INSERT INTO asset_review_report_sections (section_id, report_id, section_code, section_name, ordinal, generation_mode, required_field_codes_json, available_field_codes_json, missing_field_codes_json, content_text, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        new_ulid(),
                        report_id,
                        section["section_code"],
                        section["section_name"],
                        section["ordinal"],
                        section["generation_mode"],
                        json.dumps(section["required_field_codes"], ensure_ascii=False),
                        json.dumps(section["available_field_codes"], ensure_ascii=False),
                        json.dumps(section["missing_field_codes"], ensure_ascii=False),
                        section.get("content", ""),
                        section.get("status", "pending_content"),
                    ),
                )
        return self.get_report(report_id) or {}

    @staticmethod
    def _decode_report(row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        result = dict(row)
        result["facts_snapshot"] = json.loads(result.pop("facts_snapshot_json") or "[]")
        result["generation_summary"] = json.loads(result.pop("generation_summary_json") or "{}")
        result["is_stale"] = bool(result.get("is_stale"))
        return result

    def list_reports_for_reviewer(self, reviewer_user_id: int) -> list[dict[str, Any]]:
        """Return only reports explicitly assigned to this independent reviewer."""
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT r.*, t.name AS template_name, t.template_code, "
                "p.name AS project_name, p.project_type "
                "FROM asset_review_reports r "
                "JOIN asset_review_report_templates t ON t.template_id = r.template_id "
                "JOIN asset_review_projects p ON p.project_id = r.project_id "
                "WHERE r.reviewer_user_id = ? "
                "AND r.workflow_status IN ('submitted', 'in_review', 'rectification') "
                "ORDER BY r.submitted_at DESC, r.created_at DESC",
                (reviewer_user_id,),
            ).fetchall()
        return [self._decode_report(row) or {} for row in rows]

    def list_reports(self, project_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT r.*, t.name AS template_name, t.template_code FROM asset_review_reports r JOIN asset_review_report_templates t ON t.template_id = r.template_id WHERE r.project_id = ? ORDER BY r.created_at DESC, r.version DESC",
                (project_id,),
            ).fetchall()
        return [self._decode_report(row) or {} for row in rows]

    @staticmethod
    def _decode_chapter_draft(row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        result = dict(row)
        result["citations"] = json.loads(result.pop("citations_json") or "[]")
        result["missing_data"] = json.loads(result.pop("missing_data_json") or "[]")
        result["warnings"] = json.loads(result.pop("warnings_json") or "[]")
        result["input_snapshot"] = json.loads(result.pop("input_snapshot_json") or "{}")
        return result

    def create_chapter_draft(
        self,
        *,
        report_id: str,
        section_code: str,
        content_markdown: str,
        citations: list[dict[str, Any]],
        missing_data: list[str],
        warnings: list[str],
        model_ref: str,
        prompt_version: str,
        input_snapshot: dict[str, Any],
        created_by: int,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        draft_id = new_ulid()
        ts = now_ts()
        with self._db.transaction() as conn:
            report_query = (
                "SELECT r.workflow_status, r.is_stale, p.owner_user_id, p.project_id "
                "FROM asset_review_reports r "
                "JOIN asset_review_projects p ON p.project_id = r.project_id "
                "WHERE r.report_id = ?"
            )
            if self._db.dialect == "postgresql":
                report_query += " FOR UPDATE OF r, p"
            report_row = conn.execute(report_query, (report_id,)).fetchone()
            if report_row is None:
                raise ValueError("report not found")
            if bool(report_row["is_stale"]):
                raise ValueError("report fact snapshot is stale; regenerate the report")
            if str(report_row["workflow_status"]) not in {"drafting", "rectification"}:
                raise ValueError("chapter drafts cannot change after report submission")
            if idempotency_key:
                # The report row is locked above on PostgreSQL; SQLite's write
                # transaction serializes this check with the subsequent insert.
                # Keep the key in the existing provenance JSON to avoid a
                # schema-only migration for a workflow execution identifier.
                existing_rows = conn.execute(
                    "SELECT * FROM asset_review_chapter_drafts "
                    "WHERE report_id = ? AND section_code = ? ORDER BY version",
                    (report_id, section_code),
                ).fetchall()
                for existing_row in existing_rows:
                    existing_draft = self._decode_chapter_draft(existing_row) or {}
                    snapshot = existing_draft.get("input_snapshot") or {}
                    if snapshot.get("generation_idempotency_key") == idempotency_key:
                        return existing_draft
                input_snapshot = {
                    **input_snapshot,
                    "generation_idempotency_key": idempotency_key,
                }
            member_query = (
                "SELECT role FROM asset_review_project_members "
                "WHERE project_id = ? AND user_id = ?"
            )
            if self._db.dialect == "postgresql":
                member_query += " FOR UPDATE"
            member = conn.execute(
                member_query, (str(report_row["project_id"]), created_by)
            ).fetchone()
            if created_by != int(report_row["owner_user_id"]) and (
                member is None or str(member["role"]) != "preparer"
            ):
                raise ValueError("only project owners or preparers can create chapter drafts")
            section_query = (
                "SELECT section_id, status FROM asset_review_report_sections "
                "WHERE report_id = ? AND section_code = ?"
            )
            if self._db.dialect == "postgresql":
                section_query += " FOR UPDATE"
            section_row = conn.execute(section_query, (report_id, section_code)).fetchone()
            if section_row is None:
                raise ValueError("report section does not exist")
            if (
                str(section_row["status"]) == "reviewed"
                and str(report_row["workflow_status"]) != "rectification"
            ):
                raise ValueError(
                    "reviewed report sections can only be revised during rectification"
                )
            version_row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 AS next_version "
                "FROM asset_review_chapter_drafts WHERE report_id = ? AND section_code = ?",
                (report_id, section_code),
            ).fetchone()
            version = int(version_row["next_version"])
            conn.execute(
                "INSERT INTO asset_review_chapter_drafts "
                "(draft_id, report_id, section_code, version, status, content_markdown, "
                "citations_json, missing_data_json, warnings_json, model_ref, prompt_version, "
                "input_snapshot_json, created_by, created_at) "
                "VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    draft_id,
                    report_id,
                    section_code,
                    version,
                    content_markdown,
                    json.dumps(citations, ensure_ascii=False),
                    json.dumps(missing_data, ensure_ascii=False),
                    json.dumps(warnings, ensure_ascii=False),
                    model_ref,
                    prompt_version,
                    json.dumps(input_snapshot, ensure_ascii=False),
                    created_by,
                    ts,
                ),
            )
            conn.execute(
                "UPDATE asset_review_report_sections SET status = 'pending_content' "
                "WHERE report_id = ? AND section_code = ?",
                (report_id, section_code),
            )
            conn.execute(
                "INSERT INTO asset_review_chapter_draft_events "
                "(event_id, draft_id, event_type, previous_status, new_status, comment, actor_user_id, created_at) "
                "VALUES (?, ?, ?, NULL, 'draft', ?, ?, ?)",
                (
                    new_ulid(),
                    draft_id,
                    "revised" if input_snapshot.get("revision_of") else "generated",
                    str(input_snapshot.get("revision_reason") or ""),
                    created_by,
                    ts,
                ),
            )
            conn.execute(
                "UPDATE asset_review_report_sections SET content_text = ?, status = 'drafted' "
                "WHERE report_id = ? AND section_code = ?",
                (content_markdown, report_id, section_code),
            )
            summary_row = conn.execute(
                "SELECT generation_summary_json FROM asset_review_reports WHERE report_id = ?",
                (report_id,),
            ).fetchone()
            if summary_row is not None:
                summary = json.loads(summary_row["generation_summary_json"] or "{}")
                pending_row = conn.execute(
                    "SELECT COUNT(*) AS pending_count FROM asset_review_report_sections "
                    "WHERE report_id = ? AND status = 'pending_content'",
                    (report_id,),
                ).fetchone()
                summary["sections_pending_content"] = int(pending_row["pending_count"])
                conn.execute(
                    "UPDATE asset_review_reports SET generation_summary_json = ? WHERE report_id = ?",
                    (json.dumps(summary, ensure_ascii=False), report_id),
                )
            row = conn.execute(
                "SELECT * FROM asset_review_chapter_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
        return self._decode_chapter_draft(row) or {}

    def get_chapter_draft(self, draft_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_chapter_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
        return self._decode_chapter_draft(row)

    def review_chapter_draft(
        self, *, draft_id: str, decision: str, comment: str, reviewed_by: int
    ) -> dict[str, Any] | None:
        if decision not in {"accepted", "rejected"}:
            raise ValueError("invalid chapter draft decision")
        with self._db.transaction() as conn:
            draft_hint = conn.execute(
                "SELECT report_id, section_code FROM asset_review_chapter_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if draft_hint is None:
                return None
            report_query = (
                "SELECT r.workflow_status, r.is_stale, p.owner_user_id, p.project_id "
                "FROM asset_review_reports r "
                "JOIN asset_review_projects p ON p.project_id = r.project_id "
                "WHERE r.report_id = ?"
            )
            if self._db.dialect == "postgresql":
                report_query += " FOR UPDATE OF r, p"
            report_row = conn.execute(report_query, (draft_hint["report_id"],)).fetchone()
            if report_row is None:
                return None
            if bool(report_row["is_stale"]):
                raise ValueError("report fact snapshot is stale; regenerate the report")
            if str(report_row["workflow_status"]) not in {"drafting", "rectification"}:
                raise ValueError("chapter drafts cannot be reviewed after report submission")
            member_query = (
                "SELECT role FROM asset_review_project_members "
                "WHERE project_id = ? AND user_id = ?"
            )
            if self._db.dialect == "postgresql":
                member_query += " FOR UPDATE"
            member = conn.execute(
                member_query, (str(report_row["project_id"]), reviewed_by)
            ).fetchone()
            if reviewed_by != int(report_row["owner_user_id"]) and (
                member is None or str(member["role"]) != "professional_reviewer"
            ):
                raise ValueError(
                    "only project owners or professional reviewers can review chapter drafts"
                )
            section_query = (
                "SELECT section_id FROM asset_review_report_sections "
                "WHERE report_id = ? AND section_code = ?"
            )
            if self._db.dialect == "postgresql":
                section_query += " FOR UPDATE"
            conn.execute(
                section_query, (draft_hint["report_id"], draft_hint["section_code"])
            ).fetchone()
            draft_query = "SELECT * FROM asset_review_chapter_drafts WHERE draft_id = ?"
            if self._db.dialect == "postgresql":
                draft_query += " FOR UPDATE"
            row = conn.execute(draft_query, (draft_id,)).fetchone()
            if row is None:
                return None
            draft = self._decode_chapter_draft(row) or {}
            if draft["status"] != "draft":
                raise ValueError("only pending chapter drafts can be reviewed")
            if (
                decision == "accepted"
                and (draft.get("missing_data") or draft.get("warnings"))
                and not comment.strip()
            ):
                raise ValueError(
                    "a review comment is required when accepting warnings or missing data"
                )
            latest = conn.execute(
                "SELECT MAX(version) AS latest_version FROM asset_review_chapter_drafts "
                "WHERE report_id = ? AND section_code = ?",
                (draft["report_id"], draft["section_code"]),
            ).fetchone()
            if int(latest["latest_version"] or 0) != int(draft["version"]):
                raise ValueError("only the latest chapter draft can be reviewed")
            report = conn.execute(
                "SELECT status FROM asset_review_reports WHERE report_id = ?",
                (draft["report_id"],),
            ).fetchone()
            if report is None or report["status"] != "draft":
                raise ValueError("only drafts belonging to an editable report can be reviewed")
            ts = now_ts()
            conn.execute(
                "UPDATE asset_review_chapter_drafts SET status = ? WHERE draft_id = ?",
                (decision, draft_id),
            )
            conn.execute(
                "INSERT INTO asset_review_chapter_draft_events "
                "(event_id, draft_id, event_type, previous_status, new_status, comment, actor_user_id, created_at) "
                "VALUES (?, ?, ?, 'draft', ?, ?, ?, ?)",
                (
                    new_ulid(),
                    draft_id,
                    decision,
                    decision,
                    comment,
                    reviewed_by,
                    ts,
                ),
            )
            if decision == "accepted":
                conn.execute(
                    "UPDATE asset_review_report_sections SET status = 'reviewed' "
                    "WHERE report_id = ? AND section_code = ?",
                    (draft["report_id"], draft["section_code"]),
                )
            else:
                conn.execute(
                    "UPDATE asset_review_report_sections SET status = 'pending_content' "
                    "WHERE report_id = ? AND section_code = ?",
                    (draft["report_id"], draft["section_code"]),
                )
            updated = conn.execute(
                "SELECT * FROM asset_review_chapter_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
        return self._decode_chapter_draft(updated)

    def list_chapter_draft_events(self, draft_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_chapter_draft_events "
                "WHERE draft_id = ? ORDER BY created_at, event_id",
                (draft_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_chapter_drafts(self, report_id: str, section_code: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_chapter_drafts "
                "WHERE report_id = ? AND section_code = ? ORDER BY version DESC",
                (report_id, section_code),
            ).fetchall()
        return [self._decode_chapter_draft(row) or {} for row in rows]

    def submit_report_for_review(
        self,
        *,
        report_id: str,
        reviewer_user_id: int,
        submitted_by: int,
        comment: str = "",
    ) -> dict[str, Any] | None:
        """Submit a completed report to a distinct reviewer and retain the transition."""
        ts = now_ts()
        with self._db.transaction() as conn:
            query = (
                "SELECT r.*, p.owner_user_id FROM asset_review_reports r "
                "JOIN asset_review_projects p ON p.project_id = r.project_id "
                "WHERE r.report_id = ?"
            )
            if self._db.dialect == "postgresql":
                query += " FOR UPDATE OF r, p"
            report = conn.execute(query, (report_id,)).fetchone()
            if report is None:
                return None
            if bool(report["is_stale"]):
                raise ValueError("report fact snapshot is stale; regenerate the report before submission")
            if submitted_by != int(report["owner_user_id"]):
                raise ValueError(
                    "only the project owner can submit a report for independent review"
                )
            if reviewer_user_id in {
                int(report["created_by"]),
                int(report["owner_user_id"]),
            }:
                raise ValueError(
                    "report preparer and project owner cannot be the independent reviewer"
                )
            reviewer = conn.execute(
                "SELECT id FROM users WHERE id = ?", (reviewer_user_id,)
            ).fetchone()
            if reviewer is None:
                raise ValueError("assigned reviewer does not exist")
            reviewer_membership = conn.execute(
                "SELECT role FROM asset_review_project_members "
                "WHERE project_id = ? AND user_id = ?",
                (str(report["project_id"]), reviewer_user_id),
            ).fetchone()
            if (
                reviewer_membership is None
                or str(reviewer_membership["role"]) != "independent_reviewer"
            ):
                raise ValueError(
                    "assigned reviewer must have the independent_reviewer project role"
                )
            if str(report["workflow_status"]) not in {"drafting", "rectification"}:
                raise ValueError("only drafting or rectification reports can be submitted")
            sections = conn.execute(
                "SELECT COUNT(*) AS total, SUM(CASE WHEN status = 'reviewed' THEN 1 ELSE 0 END) AS reviewed "
                "FROM asset_review_report_sections WHERE report_id = ?",
                (report_id,),
            ).fetchone()
            total = int(sections["total"] or 0)
            reviewed = int(sections["reviewed"] or 0)
            if total == 0 or reviewed != total:
                raise ValueError(
                    "all report sections must be professionally reviewed before submission"
                )
            unresolved = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_report_issues "
                "WHERE report_id = ? AND status NOT IN ('resolved', 'closed')",
                (report_id,),
            ).fetchone()
            if int(unresolved["total"] or 0):
                raise ValueError("all report issues must be resolved before resubmission")
            previous = str(report["workflow_status"])
            conn.execute(
                "UPDATE asset_review_reports SET workflow_status = 'submitted', reviewer_user_id = ?, "
                "submitted_by = ?, submitted_at = ? WHERE report_id = ?",
                (reviewer_user_id, submitted_by, ts, report_id),
            )
            conn.execute(
                "INSERT INTO asset_review_report_workflow_events "
                "(event_id, report_id, event_type, from_status, to_status, comment, actor_user_id, "
                "reviewer_user_id, payload_json, created_at) VALUES (?, ?, 'submitted', ?, 'submitted', ?, ?, ?, '{}', ?)",
                (
                    new_ulid(),
                    report_id,
                    previous,
                    comment.strip(),
                    submitted_by,
                    reviewer_user_id,
                    ts,
                ),
            )
        return self.get_report(report_id)

    def reassign_report_reviewer(
        self,
        *,
        report_id: str,
        reviewer_user_id: int,
        reassigned_by: int,
        comment: str,
    ) -> dict[str, Any] | None:
        """Reassign an in-flight independent review and retain the handover audit."""
        if not comment.strip():
            raise ValueError("a handover reason is required")
        ts = now_ts()
        with self._db.transaction() as conn:
            query = (
                "SELECT r.*, p.owner_user_id FROM asset_review_reports r "
                "JOIN asset_review_projects p ON p.project_id = r.project_id "
                "WHERE r.report_id = ?"
            )
            if self._db.dialect == "postgresql":
                query += " FOR UPDATE OF r, p"
            report = conn.execute(query, (report_id,)).fetchone()
            if report is None:
                return None
            if reassigned_by != int(report["owner_user_id"]):
                raise ValueError("only the project owner can reassign an independent reviewer")
            if str(report["workflow_status"]) not in {"submitted", "in_review"}:
                raise ValueError("reviewer can only be reassigned while review is in progress")
            current_reviewer_id = int(report["reviewer_user_id"] or 0)
            if reviewer_user_id == current_reviewer_id:
                raise ValueError("new reviewer must differ from the currently assigned reviewer")
            if reviewer_user_id in {int(report["created_by"]), int(report["owner_user_id"])}:
                raise ValueError("report preparer and project owner cannot be the independent reviewer")
            reviewer = conn.execute(
                "SELECT id FROM users WHERE id = ?", (reviewer_user_id,)
            ).fetchone()
            if reviewer is None:
                raise ValueError("assigned reviewer does not exist")
            membership = conn.execute(
                "SELECT role FROM asset_review_project_members "
                "WHERE project_id = ? AND user_id = ?",
                (str(report["project_id"]), reviewer_user_id),
            ).fetchone()
            if membership is None or str(membership["role"]) != "independent_reviewer":
                raise ValueError("assigned reviewer must have the independent_reviewer project role")
            conn.execute(
                "UPDATE asset_review_reports SET reviewer_user_id = ? WHERE report_id = ?",
                (reviewer_user_id, report_id),
            )
            conn.execute(
                "INSERT INTO asset_review_report_workflow_events "
                "(event_id, report_id, event_type, from_status, to_status, comment, actor_user_id, "
                "reviewer_user_id, payload_json, created_at) "
                "VALUES (?, ?, 'reviewer_reassigned', ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_ulid(),
                    report_id,
                    str(report["workflow_status"]),
                    str(report["workflow_status"]),
                    comment.strip(),
                    reassigned_by,
                    reviewer_user_id,
                    json.dumps(
                        {"previous_reviewer_user_id": current_reviewer_id,
                         "new_reviewer_user_id": reviewer_user_id},
                        ensure_ascii=False,
                    ),
                    ts,
                ),
            )
        return self.get_report(report_id)

    def review_report_submission(
        self,
        *,
        report_id: str,
        decision: str,
        comment: str,
        reviewed_by: int,
    ) -> dict[str, Any] | None:
        """Record an independent review decision for a submitted report."""
        if decision not in {"request_changes", "approve"}:
            raise ValueError("report review decision must be request_changes or approve")
        if decision == "request_changes" and not comment.strip():
            raise ValueError("a review comment is required when requesting rectification")
        ts = now_ts()
        with self._db.transaction() as conn:
            query = "SELECT * FROM asset_review_reports WHERE report_id = ?"
            if self._db.dialect == "postgresql":
                query += " FOR UPDATE"
            report = conn.execute(query, (report_id,)).fetchone()
            if report is None:
                return None
            if int(report["reviewer_user_id"] or 0) != reviewed_by:
                raise ValueError("only the assigned reviewer can review this report")
            if str(report["workflow_status"]) not in {"submitted", "in_review"}:
                raise ValueError("report is not awaiting independent review")
            if decision == "approve" and bool(report["is_stale"]):
                raise ValueError("report fact snapshot is stale; request regeneration before approval")
            if decision == "approve":
                sections = conn.execute(
                    "SELECT COUNT(*) AS total, SUM(CASE WHEN status = 'reviewed' THEN 1 ELSE 0 END) AS reviewed "
                    "FROM asset_review_report_sections WHERE report_id = ?",
                    (report_id,),
                ).fetchone()
                if int(sections["total"] or 0) == 0 or int(sections["reviewed"] or 0) != int(
                    sections["total"]
                ):
                    raise ValueError("all report sections must be reviewed before approval")
                unresolved = conn.execute(
                    "SELECT COUNT(*) AS total FROM asset_review_report_issues "
                    "WHERE report_id = ? AND status NOT IN ('resolved', 'closed')",
                    (report_id,),
                ).fetchone()
                if int(unresolved["total"] or 0):
                    raise ValueError("report issues must be resolved before approval")
            previous = str(report["workflow_status"])
            target = "approved" if decision == "approve" else "rectification"
            conn.execute(
                "UPDATE asset_review_reports SET workflow_status = ? WHERE report_id = ?",
                (target, report_id),
            )
            conn.execute(
                "INSERT INTO asset_review_report_workflow_events "
                "(event_id, report_id, event_type, from_status, to_status, comment, actor_user_id, "
                "reviewer_user_id, payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', ?)",
                (
                    new_ulid(),
                    report_id,
                    decision,
                    previous,
                    target,
                    comment.strip(),
                    reviewed_by,
                    int(report["reviewer_user_id"]),
                    ts,
                ),
            )
        return self.get_report(report_id)

    def finalize_report(
        self,
        *,
        report_id: str,
        finalized_by: int,
        comment: str = "",
        final_file_storage_key: str | None = None,
        final_file_sha256: str | None = None,
        final_byte_size: int | None = None,
    ) -> dict[str, Any] | None:
        """Finalize an approved report by its project owner; keep finalization auditable."""
        artifact_values = (
            final_file_storage_key,
            final_file_sha256,
            final_byte_size,
        )
        if any(value is not None for value in artifact_values) and not all(
            value is not None for value in artifact_values
        ):
            raise ValueError("final report artifact metadata must be provided together")
        if final_byte_size is not None and final_byte_size <= 0:
            raise ValueError("final report artifact must not be empty")
        ts = now_ts()
        with self._db.transaction() as conn:
            query = (
                "SELECT r.*, p.owner_user_id FROM asset_review_reports r "
                "JOIN asset_review_projects p ON p.project_id = r.project_id WHERE r.report_id = ?"
            )
            if self._db.dialect == "postgresql":
                query += " FOR UPDATE OF r, p"
            report = conn.execute(query, (report_id,)).fetchone()
            if report is None:
                return None
            if int(report["owner_user_id"]) != finalized_by:
                raise ValueError("only the project owner can finalize the report")
            if int(report["reviewer_user_id"] or 0) == finalized_by:
                raise ValueError("the independent reviewer cannot finalize the same report")
            if str(report["workflow_status"]) != "approved":
                raise ValueError("only an approved report can be finalized")
            if bool(report["is_stale"]):
                raise ValueError("report fact snapshot is stale; regenerate before finalization")
            sections = conn.execute(
                "SELECT COUNT(*) AS total, SUM(CASE WHEN status = 'reviewed' THEN 1 ELSE 0 END) AS reviewed "
                "FROM asset_review_report_sections WHERE report_id = ?",
                (report_id,),
            ).fetchone()
            if int(sections["total"] or 0) == 0 or int(sections["reviewed"] or 0) != int(
                sections["total"]
            ):
                raise ValueError("all report sections must remain reviewed before finalization")
            unresolved = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_report_issues "
                "WHERE report_id = ? AND status NOT IN ('resolved', 'closed')",
                (report_id,),
            ).fetchone()
            if int(unresolved["total"] or 0):
                raise ValueError("report issues must be resolved before finalization")
            if final_file_storage_key is not None:
                conn.execute(
                    "UPDATE asset_review_reports SET workflow_status = 'finalized', "
                    "status = 'finalized', finalized_by = ?, finalized_at = ?, "
                    "file_storage_key = ?, file_sha256 = ?, byte_size = ? WHERE report_id = ?",
                    (
                        finalized_by, ts, final_file_storage_key,
                        final_file_sha256, final_byte_size, report_id,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE asset_review_reports SET workflow_status = 'finalized', "
                    "status = 'finalized', finalized_by = ?, finalized_at = ? "
                    "WHERE report_id = ?",
                    (finalized_by, ts, report_id),
                )
            conn.execute(
                "INSERT INTO asset_review_report_workflow_events "
                "(event_id, report_id, event_type, from_status, to_status, comment, actor_user_id, "
                "reviewer_user_id, payload_json, created_at) VALUES (?, ?, 'finalized', 'approved', "
                "'finalized', ?, ?, ?, ?, ?)",
                (
                    new_ulid(),
                    report_id,
                    comment.strip(),
                    finalized_by,
                    report["reviewer_user_id"],
                    json.dumps(
                        {
                            "file_storage_key": final_file_storage_key,
                            "file_sha256": final_file_sha256,
                            "byte_size": final_byte_size,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    ts,
                ),
            )
        return self.get_report(report_id)

    def list_report_workflow_events(self, report_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_report_workflow_events WHERE report_id = ? ORDER BY id DESC LIMIT 500",
                (report_id,),
            ).fetchall()
        events = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item.pop("payload_json") or "{}")
            events.append(item)
        return events

    def create_report_issue(
        self,
        *,
        report_id: str,
        title: str,
        description: str,
        severity: str,
        created_by: int,
        section_code: str | None = None,
        assigned_to: int | None = None,
    ) -> dict[str, Any]:
        if severity not in {"low", "major", "critical"}:
            raise ValueError("unsupported report issue severity")
        if not title.strip() or not description.strip():
            raise ValueError("report issue title and description are required")
        issue_id = new_ulid()
        ts = now_ts()
        with self._db.transaction() as conn:
            report_query = (
                "SELECT r.workflow_status, r.created_by, r.reviewer_user_id, p.owner_user_id, p.project_id "
                "FROM asset_review_reports r "
                "JOIN asset_review_projects p ON p.project_id = r.project_id "
                "WHERE r.report_id = ?"
            )
            if self._db.dialect == "postgresql":
                report_query += " FOR UPDATE OF r, p"
            report = conn.execute(report_query, (report_id,)).fetchone()
            if report is None:
                raise ValueError("report not found")
            if str(report["workflow_status"]) in {"approved", "finalized"}:
                raise ValueError("approved or finalized reports cannot accept new issues")
            participants = {
                int(report["created_by"]),
                int(report["owner_user_id"]),
            }
            reviewer_id = int(report["reviewer_user_id"] or 0)
            if reviewer_id:
                participants.add(reviewer_id)
            project_members = conn.execute(
                "SELECT user_id FROM asset_review_project_members "
                "WHERE project_id = ? AND role IN "
                "('preparer', 'professional_reviewer', 'independent_reviewer')",
                (str(report["project_id"]),),
            ).fetchall()
            participants.update(int(member["user_id"]) for member in project_members)
            if created_by not in participants:
                raise ValueError(
                    "only report participants can create report issues"
                )
            if assigned_to is not None and assigned_to not in participants:
                raise ValueError("issue assignee must be a report participant")
            if section_code is not None:
                section = conn.execute(
                    "SELECT 1 FROM asset_review_report_sections WHERE report_id = ? AND section_code = ?",
                    (report_id, section_code),
                ).fetchone()
                if section is None:
                    raise ValueError("issue section does not belong to report")
            conn.execute(
                "INSERT INTO asset_review_report_issues "
                "(issue_id, report_id, section_code, title, description, severity, status, "
                "response_text, created_by, assigned_to, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'open', '', ?, ?, ?, ?)",
                (
                    issue_id,
                    report_id,
                    section_code,
                    title.strip(),
                    description.strip(),
                    severity,
                    created_by,
                    assigned_to,
                    ts,
                    ts,
                ),
            )
            conn.execute(
                "INSERT INTO asset_review_report_issue_events "
                "(event_id, issue_id, event_type, from_status, to_status, comment, actor_user_id, created_at) "
                "VALUES (?, ?, 'created', '', 'open', ?, ?, ?)",
                (new_ulid(), issue_id, description.strip(), created_by, ts),
            )
        return self.get_report_issue(issue_id) or {}

    def get_report_issue(self, issue_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_report_issues WHERE issue_id = ?", (issue_id,)
            ).fetchone()
        return self._dict(row)

    def list_report_issues(self, report_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_report_issues WHERE report_id = ? ORDER BY created_at DESC, issue_id",
                (report_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def update_report_issue(
        self,
        *,
        issue_id: str,
        decision: str,
        response_text: str,
        comment: str,
        actor_user_id: int,
    ) -> dict[str, Any] | None:
        transitions = {"respond": ("open", "responded"), "resolve": ("responded", "resolved")}
        if decision not in transitions:
            raise ValueError("issue decision must be respond or resolve")
        expected, target = transitions[decision]
        if decision == "respond" and not response_text.strip():
            raise ValueError("a substantive response is required")
        if decision == "resolve" and not comment.strip():
            raise ValueError("a resolution comment is required")
        ts = now_ts()
        with self._db.transaction() as conn:
            query = (
                "SELECT i.*, r.reviewer_user_id, r.workflow_status, p.owner_user_id "
                "FROM asset_review_report_issues i "
                "JOIN asset_review_reports r ON r.report_id = i.report_id "
                "JOIN asset_review_projects p ON p.project_id = r.project_id "
                "WHERE i.issue_id = ?"
            )
            if self._db.dialect == "postgresql":
                query += " FOR UPDATE OF i, r, p"
            issue = conn.execute(query, (issue_id,)).fetchone()
            if issue is None:
                return None
            if decision == "respond":
                preparer = conn.execute(
                    "SELECT 1 FROM asset_review_project_members "
                    "WHERE project_id = (SELECT project_id FROM asset_review_reports WHERE report_id = ?) "
                    "AND user_id = ? AND role = 'preparer'",
                    (str(issue["report_id"]), actor_user_id),
                ).fetchone()
                allowed_responders = {int(issue["owner_user_id"])}
                if preparer is not None:
                    allowed_responders.add(actor_user_id)
                if actor_user_id not in allowed_responders:
                    raise ValueError(
                        "only an active project preparer or project owner can respond to an issue"
                    )
            if decision == "resolve":
                workflow_status = str(issue["workflow_status"])
                if workflow_status == "drafting":
                    allowed_resolver = int(issue["owner_user_id"])
                elif workflow_status == "rectification":
                    allowed_resolver = int(issue["reviewer_user_id"] or 0)
                else:
                    raise ValueError(
                        "report issues can only be resolved during drafting or rectification"
                    )
                if actor_user_id != allowed_resolver:
                    raise ValueError(
                        "only the project owner during drafting or assigned reviewer during rectification can resolve an issue"
                    )
            if str(issue["status"]) != expected:
                raise ValueError(f"only {expected} issues can be {decision}d")
            conn.execute(
                "UPDATE asset_review_report_issues SET status = ?, response_text = ?, "
                "resolved_by = ?, resolved_at = ?, updated_at = ? WHERE issue_id = ?",
                (
                    target,
                    response_text.strip() if decision == "respond" else issue["response_text"],
                    actor_user_id if decision == "resolve" else None,
                    ts if decision == "resolve" else None,
                    ts,
                    issue_id,
                ),
            )
            conn.execute(
                "INSERT INTO asset_review_report_issue_events "
                "(event_id, issue_id, event_type, from_status, to_status, comment, actor_user_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_ulid(),
                    issue_id,
                    decision,
                    expected,
                    target,
                    response_text.strip() if decision == "respond" else comment.strip(),
                    actor_user_id,
                    ts,
                ),
            )
        return self.get_report_issue(issue_id)

    def list_report_issue_events(self, issue_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_report_issue_events WHERE issue_id = ? ORDER BY id DESC LIMIT 500",
                (issue_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def record_model_invocation(
        self,
        *,
        project_id: str | None,
        report_id: str | None,
        workflow_run_id: str | None = None,
        node_execution_id: str | None = None,
        actor_user_id: int | None,
        model_ref: str,
        operation: str,
        prompt_version: str = "",
        prompt_sha256: str = "",
        response_sha256: str = "",
        provider_request_id: str | None = None,
        status: str,
        latency_ms: int,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        total_tokens: int | None = None,
        cached_input_tokens: int | None = None,
        pricing_version: str = "",
        pricing_currency: str = "",
        pricing_snapshot: dict[str, Any] | None = None,
        pricing_effective_at: int | None = None,
        input_cost: str | None = None,
        output_cost: str | None = None,
        cached_input_cost: str | None = None,
        total_cost: str | None = None,
        pricing_status: str = "not_estimated",
        error_category: str = "",
        created_at: int | None = None,
        finished_at: int | None = None,
    ) -> dict[str, Any]:
        """Persist invocation metadata only; never persist prompt or response content."""
        allowed_statuses = {"succeeded", "failed", "timed_out"}
        if status not in allowed_statuses:
            raise ValueError("unsupported model invocation status")
        if not model_ref.strip() or not operation.strip():
            raise ValueError("model_ref and operation are required")
        if provider_request_id is not None:
            if not isinstance(provider_request_id, str) or not provider_request_id.strip() or len(provider_request_id) > 256:
                raise ValueError("provider_request_id must be a non-empty string of at most 256 characters")
            provider_request_id = provider_request_id.strip()
        if latency_ms < 0:
            raise ValueError("latency_ms cannot be negative")
        if pricing_status not in {"estimated", "usage_incomplete", "pricing_unavailable", "not_estimated"}:
            raise ValueError("unsupported pricing_status")
        if cached_input_tokens is not None and (
            isinstance(cached_input_tokens, bool) or not isinstance(cached_input_tokens, int)
            or cached_input_tokens < 0
        ):
            raise ValueError("cached_input_tokens must be a non-negative integer")
        if cached_input_tokens is not None and (
            input_tokens is None or cached_input_tokens > input_tokens
        ):
            raise ValueError("cached_input_tokens must not exceed input_tokens")
        if pricing_snapshot is not None and not isinstance(pricing_snapshot, dict):
            raise ValueError("pricing_snapshot must be an object")
        if pricing_status == "estimated" and (
            not pricing_version or not pricing_currency or total_cost is None
            or pricing_snapshot is None
        ):
            raise ValueError("estimated cost requires pricing version, currency, snapshot and total")
        from decimal import Decimal, InvalidOperation
        for amount in (input_cost, output_cost, cached_input_cost, total_cost):
            if amount is not None:
                try:
                    parsed_amount = Decimal(str(amount))
                except (InvalidOperation, ValueError):
                    raise ValueError("cost amounts must be finite non-negative decimals") from None
                if not parsed_amount.is_finite() or parsed_amount < 0:
                    raise ValueError("cost amounts must be finite non-negative decimals")
        start_ts = now_ts() if created_at is None else int(created_at)
        finish_ts = now_ts() if finished_at is None else int(finished_at)
        invocation_id = new_ulid()
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO asset_review_model_invocations "
                "(invocation_id, project_id, report_id, workflow_run_id, node_execution_id, "
                "actor_user_id, model_ref, operation, prompt_version, prompt_sha256, "
                "response_sha256, provider_request_id, status, latency_ms, input_tokens, output_tokens, total_tokens, "
                "cached_input_tokens, pricing_version, pricing_currency, pricing_snapshot_json, "
                "pricing_effective_at, input_cost, output_cost, cached_input_cost, total_cost, "
                "pricing_status, error_category, created_at, finished_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    invocation_id, project_id, report_id, workflow_run_id, node_execution_id,
                    actor_user_id, model_ref, operation, prompt_version, prompt_sha256,
                    response_sha256, provider_request_id, status, int(latency_ms), input_tokens, output_tokens,
                    total_tokens, cached_input_tokens, pricing_version, pricing_currency,
                    json.dumps(pricing_snapshot or {}, ensure_ascii=False, sort_keys=True),
                    pricing_effective_at, input_cost, output_cost, cached_input_cost, total_cost,
                    pricing_status, error_category[:128], start_ts, finish_ts,
                ),
            )
        return self.get_model_invocation(invocation_id) or {}

    def get_model_invocation(self, invocation_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_model_invocations WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        raw_snapshot = result.pop("pricing_snapshot_json", "{}")
        result["pricing_snapshot"] = (
            json.loads(raw_snapshot) if isinstance(raw_snapshot, str) else raw_snapshot or {}
        )
        result["usage_complete"] = result.get("pricing_status") == "estimated"
        return result

    def list_model_invocations(
        self,
        *,
        project_id: str,
        report_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM asset_review_model_invocations WHERE project_id = ?"
        params: list[Any] = [project_id]
        if report_id is not None:
            query += " AND report_id = ?"
            params.append(report_id)
        query += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        with self._db.connect() as conn:
            rows = conn.execute(query, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    def list_model_invocation_details(
        self, *, project_id: str, report_id: str | None = None,
        workflow_run_id: str | None = None, node_execution_id: str | None = None,
        status: str | None = None, pricing_status: str | None = None,
        model_ref: str | None = None, created_after: int | None = None,
        created_before: int | None = None, limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        """Return paginated invocation metadata without prompt or response content."""
        if not project_id.strip():
            raise ValueError("project_id is required")
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid model invocation pagination")
        if status is not None and status not in {"succeeded", "failed", "timed_out"}:
            raise ValueError("unsupported model invocation status")
        if pricing_status is not None and pricing_status not in {
            "estimated", "usage_incomplete", "pricing_unavailable", "not_estimated"
        }:
            raise ValueError("unsupported pricing status")
        if created_after is not None and created_after < 0:
            raise ValueError("created_after cannot be negative")
        if created_before is not None and created_before < 0:
            raise ValueError("created_before cannot be negative")
        if created_after is not None and created_before is not None and created_after >= created_before:
            raise ValueError("created_after must be earlier than created_before")
        where = ["i.project_id = ?"]
        params: list[Any] = [project_id]
        for column, value in (
            ("i.report_id", report_id),
            ("i.workflow_run_id", workflow_run_id),
            ("i.node_execution_id", node_execution_id),
            ("i.status", status),
            ("i.pricing_status", pricing_status),
            ("i.model_ref", model_ref),
        ):
            if value is not None:
                where.append(f"{column} = ?")
                params.append(value)
        if created_after is not None:
            where.append("i.created_at >= ?")
            params.append(int(created_after))
        if created_before is not None:
            where.append("i.created_at < ?")
            params.append(int(created_before))
        predicate = " AND ".join(where)
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT i.* FROM asset_review_model_invocations i WHERE "
                + predicate
                + " ORDER BY i.created_at DESC, i.invocation_id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_model_invocations i WHERE "
                + predicate,
                tuple(params),
            ).fetchone()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            raw_snapshot = item.pop("pricing_snapshot_json", "{}")
            item["pricing_snapshot"] = (
                json.loads(raw_snapshot)
                if isinstance(raw_snapshot, str)
                else raw_snapshot or {}
            )
            # Explicitly whitelist telemetry fields; prompt/response bodies are never returned.
            items.append(item)
        return {
            "items": items,
            "total": int(total["total"] if total is not None else 0),
            "limit": limit,
            "offset": offset,
        }

    def summarize_model_invocations(
        self,
        *,
        project_id: str,
        report_id: str | None = None,
        created_after: int | None = None,
        created_before: int | None = None,
    ) -> dict[str, Any]:
        """Aggregate project model telemetry without exposing prompt/response content."""
        if not project_id.strip():
            raise ValueError("project_id is required")
        if created_after is not None and created_after < 0:
            raise ValueError("created_after cannot be negative")
        if created_before is not None and created_before < 0:
            raise ValueError("created_before cannot be negative")
        if created_after is not None and created_before is not None and created_after >= created_before:
            raise ValueError("created_after must be earlier than created_before")
        where = ["project_id = ?"]
        params: list[Any] = [project_id]
        if report_id is not None:
            where.append("report_id = ?")
            params.append(report_id)
        if created_after is not None:
            where.append("created_at >= ?")
            params.append(int(created_after))
        if created_before is not None:
            where.append("created_at < ?")
            params.append(int(created_before))
        predicate = " AND ".join(where)
        aggregate_sql = (
            "SELECT COUNT(*) AS invocation_count, "
            "SUM(CASE WHEN status = 'succeeded' THEN 1 ELSE 0 END) AS succeeded_count, "
            "SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_count, "
            "SUM(CASE WHEN status = 'timed_out' THEN 1 ELSE 0 END) AS timed_out_count, "
            "COALESCE(SUM(input_tokens), 0) AS input_tokens, "
            "COALESCE(SUM(output_tokens), 0) AS output_tokens, "
            "COALESCE(SUM(total_tokens), 0) AS total_tokens, "
            "COUNT(total_tokens) AS usage_reported_count, "
            "COALESCE(AVG(latency_ms), 0) AS average_latency_ms "
            f"FROM asset_review_model_invocations WHERE {predicate}"
        )
        grouped_queries = {
            "by_model": (
                "model_ref",
                "SELECT model_ref AS group_key, COUNT(*) AS invocation_count, "
                "COALESCE(SUM(total_tokens), 0) AS total_tokens, "
                "COALESCE(AVG(latency_ms), 0) AS average_latency_ms "
                f"FROM asset_review_model_invocations WHERE {predicate} "
                "GROUP BY model_ref ORDER BY invocation_count DESC, model_ref ASC",
            ),
            "by_operation": (
                "operation",
                "SELECT operation AS group_key, COUNT(*) AS invocation_count, "
                "COALESCE(SUM(total_tokens), 0) AS total_tokens, "
                "COALESCE(AVG(latency_ms), 0) AS average_latency_ms "
                f"FROM asset_review_model_invocations WHERE {predicate} "
                "GROUP BY operation ORDER BY invocation_count DESC, operation ASC",
            ),
        }
        with self._db.connect() as conn:
            aggregate = dict(conn.execute(aggregate_sql, tuple(params)).fetchone())
            grouped = {
                name: [dict(row) for row in conn.execute(sql, tuple(params)).fetchall()]
                for name, (_, sql) in grouped_queries.items()
            }
        for key in (
            "invocation_count", "succeeded_count", "failed_count", "timed_out_count",
            "input_tokens", "output_tokens", "total_tokens", "usage_reported_count",
        ):
            aggregate[key] = int(aggregate.get(key) or 0)
        aggregate["average_latency_ms"] = round(float(aggregate.get("average_latency_ms") or 0), 2)
        for name, (key, _) in grouped_queries.items():
            for item in grouped[name]:
                item[key] = item.pop("group_key")
                item["invocation_count"] = int(item["invocation_count"])
                item["total_tokens"] = int(item["total_tokens"] or 0)
                item["average_latency_ms"] = round(float(item["average_latency_ms"] or 0), 2)
        return {
            **aggregate,
            **grouped,
            "filters": {
                "report_id": report_id,
                "created_after": created_after,
                "created_before": created_before,
            },
        }

    @staticmethod
    def _billing_mapping_value(record: dict[str, Any], field_path: str) -> Any:
        value: Any = record
        for part in field_path.split("."):
            if not isinstance(value, dict) or part not in value:
                return None
            value = value[part]
        return value

    def save_billing_mapping_profile(
        self, *, project_id: str, actor_user_id: int, provider_key: str,
        mapping_version: str, field_map: dict[str, str], model_provider_name: str = "",
        enabled: bool = True, mapping_id: str | None = None,
    ) -> dict[str, Any]:
        import re

        provider = provider_key.strip()
        version = mapping_version.strip()
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}", provider):
            raise ValueError("provider_key must be a stable non-empty identifier")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}", version):
            raise ValueError("mapping_version must be a stable non-empty identifier")
        model_provider = model_provider_name.strip()
        if model_provider and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}", model_provider):
            raise ValueError("model_provider_name must be a stable provider identifier")
        if not isinstance(field_map, dict) or not field_map:
            raise ValueError("field_map must be a non-empty object")
        allowed_fields = {
            "external_record_key", "provider_request_id", "model_ref", "operation",
            "occurred_at", "currency", "amount", "input_tokens", "output_tokens",
        }
        unknown = set(field_map) - allowed_fields
        if unknown:
            raise ValueError("field_map contains unsupported normalized fields")
        required = {"external_record_key", "model_ref", "operation", "occurred_at", "currency", "amount"}
        if not required.issubset(field_map):
            raise ValueError("field_map must map all required normalized fields")
        normalized_map: dict[str, str] = {}
        for key, value in field_map.items():
            if not isinstance(value, str) or not value.strip() or len(value) > 256:
                raise ValueError("field_map values must be non-empty field paths")
            normalized_map[key] = value.strip()
        now = now_ts()
        target_id = mapping_id or new_ulid()
        with self._db.transaction() as conn:
            project = conn.execute(
                "SELECT project_id FROM asset_review_projects WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            if project is None:
                raise LookupError("project not found")
            existing_sql = (
                "SELECT mapping_id, enabled FROM asset_review_billing_mapping_profiles "
                "WHERE project_id = ? AND provider_key = ? AND mapping_version = ?"
            )
            if self._db.dialect == "postgresql":
                existing_sql += " FOR UPDATE"
            existing = conn.execute(
                existing_sql, (project_id, provider, version)
            ).fetchone()
            if existing is not None:
                target_id = str(existing["mapping_id"])
                current = conn.execute(
                    "SELECT mapping_json, enabled FROM asset_review_billing_mapping_profiles "
                    "WHERE mapping_id = ? AND project_id = ?",
                    (target_id, project_id),
                ).fetchone()
                current_mapping = json.loads(current["mapping_json"]) if current is not None else {}
                if current_mapping.get("field_map") != normalized_map or current_mapping.get("model_provider_name", "") != model_provider:
                    raise ValueError(
                        "mapping versions are immutable; create a new mapping_version for changes"
                    )
                previous_enabled = bool(current["enabled"]) if current is not None else False
                if previous_enabled != bool(enabled):
                    conn.execute(
                        "UPDATE asset_review_billing_mapping_profiles SET enabled = ?, updated_at = ? "
                        "WHERE mapping_id = ? AND project_id = ?",
                        (bool(enabled), now, target_id, project_id),
                    )
                    conn.execute(
                        "INSERT INTO asset_review_billing_mapping_events "
                        "(event_id, project_id, mapping_id, event_type, from_enabled, "
                        "to_enabled, actor_user_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (new_ulid(), project_id, target_id,
                         "enabled" if enabled else "disabled", previous_enabled,
                         bool(enabled), actor_user_id, now),
                    )
            else:
                conn.execute(
                    "INSERT INTO asset_review_billing_mapping_profiles "
                    "(mapping_id, project_id, provider_key, mapping_version, mapping_json, "
                    "enabled, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (target_id, project_id, provider, version,
                     json.dumps({"field_map": normalized_map, "model_provider_name": model_provider}, ensure_ascii=False, separators=(",", ":")),
                     bool(enabled), actor_user_id, now, now),
                )
                conn.execute(
                    "INSERT INTO asset_review_billing_mapping_events "
                    "(event_id, project_id, mapping_id, event_type, from_enabled, "
                    "to_enabled, actor_user_id, created_at) VALUES (?, ?, ?, 'created', NULL, ?, ?, ?)",
                    (new_ulid(), project_id, target_id, bool(enabled), actor_user_id, now),
                )
        item = self.get_billing_mapping_profile(project_id=project_id, mapping_id=target_id)
        if item is None:
            raise RuntimeError("billing mapping profile insert failed")
        return item

    def get_billing_mapping_profile(
        self, *, project_id: str, mapping_id: str
    ) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_billing_mapping_profiles "
                "WHERE project_id = ? AND mapping_id = ?",
                (project_id, mapping_id),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["enabled"] = bool(item["enabled"])
        item["mapping"] = json.loads(item.pop("mapping_json"))
        return item

    def list_billing_mapping_profiles(
        self, *, project_id: str, include_disabled: bool = False
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT * FROM asset_review_billing_mapping_profiles WHERE project_id = ?"
        )
        params: list[Any] = [project_id]
        if not include_disabled:
            sql += " AND enabled = ?"
            params.append(True if self._db.dialect == "postgresql" else 1)
        sql += " ORDER BY provider_key, mapping_version DESC"
        with self._db.connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["enabled"] = bool(item["enabled"])
            item["mapping"] = json.loads(item.pop("mapping_json"))
            items.append(item)
        return items

    def list_billing_mapping_profile_events(
        self, *, project_id: str, mapping_id: str, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid billing mapping event pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_mapping_events "
                "WHERE project_id = ? AND mapping_id = ? "
                "ORDER BY created_at DESC, event_id DESC LIMIT ? OFFSET ?",
                (project_id, mapping_id, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_mapping_events "
                "WHERE project_id = ? AND mapping_id = ?",
                (project_id, mapping_id),
            ).fetchone()
        items = []
        for row in rows:
            item = dict(row)
            if item.get("from_enabled") is not None:
                item["from_enabled"] = bool(item["from_enabled"])
            item["to_enabled"] = bool(item["to_enabled"])
            items.append(item)
        return {
            "items": items,
            "total": int(total["total"] if total is not None else 0),
            "limit": limit,
            "offset": offset,
        }

    def validate_billing_mapping_profile(
        self, *, project_id: str, mapping_id: str, actor_user_id: int,
        source_filename: str, source_sha256: str, records: list[dict[str, Any]],
        source_sheet_name: str = "",
        issue_limit: int = 100,
    ) -> dict[str, Any]:
        import re
        from decimal import Decimal, InvalidOperation

        if not re.fullmatch(r"[a-fA-F0-9]{64}", source_sha256):
            raise ValueError("source_sha256 must be a 64-character hexadecimal digest")
        if not source_filename.strip() or len(source_filename) > 255:
            raise ValueError("source_filename is required and must be at most 255 characters")
        if not isinstance(records, list) or not records or len(records) > 10000:
            raise ValueError("records must contain between 1 and 10000 rows")
        if not 1 <= issue_limit <= 500:
            raise ValueError("issue_limit must be between 1 and 500")
        profile = self.get_billing_mapping_profile(project_id=project_id, mapping_id=mapping_id)
        if profile is None:
            raise LookupError("billing mapping profile not found")
        field_map = profile.get("mapping", {}).get("field_map", {})
        required = {"external_record_key", "model_ref", "operation", "occurred_at", "currency", "amount"}
        missing_mapping_fields = sorted(required - set(field_map))
        issues: list[dict[str, Any]] = []
        valid_count = 0
        seen_keys: set[str] = set()
        for index, record in enumerate(records):
            row_errors: list[str] = []
            if not isinstance(record, dict):
                row_errors.append("record must be an object")
                normalized: dict[str, Any] = {}
            else:
                normalized = {
                    key: self._billing_mapping_value(record, source_path)
                    for key, source_path in field_map.items()
                }
            if missing_mapping_fields:
                row_errors.append("required mapping fields are not configured")
            for field_name in sorted(required & set(field_map)):
                if normalized.get(field_name) in (None, ""):
                    row_errors.append(f"{field_name} is missing")
            external_key = str(normalized.get("external_record_key") or "").strip()
            if external_key and len(external_key) > 256:
                row_errors.append("external_record_key exceeds 256 characters")
            if external_key:
                if external_key in seen_keys:
                    row_errors.append("external_record_key is duplicated within this file")
                seen_keys.add(external_key)
            provider_request_id = str(normalized.get("provider_request_id") or "").strip()
            if provider_request_id and len(provider_request_id) > 256:
                row_errors.append("provider_request_id exceeds 256 characters")
            model_ref = str(normalized.get("model_ref") or "").strip()
            operation = str(normalized.get("operation") or "").strip()
            if model_ref and len(model_ref) > 256:
                row_errors.append("model_ref exceeds 256 characters")
            if operation and len(operation) > 128:
                row_errors.append("operation exceeds 128 characters")
            raw_timestamp = normalized.get("occurred_at")
            if raw_timestamp not in (None, ""):
                try:
                    if isinstance(raw_timestamp, bool) or (
                        isinstance(raw_timestamp, float) and not raw_timestamp.is_integer()
                    ):
                        raise ValueError
                    if int(raw_timestamp) < 0:
                        raise ValueError
                except (TypeError, ValueError, OverflowError):
                    row_errors.append("occurred_at must be a non-negative Unix timestamp")
            currency = str(normalized.get("currency") or "").strip()
            if currency and (
                len(currency) != 3 or not currency.isascii() or not currency.isalpha()
            ):
                row_errors.append("currency must be a three-letter ASCII code")
            raw_amount = normalized.get("amount")
            if raw_amount not in (None, ""):
                try:
                    amount = Decimal(str(raw_amount))
                    if not amount.is_finite() or amount < 0 or len(format(amount, "f")) > 64:
                        raise InvalidOperation
                except (InvalidOperation, ValueError):
                    row_errors.append("amount must be a finite non-negative decimal")
            for token_name in ("input_tokens", "output_tokens"):
                raw_token = normalized.get(token_name)
                if raw_token in (None, ""):
                    continue
                try:
                    if isinstance(raw_token, bool) or (
                        isinstance(raw_token, float) and not raw_token.is_integer()
                    ):
                        raise ValueError
                    if int(raw_token) < 0:
                        raise ValueError
                except (TypeError, ValueError, OverflowError):
                    row_errors.append(f"{token_name} must be a non-negative integer")
            if row_errors:
                if len(issues) < issue_limit:
                    issues.append({"record_index": index, "errors": row_errors})
            else:
                valid_count += 1
        invalid_count = len(records) - valid_count
        status = "passed" if not missing_mapping_fields and invalid_count == 0 else "failed"
        result = {
            "missing_mapping_fields": missing_mapping_fields,
            "issues": issues,
            "issues_truncated": invalid_count > len(issues),
            "issue_limit": issue_limit,
        }
        validation_id = new_ulid()
        now = now_ts()
        with self._db.transaction() as conn:
            mapping_sql = (
                "SELECT enabled FROM asset_review_billing_mapping_profiles "
                "WHERE project_id = ? AND mapping_id = ?"
            )
            if self._db.dialect == "postgresql":
                mapping_sql += " FOR UPDATE"
            locked_mapping = conn.execute(
                mapping_sql, (project_id, mapping_id)
            ).fetchone()
            if locked_mapping is None:
                raise LookupError("billing mapping profile not found")
            if bool(locked_mapping["enabled"]):
                raise ValueError("published mapping profiles cannot be revalidated; create a new mapping_version")
            conn.execute(
                "INSERT INTO asset_review_billing_mapping_validations "
                "(validation_id, project_id, mapping_id, source_filename, source_sha256, "
                "validation_status, record_count, valid_count, invalid_count, result_json, "
                "actor_user_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (validation_id, project_id, mapping_id, source_filename,
                 source_sha256.lower(), status, len(records), valid_count, invalid_count,
                 json.dumps(result, ensure_ascii=False, separators=(",", ":")),
                 actor_user_id, now),
            )
        return self.get_billing_mapping_validation(
            project_id=project_id, mapping_id=mapping_id, validation_id=validation_id
        ) or {}

    def get_billing_mapping_validation(
        self, *, project_id: str, mapping_id: str, validation_id: str
    ) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_billing_mapping_validations "
                "WHERE project_id = ? AND mapping_id = ? AND validation_id = ?",
                (project_id, mapping_id, validation_id),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["result"] = json.loads(item.pop("result_json"))
        return item

    def list_billing_mapping_validations(
        self, *, project_id: str, mapping_id: str, limit: int = 20, offset: int = 0
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("invalid billing mapping validation pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_mapping_validations "
                "WHERE project_id = ? AND mapping_id = ? "
                "ORDER BY created_at DESC, validation_id DESC LIMIT ? OFFSET ?",
                (project_id, mapping_id, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_mapping_validations "
                "WHERE project_id = ? AND mapping_id = ?",
                (project_id, mapping_id),
            ).fetchone()
        items = []
        for row in rows:
            item = dict(row)
            item["result"] = json.loads(item.pop("result_json"))
            items.append(item)
        return {
            "items": items, "total": int(total["total"] if total is not None else 0),
            "limit": limit, "offset": offset,
        }

    def publish_billing_mapping_profile(
        self, *, project_id: str, mapping_id: str, actor_user_id: int
    ) -> dict[str, Any]:
        now = now_ts()
        with self._db.transaction() as conn:
            mapping_sql = (
                "SELECT * FROM asset_review_billing_mapping_profiles "
                "WHERE project_id = ? AND mapping_id = ?"
            )
            if self._db.dialect == "postgresql":
                mapping_sql += " FOR UPDATE"
            profile = conn.execute(mapping_sql, (project_id, mapping_id)).fetchone()
            if profile is None:
                raise LookupError("billing mapping profile not found")
            if bool(profile["enabled"]):
                item = dict(profile)
                item["enabled"] = True
                item["mapping"] = json.loads(item.pop("mapping_json"))
                return item
            validation = conn.execute(
                "SELECT validation_status FROM asset_review_billing_mapping_validations "
                "WHERE project_id = ? AND mapping_id = ? "
                "ORDER BY created_at DESC, validation_id DESC LIMIT 1",
                (project_id, mapping_id),
            ).fetchone()
            if validation is None or validation["validation_status"] != "passed":
                raise ValueError(
                    "mapping profile must pass its latest full-file validation before publishing"
                )
            conn.execute(
                "UPDATE asset_review_billing_mapping_profiles SET enabled = ?, updated_at = ? "
                "WHERE project_id = ? AND mapping_id = ?",
                (True, now, project_id, mapping_id),
            )
            conn.execute(
                "INSERT INTO asset_review_billing_mapping_events "
                "(event_id, project_id, mapping_id, event_type, from_enabled, "
                "to_enabled, actor_user_id, created_at) VALUES (?, ?, ?, 'enabled', ?, ?, ?, ?)",
                (new_ulid(), project_id, mapping_id, False, True, actor_user_id, now),
            )
        return self.get_billing_mapping_profile(project_id=project_id, mapping_id=mapping_id) or {}

    def disable_billing_mapping_profile(
        self, *, project_id: str, mapping_id: str, actor_user_id: int
    ) -> dict[str, Any]:
        now = now_ts()
        with self._db.transaction() as conn:
            mapping_sql = (
                "SELECT enabled FROM asset_review_billing_mapping_profiles "
                "WHERE project_id = ? AND mapping_id = ?"
            )
            if self._db.dialect == "postgresql":
                mapping_sql += " FOR UPDATE"
            profile = conn.execute(mapping_sql, (project_id, mapping_id)).fetchone()
            if profile is None:
                raise LookupError("billing mapping profile not found")
            if bool(profile["enabled"]):
                conn.execute(
                    "UPDATE asset_review_billing_mapping_profiles SET enabled = ?, updated_at = ? "
                    "WHERE project_id = ? AND mapping_id = ?",
                    (False, now, project_id, mapping_id),
                )
                conn.execute(
                    "INSERT INTO asset_review_billing_mapping_events "
                    "(event_id, project_id, mapping_id, event_type, from_enabled, "
                    "to_enabled, actor_user_id, created_at) VALUES (?, ?, ?, 'disabled', ?, ?, ?, ?)",
                    (new_ulid(), project_id, mapping_id, True, False, actor_user_id, now),
                )
        return self.get_billing_mapping_profile(project_id=project_id, mapping_id=mapping_id) or {}

    def create_billing_import_batch(self, *, project_id: str, mapping_id: str, created_by: int, items: list[dict[str, Any]]) -> dict[str, Any]:
        if not isinstance(items, list) or not items or len(items) > 100:
            raise ValueError("batch must contain between 1 and 100 files")
        normalized = []
        for index, item in enumerate(items):
            filename = str(item.get("source_filename") or "").strip()
            sheet_name = str(item.get("source_sheet_name") or "").strip()
            if not filename or len(filename) > 255 or len(sheet_name) > 128:
                raise ValueError("invalid batch filename or worksheet name")
            normalized.append((new_ulid(), index, filename, sheet_name))
        batch_id, now = new_ulid(), now_ts()
        with self._db.transaction() as conn:
            project_sql = "SELECT project_id FROM asset_review_projects WHERE project_id = ?"
            if self._db.dialect == "postgresql":
                project_sql += " FOR UPDATE"
            if conn.execute(project_sql, (project_id,)).fetchone() is None:
                raise LookupError("project not found")
            mapping_sql = "SELECT enabled FROM asset_review_billing_mapping_profiles WHERE project_id = ? AND mapping_id = ?"
            if self._db.dialect == "postgresql":
                mapping_sql += " FOR SHARE"
            mapping = conn.execute(mapping_sql, (project_id, mapping_id)).fetchone()
            if mapping is None or not bool(mapping["enabled"]):
                raise LookupError("enabled billing mapping profile not found")
            conn.execute(
                "INSERT INTO asset_review_billing_import_batches (batch_id, project_id, mapping_id, status, total_files, succeeded_files, failed_files, created_by, created_at, updated_at) VALUES (?, ?, ?, 'pending', ?, 0, 0, ?, ?, ?)",
                (batch_id, project_id, mapping_id, len(normalized), created_by, now, now),
            )
            for item_id, index, filename, sheet_name in normalized:
                conn.execute(
                    "INSERT INTO asset_review_billing_import_batch_items (batch_item_id, batch_id, project_id, item_index, source_filename, source_sheet_name, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
                    (item_id, batch_id, project_id, index, filename, sheet_name, now, now),
                )
        return self.get_billing_import_batch(project_id=project_id, batch_id=batch_id) or {}

    def get_billing_import_batch_item(self, *, project_id: str, batch_id: str, batch_item_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_billing_import_batch_items WHERE project_id = ? AND batch_id = ? AND batch_item_id = ?",
                (project_id, batch_id, batch_item_id),
            ).fetchone()
        return dict(row) if row is not None else None

    def update_billing_import_batch_item(self, *, project_id: str, batch_id: str, batch_item_id: str, status: str, source_sha256: str | None = None, import_id: str | None = None, parsed_record_count: int | None = None, error_message: str = "") -> dict[str, Any]:
        if status not in {"processing", "succeeded", "failed"}:
            raise ValueError("unsupported billing batch item status")
        if source_sha256 is not None:
            import re
            if not re.fullmatch(r"[a-fA-F0-9]{64}", source_sha256):
                raise ValueError("source_sha256 must be a 64-character hexadecimal digest")
        if parsed_record_count is not None and parsed_record_count < 0:
            raise ValueError("parsed_record_count must be non-negative")
        error_message = error_message[:4000]
        now = now_ts()
        with self._db.transaction() as conn:
            batch_sql = "SELECT batch_id FROM asset_review_billing_import_batches WHERE project_id = ? AND batch_id = ?"
            if self._db.dialect == "postgresql":
                batch_sql += " FOR UPDATE"
            if conn.execute(batch_sql, (project_id, batch_id)).fetchone() is None:
                raise LookupError("billing import batch not found")
            item_sql = "SELECT status FROM asset_review_billing_import_batch_items WHERE project_id = ? AND batch_id = ? AND batch_item_id = ?"
            if self._db.dialect == "postgresql":
                item_sql += " FOR UPDATE"
            current = conn.execute(item_sql, (project_id, batch_id, batch_item_id)).fetchone()
            if current is None:
                raise LookupError("billing import batch item not found")
            old_status = str(current["status"])
            if old_status == "processing" and status == "processing":
                raise ValueError("billing batch item is already being processed")
            if old_status in {"succeeded", "failed"} and status == "processing":
                raise ValueError("completed batch items cannot be restarted in-place")
            attempt_delta = 1 if status == "processing" and old_status != "processing" else 0
            conn.execute(
                "UPDATE asset_review_billing_import_batch_items SET status = ?, source_sha256 = COALESCE(?, source_sha256), import_id = COALESCE(?, import_id), parsed_record_count = COALESCE(?, parsed_record_count), error_message = ?, attempt_count = attempt_count + ?, updated_at = ? WHERE project_id = ? AND batch_id = ? AND batch_item_id = ?",
                (status, source_sha256.lower() if source_sha256 else None, import_id, parsed_record_count, error_message, attempt_delta, now, project_id, batch_id, batch_item_id),
            )
            counts = conn.execute(
                "SELECT SUM(CASE WHEN status = 'succeeded' THEN 1 ELSE 0 END) AS succeeded, SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed, SUM(CASE WHEN status IN ('pending', 'processing') THEN 1 ELSE 0 END) AS active FROM asset_review_billing_import_batch_items WHERE project_id = ? AND batch_id = ?",
                (project_id, batch_id),
            ).fetchone()
            succeeded, failed, active = int(counts["succeeded"] or 0), int(counts["failed"] or 0), int(counts["active"] or 0)
            if active:
                batch_status = "processing" if succeeded or failed or status == "processing" else "pending"
            elif failed == 0:
                batch_status = "completed"
            elif succeeded:
                batch_status = "partial"
            else:
                batch_status = "failed"
            conn.execute(
                "UPDATE asset_review_billing_import_batches SET status = ?, succeeded_files = ?, failed_files = ?, updated_at = ? WHERE project_id = ? AND batch_id = ?",
                (batch_status, succeeded, failed, now, project_id, batch_id),
            )
        return self.get_billing_import_batch(project_id=project_id, batch_id=batch_id) or {}

    def get_billing_import_batch(self, *, project_id: str, batch_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_billing_import_batches WHERE project_id = ? AND batch_id = ?",
                (project_id, batch_id),
            ).fetchone()
            if row is None:
                return None
            item_rows = conn.execute(
                "SELECT * FROM asset_review_billing_import_batch_items WHERE project_id = ? AND batch_id = ? ORDER BY item_index",
                (project_id, batch_id),
            ).fetchall()
        result = dict(row)
        result["items"] = [dict(item) for item in item_rows]
        return result

    def list_billing_import_batches(self, *, project_id: str, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid billing batch pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_import_batches WHERE project_id = ? ORDER BY created_at DESC, batch_id DESC LIMIT ? OFFSET ?",
                (project_id, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_import_batches WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        return {"items": [self.get_billing_import_batch(project_id=project_id, batch_id=str(row["batch_id"])) for row in rows], "total": int(total["total"] if total is not None else 0), "limit": limit, "offset": offset}

    def retry_billing_import_batch_item(
        self, *, project_id: str, batch_id: str, batch_item_id: str,
    ) -> dict[str, Any]:
        now = now_ts()
        with self._db.transaction() as conn:
            batch_sql = (
                "SELECT batch_id FROM asset_review_billing_import_batches "
                "WHERE project_id = ? AND batch_id = ?"
            )
            if self._db.dialect == "postgresql":
                batch_sql += " FOR UPDATE"
            if conn.execute(batch_sql, (project_id, batch_id)).fetchone() is None:
                raise LookupError("billing import batch not found")
            item_sql = (
                "SELECT status FROM asset_review_billing_import_batch_items "
                "WHERE project_id = ? AND batch_id = ? AND batch_item_id = ?"
            )
            if self._db.dialect == "postgresql":
                item_sql += " FOR UPDATE"
            item = conn.execute(item_sql, (project_id, batch_id, batch_item_id)).fetchone()
            if item is None:
                raise LookupError("billing import batch item not found")
            if str(item["status"]) != "failed":
                raise ValueError("only failed billing batch items can be retried")
            conn.execute(
                "UPDATE asset_review_billing_import_batch_items "
                "SET status = 'pending', error_message = '', import_id = NULL, "
                "parsed_record_count = NULL, updated_at = ? "
                "WHERE project_id = ? AND batch_id = ? AND batch_item_id = ?",
                (now, project_id, batch_id, batch_item_id),
            )
            counts = conn.execute(
                "SELECT SUM(CASE WHEN status = 'succeeded' THEN 1 ELSE 0 END) AS succeeded, "
                "SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed, "
                "SUM(CASE WHEN status IN ('pending', 'processing') THEN 1 ELSE 0 END) AS active "
                "FROM asset_review_billing_import_batch_items WHERE project_id = ? AND batch_id = ?",
                (project_id, batch_id),
            ).fetchone()
            succeeded = int(counts["succeeded"] or 0)
            failed = int(counts["failed"] or 0)
            active = int(counts["active"] or 0)
            batch_status = ("processing" if succeeded or failed else "pending") if active else (
                "completed" if not failed else "partial" if succeeded else "failed"
            )
            conn.execute(
                "UPDATE asset_review_billing_import_batches SET status = ?, "
                "succeeded_files = ?, failed_files = ?, updated_at = ? "
                "WHERE project_id = ? AND batch_id = ?",
                (batch_status, succeeded, failed, now, project_id, batch_id),
            )
        return self.get_billing_import_batch(project_id=project_id, batch_id=batch_id) or {}

    def recover_stale_billing_import_batch_items(
        self, *, project_id: str, stale_before: int, batch_id: str | None = None,
    ) -> dict[str, Any]:
        if stale_before < 0:
            raise ValueError("stale_before must be non-negative")
        now = now_ts()
        recovered: list[dict[str, str]] = []
        with self._db.transaction() as conn:
            sql = (
                "SELECT batch_id, batch_item_id FROM asset_review_billing_import_batch_items "
                "WHERE project_id = ? AND status = 'processing' AND updated_at <= ?"
            )
            params: list[Any] = [project_id, stale_before]
            if batch_id:
                sql += " AND batch_id = ?"
                params.append(batch_id)
            sql += " ORDER BY updated_at, batch_item_id"
            if self._db.dialect == "postgresql":
                sql += " FOR UPDATE SKIP LOCKED"
            rows = conn.execute(sql, tuple(params)).fetchall()
            for row in rows:
                current_batch_id, item_id = str(row["batch_id"]), str(row["batch_item_id"])
                conn.execute(
                    "UPDATE asset_review_billing_import_batch_items "
                    "SET status = 'pending', error_message = ?, updated_at = ? "
                    "WHERE project_id = ? AND batch_id = ? AND batch_item_id = ? AND status = 'processing'",
                    ("Recovered after processing lease timeout; upload the source file again to resume.", now,
                     project_id, current_batch_id, item_id),
                )
                recovered.append({"batch_id": current_batch_id, "batch_item_id": item_id})
            affected_batches = sorted({item["batch_id"] for item in recovered})
            for current_batch_id in affected_batches:
                counts = conn.execute(
                    "SELECT SUM(CASE WHEN status = 'succeeded' THEN 1 ELSE 0 END) AS succeeded, "
                    "SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed, "
                    "SUM(CASE WHEN status IN ('pending', 'processing') THEN 1 ELSE 0 END) AS active "
                    "FROM asset_review_billing_import_batch_items WHERE project_id = ? AND batch_id = ?",
                    (project_id, current_batch_id),
                ).fetchone()
                succeeded = int(counts["succeeded"] or 0)
                failed = int(counts["failed"] or 0)
                active = int(counts["active"] or 0)
                batch_status = "processing" if active and (succeeded or failed) else "pending" if active else (
                    "completed" if not failed else "partial" if succeeded else "failed"
                )
                conn.execute(
                    "UPDATE asset_review_billing_import_batches SET status = ?, succeeded_files = ?, "
                    "failed_files = ?, updated_at = ? WHERE project_id = ? AND batch_id = ?",
                    (batch_status, succeeded, failed, now, project_id, current_batch_id),
                )
        return {"recovered_count": len(recovered), "items": recovered}

    def create_billing_import(
        self, *, project_id: str, mapping_id: str, imported_by: int,
        source_filename: str, source_sha256: str, records: list[dict[str, Any]],
        source_sheet_name: str = "",
    ) -> dict[str, Any]:
        import re
        from decimal import Decimal, InvalidOperation

        if not re.fullmatch(r"[a-fA-F0-9]{64}", source_sha256):
            raise ValueError("source_sha256 must be a 64-character hexadecimal digest")
        if not source_filename.strip() or len(source_filename) > 255:
            raise ValueError("source_filename is required and must be at most 255 characters")
        if not isinstance(records, list) or not records or len(records) > 10000:
            raise ValueError("records must contain between 1 and 10000 rows")
        mapping = self.get_billing_mapping_profile(project_id=project_id, mapping_id=mapping_id)
        if mapping is None or not mapping["enabled"]:
            raise LookupError("enabled billing mapping profile not found")
        field_map = mapping["mapping"].get("field_map", {})
        provider_key = str(mapping["provider_key"])
        mapping_version = str(mapping["mapping_version"])
        import_id = new_ulid()
        now = now_ts()
        staged: list[dict[str, Any]] = []
        valid_count = 0
        for index, raw in enumerate(records):
            if not isinstance(raw, dict):
                raise ValueError("each billing record must be an object")
            normalized = {
                key: self._billing_mapping_value(raw, source_path)
                for key, source_path in field_map.items()
            }
            errors: list[str] = []
            external_key = str(normalized.get("external_record_key") or "").strip()
            if not external_key:
                external_key = f"row-{index + 1}"
                errors.append("external_record_key is required")
            model_ref = str(normalized.get("model_ref") or "").strip()
            operation = str(normalized.get("operation") or "").strip()
            provider_request_id = str(normalized.get("provider_request_id") or "").strip() or None
            currency = str(normalized.get("currency") or "").strip().upper()
            if len(model_ref) > 256:
                errors.append("model_ref must be at most 256 characters")
            if len(operation) > 128:
                errors.append("operation must be at most 128 characters")
            if provider_request_id is not None and len(provider_request_id) > 256:
                errors.append("provider_request_id must be at most 256 characters")
            occurred_at: int | None = None
            try:
                raw_timestamp = normalized.get("occurred_at")
                if isinstance(raw_timestamp, bool) or (
                    isinstance(raw_timestamp, float) and not raw_timestamp.is_integer()
                ):
                    raise ValueError
                occurred_at = int(raw_timestamp)
                if occurred_at < 0:
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                errors.append("occurred_at must be a non-negative Unix timestamp")
            if not model_ref:
                errors.append("model_ref is required")
            if not operation:
                errors.append("operation is required")
            if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
                errors.append("currency must be a three-letter ASCII code")
            amount: str | None = None
            try:
                parsed_amount = Decimal(str(normalized.get("amount")))
                if not parsed_amount.is_finite() or parsed_amount < 0:
                    raise InvalidOperation
                amount = format(parsed_amount, "f")
                if len(amount) > 64:
                    raise ValueError
            except (InvalidOperation, ValueError):
                errors.append("amount must be a finite non-negative decimal")
            token_values: dict[str, int | None] = {}
            for token_name in ("input_tokens", "output_tokens"):
                raw_token = normalized.get(token_name)
                if raw_token in (None, ""):
                    token_values[token_name] = None
                    continue
                try:
                    if isinstance(raw_token, bool) or (
                        isinstance(raw_token, float) and not raw_token.is_integer()
                    ):
                        raise ValueError
                    token = int(raw_token)
                    if token < 0:
                        raise ValueError
                    token_values[token_name] = token
                except (TypeError, ValueError, OverflowError):
                    token_values[token_name] = None
                    errors.append(f"{token_name} must be a non-negative integer")
            if not external_key or len(external_key) > 256:
                errors.append("external_record_key must be 1 to 256 characters")
            if errors:
                match_status = "ignored"
            else:
                match_status = "pending"
                valid_count += 1
            staged.append({
                "line_id": new_ulid(), "record_index": index,
                "external_record_key": external_key,
                "provider_request_id": provider_request_id,
                "model_ref": model_ref or None, "operation": operation or None,
                "occurred_at": occurred_at, "currency": currency or None,
                "amount": amount, "input_tokens": token_values["input_tokens"],
                "output_tokens": token_values["output_tokens"],
                "raw_record_json": json.dumps(raw, ensure_ascii=False, separators=(",", ":"), default=str),
                "normalized_record_json": json.dumps(normalized, ensure_ascii=False, separators=(",", ":"), default=str),
                "validation_errors_json": json.dumps(errors, ensure_ascii=False),
                "match_status": match_status,
            })
        seen_external_keys: set[str] = set()
        for item in staged:
            key = item["external_record_key"]
            if key in seen_external_keys:
                errors = json.loads(item["validation_errors_json"])
                errors.append("external_record_key is duplicated within this import")
                item["validation_errors_json"] = json.dumps(errors, ensure_ascii=False)
                if item["match_status"] != "ignored":
                    valid_count -= 1
                item["match_status"] = "ignored"
            seen_external_keys.add(key)
        with self._db.transaction() as conn:
            project_sql = "SELECT project_id FROM asset_review_projects WHERE project_id = ?"
            if self._db.dialect == "postgresql":
                project_sql += " FOR UPDATE"
            project_row = conn.execute(project_sql, (project_id,)).fetchone()
            if project_row is None:
                raise LookupError("project not found")
            mapping_sql = (
                "SELECT enabled FROM asset_review_billing_mapping_profiles "
                "WHERE project_id = ? AND mapping_id = ?"
            )
            if self._db.dialect == "postgresql":
                mapping_sql += " FOR SHARE"
            locked_mapping = conn.execute(
                mapping_sql, (project_id, mapping_id)
            ).fetchone()
            if locked_mapping is None or not bool(locked_mapping["enabled"]):
                raise LookupError("enabled billing mapping profile not found")
            existing = conn.execute(
                "SELECT import_id FROM asset_review_billing_imports WHERE project_id = ? "
                "AND provider_key = ? AND source_sha256 = ? AND mapping_version = ? "
                "AND source_sheet_name = ?",
                (project_id, provider_key, source_sha256.lower(), mapping_version, source_sheet_name),
            ).fetchone()
            if existing is not None:
                import_id = str(existing["import_id"])
            else:
                conn.execute(
                    "INSERT INTO asset_review_billing_imports "
                    "(import_id, project_id, mapping_id, provider_key, mapping_version, "
                    "source_filename, source_sha256, source_sheet_name, status, record_count, valid_count, "
                    "invalid_count, imported_by, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'staged', ?, ?, ?, ?, ?, ?)",
                    (import_id, project_id, mapping_id, provider_key, mapping_version,
                     source_filename, source_sha256.lower(), source_sheet_name, len(staged), valid_count,
                     len(staged) - valid_count, imported_by, now, now),
                )
                for item in staged:
                    conn.execute(
                        "INSERT INTO asset_review_billing_import_lines "
                        "(line_id, import_id, project_id, record_index, external_record_key, "
                        "provider_request_id, model_ref, operation, occurred_at, currency, amount, "
                        "input_tokens, output_tokens, raw_record_json, normalized_record_json, "
                        "validation_errors_json, match_status, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (item["line_id"], import_id, project_id, item["record_index"],
                         item["external_record_key"], item["provider_request_id"], item["model_ref"],
                         item["operation"], item["occurred_at"], item["currency"], item["amount"],
                         item["input_tokens"], item["output_tokens"], item["raw_record_json"],
                         item["normalized_record_json"], item["validation_errors_json"],
                         item["match_status"], now),
                    )
        return self.get_billing_import(project_id=project_id, import_id=import_id) or {}

    def get_billing_import(
        self, *, project_id: str, import_id: str
    ) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_billing_imports WHERE project_id = ? AND import_id = ?",
                (project_id, import_id),
            ).fetchone()
        return dict(row) if row is not None else None

    def list_billing_imports(
        self, *, project_id: str, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid billing import pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_imports WHERE project_id = ? "
                "ORDER BY created_at DESC, import_id DESC LIMIT ? OFFSET ?",
                (project_id, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_imports WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        return {"items": [dict(row) for row in rows],
                "total": int(total["total"] if total is not None else 0),
                "limit": limit, "offset": offset}

    def list_unbilled_model_invocations(
        self, *, project_id: str, model_ref: str | None = None,
        pricing_status: str | None = None, created_after: int | None = None,
        created_before: int | None = None, limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        """List project invocations not linked to any billing line, without inferring provider omissions."""
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid unbilled invocation pagination")
        if pricing_status is not None and pricing_status not in {
            "estimated", "usage_incomplete", "pricing_unavailable", "not_estimated"
        }:
            raise ValueError("unsupported pricing status")
        if created_after is not None and created_after < 0:
            raise ValueError("created_after cannot be negative")
        if created_before is not None and created_before < 0:
            raise ValueError("created_before cannot be negative")
        if created_after is not None and created_before is not None and created_after >= created_before:
            raise ValueError("created_after must be earlier than created_before")
        where = [
            "v.project_id = ?",
            "NOT EXISTS (SELECT 1 FROM asset_review_billing_import_lines l "
            "WHERE l.project_id = v.project_id AND l.matched_invocation_id = v.invocation_id)",
        ]
        params: list[Any] = [project_id]
        for column, value in (
            ("v.model_ref", model_ref),
            ("v.pricing_status", pricing_status),
        ):
            if value is not None:
                where.append(f"{column} = ?")
                params.append(value)
        if created_after is not None:
            where.append("v.created_at >= ?")
            params.append(int(created_after))
        if created_before is not None:
            where.append("v.created_at < ?")
            params.append(int(created_before))
        predicate = " AND ".join(where)
        columns = (
            "v.invocation_id, v.report_id, v.workflow_run_id, v.node_execution_id, "
            "v.provider_request_id, v.model_ref, v.operation, v.status, v.latency_ms, "
            "v.input_tokens, v.output_tokens, v.total_tokens, v.pricing_status, "
            "v.pricing_currency, v.total_cost, v.created_at, v.finished_at"
        )
        with self._db.connect() as conn:
            rows = conn.execute(
                f"SELECT {columns} FROM asset_review_model_invocations v WHERE {predicate} "
                "ORDER BY v.created_at DESC, v.invocation_id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_model_invocations v WHERE " + predicate,
                tuple(params),
            ).fetchone()
        return {
            "items": [dict(row) for row in rows],
            "total": int(total["total"] if total is not None else 0),
            "limit": limit,
            "offset": offset,
            "scope": "project",
            "definition": "invocations with no linked billing import line in this project",
        }

    def list_billing_import_lines(
        self, *, project_id: str, import_id: str, match_status: str | None = None,
        limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid billing import line pagination")
        if match_status is not None and match_status not in {
            "pending", "matched", "ambiguous", "unmatched", "mismatch", "ignored"
        }:
            raise ValueError("unsupported billing line match status")
        where = ["project_id = ?", "import_id = ?"]
        params: list[Any] = [project_id, import_id]
        if match_status is not None:
            where.append("match_status = ?")
            params.append(match_status)
        predicate = " AND ".join(where)
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_import_lines WHERE " + predicate
                + " ORDER BY record_index LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_import_lines WHERE " + predicate,
                tuple(params),
            ).fetchone()
        items: list[dict[str, Any]] = []
        candidate_ids: set[str] = set()
        for row in rows:
            item = dict(row)
            item["raw_record"] = json.loads(item.pop("raw_record_json"))
            item["normalized_record"] = json.loads(item.pop("normalized_record_json"))
            item["validation_errors"] = json.loads(item.pop("validation_errors_json"))
            item["discrepancy"] = json.loads(item.pop("discrepancy_json"))
            raw_candidate_ids = item["discrepancy"].get("candidate_invocation_ids", [])
            item["candidate_invocations"] = []
            if isinstance(raw_candidate_ids, list):
                candidate_ids.update(
                    str(value) for value in raw_candidate_ids[:50] if value
                )
            items.append(item)
        if candidate_ids:
            placeholders = ", ".join("?" for _ in candidate_ids)
            with self._db.connect() as conn:
                candidates = conn.execute(
                    "SELECT invocation_id, provider_request_id, model_ref, operation, "
                    "status, created_at, finished_at, input_tokens, output_tokens, total_tokens, "
                    "pricing_status, pricing_currency, total_cost "
                    "FROM asset_review_model_invocations WHERE project_id = ? "
                    f"AND invocation_id IN ({placeholders}) "
                    "ORDER BY created_at, invocation_id",
                    (project_id, *sorted(candidate_ids)),
                ).fetchall()
            candidate_by_id = {str(row["invocation_id"]): dict(row) for row in candidates}
            for item in items:
                requested = item["discrepancy"].get("candidate_invocation_ids", [])
                if isinstance(requested, list):
                    item["candidate_invocations"] = [
                        candidate_by_id[str(invocation_id)]
                        for invocation_id in requested[:50]
                        if str(invocation_id) in candidate_by_id
                    ]
        return {"items": items, "total": int(total["total"] if total is not None else 0),
                "limit": limit, "offset": offset}

    def reconcile_billing_import(
        self, *, project_id: str, import_id: str, actor_user_id: int,
    ) -> dict[str, Any]:
        """Match staged billing rows only on an exact provider request identifier."""
        from decimal import Decimal, InvalidOperation

        ts = now_ts()
        counts = {"matched": 0, "ambiguous": 0, "unmatched": 0, "mismatch": 0}
        with self._db.transaction() as conn:
            import_sql = "SELECT * FROM asset_review_billing_imports WHERE project_id = ? AND import_id = ?"
            if self._db.dialect == "postgresql":
                import_sql += " FOR UPDATE"
            import_row = conn.execute(import_sql, (project_id, import_id)).fetchone()
            if import_row is None:
                raise LookupError("billing import not found")
            mapping_row = conn.execute(
                "SELECT mapping_json FROM asset_review_billing_mapping_profiles WHERE project_id = ? AND mapping_id = ?",
                (project_id, str(import_row["mapping_id"])),
            ).fetchone()
            if mapping_row is None:
                raise LookupError("billing mapping profile not found")
            mapping = json.loads(mapping_row["mapping_json"] or "{}")
            provider_name = str(mapping.get("model_provider_name") or "").strip()
            pending = conn.execute(
                "SELECT * FROM asset_review_billing_import_lines WHERE project_id = ? "
                "AND import_id = ? AND match_status = 'pending' ORDER BY record_index",
                (project_id, import_id),
            ).fetchall()
            for line in pending:
                line_id = str(line["line_id"])
                request_id = str(line["provider_request_id"] or "").strip()
                status, invocation_id = "unmatched", None
                details: dict[str, Any] = {
                    "strategy": "exact_provider_request_id",
                    "provider_key": str(import_row["provider_key"]),
                    "model_provider_name": provider_name,
                }
                if not provider_name:
                    details["reason"] = "model_provider_association_missing"
                elif not request_id:
                    details["reason"] = "provider_request_id_missing"
                else:
                    candidates = conn.execute(
                        "SELECT * FROM asset_review_model_invocations "
                        "WHERE project_id = ? AND provider_request_id = ? ORDER BY created_at, invocation_id",
                        (project_id, request_id),
                    ).fetchall()
                    details["candidate_count"] = len(candidates)
                    if len(candidates) > 1:
                        status = "ambiguous"
                        details["reason"] = "provider_request_id_not_unique"
                        details["candidate_invocation_ids"] = [str(x["invocation_id"]) for x in candidates[:50]]
                    elif not candidates:
                        details["reason"] = "no_invocation_with_provider_request_id"
                    else:
                        candidate = candidates[0]
                        invocation_id = str(candidate["invocation_id"])
                        mismatches: list[str] = []
                        if not str(candidate["model_ref"] or "").casefold().startswith(provider_name.casefold() + "/"):
                            mismatches.append("model_provider_name")
                        if str(candidate["model_ref"] or "") != str(line["model_ref"] or ""):
                            mismatches.append("model_ref")
                        if str(candidate["operation"] or "") != str(line["operation"] or ""):
                            mismatches.append("operation")
                        for token_name in ("input_tokens", "output_tokens"):
                            left, right = line[token_name], candidate[token_name]
                            if left is not None and right is not None and int(left) != int(right):
                                mismatches.append(token_name)
                        duplicate_link = conn.execute(
                            "SELECT line_id FROM asset_review_billing_import_lines "
                            "WHERE project_id = ? AND matched_invocation_id = ? "
                            "AND line_id <> ? AND match_status IN ('matched', 'mismatch') LIMIT 1",
                            (project_id, invocation_id, line_id),
                        ).fetchone()
                        if duplicate_link is not None:
                            mismatches.append("invocation_already_linked")
                        details["metadata_mismatches"] = mismatches
                        if mismatches:
                            status = "mismatch"
                            details["reason"] = "invocation_metadata_mismatch"
                        else:
                            status = "matched"
                            details["reason"] = "unique_exact_request_id_match"
                            pricing_status = str(candidate["pricing_status"] or "")
                            pricing_currency = str(candidate["pricing_currency"] or "").upper()
                            billing_currency = str(line["currency"] or "").upper()
                            estimated_cost = candidate["total_cost"]
                            if pricing_status == "estimated" and estimated_cost is not None:
                                if pricing_currency != billing_currency:
                                    details["cost_comparison"] = {
                                        "status": "currency_mismatch",
                                        "billing_currency": billing_currency,
                                        "estimated_currency": pricing_currency,
                                    }
                                else:
                                    try:
                                        variance = Decimal(str(line["amount"])) - Decimal(str(estimated_cost))
                                        details["cost_comparison"] = {
                                            "status": "compared", "currency": billing_currency,
                                            "billing_amount": str(line["amount"]),
                                            "estimated_amount": str(estimated_cost),
                                            "variance": format(variance, "f"),
                                        }
                                    except (InvalidOperation, ValueError):
                                        details["cost_comparison"] = {"status": "unavailable", "reason": "invalid_decimal_amount"}
                            else:
                                details["cost_comparison"] = {
                                    "status": "unavailable", "reason": "invocation_cost_not_estimated",
                                    "pricing_status": pricing_status,
                                }
                updated = conn.execute(
                    "UPDATE asset_review_billing_import_lines SET match_status = ?, "
                    "matched_invocation_id = ?, discrepancy_json = ? WHERE project_id = ? "
                    "AND import_id = ? AND line_id = ? AND match_status = 'pending'",
                    (status, invocation_id, json.dumps(details, ensure_ascii=False, sort_keys=True),
                     project_id, import_id, line_id),
                )
                if updated.rowcount != 1:
                    continue
                counts[status] += 1
                conn.execute(
                    "INSERT INTO asset_review_billing_reconciliation_events "
                    "(event_id, project_id, import_id, line_id, event_type, from_status, to_status, "
                    "invocation_id, details_json, actor_user_id, created_at) "
                    "VALUES (?, ?, ?, ?, 'automatic_match_evaluated', 'pending', ?, ?, ?, ?, ?)",
                    (new_ulid(), project_id, import_id, line_id, status, invocation_id,
                     json.dumps(details, ensure_ascii=False, sort_keys=True), actor_user_id, ts),
                )
            remaining = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_import_lines "
                "WHERE project_id = ? AND import_id = ? AND match_status = 'pending'",
                (project_id, import_id),
            ).fetchone()
            if int(remaining["total"] or 0) == 0:
                conn.execute(
                    "UPDATE asset_review_billing_imports SET status = 'reconciled', updated_at = ? "
                    "WHERE project_id = ? AND import_id = ? AND status = 'staged'",
                    (ts, project_id, import_id),
                )
        return {"import": self.get_billing_import(project_id=project_id, import_id=import_id), "counts": counts}

    def review_billing_import_line(
        self, *, project_id: str, import_id: str, line_id: str,
        actor_user_id: int, decision: str, rationale: str,
        invocation_id: str | None = None,
    ) -> dict[str, Any]:
        """Apply an explicit human billing-line decision and append an audit event."""
        if decision not in {"confirm", "reject"}:
            raise ValueError("unsupported billing review decision")
        rationale = rationale.strip()
        if not rationale or len(rationale) > 4000:
            raise ValueError("a review rationale of 1 to 4000 characters is required")
        if decision == "confirm" and not invocation_id:
            raise ValueError("invocation_id is required to confirm a billing match")
        if decision == "reject" and invocation_id is not None:
            raise ValueError("invocation_id must be omitted when rejecting a billing line")
        with self._db.transaction() as conn:
            import_sql = (
                "SELECT import_id FROM asset_review_billing_imports "
                "WHERE project_id = ? AND import_id = ?"
            )
            line_sql = (
                "SELECT * FROM asset_review_billing_import_lines "
                "WHERE project_id = ? AND import_id = ? AND line_id = ?"
            )
            if self._db.dialect == "postgresql":
                import_sql += " FOR UPDATE"
                line_sql += " FOR UPDATE"
            if conn.execute(import_sql, (project_id, import_id)).fetchone() is None:
                raise LookupError("billing import not found")
            line = conn.execute(line_sql, (project_id, import_id, line_id)).fetchone()
            if line is None:
                raise LookupError("billing import line not found")
            previous = str(line["match_status"])
            if previous == "pending":
                raise ValueError("pending lines must be reconciled before human review")
            selected_invocation_id = None
            if decision == "confirm":
                invocation_sql = (
                    "SELECT invocation_id FROM asset_review_model_invocations "
                    "WHERE project_id = ? AND invocation_id = ?"
                )
                if self._db.dialect == "postgresql":
                    invocation_sql += " FOR UPDATE"
                invocation = conn.execute(
                    invocation_sql, (project_id, invocation_id),
                ).fetchone()
                if invocation is None:
                    raise LookupError("model invocation not found in this project")
                duplicate = conn.execute(
                    "SELECT line_id FROM asset_review_billing_import_lines "
                    "WHERE project_id = ? AND matched_invocation_id = ? AND line_id <> ? "
                    "AND match_status = 'matched' LIMIT 1",
                    (project_id, invocation_id, line_id),
                ).fetchone()
                if duplicate is not None:
                    raise ValueError("model invocation is already confirmed against another billing line")
                selected_invocation_id = str(invocation["invocation_id"])
                target, event_type = "matched", "manual_match_confirmed"
            else:
                target, event_type = "ignored", "manual_match_rejected"
            details = {
                "decision": decision, "rationale": rationale,
                "previous_invocation_id": line["matched_invocation_id"],
                "selected_invocation_id": selected_invocation_id,
                "previous_discrepancy": json.loads(line["discrepancy_json"] or "{}"),
            }
            conn.execute(
                "UPDATE asset_review_billing_import_lines SET match_status = ?, "
                "matched_invocation_id = ?, discrepancy_json = ? "
                "WHERE project_id = ? AND import_id = ? AND line_id = ? AND match_status = ?",
                (target, selected_invocation_id,
                 json.dumps({**details, "review": "human_decision"}, ensure_ascii=False, sort_keys=True),
                 project_id, import_id, line_id, previous),
            )
            conn.execute(
                "INSERT INTO asset_review_billing_reconciliation_events "
                "(event_id, project_id, import_id, line_id, event_type, from_status, to_status, "
                "invocation_id, details_json, actor_user_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_ulid(), project_id, import_id, line_id, event_type, previous, target,
                 selected_invocation_id, json.dumps(details, ensure_ascii=False, sort_keys=True),
                 actor_user_id, now_ts()),
            )
            updated = conn.execute(
                "SELECT * FROM asset_review_billing_import_lines "
                "WHERE project_id = ? AND import_id = ? AND line_id = ?",
                (project_id, import_id, line_id),
            ).fetchone()
        result = dict(updated)
        result["raw_record"] = json.loads(result.pop("raw_record_json"))
        result["normalized_record"] = json.loads(result.pop("normalized_record_json"))
        result["validation_errors"] = json.loads(result.pop("validation_errors_json"))
        result["discrepancy"] = json.loads(result.pop("discrepancy_json"))
        return result

    def generate_billing_review_tasks(
        self, *, project_id: str, actor_user_id: int, import_id: str | None = None,
        task_type: str | None = None,
    ) -> dict[str, int]:
        """Idempotently create actionable tasks, applying an explicitly selected SLA."""
        normalized_task_type = (task_type or "").strip() or None
        if normalized_task_type is not None and len(normalized_task_type) > 128:
            raise ValueError("task_type cannot exceed 128 characters")
        created_at = now_ts()
        created = 0
        sla_assigned = 0
        with self._db.transaction() as conn:
            policy = None
            if normalized_task_type is not None:
                policy = conn.execute(
                    "SELECT policy_id, duration_seconds FROM asset_review_billing_sla_policies "
                    "WHERE project_id = ? AND task_type = ? AND enabled = ?",
                    (project_id, normalized_task_type, True if self._db.dialect == "postgresql" else 1),
                ).fetchone()
                if policy is None:
                    raise ValueError("no enabled SLA policy exists for the selected task_type")
            if import_id is not None:
                found = conn.execute(
                    "SELECT 1 FROM asset_review_billing_imports WHERE project_id = ? AND import_id = ?",
                    (project_id, import_id),
                ).fetchone()
                if found is None:
                    raise LookupError("billing import not found")
            where = ["l.project_id = ?", "l.match_status IN ('ambiguous', 'unmatched', 'mismatch')"]
            params: list[Any] = [project_id]
            if import_id is not None:
                where.append("l.import_id = ?")
                params.append(import_id)
            rows = conn.execute(
                "SELECT l.line_id, l.import_id FROM asset_review_billing_import_lines l "
                f"WHERE {' AND '.join(where)} ORDER BY l.created_at, l.line_id",
                tuple(params),
            ).fetchall()
            for row in rows:
                task_id = new_ulid()
                due_at = created_at + int(policy["duration_seconds"]) if policy is not None else None
                result = conn.execute(
                    "INSERT INTO asset_review_billing_review_tasks "
                    "(task_id, project_id, import_id, line_id, status, created_by, created_at, updated_at, "
                    "task_type, sla_policy_id, due_at) "
                    "VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(project_id, line_id) DO NOTHING",
                    (task_id, project_id, row["import_id"], row["line_id"], actor_user_id,
                     created_at, created_at, normalized_task_type,
                     str(policy["policy_id"]) if policy is not None else None, due_at),
                )
                if result.rowcount:
                    created += 1
                    if policy is not None:
                        sla_assigned += 1
                    conn.execute(
                        "INSERT INTO asset_review_billing_review_task_events "
                        "(event_id, task_id, project_id, actor_user_id, event_type, to_status, comment, created_at) "
                        "VALUES (?, ?, ?, ?, 'created', 'open', '', ?)",
                        (new_ulid(), task_id, project_id, actor_user_id, created_at),
                    )
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_review_tasks WHERE project_id = ? "
                + ("AND import_id = ?" if import_id is not None else ""),
                (project_id, import_id) if import_id is not None else (project_id,),
            ).fetchone()
        result = {"created": created, "total": int(total["total"] if total is not None else 0)}
        if normalized_task_type is not None:
            result["sla_assigned"] = sla_assigned
        return result

    def bulk_assign_billing_review_tasks(
        self, *, project_id: str, actor_user_id: int,
        task_ids: list[str], assigned_to: int, comment: str = "",
    ) -> dict[str, int]:
        """Assign a bounded set of active tasks atomically and append task events."""
        normalized_ids = list(dict.fromkeys(str(value).strip() for value in task_ids if str(value).strip()))
        if not normalized_ids or len(normalized_ids) > 100 or len(normalized_ids) != len(task_ids):
            raise ValueError("task_ids must contain 1 to 100 unique non-empty task IDs")
        comment = comment.strip()
        if len(comment) > 4000:
            raise ValueError("task comment cannot exceed 4000 characters")
        placeholders = ", ".join("?" for _ in normalized_ids)
        with self._db.transaction() as conn:
            query = (
                "SELECT task_id, status, assigned_to FROM asset_review_billing_review_tasks "
                f"WHERE project_id = ? AND task_id IN ({placeholders}) ORDER BY task_id"
            )
            if self._db.dialect == "postgresql":
                query += " FOR UPDATE"
            rows = conn.execute(query, (project_id, *normalized_ids)).fetchall()
            if len(rows) != len(normalized_ids):
                raise LookupError("one or more billing review tasks were not found in this project")
            invalid = [
                str(row["task_id"]) for row in rows
                if row["status"] in {"completed", "cancelled"}
            ]
            if invalid:
                raise ValueError("completed or cancelled tasks cannot be bulk assigned")
            now = now_ts()
            updated = 0
            unchanged = 0
            for row in rows:
                task_id = str(row["task_id"])
                previous_status = str(row["status"])
                previous_assignee = row["assigned_to"]
                next_status = "assigned" if previous_status == "open" else previous_status
                if previous_assignee == assigned_to and previous_status == next_status:
                    unchanged += 1
                    continue
                conn.execute(
                    "UPDATE asset_review_billing_review_tasks SET assigned_to = ?, status = ?, "
                    "updated_at = ? WHERE project_id = ? AND task_id = ?",
                    (assigned_to, next_status, now, project_id, task_id),
                )
                conn.execute(
                    "INSERT INTO asset_review_billing_review_task_events "
                    "(event_id, task_id, project_id, actor_user_id, event_type, from_status, to_status, "
                    "from_assignee, to_assignee, comment, created_at) "
                    "VALUES (?, ?, ?, ?, 'assigned', ?, ?, ?, ?, ?, ?)",
                    (new_ulid(), task_id, project_id, actor_user_id, previous_status,
                     next_status, previous_assignee, assigned_to, comment, now),
                )
                if previous_status != next_status:
                    conn.execute(
                        "INSERT INTO asset_review_billing_review_task_events "
                        "(event_id, task_id, project_id, actor_user_id, event_type, from_status, to_status, "
                        "from_assignee, to_assignee, comment, created_at) "
                        "VALUES (?, ?, ?, ?, 'status_changed', ?, ?, ?, ?, ?, ?)",
                        (new_ulid(), task_id, project_id, actor_user_id, previous_status,
                         next_status, previous_assignee, assigned_to, comment, now),
                    )
                updated += 1
        return {"updated": updated, "unchanged": unchanged, "total": len(normalized_ids)}

    def list_billing_review_tasks(
        self, *, project_id: str, status: str | None = None,
        assigned_to: int | None = None, import_id: str | None = None,
        limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid billing review task pagination")
        allowed = {"open", "assigned", "in_progress", "completed", "cancelled"}
        if status is not None and status not in allowed:
            raise ValueError("unsupported billing review task status")
        where = ["t.project_id = ?"]
        params: list[Any] = [project_id]
        for column, value in (
            ("t.status", status), ("t.assigned_to", assigned_to), ("t.import_id", import_id),
        ):
            if value is not None:
                where.append(f"{column} = ?")
                params.append(value)
        predicate = " AND ".join(where)
        select = (
            "SELECT t.task_id, t.project_id, t.import_id, t.line_id, t.status, "
            "t.assigned_to, t.created_by, t.created_at, t.updated_at, t.completed_at, "
            "t.task_type, t.sla_policy_id, t.due_at, "
            "u.username AS assignee_username, l.record_index, l.external_record_key, "
            "l.provider_request_id, l.model_ref, l.operation, l.occurred_at, l.currency, "
            "l.amount, l.input_tokens, l.output_tokens, l.match_status, l.discrepancy_json, "
            "i.provider_key, i.source_filename "
            "FROM asset_review_billing_review_tasks t "
            "JOIN asset_review_billing_import_lines l ON l.project_id = t.project_id "
            "AND l.import_id = t.import_id AND l.line_id = t.line_id "
            "JOIN asset_review_billing_imports i ON i.project_id = t.project_id "
            "AND i.import_id = t.import_id "
            "LEFT JOIN users u ON u.id = t.assigned_to "
            f"WHERE {predicate}"
        )
        with self._db.connect() as conn:
            rows = conn.execute(
                select + " ORDER BY CASE t.status WHEN 'open' THEN 0 WHEN 'assigned' THEN 1 "
                "WHEN 'in_progress' THEN 2 ELSE 3 END, t.updated_at, t.task_id LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_review_tasks t WHERE " + predicate,
                tuple(params),
            ).fetchone()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["discrepancy"] = json.loads(item.pop("discrepancy_json") or "{}")
            items.append(item)
        return {"items": items, "total": int(total["total"] if total is not None else 0),
                "limit": limit, "offset": offset}

    def get_billing_review_task(self, *, project_id: str, task_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT t.*, l.match_status AS line_match_status FROM "
                "asset_review_billing_review_tasks t JOIN asset_review_billing_import_lines l "
                "ON l.project_id = t.project_id AND l.import_id = t.import_id AND l.line_id = t.line_id "
                "WHERE t.project_id = ? AND t.task_id = ?",
                (project_id, task_id),
            ).fetchone()
        return self._dict(row)

    def get_billing_review_task_detail(
        self, *, project_id: str, task_id: str,
    ) -> dict[str, Any] | None:
        """Return a project-scoped task with its source line and candidate evidence."""
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT t.task_id, t.project_id, t.import_id, t.line_id, t.status, "
                "t.assigned_to, t.created_by, t.created_at, t.updated_at, t.completed_at, "
                "t.task_type, t.sla_policy_id, t.due_at, "
                "u.username AS assignee_username, l.record_index, l.external_record_key, "
                "l.provider_request_id, l.model_ref, l.operation, l.occurred_at, l.currency, "
                "l.amount, l.input_tokens, l.output_tokens, l.match_status, l.discrepancy_json, "
                "l.raw_record_json, l.normalized_record_json, l.validation_errors_json, "
                "l.matched_invocation_id, i.provider_key, i.source_filename "
                "FROM asset_review_billing_review_tasks t "
                "JOIN asset_review_billing_import_lines l ON l.project_id = t.project_id "
                "AND l.import_id = t.import_id AND l.line_id = t.line_id "
                "JOIN asset_review_billing_imports i ON i.project_id = t.project_id "
                "AND i.import_id = t.import_id "
                "LEFT JOIN users u ON u.id = t.assigned_to "
                "WHERE t.project_id = ? AND t.task_id = ?",
                (project_id, task_id),
            ).fetchone()
            if row is None:
                return None
            item = dict(row)
            line = {
                "line_id": item.pop("line_id"),
                "record_index": item.pop("record_index"),
                "external_record_key": item.pop("external_record_key"),
                "provider_request_id": item.pop("provider_request_id"),
                "model_ref": item.pop("model_ref"),
                "operation": item.pop("operation"),
                "occurred_at": item.pop("occurred_at"),
                "currency": item.pop("currency"),
                "amount": item.pop("amount"),
                "input_tokens": item.pop("input_tokens"),
                "output_tokens": item.pop("output_tokens"),
                "match_status": item.pop("match_status"),
                "matched_invocation_id": item.pop("matched_invocation_id"),
                "raw_record": json.loads(item.pop("raw_record_json") or "{}"),
                "normalized_record": json.loads(item.pop("normalized_record_json") or "{}"),
                "validation_errors": json.loads(item.pop("validation_errors_json") or "[]"),
                "discrepancy": json.loads(item.pop("discrepancy_json") or "{}"),
            }
        candidate_ids = line["discrepancy"].get("candidate_invocation_ids", [])
        line["candidate_invocations"] = []
        if isinstance(candidate_ids, list):
            normalized_ids = list(dict.fromkeys(str(value) for value in candidate_ids[:50] if value))
            if normalized_ids:
                placeholders = ", ".join("?" for _ in normalized_ids)
                with self._db.connect() as conn:
                    candidates = conn.execute(
                        "SELECT invocation_id, provider_request_id, model_ref, operation, status, "
                        "created_at, finished_at, input_tokens, output_tokens, total_tokens, "
                        "pricing_status, pricing_currency, total_cost "
                        "FROM asset_review_model_invocations WHERE project_id = ? "
                        f"AND invocation_id IN ({placeholders}) ORDER BY created_at, invocation_id",
                        (project_id, *normalized_ids),
                    ).fetchall()
                by_id = {str(candidate["invocation_id"]): dict(candidate) for candidate in candidates}
                line["candidate_invocations"] = [
                    by_id[invocation_id] for invocation_id in normalized_ids if invocation_id in by_id
                ]
        item["billing_line"] = line
        return item

    def update_billing_review_task(
        self, *, project_id: str, task_id: str, actor_user_id: int,
        assigned_to: int | None = None, update_assignee: bool = False,
        status: str | None = None, comment: str = "",
    ) -> dict[str, Any]:
        allowed = {"open", "assigned", "in_progress", "completed", "cancelled"}
        if status is not None and status not in allowed:
            raise ValueError("unsupported billing review task status")
        comment = comment.strip()
        if len(comment) > 4000:
            raise ValueError("task comment cannot exceed 4000 characters")
        with self._db.transaction() as conn:
            query = (
                "SELECT t.*, l.match_status AS line_match_status FROM "
                "asset_review_billing_review_tasks t JOIN asset_review_billing_import_lines l "
                "ON l.project_id = t.project_id AND l.import_id = t.import_id AND l.line_id = t.line_id "
                "WHERE t.project_id = ? AND t.task_id = ?"
            )
            if self._db.dialect == "postgresql":
                query += " FOR UPDATE OF t"
            row = conn.execute(query, (project_id, task_id)).fetchone()
            if row is None:
                raise LookupError("billing review task not found")
            previous_status = str(row["status"])
            previous_assignee = row["assigned_to"]
            next_assignee = assigned_to if update_assignee else previous_assignee
            next_status = status if status is not None else previous_status
            if update_assignee and next_assignee is not None and next_status == "open":
                next_status = "assigned"
            if update_assignee and next_assignee is None and next_status == "assigned":
                next_status = "open"
            if next_status in {"assigned", "in_progress"} and next_assignee is None:
                raise ValueError("an assignee is required for assigned or in-progress tasks")
            if next_status == "completed" and row["line_match_status"] not in {"matched", "ignored"}:
                raise ValueError("billing line must be manually confirmed or rejected before completing the task")
            if previous_status == "cancelled" and next_status != "cancelled":
                raise ValueError("cancelled billing review tasks cannot be reopened")
            if previous_status == "completed" and next_status not in {"completed", "open"}:
                raise ValueError("completed billing review tasks can only remain completed or be reopened")
            now = now_ts()
            completed_at = now if next_status == "completed" else (
                None if next_status == "open" else row["completed_at"]
            )
            conn.execute(
                "UPDATE asset_review_billing_review_tasks SET assigned_to = ?, status = ?, "
                "updated_at = ?, completed_at = ? WHERE project_id = ? AND task_id = ?",
                (next_assignee, next_status, now, completed_at, project_id, task_id),
            )
            if previous_assignee != next_assignee:
                conn.execute(
                    "INSERT INTO asset_review_billing_review_task_events "
                    "(event_id, task_id, project_id, actor_user_id, event_type, from_status, to_status, "
                    "from_assignee, to_assignee, comment, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (new_ulid(), task_id, project_id, actor_user_id,
                     "assigned" if next_assignee is not None else "unassigned",
                     previous_status, next_status, previous_assignee, next_assignee, comment, now),
                )
            if previous_status != next_status:
                conn.execute(
                    "INSERT INTO asset_review_billing_review_task_events "
                    "(event_id, task_id, project_id, actor_user_id, event_type, from_status, to_status, "
                    "from_assignee, to_assignee, comment, created_at) "
                    "VALUES (?, ?, ?, ?, 'status_changed', ?, ?, ?, ?, ?, ?)",
                    (new_ulid(), task_id, project_id, actor_user_id, previous_status, next_status,
                     previous_assignee, next_assignee, comment, now),
                )
            updated = conn.execute(
                "SELECT * FROM asset_review_billing_review_tasks WHERE project_id = ? AND task_id = ?",
                (project_id, task_id),
            ).fetchone()
        return dict(updated)

    def list_billing_review_task_events(
        self, *, project_id: str, task_id: str, limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid billing review task event pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_review_task_events "
                "WHERE project_id = ? AND task_id = ? ORDER BY created_at DESC, event_id DESC "
                "LIMIT ? OFFSET ?",
                (project_id, task_id, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_review_task_events "
                "WHERE project_id = ? AND task_id = ?",
                (project_id, task_id),
            ).fetchone()
        return {"items": [dict(row) for row in rows],
                "total": int(total["total"] if total is not None else 0),
                "limit": limit, "offset": offset}

    def create_billing_review_task_note(
        self, *, project_id: str, task_id: str, note_id: str,
        created_by: int, note_type: str, content: str,
        parent_note_id: str | None = None,
        evidence_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        allowed_types = {"review", "reply", "decision"}
        if note_type not in allowed_types:
            raise ValueError("unsupported billing review note type")
        content = content.strip()
        if not content or len(content) > 10000:
            raise ValueError("billing review note must contain 1 to 10000 characters")
        normalized_evidence_ids = list(dict.fromkeys(evidence_ids or []))
        if len(normalized_evidence_ids) > 50:
            raise ValueError("a billing review note can reference at most 50 evidence files")
        if evidence_ids is not None and len(normalized_evidence_ids) != len(evidence_ids):
            raise ValueError("evidence IDs must be unique")
        now = now_ts()
        with self._db.transaction() as conn:
            task = conn.execute(
                "SELECT task_id FROM asset_review_billing_review_tasks "
                "WHERE project_id = ? AND task_id = ?",
                (project_id, task_id),
            ).fetchone()
            if task is None:
                raise LookupError("billing review task not found")
            if parent_note_id is not None:
                parent = conn.execute(
                    "SELECT note_id FROM asset_review_billing_review_task_notes "
                    "WHERE project_id = ? AND task_id = ? AND note_id = ?",
                    (project_id, task_id, parent_note_id),
                ).fetchone()
                if parent is None:
                    raise LookupError("parent billing review note not found")
            if normalized_evidence_ids:
                placeholders = ", ".join("?" for _ in normalized_evidence_ids)
                evidence_rows = conn.execute(
                    "SELECT evidence_id FROM asset_review_billing_review_task_evidence "
                    f"WHERE project_id = ? AND task_id = ? AND evidence_id IN ({placeholders})",
                    (project_id, task_id, *normalized_evidence_ids),
                ).fetchall()
                found = {str(row["evidence_id"]) for row in evidence_rows}
                missing = set(normalized_evidence_ids) - found
                if missing:
                    raise LookupError("one or more billing review evidence files were not found")
            conn.execute(
                "INSERT INTO asset_review_billing_review_task_notes "
                "(note_id, project_id, task_id, parent_note_id, note_type, content, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (note_id, project_id, task_id, parent_note_id, note_type, content, created_by, now),
            )
            for evidence_id in normalized_evidence_ids:
                conn.execute(
                    "INSERT INTO asset_review_billing_review_task_note_evidence "
                    "(note_id, evidence_id, project_id, task_id, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (note_id, evidence_id, project_id, task_id, now),
                )
            row = conn.execute(
                "SELECT * FROM asset_review_billing_review_task_notes "
                "WHERE project_id = ? AND task_id = ? AND note_id = ?",
                (project_id, task_id, note_id),
            ).fetchone()
            links = conn.execute(
                "SELECT e.evidence_id, e.filename, e.sha256, e.byte_size "
                "FROM asset_review_billing_review_task_note_evidence ne "
                "JOIN asset_review_billing_review_task_evidence e "
                "ON e.evidence_id = ne.evidence_id AND e.project_id = ne.project_id "
                "AND e.task_id = ne.task_id "
                "WHERE ne.project_id = ? AND ne.task_id = ? AND ne.note_id = ? "
                "ORDER BY e.created_at, e.evidence_id",
                (project_id, task_id, note_id),
            ).fetchall()
        result = dict(row)
        result["evidence"] = [dict(item) for item in links]
        return result

    def list_billing_review_task_notes(
        self, *, project_id: str, task_id: str, limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid billing review note pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_review_task_notes "
                "WHERE project_id = ? AND task_id = ? "
                "ORDER BY created_at DESC, note_id DESC LIMIT ? OFFSET ?",
                (project_id, task_id, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_review_task_notes "
                "WHERE project_id = ? AND task_id = ?",
                (project_id, task_id),
            ).fetchone()
            items = []
            for row in rows:
                item = dict(row)
                links = conn.execute(
                    "SELECT e.evidence_id, e.filename, e.sha256, e.byte_size "
                    "FROM asset_review_billing_review_task_note_evidence ne "
                    "JOIN asset_review_billing_review_task_evidence e "
                    "ON e.evidence_id = ne.evidence_id AND e.project_id = ne.project_id "
                    "AND e.task_id = ne.task_id "
                    "WHERE ne.project_id = ? AND ne.task_id = ? AND ne.note_id = ? "
                    "ORDER BY e.created_at, e.evidence_id",
                    (project_id, task_id, item["note_id"]),
                ).fetchall()
                item["evidence"] = [dict(link) for link in links]
                items.append(item)
        return {
            "items": items,
            "total": int(total["total"] if total is not None else 0),
            "limit": limit,
            "offset": offset,
        }

    def create_billing_review_task_evidence(
        self, *, project_id: str, task_id: str, evidence_id: str,
        uploaded_by: int, filename: str, media_type: str, byte_size: int,
        sha256: str, storage_key: str, description: str = "",
    ) -> dict[str, Any]:
        if not filename or len(filename) > 255:
            raise ValueError("invalid evidence filename")
        if not media_type or len(media_type) > 255:
            raise ValueError("invalid evidence media type")
        if (
            not isinstance(byte_size, int)
            or isinstance(byte_size, bool)
            or byte_size <= 0
        ):
            raise ValueError("evidence byte size must be positive")
        if len(sha256) != 64 or any(
            char not in "0123456789abcdef" for char in sha256
        ):
            raise ValueError("invalid evidence SHA-256")
        description = description.strip()
        if len(description) > 2000:
            raise ValueError("evidence description cannot exceed 2000 characters")
        now = now_ts()
        with self._db.transaction() as conn:
            task = conn.execute(
                "SELECT task_id FROM asset_review_billing_review_tasks "
                "WHERE project_id = ? AND task_id = ?",
                (project_id, task_id),
            ).fetchone()
            if task is None:
                raise LookupError("billing review task not found")
            conn.execute(
                "INSERT INTO asset_review_billing_review_task_evidence "
                "(evidence_id, project_id, task_id, uploaded_by, filename, media_type, "
                "byte_size, sha256, storage_key, description, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (evidence_id, project_id, task_id, uploaded_by, filename, media_type,
                 byte_size, sha256, storage_key, description, now),
            )
            row = conn.execute(
                "SELECT evidence_id, project_id, task_id, uploaded_by, filename, media_type, "
                "byte_size, sha256, description, created_at "
                "FROM asset_review_billing_review_task_evidence "
                "WHERE project_id = ? AND task_id = ? AND evidence_id = ?",
                (project_id, task_id, evidence_id),
            ).fetchone()
        return dict(row)

    def get_billing_review_task_evidence(
        self, *, project_id: str, task_id: str, evidence_id: str,
    ) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_billing_review_task_evidence "
                "WHERE project_id = ? AND task_id = ? AND evidence_id = ?",
                (project_id, task_id, evidence_id),
            ).fetchone()
        return self._dict(row)

    def list_billing_review_task_evidence(
        self, *, project_id: str, task_id: str, limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid billing review evidence pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT evidence_id, project_id, task_id, uploaded_by, filename, media_type, "
                "byte_size, sha256, description, created_at "
                "FROM asset_review_billing_review_task_evidence "
                "WHERE project_id = ? AND task_id = ? "
                "ORDER BY created_at DESC, evidence_id DESC LIMIT ? OFFSET ?",
                (project_id, task_id, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_review_task_evidence "
                "WHERE project_id = ? AND task_id = ?",
                (project_id, task_id),
            ).fetchone()
        return {
            "items": [dict(row) for row in rows],
            "total": int(total["total"] if total is not None else 0),
            "limit": limit,
            "offset": offset,
        }

    def list_billing_reconciliation_events(
        self, *, project_id: str, import_id: str, line_id: str | None = None,
        limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid reconciliation event pagination")
        where = ["project_id = ?", "import_id = ?"]
        params: list[Any] = [project_id, import_id]
        if line_id is not None:
            where.append("line_id = ?")
            params.append(line_id)
        predicate = " AND ".join(where)
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_reconciliation_events WHERE " + predicate +
                " ORDER BY created_at DESC, event_id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_reconciliation_events WHERE " + predicate,
                tuple(params),
            ).fetchone()
        items = []
        for row in rows:
            item = dict(row)
            item["details"] = json.loads(item.pop("details_json") or "{}")
            items.append(item)
        return {"items": items, "total": int(total["total"] if total is not None else 0),
                "limit": limit, "offset": offset}

    def list_model_budget_revisions(
        self, *, project_id: str, budget_id: str, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid model budget revision pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT revision_id, budget_id, project_id, actor_user_id, action, "
                "snapshot_json, created_at FROM asset_review_model_budget_revisions "
                "WHERE project_id = ? AND budget_id = ? "
                "ORDER BY created_at DESC, revision_id DESC LIMIT ? OFFSET ?",
                (project_id, budget_id, limit, offset),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["snapshot"] = json.loads(item.pop("snapshot_json"))
            except (TypeError, json.JSONDecodeError):
                item["snapshot"] = {}
            items.append(item)
        return items

    def list_model_budgets(self, *, project_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_model_budgets WHERE project_id = ? "
                "ORDER BY period_start DESC, currency ASC, created_at DESC",
                (project_id,),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["enabled"] = bool(item["enabled"])
            try:
                item["alert_thresholds"] = json.loads(item.pop("alert_thresholds_json"))
            except (TypeError, json.JSONDecodeError):
                item["alert_thresholds"] = []
            items.append(item)
        return items

    def save_model_budget(
        self, *, project_id: str, actor_user_id: int, currency: str,
        budget_amount: str, period_start: int, period_end: int,
        alert_thresholds: list[float], enabled: bool = True,
        budget_id: str | None = None,
    ) -> dict[str, Any]:
        from decimal import Decimal, InvalidOperation

        normalized_currency = currency.strip().upper()
        if len(normalized_currency) != 3 or not normalized_currency.isascii() or not normalized_currency.isalpha():
            raise ValueError("currency must be a three-letter ASCII currency code")
        try:
            amount = Decimal(str(budget_amount))
        except (InvalidOperation, ValueError):
            raise ValueError("budget_amount must be a finite positive decimal") from None
        if not amount.is_finite() or amount <= 0:
            raise ValueError("budget_amount must be a finite positive decimal")
        normalized_amount = format(amount, "f")
        if len(normalized_amount) > 64:
            raise ValueError("budget_amount exceeds the supported precision")
        if isinstance(period_start, bool) or isinstance(period_end, bool) or period_start < 0 or period_end <= period_start:
            raise ValueError("budget period must be a valid half-open Unix timestamp range")
        if not isinstance(alert_thresholds, list) or not alert_thresholds:
            raise ValueError("at least one alert threshold is required")
        normalized_thresholds: list[float] = []
        for threshold in alert_thresholds:
            if isinstance(threshold, bool):
                raise ValueError("alert thresholds must be percentages greater than 0 and at most 100")
            try:
                value = float(threshold)
            except (TypeError, ValueError):
                raise ValueError("alert thresholds must be percentages greater than 0 and at most 100") from None
            if not 0 < value <= 100:
                raise ValueError("alert thresholds must be percentages greater than 0 and at most 100")
            if value not in normalized_thresholds:
                normalized_thresholds.append(value)
        normalized_thresholds.sort()
        now = now_ts()
        target_id = budget_id or new_ulid()
        with self._db.transaction() as conn:
            if budget_id is not None:
                existing = conn.execute(
                    "SELECT * FROM asset_review_model_budgets "
                    "WHERE budget_id = ? AND project_id = ?",
                    (target_id, project_id),
                ).fetchone()
                if existing is None:
                    raise LookupError("model budget not found")
            project_sql = "SELECT project_id FROM asset_review_projects WHERE project_id = ?"
            if self._db.dialect == "postgresql":
                project_sql += " FOR UPDATE"
            project_row = conn.execute(project_sql, (project_id,)).fetchone()
            if project_row is None:
                raise LookupError("project not found")
            if enabled:
                enabled_predicate = "enabled = TRUE" if self._db.dialect == "postgresql" else "enabled = 1"
                overlap = conn.execute(
                    "SELECT budget_id FROM asset_review_model_budgets "
                    f"WHERE project_id = ? AND currency = ? AND {enabled_predicate} "
                    "AND period_start < ? AND period_end > ? AND budget_id <> ? LIMIT 1",
                    (project_id, normalized_currency, period_end, period_start, target_id),
                ).fetchone()
                if overlap is not None:
                    raise ValueError("enabled budgets for the same project and currency cannot overlap")
            values = (
                normalized_currency, normalized_amount, int(period_start), int(period_end),
                json.dumps(normalized_thresholds, separators=(",", ":")), bool(enabled), now,
            )
            if budget_id is None:
                conn.execute(
                    "INSERT INTO asset_review_model_budgets "
                    "(budget_id, project_id, currency, budget_amount, period_start, period_end, "
                    "alert_thresholds_json, enabled, created_by, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (target_id, project_id, *values[:6], actor_user_id, now, now),
                )
            else:
                conn.execute(
                    "UPDATE asset_review_model_budgets SET currency = ?, budget_amount = ?, "
                    "period_start = ?, period_end = ?, alert_thresholds_json = ?, enabled = ?, "
                    "updated_at = ? WHERE budget_id = ? AND project_id = ?",
                    (*values, target_id, project_id),
                )
            row = conn.execute(
                "SELECT * FROM asset_review_model_budgets WHERE budget_id = ? AND project_id = ?",
                (target_id, project_id),
            ).fetchone()
            snapshot = {
                "currency": str(row["currency"]),
                "budget_amount": str(row["budget_amount"]),
                "period_start": int(row["period_start"]),
                "period_end": int(row["period_end"]),
                "alert_thresholds": json.loads(row["alert_thresholds_json"]),
                "enabled": bool(row["enabled"]),
            }
            if budget_id is None:
                action = "created"
            elif bool(existing["enabled"]) != bool(row["enabled"]):
                action = "enabled" if bool(row["enabled"]) else "disabled"
            else:
                action = "updated"
            conn.execute(
                "INSERT INTO asset_review_model_budget_revisions "
                "(revision_id, budget_id, project_id, actor_user_id, action, snapshot_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    new_ulid(), target_id, project_id, actor_user_id, action,
                    json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")), now,
                ),
            )
        item = dict(row)
        item["enabled"] = bool(item["enabled"])
        item["alert_thresholds"] = json.loads(item.pop("alert_thresholds_json"))
        return item

    def summarize_model_budget(self, *, budget: dict[str, Any]) -> dict[str, Any]:
        from decimal import Decimal

        start = int(budget["period_start"])
        end = int(budget["period_end"])
        currency = str(budget["currency"])
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT total_cost FROM asset_review_model_invocations "
                "WHERE project_id = ? AND pricing_currency = ? AND pricing_status = 'estimated' "
                "AND total_cost IS NOT NULL AND created_at >= ? AND created_at < ?",
                (str(budget["project_id"]), currency, start, end),
            ).fetchall()
        consumed = sum((Decimal(str(row["total_cost"])) for row in rows), Decimal(0))
        limit = Decimal(str(budget["budget_amount"]))
        ratio = (consumed / limit * Decimal(100)) if limit else Decimal(0)
        thresholds = [float(value) for value in budget.get("alert_thresholds", [])]
        reached = [value for value in thresholds if ratio >= Decimal(str(value))]
        return {
            "budget_id": str(budget["budget_id"]),
            "project_id": str(budget["project_id"]),
            "currency": currency,
            "budget_amount": format(limit, "f"),
            "consumed_amount": format(consumed.quantize(Decimal("0.00000001")), "f"),
            "remaining_amount": format((limit - consumed).quantize(Decimal("0.00000001")), "f"),
            "consumption_percent": float(ratio.quantize(Decimal("0.01"))),
            "alert_thresholds": thresholds,
            "reached_thresholds": reached,
            "estimated_invocation_count": len(rows),
            "period_start": start,
            "period_end": end,
            "enabled": bool(budget["enabled"]),
            "over_budget": consumed > limit,
        }

    def evaluate_model_budget_alert_events(
        self, *, project_id: str, actor_user_id: int
    ) -> dict[str, Any]:
        """Persist threshold/over-budget events once per budget period and threshold."""
        from decimal import Decimal

        if not project_id.strip():
            raise ValueError("project_id is required")
        now = now_ts()
        created = 0
        created_event_keys: list[str] = []
        with self._db.transaction() as conn:
            budgets = conn.execute(
                "SELECT * FROM asset_review_model_budgets "
                "WHERE project_id = ? AND enabled = TRUE ORDER BY budget_id",
                (project_id,),
            ).fetchall()
            for row in budgets:
                budget = dict(row)
                currency = str(budget["currency"])
                start = int(budget["period_start"])
                end = int(budget["period_end"])
                amount = Decimal(str(budget["budget_amount"]))
                usage_rows = conn.execute(
                    "SELECT total_cost FROM asset_review_model_invocations "
                    "WHERE project_id = ? AND pricing_currency = ? "
                    "AND pricing_status = 'estimated' AND total_cost IS NOT NULL "
                    "AND created_at >= ? AND created_at < ?",
                    (project_id, currency, start, end),
                ).fetchall()
                consumed = sum(
                    (Decimal(str(item["total_cost"])) for item in usage_rows),
                    Decimal(0),
                )
                ratio = (consumed / amount * Decimal(100)) if amount else Decimal(0)
                thresholds = json.loads(budget["alert_thresholds_json"] or "[]")
                candidates: list[tuple[str, str, float | None]] = []
                for threshold in thresholds:
                    threshold_value = Decimal(str(threshold))
                    if ratio >= threshold_value:
                        normalized = format(threshold_value.normalize(), "f")
                        candidates.append(
                            ("threshold_reached", f"threshold:{normalized}", float(threshold_value))
                        )
                if consumed > amount:
                    candidates.append(("over_budget", "over_budget", None))
                for event_type, discriminator, threshold_percent in candidates:
                    event_key = (
                        f"{budget['budget_id']}:{start}:{end}:{discriminator}"
                    )
                    cursor = conn.execute(
                        "INSERT INTO asset_review_model_budget_alert_events "
                        "(event_id, project_id, budget_id, event_key, event_type, "
                        "threshold_percent, currency, budget_amount, consumed_amount, "
                        "consumption_percent, period_start, period_end, status, "
                        "observed_at, updated_at, updated_by) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?) "
                        "ON CONFLICT(project_id, event_key) DO NOTHING",
                        (
                            new_ulid(), project_id, str(budget["budget_id"]), event_key,
                            event_type, threshold_percent, currency, format(amount, "f"),
                            format(consumed.quantize(Decimal("0.00000001")), "f"),
                            float(ratio.quantize(Decimal("0.01"))), start, end,
                            now, now, actor_user_id,
                        ),
                    )
                    inserted = max(int(cursor.rowcount or 0), 0)
                    created += inserted
                    if inserted:
                        created_event_keys.append(event_key)
            if created_event_keys:
                placeholders = ", ".join("?" for _ in created_event_keys)
                rows = conn.execute(
                    "SELECT * FROM asset_review_model_budget_alert_events "
                    f"WHERE project_id = ? AND event_key IN ({placeholders}) "
                    "ORDER BY observed_at DESC, event_id DESC",
                    (project_id, *created_event_keys),
                ).fetchall()
            else:
                rows = []
        return {"created_count": created, "items": [dict(item) for item in rows]}

    def list_model_budget_alert_events(
        self, *, project_id: str, status: str | None = None,
        limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        if not project_id.strip():
            raise ValueError("project_id is required")
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid alert event pagination")
        if status is not None and status not in {"open", "acknowledged", "closed"}:
            raise ValueError("unsupported alert event status")
        where = ["project_id = ?"]
        params: list[Any] = [project_id]
        if status is not None:
            where.append("status = ?")
            params.append(status)
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_model_budget_alert_events WHERE "
                + " AND ".join(where)
                + " ORDER BY observed_at DESC, event_id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_model_budget_alert_events WHERE "
                + " AND ".join(where),
                tuple(params),
            ).fetchone()
        return {
            "items": [dict(row) for row in rows],
            "total": int(total["total"] if total is not None else 0),
            "limit": limit,
            "offset": offset,
        }

    def update_model_budget_alert_event_status(
        self, *, project_id: str, event_id: str, actor_user_id: int,
        status: str, comment: str = "",
    ) -> dict[str, Any]:
        if status not in {"open", "acknowledged", "closed"}:
            raise ValueError("unsupported alert event status")
        if len(comment) > 4000:
            raise ValueError("comment exceeds the supported length")
        with self._db.transaction() as conn:
            event_sql = (
                "SELECT * FROM asset_review_model_budget_alert_events "
                "WHERE project_id = ? AND event_id = ?"
            )
            if self._db.dialect == "postgresql":
                event_sql += " FOR UPDATE"
            row = conn.execute(event_sql, (project_id, event_id)).fetchone()
            if row is None:
                raise LookupError("model budget alert event not found")
            previous = str(row["status"])
            if previous == status:
                return dict(row)
            action = {
                "acknowledged": "acknowledged",
                "closed": "closed",
                "open": "reopened",
            }[status]
            conn.execute(
                "UPDATE asset_review_model_budget_alert_events "
                "SET status = ?, updated_at = ?, updated_by = ? "
                "WHERE project_id = ? AND event_id = ? AND status = ?",
                (status, now_ts(), actor_user_id, project_id, event_id, previous),
            )
            conn.execute(
                "INSERT INTO asset_review_model_budget_alert_event_history "
                "(history_id, event_id, project_id, actor_user_id, action, comment, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (new_ulid(), event_id, project_id, actor_user_id, action, comment, now_ts()),
            )
            updated = conn.execute(
                "SELECT * FROM asset_review_model_budget_alert_events "
                "WHERE project_id = ? AND event_id = ?",
                (project_id, event_id),
            ).fetchone()
        return dict(updated)

    def list_model_budget_alert_event_history(
        self, *, project_id: str, event_id: str,
        limit: int = 50, offset: int = 0,
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid alert event history pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_model_budget_alert_event_history "
                "WHERE project_id = ? AND event_id = ? "
                "ORDER BY created_at DESC, history_id DESC LIMIT ? OFFSET ?",
                (project_id, event_id, limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def summarize_model_invocation_costs(
        self, *, project_id: str, report_id: str | None = None,
        created_after: int | None = None, created_before: int | None = None,
    ) -> dict[str, Any]:
        """Aggregate estimates by currency, workflow, Agent node, model and operation."""
        if not project_id.strip():
            raise ValueError("project_id is required")
        if created_after is not None and created_after < 0:
            raise ValueError("created_after cannot be negative")
        if created_before is not None and created_before < 0:
            raise ValueError("created_before cannot be negative")
        if created_after is not None and created_before is not None and created_after >= created_before:
            raise ValueError("created_after must be earlier than created_before")
        where = ["i.project_id = ?"]
        params: list[Any] = [project_id]
        if report_id is not None:
            where.append("i.report_id = ?")
            params.append(report_id)
        if created_after is not None:
            where.append("i.created_at >= ?")
            params.append(int(created_after))
        if created_before is not None:
            where.append("i.created_at < ?")
            params.append(int(created_before))
        from decimal import Decimal
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT i.model_ref, i.pricing_version, i.pricing_currency, i.pricing_status, "
                "i.total_cost, i.workflow_run_id, i.node_execution_id, i.operation, "
                "n.node_id, n.agent_type FROM asset_review_model_invocations i "
                "LEFT JOIN asset_review_workflow_nodes n "
                "ON n.node_execution_id = i.node_execution_id "
                "AND n.run_id = i.workflow_run_id WHERE "
                + " AND ".join(where)
                + " ORDER BY i.pricing_currency, i.model_ref, i.pricing_version, "
                "i.workflow_run_id, n.node_id, i.operation",
                tuple(params),
            ).fetchall()
        currencies: dict[str, dict[str, Any]] = {}
        model_groups: dict[tuple[str, str, str], dict[str, Any]] = {}
        workflow_groups: dict[tuple[str, str | None, str], dict[str, Any]] = {}
        agent_node_groups: dict[
            tuple[str, str | None, str | None, str | None, str | None, str, str, str],
            dict[str, Any],
        ] = {}
        operation_groups: dict[tuple[str, str], dict[str, Any]] = {}
        statuses = {
            "estimated": 0,
            "usage_incomplete": 0,
            "pricing_unavailable": 0,
            "not_estimated": 0,
        }
        for row in rows:
            item = dict(row)
            status = str(item["pricing_status"])
            statuses[status] = statuses.get(status, 0) + 1
            if status != "estimated" or item["total_cost"] is None:
                continue
            currency = str(item["pricing_currency"])
            amount = Decimal(str(item["total_cost"]))
            currencies.setdefault(
                currency,
                {"currency": currency, "invocation_count": 0, "total_cost": Decimal(0)},
            )
            currencies[currency]["invocation_count"] += 1
            currencies[currency]["total_cost"] += amount

            model_key = (currency, str(item["model_ref"]), str(item["pricing_version"]))
            model_group = model_groups.setdefault(
                model_key,
                {
                    "currency": currency,
                    "model_ref": model_key[1],
                    "pricing_version": model_key[2],
                    "invocation_count": 0,
                    "total_cost": Decimal(0),
                },
            )
            model_group["invocation_count"] += 1
            model_group["total_cost"] += amount

            workflow_run_id = str(item["workflow_run_id"]) if item["workflow_run_id"] else None
            operation = str(item["operation"])
            workflow_key = (currency, workflow_run_id, operation)
            workflow_group = workflow_groups.setdefault(
                workflow_key,
                {
                    "currency": currency,
                    "workflow_run_id": workflow_run_id,
                    "operation": operation,
                    "invocation_count": 0,
                    "total_cost": Decimal(0),
                },
            )
            workflow_group["invocation_count"] += 1
            workflow_group["total_cost"] += amount

            operation_key = (currency, operation)
            operation_group = operation_groups.setdefault(
                operation_key,
                {
                    "currency": currency,
                    "operation": operation,
                    "invocation_count": 0,
                    "total_cost": Decimal(0),
                },
            )
            operation_group["invocation_count"] += 1
            operation_group["total_cost"] += amount

            node_execution_id = (
                str(item["node_execution_id"]) if item["node_execution_id"] else None
            )
            node_id = str(item["node_id"]) if item["node_id"] else None
            agent_type = str(item["agent_type"]) if item["agent_type"] else None
            agent_node_key = (
                currency,
                workflow_run_id,
                node_execution_id,
                node_id,
                agent_type,
                str(item["model_ref"]),
                str(item["pricing_version"]),
                operation,
            )
            agent_node_group = agent_node_groups.setdefault(
                agent_node_key,
                {
                    "currency": currency,
                    "workflow_run_id": workflow_run_id,
                    "node_execution_id": node_execution_id,
                    "node_id": node_id,
                    "agent_type": agent_type,
                    "model_ref": str(item["model_ref"]),
                    "pricing_version": str(item["pricing_version"]),
                    "operation": operation,
                    "invocation_count": 0,
                    "total_cost": Decimal(0),
                },
            )
            agent_node_group["invocation_count"] += 1
            agent_node_group["total_cost"] += amount

        def serialize(items: dict[Any, dict[str, Any]]) -> list[dict[str, Any]]:
            return [
                {
                    **item,
                    "total_cost": format(
                        item["total_cost"].quantize(Decimal("0.00000001")), "f"
                    ),
                }
                for item in items.values()
            ]

        return {
            "estimated_by_currency": serialize(currencies),
            "estimated_by_model_and_pricing_version": serialize(model_groups),
            "estimated_by_workflow_run_and_operation": serialize(workflow_groups),
            "estimated_by_agent_node": serialize(agent_node_groups),
            "estimated_by_operation": serialize(operation_groups),
            "pricing_status_counts": statuses,
            "filters": {
                "report_id": report_id,
                "created_after": created_after,
                "created_before": created_before,
            },
            "billing_notice": "Application estimates only; not provider invoices or settled charges.",
        }

    def create_workflow_run(
        self,
        *,
        workflow_config: dict[str, Any],
        input_data: dict[str, Any],
        created_by: int,
        project_id: str | None = None,
        report_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Persist a validated workflow definition and its initial node executions."""
        from octop.infra.asset_review.workflow_orchestrator import WorkflowSpec

        spec = WorkflowSpec.from_mapping(workflow_config)
        run_id = new_ulid()
        ts = now_ts()
        with self._db.transaction() as conn:
            if idempotency_key:
                existing = conn.execute(
                    "SELECT run_id FROM asset_review_workflow_runs "
                    "WHERE created_by = ? AND idempotency_key = ?",
                    (created_by, idempotency_key),
                ).fetchone()
                if existing is not None:
                    existing_run = self.get_workflow_run(str(existing["run_id"]))
                    if existing_run is None:
                        raise RuntimeError("idempotent workflow run disappeared")
                    if (
                        existing_run.get("config") != workflow_config
                        or existing_run.get("input") != input_data
                        or existing_run.get("project_id") != project_id
                        or existing_run.get("report_id") != report_id
                    ):
                        raise ValueError(
                            "idempotency key was already used with a different workflow payload"
                        )
                    return existing_run
            conn.execute(
                "INSERT INTO asset_review_workflow_runs "
                "(run_id, workflow_id, project_id, report_id, created_by, idempotency_key, "
                "config_json, input_json, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)",
                (
                    run_id, spec.workflow_id, project_id, report_id, created_by,
                    idempotency_key, json.dumps(workflow_config, ensure_ascii=False),
                    json.dumps(input_data, ensure_ascii=False), ts, ts,
                ),
            )
            for node in spec.nodes:
                conn.execute(
                    "INSERT INTO asset_review_workflow_nodes "
                    "(node_execution_id, run_id, node_id, agent_type, depends_on_json, "
                    "input_mapping_json, recovery_policy_json, status, attempts, max_attempts, "
                    "retry_delay_seconds, timeout_seconds, available_at, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?, ?, ?, ?, ?)",
                    (
                        new_ulid(), run_id, node.node_id, node.agent_type,
                        json.dumps(list(node.depends_on), ensure_ascii=False),
                        json.dumps(dict(node.input_mapping), ensure_ascii=False),
                        json.dumps(
                            node.recovery_policy.as_dict(),
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                        node.retry.max_attempts,
                        int(node.retry.delay_seconds),
                        node.timeout_seconds,
                        ts, ts, ts,
                    ),
                )
            self._record_workflow_event(
                conn, run_id=run_id, event_type="workflow_queued",
                payload={"workflow_id": spec.workflow_id, "node_count": len(spec.nodes)},
                actor=str(created_by), created_at=ts,
            )
        return self.get_workflow_run(run_id) or {}

    @staticmethod
    def _record_workflow_event(
        conn: Any, *, run_id: str, event_type: str,
        payload: dict[str, Any], actor: str, created_at: int,
        node_execution_id: str | None = None,
    ) -> None:
        conn.execute(
            "INSERT INTO asset_review_workflow_events "
            "(event_id, run_id, node_execution_id, event_type, payload_json, actor, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                new_ulid(), run_id, node_execution_id, event_type,
                json.dumps(payload, ensure_ascii=False), actor, created_at,
            ),
        )

    @staticmethod
    def _validate_sha256(value: str, field_name: str) -> str:
        normalized = str(value or "").strip().lower()
        if len(normalized) != 64 or any(
            char not in "0123456789abcdef" for char in normalized
        ):
            raise ValueError(f"{field_name} must be a 64-character SHA-256 hex digest")
        return normalized

    def prepare_workflow_side_effect(
        self,
        *,
        run_id: str,
        node_execution_id: str,
        effect_key: str,
        effect_type: str,
        provider_ref: str,
        provider_idempotency_key: str,
        request_sha256: str,
    ) -> dict[str, Any]:
        """Persist an idempotency claim before dispatching an external side effect.

        A prepared record may be submitted once. Any existing submitted or
        terminal record is returned for reconciliation, never re-dispatched
        automatically by this repository method.
        """
        values = {
            "effect_key": effect_key,
            "effect_type": effect_type,
            "provider_ref": provider_ref,
            "provider_idempotency_key": provider_idempotency_key,
        }
        for name, value in values.items():
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} is required")
            if len(value.strip()) > 256:
                raise ValueError(f"{name} must not exceed 256 characters")
        effect_key = effect_key.strip()
        effect_type = effect_type.strip()
        provider_ref = provider_ref.strip()
        provider_idempotency_key = provider_idempotency_key.strip()
        request_sha256 = self._validate_sha256(request_sha256, "request_sha256")
        ts = now_ts()
        with self._db.transaction() as conn:
            node = conn.execute(
                "SELECT recovery_policy_json FROM asset_review_workflow_nodes "
                "WHERE run_id = ? AND node_execution_id = ?",
                (run_id, node_execution_id),
            ).fetchone()
            if node is None:
                raise ValueError("workflow node execution not found")
            policy = json.loads(node["recovery_policy_json"] or "{}")
            if not isinstance(policy, dict) or (
                policy.get("side_effect_class") != "idempotent_write"
                or not policy.get("idempotency_strategy")
                or not policy.get("idempotency_scope")
            ):
                raise ValueError(
                    "workflow node must declare a complete idempotent_write recovery policy"
                )
            inserted = conn.execute(
                "INSERT INTO asset_review_workflow_side_effects "
                "(effect_id, run_id, node_execution_id, effect_key, effect_type, "
                "provider_ref, provider_idempotency_key, request_sha256, status, "
                "created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'prepared', ?, ?) "
                "ON CONFLICT DO NOTHING",
                (
                    new_ulid(), run_id, node_execution_id, effect_key, effect_type,
                    provider_ref, provider_idempotency_key, request_sha256, ts, ts,
                ),
            )
            effect = conn.execute(
                "SELECT * FROM asset_review_workflow_side_effects "
                "WHERE node_execution_id = ? AND effect_key = ?",
                (node_execution_id, effect_key),
            ).fetchone()
            if effect is None:
                provider_key = conn.execute(
                    "SELECT effect_id FROM asset_review_workflow_side_effects "
                    "WHERE provider_ref = ? AND provider_idempotency_key = ?",
                    (provider_ref, provider_idempotency_key),
                ).fetchone()
                if provider_key is not None:
                    raise ValueError(
                        "provider idempotency key is already assigned to another side effect"
                    )
                raise RuntimeError("workflow side-effect ledger insert failed")
            result = dict(effect)
            expected = {
                "run_id": run_id,
                "effect_type": effect_type,
                "provider_ref": provider_ref,
                "provider_idempotency_key": provider_idempotency_key,
                "request_sha256": request_sha256,
            }
            if any(result[key] != value for key, value in expected.items()):
                raise ValueError(
                    "side-effect key was already used with a different request contract"
                )
            if inserted.rowcount == 1:
                conn.execute(
                    "INSERT INTO asset_review_workflow_side_effect_events "
                    "(event_id, effect_id, run_id, node_execution_id, event_type, "
                    "actor, metadata_json, created_at) "
                    "VALUES (?, ?, ?, ?, 'prepared', 'system', '{}', ?)",
                    (new_ulid(), result["effect_id"], run_id, node_execution_id, ts),
                )
        result["ready_for_submission"] = result["status"] == "prepared"
        result["dispatch_permitted"] = False
        return result

    def mark_workflow_side_effect_submitted(
        self, *, effect_id: str, actor: str = "system"
    ) -> dict[str, Any]:
        """Atomically consume the one-time dispatch permission for an effect."""
        actor = str(actor or "system").strip()[:128] or "system"
        ts = now_ts()
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_workflow_side_effects WHERE effect_id = ?",
                (effect_id,),
            ).fetchone()
            if row is None:
                raise ValueError("workflow side effect not found")
            updated = conn.execute(
                "UPDATE asset_review_workflow_side_effects "
                "SET status = 'submitted', updated_at = ? "
                "WHERE effect_id = ? AND status = 'prepared'",
                (ts, effect_id),
            )
            if updated.rowcount != 1:
                raise ValueError("workflow side effect is not in prepared state")
            conn.execute(
                "INSERT INTO asset_review_workflow_side_effect_events "
                "(event_id, effect_id, run_id, node_execution_id, event_type, "
                "actor, metadata_json, created_at) "
                "VALUES (?, ?, ?, ?, 'submitted', ?, '{}', ?)",
                (
                    new_ulid(), effect_id, row["run_id"], row["node_execution_id"],
                    actor, ts,
                ),
            )
            result = dict(row)
            result.update(status="submitted", updated_at=ts, dispatch_permitted=True)
            return result

    def finish_workflow_side_effect(
        self,
        *,
        effect_id: str,
        status: str,
        actor: str = "system",
        external_reference: str = "",
        response_sha256: str = "",
        error_category: str = "",
    ) -> dict[str, Any]:
        """Record a provider outcome, including a confirmed resolution of unknown."""
        if status not in {"succeeded", "failed", "unknown"}:
            raise ValueError("unsupported workflow side-effect terminal status")
        if not isinstance(external_reference, str) or not isinstance(error_category, str):
            raise ValueError("workflow side-effect outcome metadata must be strings")
        if len(external_reference) > 512 or len(error_category) > 128:
            raise ValueError("workflow side-effect outcome metadata is too long")
        if response_sha256:
            response_sha256 = self._validate_sha256(response_sha256, "response_sha256")
        actor = str(actor or "system").strip()[:128] or "system"
        ts = now_ts()
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_workflow_side_effects WHERE effect_id = ?",
                (effect_id,),
            ).fetchone()
            if row is None:
                raise ValueError("workflow side effect not found")
            updated = conn.execute(
                "UPDATE asset_review_workflow_side_effects SET status = ?, "
                "external_reference = ?, response_sha256 = ?, error_category = ?, "
                "updated_at = ? WHERE effect_id = ? "
                "AND status IN ('submitted', 'unknown')",
                (
                    status, external_reference, response_sha256, error_category,
                    ts, effect_id,
                ),
            )
            if updated.rowcount != 1:
                raise ValueError(
                    "workflow side effect is not awaiting provider reconciliation"
                )
            conn.execute(
                "INSERT INTO asset_review_workflow_side_effect_events "
                "(event_id, effect_id, run_id, node_execution_id, event_type, "
                "actor, metadata_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_ulid(), effect_id, row["run_id"], row["node_execution_id"],
                    status, actor,
                    json.dumps(
                        {
                            "external_reference": external_reference,
                            "response_sha256": response_sha256,
                            "error_category": error_category,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    ts,
                ),
            )
            result = dict(row)
            result.update(
                status=status,
                external_reference=external_reference,
                response_sha256=response_sha256,
                error_category=error_category,
                updated_at=ts,
                dispatch_permitted=False,
            )
            return result

    def list_workflow_side_effects(
        self, *, run_id: str, node_execution_id: str | None = None
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT * FROM asset_review_workflow_side_effects WHERE run_id = ?"
        )
        params: tuple[Any, ...] = (run_id,)
        if node_execution_id is not None:
            sql += " AND node_execution_id = ?"
            params += (node_execution_id,)
        sql += " ORDER BY created_at, id"
        with self._db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            results = [dict(row) for row in rows]
            for item in results:
                events = conn.execute(
                    "SELECT event_id, event_type, actor, metadata_json, created_at "
                    "FROM asset_review_workflow_side_effect_events "
                    "WHERE effect_id = ? ORDER BY id",
                    (item["effect_id"],),
                ).fetchall()
                item["events"] = [
                    {
                        **dict(event),
                        "metadata": json.loads(event["metadata_json"] or "{}"),
                    }
                    for event in events
                ]
                item["ready_for_submission"] = item["status"] == "prepared"
                item["dispatch_permitted"] = False
        return results

    def get_workflow_run(self, run_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_workflow_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                return None
            result = dict(row)
            nodes = conn.execute(
                "SELECT * FROM asset_review_workflow_nodes WHERE run_id = ? ORDER BY id",
                (run_id,),
            ).fetchall()
            events = conn.execute(
                "SELECT * FROM asset_review_workflow_events WHERE run_id = ? ORDER BY id",
                (run_id,),
            ).fetchall()
        for key in ("config_json", "input_json"):
            result[key.removesuffix("_json")] = json.loads(result.pop(key) or "{}")
        result["nodes"] = []
        for node in nodes:
            item = dict(node)
            for key in (
                "depends_on_json",
                "input_mapping_json",
                "output_json",
                "recovery_policy_json",
            ):
                item[key.removesuffix("_json")] = json.loads(item.pop(key) or "{}")
            result["nodes"].append(item)
        result["events"] = []
        for event in events:
            item = dict(event)
            item["payload"] = json.loads(item.pop("payload_json") or "{}")
            result["events"].append(item)
        return result

    def list_workflow_runs(
        self, *, project_id: str | None = None, created_by: int | None = None,
        status: str | None = None, limit: int = 50, offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List workflow runs in stable newest-first pages."""
        clauses: list[str] = []
        params: list[Any] = []
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        if created_by is not None:
            clauses.append("created_by = ?")
            params.append(created_by)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        bounded_limit = max(1, min(int(limit), 200))
        bounded_offset = max(0, int(offset))
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT run_id FROM asset_review_workflow_runs" + where
                + " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (*params, bounded_limit, bounded_offset),
            ).fetchall()
        return [
            item for row in rows
            if (item := self.get_workflow_run(str(row["run_id"]))) is not None
        ]

    def list_workflow_run_summaries(
        self, *, project_id: str, status: str | None = None,
        limit: int = 50, offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Return lightweight task-center rows without hydrating node/event payloads."""
        clauses = ["r.project_id = ?"]
        params: list[Any] = [project_id]
        if status is not None:
            clauses.append("r.status = ?")
            params.append(status)
        where = " WHERE " + " AND ".join(clauses)
        bounded_limit = max(1, min(int(limit), 200))
        bounded_offset = max(0, int(offset))
        query = (
            "SELECT r.run_id, r.workflow_id, r.project_id, r.report_id, "
            "r.created_by, r.status, r.created_at, r.updated_at, "
            "r.started_at, r.finished_at, "
            "(SELECT COUNT(*) FROM asset_review_workflow_nodes n "
            " WHERE n.run_id = r.run_id) AS node_count, "
            "(SELECT COUNT(*) FROM asset_review_workflow_nodes n "
            " WHERE n.run_id = r.run_id AND n.status = 'succeeded') AS succeeded_nodes, "
            "(SELECT COUNT(*) FROM asset_review_workflow_nodes n "
            " WHERE n.run_id = r.run_id AND n.status = 'failed') AS failed_nodes, "
            "(SELECT COUNT(*) FROM asset_review_workflow_nodes n "
            " WHERE n.run_id = r.run_id AND n.status = 'running') AS running_nodes, "
            "(SELECT COUNT(*) FROM asset_review_workflow_nodes n "
            " WHERE n.run_id = r.run_id AND n.status IN ('pending', 'retry_wait')) AS pending_nodes, "
            "(SELECT MAX(e.created_at) FROM asset_review_workflow_events e "
            " WHERE e.run_id = r.run_id) AS latest_event_at "
            "FROM asset_review_workflow_runs r" + where
            + " ORDER BY r.created_at DESC, r.id DESC LIMIT ? OFFSET ?"
        )
        with self._db.connect() as conn:
            rows = conn.execute(
                query, (*params, bounded_limit, bounded_offset)
            ).fetchall()
        return [dict(row) for row in rows]

    def claim_workflow_node(
        self, *, worker_id: str, lease_seconds: int = 60,
    ) -> dict[str, Any] | None:
        """Atomically claim one ready node; expired leases are eligible for recovery."""
        if not worker_id.strip():
            raise ValueError("worker_id is required")
        lease_seconds = max(5, min(int(lease_seconds), 3600))
        ts = now_ts()
        with self._db.transaction() as conn:
            # Exhausted leases are terminal; non-exhausted expired leases can be reclaimed.
            expired = conn.execute(
                "SELECT run_id, node_execution_id, attempts FROM asset_review_workflow_nodes "
                "WHERE status = 'running' AND lease_expires_at <= ? AND attempts >= max_attempts",
                (ts,),
            ).fetchall()
            conn.execute(
                "UPDATE asset_review_workflow_nodes SET status = 'failed', "
                "lease_owner = NULL, lease_token = NULL, lease_expires_at = NULL, "
                "error_text = 'worker lease expired after maximum attempts', "
                "finished_at = ?, updated_at = ? "
                "WHERE status = 'running' AND lease_expires_at <= ? AND attempts >= max_attempts",
                (ts, ts, ts),
            )
            for expired_node in expired:
                self._record_workflow_event(
                    conn,
                    run_id=str(expired_node["run_id"]),
                    node_execution_id=str(expired_node["node_execution_id"]),
                    event_type="node_lease_exhausted",
                    payload={"attempts": int(expired_node["attempts"])},
                    actor="system",
                    created_at=ts,
                )
            query = (
                "SELECT n.* FROM asset_review_workflow_nodes n "
                "JOIN asset_review_workflow_runs r ON r.run_id = n.run_id "
                "WHERE r.status IN ('queued', 'running') "
                "AND (SELECT COUNT(*) FROM asset_review_workflow_nodes active "
                "WHERE active.run_id = r.run_id AND active.status = 'running' "
                "AND active.lease_expires_at > ?) "
                "< COALESCE(CAST(json_extract(r.config_json, '$.max_concurrency') AS INTEGER), 4) "
                "AND ("
                "(n.status IN ('pending', 'retry_wait') AND n.available_at <= ? "
                "AND NOT EXISTS ("
                "SELECT 1 FROM json_each(n.depends_on_json) d "
                "JOIN asset_review_workflow_nodes p ON p.run_id = n.run_id AND p.node_id = d.value "
                "WHERE p.status <> 'succeeded')) "
                "OR (n.status = 'running' AND n.lease_expires_at <= ? AND n.attempts < n.max_attempts)) "
                "ORDER BY n.created_at, n.id LIMIT 1"
            )
            if self._db.dialect == "postgresql":
                query = (
                    "SELECT n.* FROM asset_review_workflow_nodes n "
                    "JOIN asset_review_workflow_runs r ON r.run_id = n.run_id "
                    "WHERE r.status IN ('queued', 'running') "
                    "AND (SELECT COUNT(*) FROM asset_review_workflow_nodes active "
                    "WHERE active.run_id = r.run_id AND active.status = 'running' "
                    "AND active.lease_expires_at > ?) "
                    "< COALESCE((r.config_json::jsonb ->> 'max_concurrency')::integer, 4) "
                    "AND ("
                    "(n.status IN ('pending', 'retry_wait') AND n.available_at <= ? "
                    "AND NOT EXISTS ("
                    "SELECT 1 FROM jsonb_array_elements_text(n.depends_on_json::jsonb) d(value) "
                    "JOIN asset_review_workflow_nodes p ON p.run_id = n.run_id AND p.node_id = d.value "
                    "WHERE p.status <> 'succeeded')) "
                    "OR (n.status = 'running' AND n.lease_expires_at <= ? AND n.attempts < n.max_attempts)) "
                    "ORDER BY n.created_at, n.id LIMIT 1 FOR UPDATE OF r, n SKIP LOCKED"
                )
            row = conn.execute(query, (ts, ts, ts)).fetchone()
            if row is None:
                # Propagate terminal dependency failures so blocked descendants cannot remain queued forever.
                if self._db.dialect == "postgresql":
                    dependency_sql = (
                        "UPDATE asset_review_workflow_nodes n SET status = 'skipped', "
                        "error_text = 'one or more dependencies failed', finished_at = ?, updated_at = ? "
                        "WHERE n.status IN ('pending', 'retry_wait') AND EXISTS ("
                        "SELECT 1 FROM jsonb_array_elements_text(n.depends_on_json::jsonb) d(value) "
                        "JOIN asset_review_workflow_nodes p ON p.run_id = n.run_id AND p.node_id = d.value "
                        "WHERE p.status IN ('failed', 'skipped', 'cancelled'))"
                    )
                else:
                    dependency_sql = (
                        "UPDATE asset_review_workflow_nodes AS n SET status = 'skipped', "
                        "error_text = 'one or more dependencies failed', finished_at = ?, updated_at = ? "
                        "WHERE n.status IN ('pending', 'retry_wait') AND EXISTS ("
                        "SELECT 1 FROM json_each(n.depends_on_json) d "
                        "JOIN asset_review_workflow_nodes p ON p.run_id = n.run_id AND p.node_id = d.value "
                        "WHERE p.status IN ('failed', 'skipped', 'cancelled'))"
                    )
                conn.execute(dependency_sql, (ts, ts))
                active_runs = conn.execute(
                    "SELECT DISTINCT run_id FROM asset_review_workflow_nodes "
                    "WHERE status IN ('failed', 'skipped')"
                ).fetchall()
                for active_run in active_runs:
                    self._refresh_workflow_run_status(conn, str(active_run["run_id"]), ts)
                return None
            node = dict(row)
            token = new_ulid()
            attempt = int(node["attempts"]) + 1
            claim_update = conn.execute(
                "UPDATE asset_review_workflow_nodes SET status = 'running', attempts = ?, "
                "lease_owner = ?, lease_token = ?, lease_expires_at = ?, heartbeat_at = ?, "
                "started_at = COALESCE(started_at, ?), updated_at = ? "
                "WHERE node_execution_id = ? AND ("
                "(status IN ('pending', 'retry_wait') AND available_at <= ?) OR "
                "(status = 'running' AND lease_expires_at <= ? AND attempts < max_attempts))",
                (
                    attempt, worker_id, token, ts + lease_seconds, ts, ts, ts,
                    str(node["node_execution_id"]), ts, ts,
                ),
            )
            if claim_update.rowcount != 1:
                return None
            conn.execute(
                "UPDATE asset_review_workflow_runs SET status = 'running', "
                "started_at = COALESCE(started_at, ?), updated_at = ? WHERE run_id = ?",
                (ts, ts, str(node["run_id"])),
            )
            self._record_workflow_event(
                conn, run_id=str(node["run_id"]), node_execution_id=str(node["node_execution_id"]),
                event_type="node_claimed",
                payload={"worker_id": worker_id, "attempt": attempt, "lease_expires_at": ts + lease_seconds},
                actor=worker_id, created_at=ts,
            )
            claimed = dict(node)
            claimed.update({
                "status": "running", "attempts": attempt, "lease_owner": worker_id,
                "lease_token": token, "lease_expires_at": ts + lease_seconds,
            })
        for key in ("depends_on_json", "input_mapping_json", "output_json"):
            claimed[key.removesuffix("_json")] = json.loads(claimed.pop(key) or "{}")
        return claimed

    def heartbeat_workflow_node(
        self, *, node_execution_id: str, lease_token: str, lease_seconds: int = 60,
    ) -> bool:
        ts = now_ts()
        lease_seconds = max(5, min(int(lease_seconds), 3600))
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE asset_review_workflow_nodes SET heartbeat_at = ?, "
                "lease_expires_at = ?, updated_at = ? "
                "WHERE node_execution_id = ? AND status = 'running' AND lease_token = ? AND lease_expires_at > ?",
                (ts, ts + lease_seconds, ts, node_execution_id, lease_token, ts),
            )
            return cursor.rowcount == 1

    def finish_workflow_node(
        self, *, node_execution_id: str, lease_token: str,
        output: dict[str, Any], worker_id: str,
    ) -> dict[str, Any]:
        ts = now_ts()
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT run_id, status, lease_token, lease_expires_at FROM asset_review_workflow_nodes "
                "WHERE node_execution_id = ?", (node_execution_id,),
            ).fetchone()
            if (row is None or str(row["status"]) != "running" or row["lease_token"] != lease_token
                    or int(row["lease_expires_at"] or 0) <= ts):
                raise ValueError("workflow node lease is no longer owned by this worker")
            conn.execute(
                "UPDATE asset_review_workflow_nodes SET status = 'succeeded', output_json = ?, "
                "error_text = '', lease_owner = NULL, lease_token = NULL, lease_expires_at = NULL, "
                "finished_at = ?, updated_at = ? WHERE node_execution_id = ?",
                (json.dumps(output, ensure_ascii=False), ts, ts, node_execution_id),
            )
            run_id = str(row["run_id"])
            self._record_workflow_event(
                conn, run_id=run_id, node_execution_id=node_execution_id,
                event_type="node_succeeded", payload={"output_keys": sorted(output)},
                actor=worker_id, created_at=ts,
            )
            self._refresh_workflow_run_status(conn, run_id, ts)
        return self.get_workflow_run(str(row["run_id"])) or {}

    def fail_workflow_node(
        self, *, node_execution_id: str, lease_token: str,
        error: str, worker_id: str, retry_delay_seconds: int = 0,
        error_category: str = "execution_error",
    ) -> dict[str, Any]:
        allowed_error_categories = {
            "execution_error",
            "timeout",
            "validation_error",
            "handler_unavailable",
            "provider_error",
            "worker_error",
        }
        if error_category not in allowed_error_categories:
            raise ValueError("unsupported workflow error category")
        ts = now_ts()
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT run_id, status, lease_token, lease_expires_at, attempts, max_attempts "
                "FROM asset_review_workflow_nodes WHERE node_execution_id = ?",
                (node_execution_id,),
            ).fetchone()
            if (row is None or str(row["status"]) != "running" or row["lease_token"] != lease_token
                    or int(row["lease_expires_at"] or 0) <= ts):
                raise ValueError("workflow node lease is no longer owned by this worker")
            retry = int(row["attempts"]) < int(row["max_attempts"])
            status = "retry_wait" if retry else "failed"
            available_at = ts + max(0, min(int(retry_delay_seconds), 86400))
            conn.execute(
                "UPDATE asset_review_workflow_nodes SET status = ?, available_at = ?, "
                "error_text = ?, lease_owner = NULL, lease_token = NULL, lease_expires_at = NULL, "
                "finished_at = ?, updated_at = ? WHERE node_execution_id = ?",
                (status, available_at, error[:8000], None if retry else ts, ts, node_execution_id),
            )
            run_id = str(row["run_id"])
            self._record_workflow_event(
                conn, run_id=run_id, node_execution_id=node_execution_id,
                event_type="node_retry_scheduled" if retry else "node_failed",
                payload={
                    "attempts": int(row["attempts"]),
                    "error": error[:2000],
                    "error_category": error_category,
                    "available_at": available_at,
                },
                actor=worker_id, created_at=ts,
            )
            self._refresh_workflow_run_status(conn, run_id, ts)
        return self.get_workflow_run(str(row["run_id"])) or {}

    @staticmethod
    def _refresh_workflow_run_status(conn: Any, run_id: str, ts: int) -> None:
        rows = conn.execute(
            "SELECT status FROM asset_review_workflow_nodes WHERE run_id = ?", (run_id,)
        ).fetchall()
        statuses = {str(row["status"]) for row in rows}
        if statuses & {"pending", "running", "retry_wait"}:
            status = "running" if statuses & {"running", "retry_wait"} else "queued"
            finished = None
        elif statuses and statuses <= {"succeeded"}:
            status, finished = "succeeded", ts
        elif statuses:
            status, finished = "failed", ts
        else:
            status, finished = "failed", ts
        conn.execute(
            "UPDATE asset_review_workflow_runs SET status = ?, finished_at = ?, updated_at = ? "
            "WHERE run_id = ? AND status <> 'cancelled'",
            (status, finished, ts, run_id),
        )

    def create_workflow_recovery_approval(
        self, *, run_id: str, requested_by: int, rationale: str,
        analysis: dict[str, Any],
    ) -> dict[str, Any]:
        """Create a pending human review request; this never authorizes replay."""
        normalized_rationale = rationale.strip()
        if not normalized_rationale:
            raise ValueError("recovery rationale is required")
        ts = now_ts()
        approval_id = new_ulid()
        with self._db.transaction() as conn:
            run_sql = (
                "SELECT status FROM asset_review_workflow_runs WHERE run_id = ?"
            )
            if self._db.dialect == "postgresql":
                run_sql += " FOR UPDATE"
            run = conn.execute(run_sql, (run_id,)).fetchone()
            if run is None:
                raise ValueError("workflow run not found")
            if str(run["status"]) != "failed":
                raise ValueError("only failed workflow runs can request recovery review")
            pending = conn.execute(
                "SELECT approval_id FROM asset_review_workflow_recovery_approvals "
                "WHERE run_id = ? AND status = 'pending'",
                (run_id,),
            ).fetchone()
            if pending is not None:
                raise ValueError("a pending recovery approval already exists for this run")
            conn.execute(
                "INSERT INTO asset_review_workflow_recovery_approvals "
                "(approval_id, run_id, requested_by, requested_at, rationale, "
                "analysis_json, status, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)",
                (
                    approval_id, run_id, requested_by, ts, normalized_rationale,
                    json.dumps(analysis, ensure_ascii=False, sort_keys=True), ts,
                ),
            )
            conn.execute(
                "INSERT INTO asset_review_workflow_recovery_approval_events "
                "(event_id, approval_id, run_id, event_type, actor_user_id, comment, created_at) "
                "VALUES (?, ?, ?, 'requested', ?, ?, ?)",
                (new_ulid(), approval_id, run_id, requested_by, normalized_rationale, ts),
            )
        return self.get_workflow_recovery_approval(approval_id) or {}

    def decide_workflow_recovery_approval(
        self, *, approval_id: str, actor_user_id: int,
        decision: str, comment: str = "",
    ) -> dict[str, Any]:
        """Record an independent human decision; approval does not enqueue work."""
        if decision not in {"approved", "rejected"}:
            raise ValueError("decision must be approved or rejected")
        normalized_comment = comment.strip()
        if decision == "rejected" and not normalized_comment:
            raise ValueError("a rejection comment is required")
        ts = now_ts()
        with self._db.transaction() as conn:
            approval = conn.execute(
                "SELECT run_id, requested_by, status "
                "FROM asset_review_workflow_recovery_approvals WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
            if approval is None:
                raise ValueError("recovery approval not found")
            if str(approval["status"]) != "pending":
                raise ValueError("recovery approval has already been decided")
            if int(approval["requested_by"]) == actor_user_id:
                raise ValueError("the requester cannot decide their own recovery request")
            updated = conn.execute(
                "UPDATE asset_review_workflow_recovery_approvals "
                "SET status = ?, decided_by = ?, decided_at = ?, "
                "decision_comment = ?, updated_at = ? "
                "WHERE approval_id = ? AND status = 'pending'",
                (
                    decision, actor_user_id, ts, normalized_comment, ts, approval_id,
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("recovery approval was concurrently decided")
            conn.execute(
                "INSERT INTO asset_review_workflow_recovery_approval_events "
                "(event_id, approval_id, run_id, event_type, actor_user_id, comment, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    new_ulid(), approval_id, str(approval["run_id"]),
                    decision, actor_user_id, normalized_comment, ts,
                ),
            )
        return self.get_workflow_recovery_approval(approval_id) or {}

    def get_workflow_recovery_approval(
        self, approval_id: str,
    ) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_workflow_recovery_approvals "
                "WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
            if row is None:
                return None
            events = conn.execute(
                "SELECT event_id, approval_id, run_id, event_type, actor_user_id, "
                "comment, created_at "
                "FROM asset_review_workflow_recovery_approval_events "
                "WHERE approval_id = ? ORDER BY id",
                (approval_id,),
            ).fetchall()
        result = dict(row)
        result["analysis"] = json.loads(result.pop("analysis_json") or "{}")
        result["events"] = [dict(event) for event in events]
        return result

    def list_workflow_recovery_approvals(
        self, *, run_id: str,
    ) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT approval_id FROM asset_review_workflow_recovery_approvals "
                "WHERE run_id = ? ORDER BY requested_at DESC, id DESC",
                (run_id,),
            ).fetchall()
        return [
            item for row in rows
            if (item := self.get_workflow_recovery_approval(str(row["approval_id"])))
            is not None
        ]

    def retry_failed_single_node_workflow_run(
        self, *, run_id: str, actor_user_id: int,
    ) -> dict[str, Any]:
        """Safely requeue a failed one-node run without replaying successful DAG nodes.

        Multi-node recovery is deliberately rejected until dependency-aware
        downstream invalidation and business-side-effect policies are defined.
        The original node execution row and event history are retained.
        """
        ts = now_ts()
        with self._db.transaction() as conn:
            run = conn.execute(
                "SELECT status FROM asset_review_workflow_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if run is None:
                raise ValueError("workflow run not found")
            if str(run["status"]) != "failed":
                raise ValueError("only failed workflow runs can be manually retried")
            nodes = conn.execute(
                "SELECT node_execution_id, node_id, status, attempts, max_attempts "
                "FROM asset_review_workflow_nodes WHERE run_id = ? ORDER BY id",
                (run_id,),
            ).fetchall()
            if len(nodes) != 1:
                raise ValueError("manual retry currently supports single-node workflow runs only")
            node = nodes[0]
            if str(node["status"]) != "failed":
                raise ValueError("the workflow node is not in a retryable failed state")
            run_update = conn.execute(
                "UPDATE asset_review_workflow_runs SET status = 'queued', "
                "started_at = NULL, finished_at = NULL, updated_at = ? "
                "WHERE run_id = ? AND status = 'failed'",
                (ts, run_id),
            )
            if run_update.rowcount != 1:
                raise ValueError("workflow run was concurrently modified; refresh before retrying")
            node_update = conn.execute(
                "UPDATE asset_review_workflow_nodes SET status = 'pending', attempts = 0, "
                "available_at = ?, started_at = NULL, finished_at = NULL, "
                "error_text = '', output_json = '{}', lease_owner = NULL, "
                "lease_token = NULL, lease_expires_at = NULL, heartbeat_at = NULL, "
                "updated_at = ? WHERE node_execution_id = ? AND status = 'failed'",
                (ts, ts, str(node["node_execution_id"])),
            )
            if node_update.rowcount != 1:
                raise ValueError("workflow node was concurrently modified; retry was rolled back")
            self._record_workflow_event(
                conn, run_id=run_id,
                node_execution_id=str(node["node_execution_id"]),
                event_type="node_manual_retry_requested",
                payload={
                    "node_id": str(node["node_id"]),
                    "previous_attempts": int(node["attempts"]),
                    "max_attempts_per_cycle": int(node["max_attempts"]),
                },
                actor=str(actor_user_id), created_at=ts,
            )
            self._record_workflow_event(
                conn, run_id=run_id, event_type="workflow_manual_retry_requested",
                payload={"scope": "single_node", "node_id": str(node["node_id"])},
                actor=str(actor_user_id), created_at=ts,
            )
        return self.get_workflow_run(run_id) or {}

    def cancel_workflow_run(
        self, *, run_id: str, actor_user_id: int,
    ) -> dict[str, Any]:
        ts = now_ts()
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT status FROM asset_review_workflow_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise ValueError("workflow run not found")
            if str(row["status"]) in {"succeeded", "failed", "cancelled"}:
                raise ValueError("completed workflow run cannot be cancelled")
            active_nodes = conn.execute(
                "SELECT node_execution_id, node_id, status, attempts "
                "FROM asset_review_workflow_nodes "
                "WHERE run_id = ? AND status IN ('pending', 'retry_wait', 'running') "
                "ORDER BY id",
                (run_id,),
            ).fetchall()
            conn.execute(
                "UPDATE asset_review_workflow_nodes SET status = 'cancelled', "
                "lease_owner = NULL, lease_token = NULL, lease_expires_at = NULL, "
                "finished_at = ?, updated_at = ? "
                "WHERE run_id = ? AND status IN ('pending', 'retry_wait', 'running')",
                (ts, ts, run_id),
            )
            for node in active_nodes:
                self._record_workflow_event(
                    conn,
                    run_id=run_id,
                    node_execution_id=str(node["node_execution_id"]),
                    event_type="node_cancelled",
                    payload={
                        "node_id": str(node["node_id"]),
                        "previous_status": str(node["status"]),
                        "attempts": int(node["attempts"]),
                        "reason": "workflow_cancelled_by_user",
                    },
                    actor=str(actor_user_id),
                    created_at=ts,
                )
            conn.execute(
                "UPDATE asset_review_workflow_runs SET status = 'cancelled', "
                "finished_at = ?, updated_at = ? WHERE run_id = ?",
                (ts, ts, run_id),
            )
            self._record_workflow_event(
                conn, run_id=run_id, event_type="workflow_cancelled",
                payload={"cancelled_node_count": len(active_nodes)},
                actor=str(actor_user_id), created_at=ts,
            )
        return self.get_workflow_run(run_id) or {}

    def get_report(self, report_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT r.*, t.name AS template_name, t.template_code FROM asset_review_reports r JOIN asset_review_report_templates t ON t.template_id = r.template_id WHERE r.report_id = ?",
                (report_id,),
            ).fetchone()
            sections = conn.execute(
                "SELECT * FROM asset_review_report_sections WHERE report_id = ? ORDER BY ordinal",
                (report_id,),
            ).fetchall()
        result = self._decode_report(row)
        if result is None:
            return None
        result["sections"] = []
        for section in sections:
            item = dict(section)
            item["required_field_codes"] = json.loads(item.pop("required_field_codes_json") or "[]")
            item["available_field_codes"] = json.loads(
                item.pop("available_field_codes_json") or "[]"
            )
            item["missing_field_codes"] = json.loads(item.pop("missing_field_codes_json") or "[]")
            result["sections"].append(item)
        return result


    def summarize_billing_imports(
        self,
        *,
        project_id: str,
        provider_key: str | None = None,
        mapping_id: str | None = None,
        import_id: str | None = None,
        model_ref: str | None = None,
        currency: str | None = None,
        match_status: str | None = None,
        created_after: int | None = None,
        created_before: int | None = None,
    ) -> dict[str, Any]:
        """Summarize staged billing and linked invocation telemetry without cross-currency totals."""
        from decimal import Decimal, InvalidOperation

        if not project_id.strip():
            raise ValueError("project_id is required")
        if created_after is not None and created_after < 0:
            raise ValueError("created_after cannot be negative")
        if created_before is not None and created_before < 0:
            raise ValueError("created_before cannot be negative")
        if (
            created_after is not None
            and created_before is not None
            and created_after >= created_before
        ):
            raise ValueError("created_after must be earlier than created_before")
        allowed_statuses = {
            "pending", "matched", "ambiguous", "unmatched", "mismatch", "ignored"
        }
        if match_status is not None and match_status not in allowed_statuses:
            raise ValueError("unsupported billing line match status")

        where = ["l.project_id = ?"]
        params: list[Any] = [project_id]
        for column, value in (
            ("i.provider_key", provider_key),
            ("i.mapping_id", mapping_id),
            ("i.import_id", import_id),
            ("l.model_ref", model_ref),
            ("l.currency", currency),
            ("l.match_status", match_status),
        ):
            if value is not None:
                where.append(f"{column} = ?")
                params.append(value)
        if created_after is not None:
            where.append("i.created_at >= ?")
            params.append(int(created_after))
        if created_before is not None:
            where.append("i.created_at < ?")
            params.append(int(created_before))

        query = (
            "SELECT l.line_id, l.model_ref, l.operation, l.currency, l.amount, "
            "l.input_tokens AS billed_input_tokens, l.output_tokens AS billed_output_tokens, "
            "l.match_status, l.matched_invocation_id, l.discrepancy_json, "
            "i.provider_key, i.mapping_id, i.import_id, "
            "v.pricing_status, v.pricing_currency, v.total_cost, "
            "v.input_tokens AS platform_input_tokens, "
            "v.output_tokens AS platform_output_tokens "
            "FROM asset_review_billing_import_lines l "
            "JOIN asset_review_billing_imports i "
            "ON i.project_id = l.project_id AND i.import_id = l.import_id "
            "LEFT JOIN asset_review_model_invocations v "
            "ON v.project_id = l.project_id "
            "AND v.invocation_id = l.matched_invocation_id WHERE "
            + " AND ".join(where)
            + " ORDER BY i.provider_key, l.model_ref, l.currency, l.record_index"
        )
        with self._db.connect() as conn:
            rows = conn.execute(query, tuple(params)).fetchall()
            platform_where = ["v.project_id = ?", "NOT EXISTS ("
                "SELECT 1 FROM asset_review_billing_import_lines l "
                "WHERE l.project_id = v.project_id "
                "AND l.matched_invocation_id = v.invocation_id)"]
            platform_params: list[Any] = [project_id]
            if created_after is not None:
                platform_where.append("v.created_at >= ?")
                platform_params.append(int(created_after))
            if created_before is not None:
                platform_where.append("v.created_at < ?")
                platform_params.append(int(created_before))
            if model_ref is not None:
                platform_where.append("v.model_ref = ?")
                platform_params.append(model_ref)
            platform_only_row = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_model_invocations v WHERE "
                + " AND ".join(platform_where),
                tuple(platform_params),
            ).fetchone()

        status_counts = {status: 0 for status in sorted(allowed_statuses)}
        groups: dict[tuple[str, str, str], dict[str, Any]] = {}
        discrepancy_reasons: dict[str, int] = {}
        totals_by_currency: dict[str, dict[str, Any]] = {}
        for raw in rows:
            item = dict(raw)
            status = str(item["match_status"])
            status_counts[status] = status_counts.get(status, 0) + 1
            currency_code = str(item["currency"] or "").strip()
            provider = str(item["provider_key"])
            model = str(item["model_ref"] or "")
            key = (provider, model, currency_code)
            group = groups.setdefault(
                key,
                {
                    "provider_key": provider,
                    "model_ref": model,
                    "currency": currency_code,
                    "line_count": 0,
                    "match_status_counts": {name: 0 for name in sorted(allowed_statuses)},
                    "billed_amount": Decimal(0),
                    "billed_amount_count": 0,
                    "comparable_estimated_cost": Decimal(0),
                    "comparable_cost_count": 0,
                    "amount_delta": Decimal(0),
                    "amount_comparison_count": 0,
                    "cost_unavailable_count": 0,
                    "currency_mismatch_count": 0,
                    "input_token_delta": 0,
                    "input_token_comparison_count": 0,
                    "output_token_delta": 0,
                    "output_token_comparison_count": 0,
                    "token_unavailable_count": 0,
                },
            )
            group["line_count"] += 1
            group["match_status_counts"][status] += 1
            if status != "ignored" and item["amount"] is not None and currency_code:
                try:
                    billed = Decimal(str(item["amount"]))
                except InvalidOperation:
                    billed = None
                if billed is not None:
                    group["billed_amount"] += billed
                    group["billed_amount_count"] += 1
                    currency_total = totals_by_currency.setdefault(
                        currency_code,
                        {
                            "currency": currency_code,
                            "billed_amount": Decimal(0),
                            "billed_line_count": 0,
                            "comparable_estimated_cost": Decimal(0),
                            "comparable_cost_count": 0,
                            "amount_delta": Decimal(0),
                            "amount_comparison_count": 0,
                        },
                    )
                    currency_total["billed_amount"] += billed
                    currency_total["billed_line_count"] += 1
                    if item["matched_invocation_id"]:
                        if item["pricing_status"] == "estimated" and item["total_cost"] is not None:
                            if str(item["pricing_currency"] or "") == currency_code:
                                estimated = Decimal(str(item["total_cost"]))
                                delta = billed - estimated
                                group["comparable_estimated_cost"] += estimated
                                group["comparable_cost_count"] += 1
                                group["amount_delta"] += delta
                                group["amount_comparison_count"] += 1
                                currency_total["comparable_estimated_cost"] += estimated
                                currency_total["comparable_cost_count"] += 1
                                currency_total["amount_delta"] += delta
                                currency_total["amount_comparison_count"] += 1
                            else:
                                group["currency_mismatch_count"] += 1
                        else:
                            group["cost_unavailable_count"] += 1
            billed_input = item["billed_input_tokens"]
            platform_input = item["platform_input_tokens"]
            billed_output = item["billed_output_tokens"]
            platform_output = item["platform_output_tokens"]
            if item["matched_invocation_id"]:
                if billed_input is not None and platform_input is not None:
                    group["input_token_delta"] += int(billed_input) - int(platform_input)
                    group["input_token_comparison_count"] += 1
                if billed_output is not None and platform_output is not None:
                    group["output_token_delta"] += int(billed_output) - int(platform_output)
                    group["output_token_comparison_count"] += 1
                if billed_input is None or platform_input is None or billed_output is None or platform_output is None:
                    group["token_unavailable_count"] += 1
            discrepancy = json.loads(item["discrepancy_json"] or "{}")
            reason = str(discrepancy.get("reason") or "")
            if reason:
                discrepancy_reasons[reason] = discrepancy_reasons.get(reason, 0) + 1

        def serialize_group(group: dict[str, Any]) -> dict[str, Any]:
            result = dict(group)
            for field in (
                "billed_amount", "comparable_estimated_cost", "amount_delta"
            ):
                if isinstance(result.get(field), Decimal):
                    result[field] = format(result[field], "f")
            return result

        return {
            "project_id": project_id,
            "filters": {
                "provider_key": provider_key,
                "mapping_id": mapping_id,
                "import_id": import_id,
                "model_ref": model_ref,
                "currency": currency,
                "match_status": match_status,
                "created_after": created_after,
                "created_before": created_before,
            },
            "total_lines": len(rows),
            "match_status_counts": status_counts,
            "by_provider_model_currency": [
                serialize_group(groups[key]) for key in sorted(groups)
            ],
            "by_currency": [
                serialize_group(totals_by_currency[key])
                for key in sorted(totals_by_currency)
            ],
            "discrepancy_reason_counts": discrepancy_reasons,
            "billing_only_line_count": status_counts.get("pending", 0)
            + status_counts.get("unmatched", 0)
            + status_counts.get("ambiguous", 0),
            "platform_only_invocation_count": int(
                platform_only_row["total"] if platform_only_row is not None else 0
            ),
            "comparison_policy": {
                "currency_isolation": True,
                "estimated_cost_requires_estimated_status_and_matching_currency": True,
                "missing_cost_is_not_zero": True,
                "token_comparison_requires_both_values": True,
                "platform_only_invocations_are_project_scoped": True,
            },
        }


    def save_billing_sla_policy(
        self, *, project_id: str, actor_user_id: int, task_type: str,
        duration_seconds: int, enabled: bool = True, policy_id: str | None = None,
    ) -> dict[str, Any]:
        normalized_type = task_type.strip()
        if not normalized_type or len(normalized_type) > 128:
            raise ValueError("task_type must contain 1 to 128 characters")
        if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int) or duration_seconds <= 0:
            raise ValueError("duration_seconds must be a positive integer")
        now = now_ts()
        with self._db.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM asset_review_billing_sla_policies WHERE project_id = ? AND task_type = ?",
                (project_id, normalized_type),
            ).fetchone()
            if existing is not None:
                if policy_id is not None and str(existing["policy_id"]) != policy_id:
                    raise ValueError("task_type already has a different SLA policy")
                selected_id = str(existing["policy_id"])
                old_enabled = bool(existing["enabled"])
                old_duration = int(existing["duration_seconds"])
                if old_enabled == bool(enabled) and old_duration == duration_seconds:
                    return dict(existing)
                action = "disabled" if old_enabled and not enabled else (
                    "enabled" if not old_enabled and enabled else "updated"
                )
                conn.execute(
                    "UPDATE asset_review_billing_sla_policies SET duration_seconds = ?, enabled = ?, "
                    "updated_at = ? WHERE project_id = ? AND policy_id = ?",
                    (duration_seconds, enabled if self._db.dialect == "postgresql" else int(enabled),
                     now, project_id, selected_id),
                )
            else:
                selected_id = policy_id or new_ulid()
                action = "created" if enabled else "disabled"
                try:
                    conn.execute(
                        "INSERT INTO asset_review_billing_sla_policies "
                        "(policy_id, project_id, task_type, duration_seconds, enabled, created_by, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (selected_id, project_id, normalized_type, duration_seconds,
                         enabled if self._db.dialect == "postgresql" else int(enabled),
                         actor_user_id, now, now),
                    )
                except Exception as exc:
                    if "UNIQUE" in str(exc).upper():
                        raise ValueError("SLA policy identifier or task_type already exists") from exc
                    raise
            conn.execute(
                "INSERT INTO asset_review_billing_sla_policy_revisions "
                "(revision_id, project_id, policy_id, task_type, duration_seconds, enabled, action, actor_user_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_ulid(), project_id, selected_id, normalized_type, duration_seconds,
                 enabled if self._db.dialect == "postgresql" else int(enabled),
                 action, actor_user_id, now),
            )
            row = conn.execute(
                "SELECT * FROM asset_review_billing_sla_policies WHERE project_id = ? AND policy_id = ?",
                (project_id, selected_id),
            ).fetchone()
        return dict(row)

    def list_billing_sla_policies(
        self, *, project_id: str, enabled: bool | None = None,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM asset_review_billing_sla_policies WHERE project_id = ?"
        params: list[Any] = [project_id]
        if enabled is not None:
            query += " AND enabled = ?"
            params.append(enabled if self._db.dialect == "postgresql" else int(enabled))
        query += " ORDER BY task_type, policy_id"
        with self._db.connect() as conn:
            rows = conn.execute(query, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    def list_billing_sla_policy_revisions(
        self, *, project_id: str, policy_id: str, limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid SLA policy revision pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_sla_policy_revisions "
                "WHERE project_id = ? AND policy_id = ? ORDER BY created_at DESC, revision_id DESC "
                "LIMIT ? OFFSET ?",
                (project_id, policy_id, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_sla_policy_revisions "
                "WHERE project_id = ? AND policy_id = ?", (project_id, policy_id),
            ).fetchone()
        return {"items": [dict(row) for row in rows],
                "total": int(total["total"] if total is not None else 0),
                "limit": limit, "offset": offset}

    def summarize_billing_review_sla(
        self, *, project_id: str, as_of: int | None = None,
        assigned_to: int | None = None, task_type: str | None = None,
        created_after: int | None = None, created_before: int | None = None,
    ) -> dict[str, Any]:
        """Summarize SLA delivery and processing durations without mutating task state."""
        evaluated_at = now_ts() if as_of is None else int(as_of)
        if evaluated_at < 0:
            raise ValueError("as_of must be a non-negative Unix timestamp")
        if created_after is not None and created_after < 0:
            raise ValueError("created_after must be a non-negative Unix timestamp")
        if created_before is not None and created_before < 0:
            raise ValueError("created_before must be a non-negative Unix timestamp")
        if created_after is not None and created_before is not None and created_after > created_before:
            raise ValueError("created_after must not be later than created_before")
        where = ["t.project_id = ?"]
        params: list[Any] = [project_id]
        for column, value in (
            ("t.assigned_to", assigned_to), ("t.task_type", task_type),
            ("t.created_at >= ", created_after), ("t.created_at <= ", created_before),
        ):
            if value is not None:
                if column.endswith(" "):
                    where.append(column + "?")
                else:
                    where.append(column + " = ?")
                params.append(value)
        predicate = " AND ".join(where)
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT t.task_id, t.task_type, t.assigned_to, u.username AS assignee_username, "
                "t.status, t.created_at, t.completed_at, t.due_at "
                "FROM asset_review_billing_review_tasks t "
                "LEFT JOIN users u ON u.id = t.assigned_to "
                f"WHERE {predicate} ORDER BY t.created_at, t.task_id",
                tuple(params),
            ).fetchall()

        def blank() -> dict[str, Any]:
            return {
                "total_tasks": 0, "sla_tasks": 0, "completed_tasks": 0, "cancelled_tasks": 0,
                "completed_on_time": 0, "completed_late": 0, "active_overdue": 0,
                "completion_rate": None, "on_time_rate": None,
                "average_processing_seconds": None, "average_lateness_seconds": None,
                "average_active_overdue_seconds": None,
            }

        def accumulate(target: dict[str, Any], row: Any) -> None:
            target["total_tasks"] += 1
            due_at = row["due_at"]
            completed_at = row["completed_at"]
            created_at = int(row["created_at"])
            is_completed = row["status"] == "completed" and completed_at is not None
            if row["status"] == "cancelled":
                target["cancelled_tasks"] += 1
            if due_at is not None:
                target["sla_tasks"] += 1
            if is_completed:
                target["completed_tasks"] += 1
                duration = max(0, int(completed_at) - created_at)
                target.setdefault("_processing_total", 0)
                target["_processing_total"] += duration
                if due_at is not None:
                    if int(completed_at) <= int(due_at):
                        target["completed_on_time"] += 1
                    else:
                        target["completed_late"] += 1
                        target.setdefault("_lateness_total", 0)
                        target["_lateness_total"] += int(completed_at) - int(due_at)
            elif due_at is not None and row["status"] in {"open", "assigned", "in_progress"}:
                overdue = max(0, evaluated_at - int(due_at))
                if overdue > 0:
                    target["active_overdue"] += 1
                    target.setdefault("_active_overdue_total", 0)
                    target["_active_overdue_total"] += overdue

        overall = blank()
        by_task_type: dict[str, dict[str, Any]] = {}
        by_assignee: dict[str, dict[str, Any]] = {}
        for row in rows:
            accumulate(overall, row)
            type_key = str(row["task_type"] or "unclassified")
            type_metrics = by_task_type.setdefault(type_key, {"key": type_key, **blank()})
            accumulate(type_metrics, row)
            assignee_key = str(row["assigned_to"]) if row["assigned_to"] is not None else "unassigned"
            assignee_metrics = by_assignee.setdefault(assignee_key, {
                "key": assignee_key,
                "label": row["assignee_username"] or ("未分配" if assignee_key == "unassigned" else assignee_key),
                **blank(),
            })
            accumulate(assignee_metrics, row)

        def finalize(metrics: dict[str, Any]) -> dict[str, Any]:
            completed = metrics["completed_tasks"]
            sla_completed = metrics["completed_on_time"] + metrics["completed_late"]
            completion_denominator = metrics["total_tasks"] - metrics["cancelled_tasks"]
            metrics["completion_rate"] = (
                round(completed / completion_denominator, 6) if completion_denominator else None
            )
            metrics["on_time_rate"] = (
                round(metrics["completed_on_time"] / sla_completed, 6) if sla_completed else None
            )
            metrics["average_processing_seconds"] = (
                round(metrics.pop("_processing_total") / completed, 2)
                if completed else None
            )
            lateness_count = metrics["completed_late"]
            metrics["average_lateness_seconds"] = (
                round(metrics.pop("_lateness_total") / lateness_count, 2)
                if lateness_count else None
            )
            active_count = metrics["active_overdue"]
            metrics["average_active_overdue_seconds"] = (
                round(metrics.pop("_active_overdue_total") / active_count, 2)
                if active_count else None
            )
            return metrics

        return {
            "project_id": project_id,
            "as_of": evaluated_at,
            "filters": {
                "assigned_to": assigned_to, "task_type": task_type,
                "created_after": created_after, "created_before": created_before,
            },
            "overall": finalize(overall),
            "by_task_type": [finalize(value) for _, value in sorted(by_task_type.items())],
            "by_assignee": [finalize(value) for _, value in sorted(by_assignee.items())],
        }

    def list_overdue_billing_review_tasks(
        self, *, project_id: str, as_of: int | None = None,
        assigned_to: int | None = None, limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid overdue task pagination")
        evaluated_at = now_ts() if as_of is None else int(as_of)
        where = [
            "t.project_id = ?", "t.due_at IS NOT NULL", "t.due_at < ?",
            "t.status IN ('open', 'assigned', 'in_progress')",
        ]
        params: list[Any] = [project_id, evaluated_at]
        if assigned_to is not None:
            where.append("t.assigned_to = ?")
            params.append(assigned_to)
        predicate = " AND ".join(where)
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT t.task_id, t.project_id, t.task_type, t.sla_policy_id, t.due_at, "
                "t.status, t.assigned_to, t.created_at, t.updated_at, u.username AS assignee_username, "
                "l.line_id, l.import_id, l.match_status "
                "FROM asset_review_billing_review_tasks t "
                "JOIN asset_review_billing_import_lines l ON l.project_id = t.project_id "
                "AND l.import_id = t.import_id AND l.line_id = t.line_id "
                "LEFT JOIN users u ON u.id = t.assigned_to "
                f"WHERE {predicate} ORDER BY t.due_at, t.task_id LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_review_tasks t WHERE " + predicate,
                tuple(params),
            ).fetchone()
        items = []
        for row in rows:
            item = dict(row)
            item["overdue_seconds"] = max(0, evaluated_at - int(item["due_at"]))
            item["sla_state"] = "overdue"
            items.append(item)
        return {"items": items, "total": int(total["total"] if total is not None else 0),
                "as_of": evaluated_at, "limit": limit, "offset": offset}

    def create_billing_task_extension_request(
        self, *, project_id: str, task_id: str, requested_by: int,
        requested_due_at: int, rationale: str,
    ) -> dict[str, Any]:
        rationale = rationale.strip()
        if not rationale or len(rationale) > 4000:
            raise ValueError("extension rationale must contain 1 to 4000 characters")
        if isinstance(requested_due_at, bool) or int(requested_due_at) <= 0:
            raise ValueError("requested_due_at must be a positive Unix timestamp")
        now = now_ts()
        request_id = new_ulid()
        with self._db.transaction() as conn:
            query = (
                "SELECT due_at, status FROM asset_review_billing_review_tasks "
                "WHERE project_id = ? AND task_id = ?"
            )
            if self._db.dialect == "postgresql":
                query += " FOR UPDATE"
            task = conn.execute(query, (project_id, task_id)).fetchone()
            if task is None:
                raise LookupError("billing review task not found")
            if task["status"] not in {"open", "assigned", "in_progress"}:
                raise ValueError("only active billing review tasks can request a deadline extension")
            current_due = int(task["due_at"]) if task["due_at"] is not None else None
            if current_due is not None and int(requested_due_at) <= current_due:
                raise ValueError("requested deadline must be later than the current deadline")
            conn.execute(
                "INSERT INTO asset_review_billing_task_extension_requests "
                "(request_id, project_id, task_id, requested_by, current_due_at, requested_due_at, "
                "rationale, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
                (request_id, project_id, task_id, requested_by, current_due,
                 int(requested_due_at), rationale, now),
            )
            conn.execute(
                "INSERT INTO asset_review_billing_task_extension_events "
                "(event_id, request_id, project_id, task_id, actor_user_id, event_type, "
                "from_due_at, to_due_at, comment, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'requested', ?, ?, ?, ?)",
                (new_ulid(), request_id, project_id, task_id, requested_by,
                 current_due, int(requested_due_at), rationale, now),
            )
            row = conn.execute(
                "SELECT * FROM asset_review_billing_task_extension_requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
        return dict(row)

    def decide_billing_task_extension_request(
        self, *, project_id: str, request_id: str, decided_by: int,
        decision: str, comment: str = "",
    ) -> dict[str, Any]:
        if decision not in {"approved", "rejected"}:
            raise ValueError("decision must be approved or rejected")
        comment = comment.strip()
        if len(comment) > 4000:
            raise ValueError("decision comment cannot exceed 4000 characters")
        now = now_ts()
        with self._db.transaction() as conn:
            query = (
                "SELECT * FROM asset_review_billing_task_extension_requests "
                "WHERE project_id = ? AND request_id = ?"
            )
            if self._db.dialect == "postgresql":
                query += " FOR UPDATE"
            request = conn.execute(query, (project_id, request_id)).fetchone()
            if request is None:
                raise LookupError("billing task extension request not found")
            if request["status"] != "pending":
                raise ValueError("billing task extension request has already been decided")
            task_query = (
                "SELECT due_at, status FROM asset_review_billing_review_tasks "
                "WHERE project_id = ? AND task_id = ?"
            )
            if self._db.dialect == "postgresql":
                task_query += " FOR UPDATE"
            task = conn.execute(task_query, (project_id, request["task_id"])).fetchone()
            if task is None:
                raise LookupError("billing review task not found")
            if decision == "approved":
                if task["status"] not in {"open", "assigned", "in_progress"}:
                    raise ValueError("only active billing review tasks can receive an approved extension")
                if task["due_at"] != request["current_due_at"]:
                    raise ValueError("task deadline changed after this extension was requested")
                conn.execute(
                    "UPDATE asset_review_billing_review_tasks SET due_at = ?, updated_at = ? "
                    "WHERE project_id = ? AND task_id = ?",
                    (request["requested_due_at"], now, project_id, request["task_id"]),
                )
            conn.execute(
                "UPDATE asset_review_billing_task_extension_requests SET status = ?, decided_by = ?, "
                "decision_comment = ?, decided_at = ? WHERE project_id = ? AND request_id = ?",
                (decision, decided_by, comment, now, project_id, request_id),
            )
            conn.execute(
                "INSERT INTO asset_review_billing_task_extension_events "
                "(event_id, request_id, project_id, task_id, actor_user_id, event_type, "
                "from_due_at, to_due_at, comment, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_ulid(), request_id, project_id, request["task_id"], decided_by,
                 decision, request["current_due_at"], request["requested_due_at"], comment, now),
            )
            row = conn.execute(
                "SELECT * FROM asset_review_billing_task_extension_requests WHERE project_id = ? AND request_id = ?",
                (project_id, request_id),
            ).fetchone()
        return dict(row)

    def list_billing_task_extension_requests(
        self, *, project_id: str, task_id: str | None = None,
        status: str | None = None, limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid extension request pagination")
        if status is not None and status not in {"pending", "approved", "rejected"}:
            raise ValueError("unsupported extension request status")
        where = ["project_id = ?"]
        params: list[Any] = [project_id]
        if task_id is not None:
            where.append("task_id = ?")
            params.append(task_id)
        if status is not None:
            where.append("status = ?")
            params.append(status)
        predicate = " AND ".join(where)
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_task_extension_requests WHERE "
                + predicate + " ORDER BY created_at DESC, request_id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_task_extension_requests WHERE " + predicate,
                tuple(params),
            ).fetchone()
        return {"items": [dict(row) for row in rows],
                "total": int(total["total"] if total is not None else 0),
                "limit": limit, "offset": offset}

    def list_billing_task_extension_events(
        self, *, project_id: str, task_id: str, limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid extension event pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_task_extension_events "
                "WHERE project_id = ? AND task_id = ? ORDER BY created_at DESC, event_id DESC "
                "LIMIT ? OFFSET ?",
                (project_id, task_id, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_task_extension_events "
                "WHERE project_id = ? AND task_id = ?", (project_id, task_id),
            ).fetchone()
        return {"items": [dict(row) for row in rows],
                "total": int(total["total"] if total is not None else 0),
                "limit": limit, "offset": offset}


    def save_billing_sla_notification_rule(
        self, *, project_id: str, actor_user_id: int, task_type: str,
        trigger_type: str, threshold_seconds: int, escalation_level: int,
        recipient_strategy: str, channel_key: str, config: dict[str, Any] | None = None,
        recipient_role: str | None = None, recipient_user_id: int | None = None,
        enabled: bool = True, rule_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or revise a project-scoped, configuration-driven SLA notification rule."""
        normalized_type = task_type.strip()
        normalized_channel = channel_key.strip()
        if not normalized_type or len(normalized_type) > 128:
            raise ValueError("task_type must contain 1 to 128 characters")
        if trigger_type not in {"before_due", "after_due"}:
            raise ValueError("unsupported notification trigger_type")
        if isinstance(threshold_seconds, bool) or not isinstance(threshold_seconds, int) or threshold_seconds < 0:
            raise ValueError("threshold_seconds must be a non-negative integer")
        if trigger_type == "before_due" and threshold_seconds == 0:
            raise ValueError("before_due notification threshold_seconds must be positive")
        if isinstance(escalation_level, bool) or not isinstance(escalation_level, int) or escalation_level < 0:
            raise ValueError("escalation_level must be a non-negative integer")
        if recipient_strategy not in {"assignee", "project_owner", "project_role", "explicit_user"}:
            raise ValueError("unsupported recipient_strategy")
        role = recipient_role.strip() if recipient_role is not None else None
        if recipient_strategy == "project_role":
            if not role:
                raise ValueError("recipient_role is required for project_role strategy")
        elif role is not None:
            raise ValueError("recipient_role is only valid for project_role strategy")
        if recipient_strategy == "explicit_user":
            if recipient_user_id is None:
                raise ValueError("recipient_user_id is required for explicit_user strategy")
        elif recipient_user_id is not None:
            raise ValueError("recipient_user_id is only valid for explicit_user strategy")
        if not normalized_channel or len(normalized_channel) > 128:
            raise ValueError("channel_key must contain 1 to 128 characters")
        config_json = json.dumps(config or {}, ensure_ascii=False, allow_nan=False, sort_keys=True)
        now = now_ts()
        selected_id = rule_id or new_ulid()
        with self._db.transaction() as conn:
            sla_policy = conn.execute(
                "SELECT 1 FROM asset_review_billing_sla_policies "
                "WHERE project_id = ? AND task_type = ?",
                (project_id, normalized_type),
            ).fetchone()
            if sla_policy is None:
                raise ValueError("an SLA policy must exist for the notification rule task_type")
            if recipient_strategy == "explicit_user":
                member = conn.execute(
                    "SELECT 1 FROM asset_review_project_members WHERE project_id = ? AND user_id = ?",
                    (project_id, recipient_user_id),
                ).fetchone()
                if member is None:
                    raise ValueError("explicit notification recipient must be a project member")
            existing = conn.execute(
                "SELECT * FROM asset_review_billing_sla_notification_rules "
                "WHERE project_id = ? AND rule_id = ?",
                (project_id, selected_id),
            ).fetchone()
            values = {
                "task_type": normalized_type, "trigger_type": trigger_type,
                "threshold_seconds": threshold_seconds, "escalation_level": escalation_level,
                "recipient_strategy": recipient_strategy, "recipient_role": role,
                "recipient_user_id": recipient_user_id, "channel_key": normalized_channel,
                "enabled": bool(enabled), "config_json": config_json,
            }
            if existing is not None:
                if self._db.dialect == "postgresql":
                    conn.execute(
                        "SELECT rule_id FROM asset_review_billing_sla_notification_rules "
                        "WHERE project_id = ? AND rule_id = ? FOR UPDATE",
                        (project_id, selected_id),
                    ).fetchone()
                previous = {
                    "task_type": existing["task_type"], "trigger_type": existing["trigger_type"],
                    "threshold_seconds": int(existing["threshold_seconds"]),
                    "escalation_level": int(existing["escalation_level"]),
                    "recipient_strategy": existing["recipient_strategy"],
                    "recipient_role": existing["recipient_role"],
                    "recipient_user_id": existing["recipient_user_id"],
                    "channel_key": existing["channel_key"], "enabled": bool(existing["enabled"]),
                    "config_json": existing["config_json"],
                }
                if previous == values:
                    result = dict(existing)
                    result["config"] = json.loads(result.pop("config_json"))
                    return result
                action = "disabled" if previous["enabled"] and not enabled else (
                    "enabled" if not previous["enabled"] and enabled else "updated"
                )
                conn.execute(
                    "UPDATE asset_review_billing_sla_notification_rules SET task_type = ?, "
                    "trigger_type = ?, threshold_seconds = ?, escalation_level = ?, "
                    "recipient_strategy = ?, recipient_role = ?, recipient_user_id = ?, "
                    "channel_key = ?, enabled = ?, config_json = ?, updated_at = ? "
                    "WHERE project_id = ? AND rule_id = ?",
                    (normalized_type, trigger_type, threshold_seconds, escalation_level,
                     recipient_strategy, role, recipient_user_id, normalized_channel,
                     enabled if self._db.dialect == "postgresql" else int(enabled),
                     config_json, now, project_id, selected_id),
                )
            else:
                action = "created" if enabled else "disabled"
                conn.execute(
                    "INSERT INTO asset_review_billing_sla_notification_rules "
                    "(rule_id, project_id, task_type, trigger_type, threshold_seconds, "
                    "escalation_level, recipient_strategy, recipient_role, recipient_user_id, "
                    "channel_key, enabled, config_json, created_by, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (selected_id, project_id, normalized_type, trigger_type, threshold_seconds,
                     escalation_level, recipient_strategy, role, recipient_user_id, normalized_channel,
                     enabled if self._db.dialect == "postgresql" else int(enabled),
                     config_json, actor_user_id, now, now),
                )
            revision = conn.execute(
                "SELECT COALESCE(MAX(revision_number), 0) + 1 AS next_revision "
                "FROM asset_review_billing_sla_notification_rule_revisions "
                "WHERE project_id = ? AND rule_id = ?",
                (project_id, selected_id),
            ).fetchone()
            snapshot = {**values, "project_id": project_id, "rule_id": selected_id,
                        "revision_number": int(revision["next_revision"])}
            conn.execute(
                "INSERT INTO asset_review_billing_sla_notification_rule_revisions "
                "(revision_id, project_id, rule_id, revision_number, snapshot_json, action, "
                "actor_user_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (new_ulid(), project_id, selected_id, int(revision["next_revision"]),
                 json.dumps(snapshot, ensure_ascii=False, sort_keys=True), action, actor_user_id, now),
            )
            row = conn.execute(
                "SELECT * FROM asset_review_billing_sla_notification_rules "
                "WHERE project_id = ? AND rule_id = ?",
                (project_id, selected_id),
            ).fetchone()
        result = dict(row)
        result["config"] = json.loads(result.pop("config_json"))
        return result

    def list_billing_sla_notification_rules(
        self, *, project_id: str, task_type: str | None = None,
        enabled: bool | None = None, limit: int = 100, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("invalid SLA notification rule pagination")
        where = ["project_id = ?"]
        params: list[Any] = [project_id]
        if task_type is not None:
            where.append("task_type = ?")
            params.append(task_type)
        if enabled is not None:
            where.append("enabled = ?")
            params.append(enabled if self._db.dialect == "postgresql" else int(enabled))
        predicate = " AND ".join(where)
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_sla_notification_rules WHERE "
                + predicate + " ORDER BY task_type, trigger_type, threshold_seconds, escalation_level, rule_id "
                "LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_sla_notification_rules WHERE " + predicate,
                tuple(params),
            ).fetchone()
        items = []
        for row in rows:
            item = dict(row)
            item["config"] = json.loads(item.pop("config_json") or "{}")
            items.append(item)
        return {"items": items, "total": int(total["total"] if total is not None else 0),
                "limit": limit, "offset": offset}

    def list_billing_sla_notification_rule_revisions(
        self, *, project_id: str, rule_id: str, limit: int = 100, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("invalid SLA notification rule revision pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_sla_notification_rule_revisions "
                "WHERE project_id = ? AND rule_id = ? "
                "ORDER BY revision_number DESC LIMIT ? OFFSET ?",
                (project_id, rule_id, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_sla_notification_rule_revisions "
                "WHERE project_id = ? AND rule_id = ?", (project_id, rule_id),
            ).fetchone()
        items = [dict(row) for row in rows]
        for item in items:
            item["snapshot"] = json.loads(item.pop("snapshot_json"))
        return {"items": items, "total": int(total["total"] if total is not None else 0),
                "limit": limit, "offset": offset}

    def enqueue_due_billing_sla_notifications(
        self, *, project_id: str | None = None, as_of: int | None = None,
        limit: int = 500,
    ) -> dict[str, int]:
        """Materialize eligible reminder/escalation events into an idempotent outbox."""
        evaluated_at = now_ts() if as_of is None else int(as_of)
        if evaluated_at < 0 or not 1 <= limit <= 5000:
            raise ValueError("invalid notification evaluation time or limit")
        where = [
            "r.enabled = ?", "t.due_at IS NOT NULL",
            "t.status IN ('open', 'assigned', 'in_progress')",
            "NOT EXISTS (SELECT 1 FROM asset_review_billing_notification_outbox o "
            "WHERE o.project_id = t.project_id AND o.task_id = t.task_id "
            "AND o.rule_id = r.rule_id AND o.task_due_at = t.due_at)",
            "((r.trigger_type = 'before_due' AND t.due_at - r.threshold_seconds <= ? AND t.due_at > ?) "
            "OR (r.trigger_type = 'after_due' AND t.due_at + r.threshold_seconds <= ?))",
        ]
        params: list[Any] = [
            True if self._db.dialect == "postgresql" else 1,
            evaluated_at, evaluated_at, evaluated_at,
        ]
        if project_id is not None:
            where.append("t.project_id = ?")
            params.append(project_id)
        recipient_eligibility = (
            "(r.recipient_strategy = 'project_owner' "
            "OR (r.recipient_strategy = 'assignee' AND t.assigned_to IS NOT NULL) "
            "OR (r.recipient_strategy = 'project_role' AND EXISTS ("
            "SELECT 1 FROM asset_review_project_members m "
            "WHERE m.project_id = t.project_id AND m.role = r.recipient_role)) "
            "OR (r.recipient_strategy = 'explicit_user' AND EXISTS ("
            "SELECT 1 FROM asset_review_project_members m "
            "WHERE m.project_id = t.project_id AND m.user_id = r.recipient_user_id)))"
        )
        created = 0
        skipped = 0
        with self._db.transaction() as conn:
            skipped_row = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_sla_notification_rules r "
                "JOIN asset_review_billing_review_tasks t ON t.project_id = r.project_id "
                "AND t.task_type = r.task_type "
                "JOIN asset_review_projects p ON p.project_id = t.project_id "
                f"WHERE {' AND '.join(where)} AND NOT {recipient_eligibility}",
                tuple(params),
            ).fetchone()
            skipped = int(skipped_row["total"] if skipped_row is not None else 0)
            where.append(recipient_eligibility)
            candidate_params = (*params, limit)
            candidates = conn.execute(
                "SELECT r.*, t.project_id AS task_project_id, t.task_id, t.task_type AS current_task_type, "
                "t.assigned_to, t.due_at, p.owner_user_id "
                "FROM asset_review_billing_sla_notification_rules r "
                "JOIN asset_review_billing_review_tasks t ON t.project_id = r.project_id "
                "AND t.task_type = r.task_type "
                "JOIN asset_review_projects p ON p.project_id = t.project_id "
                f"WHERE {' AND '.join(where)} ORDER BY t.due_at, r.escalation_level, r.rule_id "
                "LIMIT ?",
                candidate_params,
            ).fetchall()
            for rule in candidates:
                due_at = int(rule["due_at"])
                threshold = int(rule["threshold_seconds"])
                if rule["recipient_strategy"] == "assignee":
                    recipients = [int(rule["assigned_to"])] if rule["assigned_to"] is not None else []
                elif rule["recipient_strategy"] == "project_owner":
                    recipients = [int(rule["owner_user_id"])]
                elif rule["recipient_strategy"] == "explicit_user":
                    recipients = [int(rule["recipient_user_id"])]
                else:
                    member_rows = conn.execute(
                        "SELECT user_id FROM asset_review_project_members "
                        "WHERE project_id = ? AND role = ? ORDER BY user_id",
                        (rule["task_project_id"], rule["recipient_role"]),
                    ).fetchall()
                    recipients = [int(item["user_id"]) for item in member_rows]
                if not recipients:
                    skipped += 1
                    continue
                revision_row = conn.execute(
                    "SELECT COALESCE(MAX(revision_number), 1) AS revision_number "
                    "FROM asset_review_billing_sla_notification_rule_revisions "
                    "WHERE project_id = ? AND rule_id = ?",
                    (rule["project_id"], rule["rule_id"]),
                ).fetchone()
                revision_number = int(revision_row["revision_number"])
                for recipient in recipients:
                    dedupe_key = (
                        f"{rule['project_id']}:{rule['task_id']}:{rule['rule_id']}:"
                        f"{due_at}:{recipient}"
                    )
                    payload = {
                        "project_id": rule["project_id"], "task_id": rule["task_id"],
                        "rule_revision": revision_number,
                        "task_type": rule["current_task_type"], "due_at": due_at,
                        "trigger_type": rule["trigger_type"], "threshold_seconds": threshold,
                        "escalation_level": int(rule["escalation_level"]),
                        "recipient_user_id": recipient, "channel_key": rule["channel_key"],
                        "config": json.loads(rule["config_json"] or "{}"),
                    }
                    notification_id = new_ulid()
                    result = conn.execute(
                        "INSERT INTO asset_review_billing_notification_outbox "
                        "(notification_id, project_id, task_id, rule_id, task_due_at, recipient_user_id, "
                        "channel_key, dedupe_key, payload_json, status, attempt_count, "
                        "available_at, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?, ?) "
                        "ON CONFLICT(dedupe_key) DO NOTHING",
                        (notification_id, rule["project_id"], rule["task_id"], rule["rule_id"],
                         due_at, recipient, rule["channel_key"], dedupe_key,
                         json.dumps(payload, ensure_ascii=False, sort_keys=True),
                         evaluated_at, evaluated_at, evaluated_at),
                    )
                    if result.rowcount:
                        created += 1
                        conn.execute(
                            "INSERT INTO asset_review_billing_notification_events "
                            "(event_id, project_id, notification_id, event_type, attempt_number, "
                            "detail_json, created_at) VALUES (?, ?, ?, 'queued', 0, '{}', ?)",
                            (new_ulid(), rule["project_id"], notification_id, evaluated_at),
                        )
            return {"created": created, "skipped_unassigned": skipped, "evaluated_at": evaluated_at}

    def record_billing_notification_worker_state(
        self, *, worker_id: str, status: str, metrics: Mapping[str, Any],
        instance_token: str = "legacy", host_name: str | None = None,
        process_id: int | None = None, error_category: str | None = None,
        stale_after_seconds: int | None = None, now: int | None = None,
    ) -> dict[str, Any]:
        """Persist a worker snapshot using a fencing token for each process incarnation.

        A new process may take over a logical worker ID only after its prior
        heartbeat is stale or the prior process recorded a terminal state.
        Heartbeats and shutdowns from a fenced-out process cannot overwrite the
        current owner.
        """
        normalized_id = worker_id.strip()
        normalized_token = instance_token.strip()
        recorded_at = now_ts() if now is None else int(now)
        threshold = stale_after_seconds
        if threshold is None:
            try:
                threshold = int(os.environ.get(
                    "OCTOP_ASSET_REVIEW_NOTIFICATION_WORKER_STALE_AFTER_SECONDS", "180",
                ))
            except (TypeError, ValueError) as exc:
                raise ValueError("invalid notification worker stale threshold") from exc
        if not normalized_id or not normalized_token or status not in {"running", "stopped", "failed"}:
            raise ValueError("invalid notification worker identity, token or status")
        if recorded_at < 0 or (process_id is not None and process_id <= 0):
            raise ValueError("invalid notification worker timestamp or process id")
        if not 5 <= threshold <= 86400:
            raise ValueError("stale_after_seconds must be between 5 and 86400")
        if error_category is not None and not error_category.strip():
            raise ValueError("error_category must be non-empty when supplied")
        metrics_json = json.dumps(dict(metrics), ensure_ascii=False, sort_keys=True, default=str)
        stopped_at = recorded_at if status in {"stopped", "failed"} else None
        metrics_placeholder = "CAST(? AS JSONB)" if self._db.dialect == "postgresql" else "?"
        stale_before = recorded_at - threshold
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO asset_review_billing_notification_workers "
                "(worker_id, status, host_name, process_id, started_at, heartbeat_at, "
                "stopped_at, metrics_json, error_category, updated_at, instance_token) "
                f"VALUES (?, ?, ?, ?, ?, ?, ?, {metrics_placeholder}, ?, ?, ?) "
                "ON CONFLICT(worker_id) DO UPDATE SET "
                "started_at = CASE WHEN excluded.status = 'running' "
                "AND asset_review_billing_notification_workers.status IN ('stopped', 'failed') "
                "THEN excluded.heartbeat_at "
                "WHEN excluded.status = 'running' "
                "AND asset_review_billing_notification_workers.instance_token <> excluded.instance_token "
                "AND asset_review_billing_notification_workers.heartbeat_at <= ? "
                "THEN excluded.heartbeat_at "
                "ELSE asset_review_billing_notification_workers.started_at END, "
                "status = excluded.status, host_name = excluded.host_name, "
                "process_id = excluded.process_id, heartbeat_at = excluded.heartbeat_at, "
                "stopped_at = excluded.stopped_at, metrics_json = excluded.metrics_json, "
                "error_category = excluded.error_category, updated_at = excluded.updated_at, "
                "instance_token = excluded.instance_token "
                "WHERE asset_review_billing_notification_workers.instance_token = excluded.instance_token "
                "OR (excluded.status = 'running' AND ("
                "asset_review_billing_notification_workers.status IN ('stopped', 'failed') "
                "OR asset_review_billing_notification_workers.heartbeat_at <= ?))",
                (normalized_id, status, host_name, process_id, recorded_at, recorded_at,
                 stopped_at, metrics_json, error_category, recorded_at, normalized_token,
                 stale_before, stale_before),
            )
            row = conn.execute(
                "SELECT * FROM asset_review_billing_notification_workers WHERE worker_id = ?",
                (normalized_id,),
            ).fetchone()
        result = dict(row)
        if result.get("instance_token") != normalized_token:
            raise BillingNotificationWorkerIdentityConflict(
                f"notification worker_id '{normalized_id}' is owned by another active instance"
            )
        raw_metrics = result.pop("metrics_json")
        result["metrics"] = (
            json.loads(raw_metrics)
            if isinstance(raw_metrics, (str, bytes, bytearray))
            else dict(raw_metrics or {})
        )
        return result

    def list_billing_notification_workers(
        self, *, stale_after_seconds: int, now: int | None = None,
    ) -> list[dict[str, Any]]:
        """List worker snapshots and classify running workers with stale heartbeats."""
        checked_at = now_ts() if now is None else int(now)
        if stale_after_seconds < 1 or checked_at < 0:
            raise ValueError("stale_after_seconds must be positive and now non-negative")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_notification_workers "
                "ORDER BY heartbeat_at DESC, worker_id"
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            raw_metrics = item.pop("metrics_json")
            item["metrics"] = (
                json.loads(raw_metrics)
                if isinstance(raw_metrics, (str, bytes, bytearray))
                else dict(raw_metrics or {})
            )
            item["health_status"] = (
                "stale" if item["status"] == "running"
                and checked_at - int(item["heartbeat_at"]) > stale_after_seconds
                else item["status"]
            )
            result.append(item)
        return result

    def claim_billing_notifications(
        self, *, worker_id: str, now: int | None = None,
        lease_seconds: int = 60, limit: int = 20,
        channel_keys: list[str] | tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        if not worker_id.strip() or lease_seconds <= 0 or not 1 <= limit <= 200:
            raise ValueError("invalid notification worker lease or batch size")
        normalized_channels = tuple(sorted({str(item).strip() for item in (channel_keys or ()) if str(item).strip()}))
        if channel_keys is not None and not normalized_channels:
            return []
        claimed_at = now_ts() if now is None else int(now)
        if claimed_at < 0:
            raise ValueError("now must be a non-negative Unix timestamp")
        claimed: list[dict[str, Any]] = []
        with self._db.transaction() as conn:
            stale_query = (
                "SELECT o.* FROM asset_review_billing_notification_outbox o "
                "JOIN asset_review_billing_review_tasks t ON t.project_id = o.project_id "
                "AND t.task_id = o.task_id "
                "WHERE o.status IN ('pending', 'failed') AND "
                "(t.status NOT IN ('open', 'assigned', 'in_progress') "
                "OR t.due_at IS NULL OR t.due_at <> o.task_due_at)"
            )
            if self._db.dialect == "postgresql":
                stale_query += " FOR UPDATE OF o"
            stale_rows = conn.execute(stale_query).fetchall()
            for stale in stale_rows:
                conn.execute(
                    "UPDATE asset_review_billing_notification_outbox SET status = 'cancelled', "
                    "updated_at = ?, last_error = 'task state or deadline changed before delivery' "
                    "WHERE notification_id = ? AND status IN ('pending', 'failed')",
                    (claimed_at, stale["notification_id"]),
                )
                conn.execute(
                    "INSERT INTO asset_review_billing_notification_events "
                    "(event_id, project_id, notification_id, event_type, attempt_number, "
                    "worker_id, detail_json, created_at) "
                    "VALUES (?, ?, ?, 'cancelled', ?, ?, ?, ?)",
                    (new_ulid(), stale["project_id"], stale["notification_id"],
                     int(stale["attempt_count"]), worker_id,
                     json.dumps({"reason": "task_state_or_deadline_changed"}, sort_keys=True),
                     claimed_at),
                )
            query = (
                "SELECT * FROM asset_review_billing_notification_outbox "
                "WHERE ((status IN ('pending', 'failed') AND available_at <= ?) "
                "OR (status = 'processing' AND lease_expires_at <= ?))"
            )
            query_params: list[Any] = [claimed_at, claimed_at]
            if channel_keys is not None:
                placeholders = ", ".join("?" for _ in normalized_channels)
                query += f" AND channel_key IN ({placeholders})"
                query_params.extend(normalized_channels)
            query += " ORDER BY available_at, created_at, notification_id LIMIT ?"
            query_params.append(limit)
            if self._db.dialect == "postgresql":
                query = query.replace(
                    "LIMIT ?", "LIMIT ? FOR UPDATE SKIP LOCKED"
                )
            rows = conn.execute(query, tuple(query_params)).fetchall()
            for row in rows:
                attempt = int(row["attempt_count"]) + 1
                updated = conn.execute(
                    "UPDATE asset_review_billing_notification_outbox SET status = 'processing', "
                    "attempt_count = ?, lease_owner = ?, lease_expires_at = ?, "
                    "updated_at = ?, last_error = NULL WHERE notification_id = ? "
                    "AND ((status IN ('pending', 'failed') AND available_at <= ?) "
                    "OR (status = 'processing' AND lease_expires_at <= ?))",
                    (attempt, worker_id, claimed_at + lease_seconds, claimed_at,
                     row["notification_id"], claimed_at, claimed_at),
                )
                if not updated.rowcount:
                    continue
                claim_event = "retried" if int(row["attempt_count"]) > 0 else "claimed"
                conn.execute(
                    "INSERT INTO asset_review_billing_notification_events "
                    "(event_id, project_id, notification_id, event_type, attempt_number, "
                    "worker_id, detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?, '{}', ?)",
                    (new_ulid(), row["project_id"], row["notification_id"],
                     claim_event, attempt, worker_id, claimed_at),
                )
                item = dict(row)
                item.update({"status": "processing", "attempt_count": attempt,
                             "lease_owner": worker_id, "lease_expires_at": claimed_at + lease_seconds})
                item["payload"] = json.loads(item.pop("payload_json"))
                claimed.append(item)
        return claimed

    def validate_billing_notification_before_delivery(
        self, *, notification_id: str, worker_id: str, now: int | None = None,
    ) -> bool:
        """Revalidate the task and lease immediately before external delivery.

        This closes the claim-to-send gap for changes already committed to the
        database. A task can still change after this transaction commits and
        before a remote provider accepts the message; that cross-system race is
        documented as best-effort because it cannot be made atomic here.
        """
        checked_at = now_ts() if now is None else int(now)
        if checked_at < 0 or not worker_id.strip():
            raise ValueError("invalid notification validation context")
        with self._db.transaction() as conn:
            query = (
                "SELECT o.notification_id, o.project_id, o.status, o.lease_owner, "
                "o.lease_expires_at, o.attempt_count, o.task_due_at, t.status AS task_status, "
                "t.due_at AS current_due_at "
                "FROM asset_review_billing_notification_outbox o "
                "JOIN asset_review_billing_review_tasks t ON t.project_id = o.project_id "
                "AND t.task_id = o.task_id WHERE o.notification_id = ?"
            )
            if self._db.dialect == "postgresql":
                query += " FOR UPDATE OF o, t"
            row = conn.execute(query, (notification_id,)).fetchone()
            if row is None:
                raise LookupError("billing notification not found")
            if (
                row["status"] != "processing"
                or row["lease_owner"] != worker_id
                or int(row["lease_expires_at"] or 0) <= checked_at
            ):
                return False
            task_is_active = row["task_status"] in {"open", "assigned", "in_progress"}
            deadline_is_current = (
                row["current_due_at"] is not None
                and int(row["current_due_at"]) == int(row["task_due_at"])
            )
            if task_is_active and deadline_is_current:
                return True
            reason = "task_state_or_deadline_changed_before_delivery"
            conn.execute(
                "UPDATE asset_review_billing_notification_outbox SET status = 'cancelled', "
                "lease_owner = NULL, lease_expires_at = NULL, updated_at = ?, "
                "last_error = 'task state or deadline changed before delivery' "
                "WHERE notification_id = ? AND status = 'processing' AND lease_owner = ?",
                (checked_at, notification_id, worker_id),
            )
            conn.execute(
                "INSERT INTO asset_review_billing_notification_events "
                "(event_id, project_id, notification_id, event_type, attempt_number, "
                "worker_id, detail_json, created_at) VALUES (?, ?, ?, 'cancelled', ?, ?, ?, ?)",
                (new_ulid(), row["project_id"], notification_id,
                 int(row["attempt_count"]), worker_id,
                 json.dumps({"reason": reason}, sort_keys=True), checked_at),
            )
            return False

    def renew_billing_notification_lease(
        self, *, notification_id: str, worker_id: str,
        lease_seconds: int, now: int | None = None,
    ) -> bool:
        """Extend an active lease only while its task remains deliverable."""
        renewed_at = now_ts() if now is None else int(now)
        if not notification_id.strip() or not worker_id.strip():
            raise ValueError("notification_id and worker_id are required")
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 5 and 3600")
        if renewed_at < 0:
            raise ValueError("now must be non-negative")
        with self._db.transaction() as conn:
            query = (
                "SELECT o.status, o.lease_owner, o.lease_expires_at, o.task_due_at, "
                "t.status AS task_status, t.due_at AS current_due_at "
                "FROM asset_review_billing_notification_outbox o "
                "JOIN asset_review_billing_review_tasks t ON t.project_id = o.project_id "
                "AND t.task_id = o.task_id WHERE o.notification_id = ?"
            )
            if self._db.dialect == "postgresql":
                query += " FOR UPDATE OF o, t"
            row = conn.execute(query, (notification_id,)).fetchone()
            if row is None:
                raise LookupError("billing notification not found")
            lease_is_owned = (
                row["status"] == "processing"
                and row["lease_owner"] == worker_id
                and int(row["lease_expires_at"] or 0) > renewed_at
            )
            if not lease_is_owned:
                return False
            task_is_active = row["task_status"] in {"open", "assigned", "in_progress"}
            deadline_is_current = (
                row["current_due_at"] is not None
                and int(row["current_due_at"]) == int(row["task_due_at"])
            )
            if not task_is_active or not deadline_is_current:
                reason = "task_state_or_deadline_changed_during_delivery"
                conn.execute(
                    "UPDATE asset_review_billing_notification_outbox "
                    "SET status = 'cancelled', lease_owner = NULL, lease_expires_at = NULL, "
                    "updated_at = ?, last_error = 'task state or deadline changed during delivery' "
                    "WHERE notification_id = ? AND status = 'processing' AND lease_owner = ?",
                    (renewed_at, notification_id, worker_id),
                )
                conn.execute(
                    "INSERT INTO asset_review_billing_notification_events "
                    "(event_id, project_id, notification_id, event_type, attempt_number, "
                    "worker_id, detail_json, created_at) VALUES (?, ?, ?, 'cancelled', ?, ?, ?, ?)",
                    (new_ulid(), row["project_id"], notification_id,
                     int(row["attempt_count"]), worker_id,
                     json.dumps({"reason": reason}, sort_keys=True), renewed_at),
                )
                return False
            updated = conn.execute(
                "UPDATE asset_review_billing_notification_outbox "
                "SET lease_expires_at = ?, updated_at = ? "
                "WHERE notification_id = ? AND status = 'processing' "
                "AND lease_owner = ? AND lease_expires_at > ?",
                (renewed_at + lease_seconds, renewed_at, notification_id, worker_id, renewed_at),
            )
            return bool(updated.rowcount)

    def finish_billing_notification(
        self, *, notification_id: str, worker_id: str, succeeded: bool,
        error: str = "", error_category: str = "provider_error",
        retryable: bool = True, retry_after_seconds: int = 60, max_attempts: int = 5,
        now: int | None = None,
    ) -> dict[str, Any]:
        if retry_after_seconds < 0 or max_attempts < 1:
            raise ValueError("invalid notification retry configuration")
        normalized_category = str(error_category).strip()
        if not normalized_category or len(normalized_category) > 64:
            raise ValueError("error_category must contain 1 to 64 characters")
        normalized_error = error.strip()
        if not succeeded and not normalized_error:
            raise ValueError("a failed notification requires an error description")
        if len(normalized_error) > 4000:
            normalized_error = normalized_error[:4000]
        completed_at = now_ts() if now is None else int(now)
        with self._db.transaction() as conn:
            query = (
                "SELECT * FROM asset_review_billing_notification_outbox "
                "WHERE notification_id = ?"
            )
            if self._db.dialect == "postgresql":
                query += " FOR UPDATE"
            row = conn.execute(query, (notification_id,)).fetchone()
            if row is None:
                raise LookupError("billing notification not found")
            if (
                row["status"] != "processing"
                or row["lease_owner"] != worker_id
                or int(row["lease_expires_at"] or 0) <= completed_at
            ):
                raise ValueError("notification lease is not owned by this worker")
            if succeeded:
                status = "sent"
                event_type = "delivered"
                available_at = int(row["available_at"])
                sent_at = completed_at
                last_error = None
            else:
                status = "dead" if (not retryable or int(row["attempt_count"]) >= max_attempts) else "failed"
                event_type = "dead_lettered" if status == "dead" else "failed"
                available_at = completed_at + retry_after_seconds
                sent_at = None
                last_error = normalized_error
            conn.execute(
                "UPDATE asset_review_billing_notification_outbox SET status = ?, "
                "available_at = ?, lease_owner = NULL, lease_expires_at = NULL, "
                "last_error = ?, sent_at = ?, updated_at = ? WHERE notification_id = ?",
                (status, available_at, last_error, sent_at, completed_at, notification_id),
            )
            conn.execute(
                "INSERT INTO asset_review_billing_notification_events "
                "(event_id, project_id, notification_id, event_type, attempt_number, "
                "worker_id, detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (new_ulid(), row["project_id"], notification_id, event_type,
                 int(row["attempt_count"]), worker_id,
                 json.dumps({"error": last_error, "error_category": normalized_category, "retryable": bool(retryable)} if last_error else {}, ensure_ascii=False, sort_keys=True),
                 completed_at),
            )
            updated_row = conn.execute(
                "SELECT * FROM asset_review_billing_notification_outbox WHERE notification_id = ?",
                (notification_id,),
            ).fetchone()
        result = dict(updated_row)
        result["payload"] = json.loads(result.pop("payload_json"))
        return result

    def replay_dead_billing_notification(
        self, *, project_id: str, notification_id: str,
        actor_user_id: int, rationale: str, now: int | None = None,
    ) -> dict[str, Any]:
        """Manually requeue one dead notification with immutable audit history."""
        normalized_rationale = rationale.strip()
        if not normalized_rationale or len(normalized_rationale) > 4000:
            raise ValueError("replay rationale must contain 1 to 4000 characters")
        if actor_user_id <= 0:
            raise ValueError("actor_user_id must be positive")
        replayed_at = now_ts() if now is None else int(now)
        if replayed_at < 0:
            raise ValueError("now must be non-negative")
        with self._db.transaction() as conn:
            query = (
                "SELECT o.*, t.status AS task_status, t.due_at AS current_due_at "
                "FROM asset_review_billing_notification_outbox o "
                "JOIN asset_review_billing_review_tasks t ON t.project_id = o.project_id "
                "AND t.task_id = o.task_id WHERE o.project_id = ? AND o.notification_id = ?"
            )
            if self._db.dialect == "postgresql":
                query += " FOR UPDATE OF o, t"
            row = conn.execute(query, (project_id, notification_id)).fetchone()
            if row is None:
                raise LookupError("billing notification not found")
            if row["status"] != "dead":
                raise ValueError("only dead-letter notifications can be manually replayed")
            if (
                row["task_status"] not in {"open", "assigned", "in_progress"}
                or row["current_due_at"] is None
                or int(row["current_due_at"]) != int(row["task_due_at"])
            ):
                raise ValueError("notification task state or deadline is no longer current")
            previous_attempt_count = int(row["attempt_count"])
            previous_dedupe_key = str(row["dedupe_key"])
            replay_dedupe_key = f"{notification_id}:manual:{new_ulid()}"
            updated = conn.execute(
                "UPDATE asset_review_billing_notification_outbox SET status = 'pending', "
                "attempt_count = 0, available_at = ?, lease_owner = NULL, "
                "lease_expires_at = NULL, last_error = NULL, sent_at = NULL, "
                "dedupe_key = ?, updated_at = ? "
                "WHERE project_id = ? AND notification_id = ? AND status = 'dead'",
                (replayed_at, replay_dedupe_key, replayed_at, project_id, notification_id),
            )
            if not updated.rowcount:
                raise ValueError("notification is no longer in dead-letter state")
            conn.execute(
                "INSERT INTO asset_review_billing_notification_events "
                "(event_id, project_id, notification_id, event_type, attempt_number, "
                "worker_id, detail_json, created_at) VALUES (?, ?, ?, 'retried', ?, NULL, ?, ?)",
                (new_ulid(), project_id, notification_id, previous_attempt_count,
                 json.dumps({"action": "manual_dead_letter_replay", "actor_user_id": actor_user_id,
                             "rationale": normalized_rationale,
                             "previous_attempt_count": previous_attempt_count,
                             "previous_dedupe_key": previous_dedupe_key,
                             "dedupe_key": replay_dedupe_key},
                            ensure_ascii=False, sort_keys=True), replayed_at),
            )
            updated_row = conn.execute(
                "SELECT * FROM asset_review_billing_notification_outbox "
                "WHERE project_id = ? AND notification_id = ?",
                (project_id, notification_id),
            ).fetchone()
        result = dict(updated_row)
        result["payload"] = json.loads(result.pop("payload_json") or "{}")
        return result

    def list_billing_notification_events(
        self, *, project_id: str, notification_id: str,
        limit: int = 100, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("invalid notification event pagination")
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_notification_events "
                "WHERE project_id = ? AND notification_id = ? "
                "ORDER BY created_at, event_id LIMIT ? OFFSET ?",
                (project_id, notification_id, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_notification_events "
                "WHERE project_id = ? AND notification_id = ?",
                (project_id, notification_id),
            ).fetchone()
        items = [dict(row) for row in rows]
        for item in items:
            item["detail"] = json.loads(item.pop("detail_json") or "{}")
        return {"items": items, "total": int(total["total"] if total is not None else 0),
                "limit": limit, "offset": offset}


    def list_billing_notifications(
        self, *, project_id: str, task_id: str | None = None,
        status: str | None = None, limit: int = 50, offset: int = 0,
    ) -> dict[str, Any]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("invalid notification pagination")
        if status is not None and status not in {"pending", "processing", "sent", "failed", "dead", "cancelled"}:
            raise ValueError("unsupported notification status")
        where = ["project_id = ?"]
        params: list[Any] = [project_id]
        if task_id is not None:
            where.append("task_id = ?")
            params.append(task_id)
        if status is not None:
            where.append("status = ?")
            params.append(status)
        predicate = " AND ".join(where)
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM asset_review_billing_notification_outbox WHERE "
                + predicate + " ORDER BY created_at DESC, notification_id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_billing_notification_outbox WHERE " + predicate,
                tuple(params),
            ).fetchone()
        items = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item.pop("payload_json") or "{}")
            items.append(item)
        return {"items": items, "total": int(total["total"] if total is not None else 0),
                "limit": limit, "offset": offset}


    def summarize_billing_notification_delivery(
        self, *, project_id: str, channel_key: str | None = None,
        task_type: str | None = None, created_after: int | None = None,
        created_before: int | None = None,
    ) -> dict[str, Any]:
        """Summarize notification delivery without exposing payloads or credentials."""
        if created_after is not None and created_after < 0:
            raise ValueError("created_after must be non-negative")
        if created_before is not None and created_before < 0:
            raise ValueError("created_before must be non-negative")
        if created_after is not None and created_before is not None and created_before < created_after:
            raise ValueError("created_before must be greater than or equal to created_after")
        where = ["o.project_id = ?"]
        params: list[Any] = [project_id]
        if channel_key is not None:
            where.append("o.channel_key = ?")
            params.append(channel_key)
        if task_type is not None:
            where.append("t.task_type = ?")
            params.append(task_type)
        if created_after is not None:
            where.append("o.created_at >= ?")
            params.append(created_after)
        if created_before is not None:
            where.append("o.created_at <= ?")
            params.append(created_before)
        predicate = " AND ".join(where)
        join = (
            " FROM asset_review_billing_notification_outbox o "
            "JOIN asset_review_billing_review_tasks t ON t.project_id = o.project_id "
            "AND t.task_id = o.task_id WHERE " + predicate
        )
        aggregate = (
            "SELECT COUNT(*) AS total_notifications, "
            "SUM(CASE WHEN o.status = 'pending' THEN 1 ELSE 0 END) AS pending, "
            "SUM(CASE WHEN o.status = 'processing' THEN 1 ELSE 0 END) AS processing, "
            "SUM(CASE WHEN o.status = 'sent' THEN 1 ELSE 0 END) AS sent, "
            "SUM(CASE WHEN o.status = 'failed' THEN 1 ELSE 0 END) AS failed, "
            "SUM(CASE WHEN o.status = 'dead' THEN 1 ELSE 0 END) AS dead, "
            "SUM(CASE WHEN o.status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled, "
            "AVG(CASE WHEN o.status = 'sent' THEN o.sent_at - o.created_at END) AS average_delivery_seconds, "
            "AVG(CASE WHEN o.status = 'sent' THEN o.attempt_count END) AS average_attempts_for_delivery"
            + join
        )
        channel_query = (
            "SELECT o.channel_key, COUNT(*) AS total_notifications, "
            "SUM(CASE WHEN o.status = 'sent' THEN 1 ELSE 0 END) AS sent, "
            "SUM(CASE WHEN o.status = 'failed' THEN 1 ELSE 0 END) AS failed, "
            "SUM(CASE WHEN o.status = 'dead' THEN 1 ELSE 0 END) AS dead, "
            "SUM(CASE WHEN o.status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled"
            + join + " GROUP BY o.channel_key ORDER BY o.channel_key"
        )
        task_query = (
            "SELECT t.task_type, COUNT(*) AS total_notifications, "
            "SUM(CASE WHEN o.status = 'sent' THEN 1 ELSE 0 END) AS sent, "
            "SUM(CASE WHEN o.status = 'failed' THEN 1 ELSE 0 END) AS failed, "
            "SUM(CASE WHEN o.status = 'dead' THEN 1 ELSE 0 END) AS dead, "
            "SUM(CASE WHEN o.status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled"
            + join + " GROUP BY t.task_type ORDER BY t.task_type"
        )
        with self._db.connect() as conn:
            row = conn.execute(aggregate, tuple(params)).fetchone()
            channels = conn.execute(channel_query, tuple(params)).fetchall()
            task_types = conn.execute(task_query, tuple(params)).fetchall()
        result = dict(row) if row is not None else {}
        for key in (
            "total_notifications", "pending", "processing", "sent",
            "failed", "dead", "cancelled",
        ):
            result[key] = int(result.get(key) or 0)
        for metric in ("average_delivery_seconds", "average_attempts_for_delivery"):
            if result.get(metric) is not None:
                result[metric] = float(result[metric])
        terminal = result["sent"] + result["dead"]
        result["delivery_success_rate"] = (
            result["sent"] / terminal if terminal else None
        )
        result["delivery_failure_rate"] = (
            result["dead"] / terminal if terminal else None
        )
        result["terminal_delivery_count"] = terminal
        result["by_channel"] = [
            {**dict(item), **{
                key: int(item[key] or 0)
                for key in ("total_notifications", "sent", "failed", "dead", "cancelled")
            }}
            for item in channels
        ]
        result["by_task_type"] = [
            {**dict(item), **{
                key: int(item[key] or 0)
                for key in ("total_notifications", "sent", "failed", "dead", "cancelled")
            }}
            for item in task_types
        ]
        result["filters"] = {
            "channel_key": channel_key, "task_type": task_type,
            "created_after": created_after, "created_before": created_before,
        }
        return result
