"""Project-scoped appraisal document repository."""
from __future__ import annotations

import json
import time
from typing import Any

from octop.infra.db.pool import DatabasePool
from octop.infra.utils.ulid import new_ulid


class AssetReviewDocumentRepository:
    def __init__(self, db: DatabasePool) -> None:
        self._db = db

    def _member(self, project_id: str, user_id: int) -> str | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT member_role FROM ar_project_members WHERE project_id = ? AND user_id = ?",
                (project_id, user_id),
            ).fetchone()
        return str(row["member_role"]) if row else None

    def member_role(self, project_id: str, user_id: int) -> str | None:
        return self._member(project_id, user_id)

    def require_write_access(self, project_id: str, user_id: int) -> None:
        role = self._member(project_id, user_id)
        if role is None:
            raise LookupError("project not found")
        if role not in {"owner", "editor"}:
            raise PermissionError("project is read-only for this member")

    def list_for_user(self, project_id: str, user_id: int) -> list[dict[str, Any]] | None:
        if self._member(project_id, user_id) is None:
            return None
        with self._db.connect() as conn:
            rows = conn.execute(
                """SELECT document_id, project_id, document_name, document_type, mime_type,
                          file_size, checksum_sha256, parse_status, metadata_json,
                          uploaded_by_user_id, created_at, parsed_at, page_count,
                          extracted_char_count, parse_error
                   FROM ar_documents WHERE project_id = ? ORDER BY created_at DESC""",
                (project_id,),
            ).fetchall()
        return [{key: row[key] for key in row.keys()} for row in rows]

    def get_for_user(self, project_id: str, document_id: str, user_id: int) -> dict[str, Any] | None:
        if self._member(project_id, user_id) is None:
            return None
        with self._db.connect() as conn:
            row = conn.execute(
                """SELECT * FROM ar_documents
                   WHERE project_id = ? AND document_id = ?""",
                (project_id, document_id),
            ).fetchone()
        return {key: row[key] for key in row.keys()} if row else None

    def create(
        self, *, project_id: str, user_id: int, name: str, document_type: str,
        storage_key: str, mime_type: str, file_size: int, checksum: str,
    ) -> dict[str, Any]:
        role = self._member(project_id, user_id)
        if role is None:
            raise LookupError("project not found")
        if role not in {"owner", "editor"}:
            raise PermissionError("project is read-only for this member")
        now = int(time.time())
        document_id = new_ulid()
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO ar_documents
                   (document_id, project_id, document_name, document_type, storage_key,
                    mime_type, file_size, checksum_sha256, parse_status, metadata_json,
                    uploaded_by_user_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', '{}', ?, ?)""",
                (document_id, project_id, name, document_type, storage_key,
                 mime_type, file_size, checksum, user_id, now),
            )
            conn.execute(
                """INSERT INTO ar_audit_logs
                   (event_id, project_id, actor_user_id, action, target_type, target_id,
                    details_json, created_at)
                   VALUES (?, ?, ?, 'document.uploaded', 'document', ?, ?, ?)""",
                (new_ulid(), project_id, user_id, document_id,
                 json.dumps({"name": name, "size": file_size, "sha256": checksum}, ensure_ascii=False), now),
            )
        result = self.get_for_user(project_id, document_id, user_id)
        assert result is not None
        return result

    def start_parse(self, project_id: str, document_id: str, user_id: int) -> None:
        self.require_write_access(project_id, user_id)
        now = int(time.time())
        with self._db.transaction() as conn:
            updated = conn.execute(
                """UPDATE ar_documents
                   SET parse_status = 'processing', extracted_text_key = NULL,
                       parsed_at = NULL, page_count = NULL, extracted_char_count = 0,
                       parse_error = NULL
                   WHERE project_id = ? AND document_id = ? AND parse_status <> 'processing'""",
                (project_id, document_id),
            )
            if updated.rowcount == 0:
                raise RuntimeError("document is missing or already being parsed")
            conn.execute(
                """INSERT INTO ar_audit_logs
                   (event_id, project_id, actor_user_id, action, target_type, target_id,
                    details_json, created_at)
                   VALUES (?, ?, ?, 'document.parse_processing', 'document', ?, '{}', ?)""",
                (new_ulid(), project_id, user_id, document_id, now),
            )

    def set_parse_result(
        self, project_id: str, document_id: str, user_id: int, *,
        status: str, extracted_text_key: str | None, page_count: int | None,
        extracted_char_count: int, parse_error: str | None, parser: str | None,
        ocr_used: bool = False,
    ) -> None:
        self.require_write_access(project_id, user_id)
        now = int(time.time())
        with self._db.transaction() as conn:
            conn.execute(
                """UPDATE ar_documents SET parse_status = ?, extracted_text_key = ?,
                   parsed_at = ?, page_count = ?, extracted_char_count = ?, parse_error = ?,
                   metadata_json = ? WHERE project_id = ? AND document_id = ?""",
                (status, extracted_text_key, now, page_count, extracted_char_count, parse_error,
                 json.dumps({"parser": parser, "ocr_used": ocr_used}, ensure_ascii=False),
                 project_id, document_id),
            )
            conn.execute(
                """INSERT INTO ar_audit_logs
                   (event_id, project_id, actor_user_id, action, target_type, target_id,
                    details_json, created_at)
                   VALUES (?, ?, ?, ?, 'document', ?, ?, ?)""",
                (new_ulid(), project_id, user_id, f"document.parse_{status}", document_id,
                 json.dumps({"parser": parser, "ocr_used": ocr_used, "error": parse_error}, ensure_ascii=False), now),
            )

    def delete(self, project_id: str, document_id: str, user_id: int) -> dict[str, Any] | None:
        role = self._member(project_id, user_id)
        if role is None:
            return None
        if role not in {"owner", "editor"}:
            raise PermissionError("project is read-only for this member")
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM ar_documents WHERE project_id = ? AND document_id = ?",
                (project_id, document_id),
            ).fetchone()
            if row is None:
                return None
            if row["parse_status"] == "processing":
                raise RuntimeError("document is being parsed and cannot be deleted")
            result = {key: row[key] for key in row.keys()}
            conn.execute("DELETE FROM ar_documents WHERE project_id = ? AND document_id = ?", (project_id, document_id))
            conn.execute(
                """INSERT INTO ar_audit_logs
                   (event_id, project_id, actor_user_id, action, target_type, target_id,
                    details_json, created_at)
                   VALUES (?, ?, ?, 'document.deleted', 'document', ?, '{}', ?)""",
                (new_ulid(), project_id, user_id, document_id, int(time.time())),
            )
        return result
