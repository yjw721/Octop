"""Persistent project and versioned fact repository for asset review."""

from __future__ import annotations

import json
from typing import Any

from octop.infra.db.pool import DatabasePool
from octop.infra.db.repos._base import now_ts
from octop.infra.utils.ulid import new_ulid


class AssetReviewRepo:
    """Stores project-scoped appraisal facts and append-only review decisions."""

    def __init__(self, db: DatabasePool) -> None:
        self._db = db

    @staticmethod
    def _dict(row: Any) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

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
        row = self.get_project(project_id)
        if row is None:
            raise RuntimeError("asset review project insert failed")
        return row

    def list_projects(self, *, user_id: int, is_admin: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM asset_review_projects"
        params: tuple[Any, ...] = ()
        if not is_admin:
            sql += " WHERE owner_user_id = ?"
            params = (user_id,)
        sql += " ORDER BY updated_at DESC, project_id"
        with self._db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        items = [dict(row) for row in rows]
        for item in items:
            item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
        return items

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM asset_review_projects WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        result = self._dict(row)
        if result is not None:
            result["metadata"] = json.loads(result.pop("metadata_json") or "{}")
        return result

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
                "SELECT version, field_code, subject_key, period_key "
                "FROM asset_review_fact_versions "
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
                )
                requested = (field_code, subject_key, period_key)
                if dimensions != requested:
                    raise ValueError(
                        "a fact revision must keep field, subject and period identity unchanged"
                    )
                version = int(latest["version"]) + 1

            conn.execute(
                "INSERT INTO asset_review_fact_versions "
                "(fact_version_id, project_id, fact_key, version, field_code, subject_key, "
                "period_key, value_json, unit, source_document_id, source_locator_json, "
                "created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                    source_document_id,
                    json.dumps(source_locator or {}, ensure_ascii=False),
                    created_by,
                    ts,
                ),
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

    def update_document_parse(
        self,
        *,
        document_id: str,
        status: str,
        error: str = "",
        block_count: int = 0,
        extracted_key: str | None = None,
    ) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE asset_review_documents SET parse_status = ?, parse_error = ?, "
                "block_count = ?, extracted_key = ?, updated_at = ? WHERE document_id = ?",
                (status, error, block_count, extracted_key, now_ts(), document_id),
            )

    def delete_document(self, document_id: str) -> dict[str, Any] | None:
        with self._db.transaction() as conn:
            select_sql = "SELECT * FROM asset_review_documents WHERE document_id = ?"
            if self._db.dialect == "postgresql":
                select_sql += " FOR UPDATE"
            row = conn.execute(select_sql, (document_id,)).fetchone()
            if row is None:
                return None
            payload = dict(row)
            referenced = conn.execute(
                "SELECT 1 FROM asset_review_fact_versions WHERE source_document_id = ? LIMIT 1",
                (document_id,),
            ).fetchone()
            if referenced is not None:
                raise ValueError("document is referenced by project facts")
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
        return self.get_fact_version(fact_version_id)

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
    ) -> dict[str, Any]:
        ts = now_ts()
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO asset_review_standard_packages "
                "(package_id, owner_user_id, name, source_filename, source_sha256, "
                "source_storage_key, status, summary_json, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?)",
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
                ),
            )
            for item in items:
                conn.execute(
                    "INSERT INTO asset_review_standard_items "
                    "(item_id, package_id, sheet_name, row_number, item_key, payload_json, "
                    "responsibility_json, source_status, review_state, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
                    (
                        new_ulid(),
                        package_id,
                        item["sheet_name"],
                        item["row_number"],
                        item["item_key"],
                        json.dumps(item["payload"], ensure_ascii=False),
                        json.dumps(item.get("responsibility") or [], ensure_ascii=False),
                        item.get("source_status", ""),
                        ts,
                    ),
                )
        return self.get_standard_package(package_id) or {}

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
            "WHERE i.package_id = p.package_id AND i.sheet_name = '02_数据字典' "
            "AND i.review_state = 'confirmed') AS confirmed_dictionary_count, "
            "(SELECT COUNT(*) FROM asset_review_standard_items i "
            "WHERE i.package_id = p.package_id AND i.sheet_name = '02_数据字典' "
            "AND i.review_state = 'confirmed') AS confirmed_dictionary_count, "
            "(SELECT COUNT(*) FROM asset_review_standard_items i "
            "WHERE i.package_id = p.package_id AND i.review_state = 'pending') "
            "AS pending_count "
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
                "WHERE i.package_id = p.package_id AND i.sheet_name = '02_数据字典' "
                "AND i.review_state = 'confirmed') AS confirmed_dictionary_count, "
                "(SELECT COUNT(*) FROM asset_review_standard_items i "
                "WHERE i.package_id = p.package_id AND i.sheet_name = '02_数据字典' "
                "AND i.review_state = 'confirmed') AS confirmed_dictionary_count, "
                "(SELECT COUNT(*) FROM asset_review_standard_items i "
                "WHERE i.package_id = p.package_id AND i.review_state = 'pending') "
                "AS pending_count "
                "FROM asset_review_standard_packages p WHERE p.package_id = ?",
                (package_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["summary"] = json.loads(result.pop("summary_json") or "{}")
        return result

    def list_standard_package_items(
        self, package_id: str, *, sheet_name: str | None = None, limit: int = 5000
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM asset_review_standard_items WHERE package_id = ?"
        params: list[Any] = [package_id]
        if sheet_name:
            sql += " AND sheet_name = ?"
            params.append(sheet_name)
        sql += " ORDER BY sheet_name, row_number LIMIT ?"
        params.append(max(1, min(limit, 10000)))
        with self._db.connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item.pop("payload_json") or "{}")
            item["responsibility"] = json.loads(item.pop("responsibility_json") or "[]")
            result.append(item)
        return result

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

    def review_standard_item(
        self,
        *,
        item_id: str,
        decision: str,
        comment: str,
        reviewed_by: int,
    ) -> dict[str, Any] | None:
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

    def activate_standard_package(self, package_id: str) -> dict[str, Any] | None:
        ts = now_ts()
        with self._db.transaction() as conn:
            package_sql = (
                "SELECT owner_user_id, status FROM asset_review_standard_packages "
                "WHERE package_id = ?"
            )
            if self._db.dialect == "postgresql":
                package_sql += " FOR UPDATE"
            package = conn.execute(package_sql, (package_id,)).fetchone()
            if package is None:
                return None
            if package["status"] != "draft":
                raise ValueError("only draft standard packages can be activated")
            dictionary = conn.execute(
                "SELECT COUNT(*) AS total FROM asset_review_standard_items "
                "WHERE package_id = ? AND sheet_name = '02_数据字典' "
                "AND review_state = 'confirmed'",
                (package_id,),
            ).fetchone()
            if int(dictionary["total"]) < 1:
                raise ValueError("at least one dictionary field must be professionally confirmed")
            duplicates = conn.execute(
                "SELECT item_key FROM asset_review_standard_items "
                "WHERE package_id = ? AND sheet_name = '02_数据字典' "
                "AND review_state = 'confirmed' GROUP BY item_key HAVING COUNT(*) > 1 LIMIT 1",
                (package_id,),
            ).fetchone()
            if duplicates is not None:
                raise ValueError("confirmed dictionary field codes must be unique")
            conn.execute(
                "UPDATE asset_review_standard_packages SET status = 'archived' "
                "WHERE owner_user_id = ? AND status = 'active'",
                (package["owner_user_id"],),
            )
            conn.execute(
                "UPDATE asset_review_standard_packages SET status = 'active', activated_at = ? "
                "WHERE package_id = ?",
                (ts, package_id),
            )
        return self.get_standard_package(package_id)
