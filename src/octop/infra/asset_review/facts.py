"""Project-scoped immutable fact repository with source provenance."""
from __future__ import annotations
import json
import time
from typing import Any
from octop.infra.asset_review.documents import AssetReviewDocumentRepository
from octop.infra.db.pool import DatabasePool
from octop.infra.utils.ulid import new_ulid


class AssetReviewFactRepository:
    def __init__(self, db: DatabasePool) -> None:
        self._db = db
        self._documents = AssetReviewDocumentRepository(db)

    @staticmethod
    def _decode(row: Any) -> dict[str, Any]:
        item = {key: row[key] for key in row.keys()}
        item["value"] = json.loads(item.pop("value_json"))
        item["source_location"] = json.loads(item.pop("source_location_json") or "{}")
        item["is_current"] = bool(item["is_current"])
        return item

    def list_for_user(self, project_id: str, user_id: int, *, status: str | None = None,
                      field_code: str | None = None, limit: int = 100,
                      offset: int = 0) -> list[dict[str, Any]] | None:
        if self._documents.member_role(project_id, user_id) is None:
            return None
        clauses = ["f.project_id = ?", "f.is_current = TRUE"]
        params: list[Any] = [project_id]
        if status:
            clauses.append("f.review_status = ?")
            params.append(status)
        if field_code:
            clauses.append("f.field_code = ?")
            params.append(field_code)
        params.extend([limit, offset])
        with self._db.connect() as conn:
            rows = conn.execute(
                f"""SELECT f.* FROM ar_project_facts f WHERE {' AND '.join(clauses)}
                    ORDER BY f.updated_at DESC, f.fact_id DESC LIMIT ? OFFSET ?""",
                tuple(params),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def create_version(self, *, project_id: str, user_id: int, field_code: str,
                       fact_key: str, value: Any, source_document_id: str,
                       source_location: dict[str, Any], subject_key: str | None = None,
                       period_key: str | None = None, unit: str | None = None,
                       currency: str | None = None, extraction_method: str = "manual",
                       confidence: float | None = None, notes: str | None = None) -> dict[str, Any]:
        self._documents.require_write_access(project_id, user_id)
        if not fact_key.strip() or not field_code.strip():
            raise ValueError("fact_key and field_code are required")
        if confidence is not None and not 0 <= confidence <= 1:
            raise ValueError("confidence must be between 0 and 1")
        now = int(time.time())
        with self._db.transaction() as conn:
            field = conn.execute(
                """SELECT field_code FROM ar_data_dictionary_fields
                   WHERE project_id = ? AND field_code = ? ORDER BY version_no DESC LIMIT 1""",
                (project_id, field_code)).fetchone()
            if field is None:
                raise LookupError("field_code is not defined in this project dictionary")
            source = conn.execute(
                "SELECT document_id FROM ar_documents WHERE project_id = ? AND document_id = ?",
                (project_id, source_document_id)).fetchone()
            if source is None:
                raise LookupError("source document was not found in this project")
            latest = conn.execute(
                """SELECT fact_id, version_no FROM ar_project_facts
                   WHERE project_id = ? AND fact_key = ? ORDER BY version_no DESC LIMIT 1""",
                (project_id, fact_key)).fetchone()
            version_no = int(latest["version_no"] if latest else 0) + 1
            fact_id = new_ulid()
            if latest:
                conn.execute(
                    """UPDATE ar_project_facts SET is_current = FALSE, updated_at = ?
                       WHERE project_id = ? AND fact_key = ? AND is_current = TRUE""",
                    (now, project_id, fact_key))
            conn.execute(
                """INSERT INTO ar_project_facts
                   (fact_id, project_id, fact_key, version_no, field_code, subject_key,
                    period_key, value_json, unit, currency, source_document_id,
                    source_location_json, extraction_method, confidence, review_status,
                    notes, supersedes_fact_id, is_current, created_by_user_id,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending',
                           ?, ?, TRUE, ?, ?, ?)""",
                (fact_id, project_id, fact_key, version_no, field_code, subject_key, period_key,
                 json.dumps(value, ensure_ascii=False), unit, currency, source_document_id,
                 json.dumps(source_location, ensure_ascii=False), extraction_method, confidence,
                 notes, str(latest["fact_id"]) if latest else None, user_id, now, now))
            conn.execute(
                """INSERT INTO ar_audit_logs
                   (event_id, project_id, actor_user_id, action, target_type, target_id,
                    details_json, created_at)
                   VALUES (?, ?, ?, 'fact.version_created', 'project_fact', ?, ?, ?)""",
                (new_ulid(), project_id, user_id, fact_id,
                 json.dumps({"fact_key": fact_key, "field_code": field_code,
                             "version_no": version_no, "source_document_id": source_document_id},
                            ensure_ascii=False), now))
        return self.get_for_user(project_id, fact_id, user_id) or {}

    def review(self, *, project_id: str, fact_id: str, user_id: int,
               review_status: str, review_note: str | None = None) -> dict[str, Any]:
        self._documents.require_write_access(project_id, user_id)
        if review_status not in {"pending", "confirmed", "rejected"}:
            raise ValueError("invalid review_status")
        now = int(time.time())
        with self._db.transaction() as conn:
            row = conn.execute(
                """SELECT fact_id FROM ar_project_facts
                   WHERE project_id = ? AND fact_id = ? AND is_current = TRUE""",
                (project_id, fact_id)).fetchone()
            if row is None:
                raise LookupError("current project fact was not found")
            conn.execute(
                """UPDATE ar_project_facts SET review_status = ?, review_note = ?,
                   reviewed_by_user_id = ?, reviewed_at = ?, updated_at = ?
                   WHERE project_id = ? AND fact_id = ?""",
                (review_status, review_note, user_id, now, now, project_id, fact_id))
            conn.execute(
                """INSERT INTO ar_audit_logs
                   (event_id, project_id, actor_user_id, action, target_type, target_id,
                    details_json, created_at)
                   VALUES (?, ?, ?, 'fact.reviewed', 'project_fact', ?, ?, ?)""",
                (new_ulid(), project_id, user_id, fact_id,
                 json.dumps({"review_status": review_status, "review_note": review_note},
                            ensure_ascii=False), now))
        return self.get_for_user(project_id, fact_id, user_id) or {}

    def get_for_user(self, project_id: str, fact_id: str, user_id: int) -> dict[str, Any] | None:
        if self._documents.member_role(project_id, user_id) is None:
            return None
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM ar_project_facts WHERE project_id = ? AND fact_id = ?",
                (project_id, fact_id)).fetchone()
        return self._decode(row) if row else None
