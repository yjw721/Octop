"""Project-scoped asset appraisal data access.

This module deliberately owns appraisal records separately from OCTOP agent,
thread and session persistence. Every read is scoped by project membership.
"""
from __future__ import annotations

import json
import time
from typing import Any

from octop.infra.db.pool import DatabasePool
from octop.infra.utils.ulid import new_ulid


def _dump(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _project_payload(row: Any, member_role: str | None = None) -> dict[str, Any]:
    result = {key: row[key] for key in row.keys()}
    result["member_role"] = member_role
    return result


class AssetReviewProjectRepository:
    def __init__(self, db: DatabasePool) -> None:
        self._db = db

    def list_for_user(
        self, user_id: int, *, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                """
                SELECT p.*, m.member_role
                FROM ar_projects p
                JOIN ar_project_members m ON m.project_id = p.project_id
                WHERE m.user_id = ?
                ORDER BY p.updated_at DESC, p.id DESC
                LIMIT ? OFFSET ?
                """,
                (user_id, limit, offset),
            ).fetchall()
        return [_project_payload(row, row["member_role"]) for row in rows]

    def get_for_user(self, project_id: str, user_id: int) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                """
                SELECT p.*, m.member_role
                FROM ar_projects p
                JOIN ar_project_members m ON m.project_id = p.project_id
                WHERE p.project_id = ? AND m.user_id = ?
                """,
                (project_id, user_id),
            ).fetchone()
        return _project_payload(row, row["member_role"]) if row is not None else None

    def create(self, *, owner_user_id: int, values: dict[str, Any]) -> dict[str, Any]:
        now = int(time.time())
        project_id = new_ulid()
        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO ar_projects (
                    project_id, project_code, name, valuation_purpose, valuation_type,
                    client_name, appraised_entity_name, benchmark_date, description,
                    owner_user_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    values.get("project_code") or None,
                    values["name"],
                    values.get("valuation_purpose"), values.get("valuation_type"),
                    values.get("client_name"), values.get("appraised_entity_name"),
                    values.get("benchmark_date"), values.get("description"),
                    owner_user_id, now, now,
                ),
            )
            conn.execute(
                """
                INSERT INTO ar_project_members (
                    project_id, user_id, member_role, added_by_user_id, created_at
                ) VALUES (?, ?, 'owner', ?, ?)
                """,
                (project_id, owner_user_id, owner_user_id, now),
            )
            conn.execute(
                """
                INSERT INTO ar_audit_logs (
                    event_id, project_id, actor_user_id, action, target_type,
                    target_id, details_json, created_at
                ) VALUES (?, ?, ?, 'project.created', 'project', ?, ?, ?)
                """,
                (
                    new_ulid(),
                    project_id,
                    owner_user_id,
                    project_id,
                    _dump({"name": values["name"]}),
                    now,
                ),
            )
        result = self.get_for_user(project_id, owner_user_id)
        assert result is not None
        return result

    def update_for_user(
        self, project_id: str, user_id: int, values: dict[str, Any]
    ) -> dict[str, Any] | None:
        allowed = {
            "project_code",
            "name",
            "valuation_purpose",
            "valuation_type",
            "client_name",
            "appraised_entity_name",
            "benchmark_date",
            "description",
            "status",
        }
        updates = {key: value for key, value in values.items() if key in allowed}
        if not updates:
            return self.get_for_user(project_id, user_id)
        if "project_code" in updates and not updates["project_code"]:
            updates["project_code"] = None
        now = int(time.time())
        assignments = ", ".join(f"{key} = ?" for key in updates)
        with self._db.transaction() as conn:
            member = conn.execute(
                """
                SELECT member_role
                FROM ar_project_members
                WHERE project_id = ? AND user_id = ?
                """,
                (project_id, user_id),
            ).fetchone()
            if member is None:
                return None
            if member["member_role"] not in ("owner", "editor"):
                raise PermissionError("project is read-only for this member")
            conn.execute(
                f"UPDATE ar_projects SET {assignments}, updated_at = ? WHERE project_id = ?",
                (*updates.values(), now, project_id),
            )
            conn.execute(
                """INSERT INTO ar_audit_logs (
                    event_id, project_id, actor_user_id, action, target_type,
                    target_id, details_json, created_at
                ) VALUES (?, ?, ?, 'project.updated', 'project', ?, ?, ?)""",
                (
                    new_ulid(),
                    project_id,
                    user_id,
                    project_id,
                    _dump({"changed_fields": sorted(updates)}),
                    now,
                ),
            )
        return self.get_for_user(project_id, user_id)

    def list_members_for_user(
        self, project_id: str, user_id: int
    ) -> list[dict[str, Any]] | None:
        if self.get_for_user(project_id, user_id) is None:
            return None
        with self._db.connect() as conn:
            rows = conn.execute(
                """
                SELECT m.user_id, u.username, u.display_name, m.member_role,
                       m.added_by_user_id, m.created_at
                FROM ar_project_members m
                JOIN users u ON u.id = m.user_id
                WHERE m.project_id = ?
                ORDER BY CASE m.member_role
                    WHEN 'owner' THEN 0 WHEN 'editor' THEN 1
                    WHEN 'reviewer' THEN 2 ELSE 3 END,
                    u.username COLLATE NOCASE
                """,
                (project_id,),
            ).fetchall()
        return [{key: row[key] for key in row.keys()} for row in rows]

    def upsert_member_for_owner(
        self,
        project_id: str,
        actor_user_id: int,
        member_user_id: int,
        member_role: str,
    ) -> bool:
        now = int(time.time())
        with self._db.transaction() as conn:
            project = conn.execute(
                """
                SELECT p.owner_user_id, m.member_role AS actor_role
                FROM ar_projects p
                JOIN ar_project_members m ON m.project_id = p.project_id
                WHERE p.project_id = ? AND m.user_id = ?
                """,
                (project_id, actor_user_id),
            ).fetchone()
            if project is None:
                raise LookupError("project not found")
            if project["actor_role"] != "owner":
                raise PermissionError("only the project owner can manage members")
            if member_user_id == project["owner_user_id"]:
                raise ValueError("project owner role cannot be changed")
            target = conn.execute(
                "SELECT id FROM users WHERE id = ?", (member_user_id,)
            ).fetchone()
            if target is None:
                raise LookupError("user not found")
            conn.execute(
                """
                INSERT INTO ar_project_members (
                    project_id, user_id, member_role, added_by_user_id, created_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_id, user_id)
                DO UPDATE SET member_role = excluded.member_role,
                              added_by_user_id = excluded.added_by_user_id
                """,
                (project_id, member_user_id, member_role, actor_user_id, now),
            )
            conn.execute(
                """
                INSERT INTO ar_audit_logs (
                    event_id, project_id, actor_user_id, action, target_type,
                    target_id, details_json, created_at
                ) VALUES (?, ?, ?, 'project.member_upserted', 'project_member', ?, ?, ?)
                """,
                (
                    new_ulid(),
                    project_id,
                    actor_user_id,
                    str(member_user_id),
                    _dump({"user_id": member_user_id, "member_role": member_role}),
                    now,
                ),
            )
        return True

    def remove_member_for_owner(
        self, project_id: str, actor_user_id: int, member_user_id: int
    ) -> bool:
        now = int(time.time())
        with self._db.transaction() as conn:
            project = conn.execute(
                """
                SELECT p.owner_user_id, m.member_role AS actor_role
                FROM ar_projects p
                JOIN ar_project_members m ON m.project_id = p.project_id
                WHERE p.project_id = ? AND m.user_id = ?
                """,
                (project_id, actor_user_id),
            ).fetchone()
            if project is None:
                raise LookupError("project not found")
            if project["actor_role"] != "owner":
                raise PermissionError("only the project owner can manage members")
            if member_user_id == project["owner_user_id"]:
                raise ValueError("project owner cannot be removed")
            deleted = conn.execute(
                "DELETE FROM ar_project_members WHERE project_id = ? AND user_id = ?",
                (project_id, member_user_id),
            )
            if deleted.rowcount == 0:
                raise LookupError("project member not found")
            conn.execute(
                """
                INSERT INTO ar_audit_logs (
                    event_id, project_id, actor_user_id, action, target_type,
                    target_id, details_json, created_at
                ) VALUES (?, ?, ?, 'project.member_removed', 'project_member', ?, ?, ?)
                """,
                (
                    new_ulid(),
                    project_id,
                    actor_user_id,
                    str(member_user_id),
                    _dump({"user_id": member_user_id}),
                    now,
                ),
            )
        return True
