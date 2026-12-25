from __future__ import annotations

from pathlib import Path

import pytest

from octop.infra.asset_review.projects import AssetReviewProjectRepository
from octop.infra.db.pool import SqlitePool


def _database(tmp_path: Path) -> SqlitePool:
    db = SqlitePool(tmp_path / "asset-review-test.db")
    migration = (
        Path(__file__).resolve().parents[3]
        / "src/octop/infra/db/migrations/033_asset_review.sql"
    )
    with db.connect() as conn:
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO _schema_version(version) VALUES (32)")
        conn.execute("INSERT INTO users(id) VALUES (1), (2)")
        conn.executescript(migration.read_text(encoding="utf-8"))
    return db


def test_create_project_adds_owner_membership_and_audit_log(tmp_path: Path) -> None:
    db = _database(tmp_path)
    try:
        repo = AssetReviewProjectRepository(db)
        project = repo.create(
            owner_user_id=1,
            values={
                "name": "某制造企业股东全部权益价值评估",
                "project_code": "AR-2026-001",
                "valuation_purpose": "股权转让",
                "valuation_type": "企业价值",
            },
        )

        assert project["name"] == "某制造企业股东全部权益价值评估"
        assert project["project_code"] == "AR-2026-001"
        assert project["member_role"] == "owner"
        assert project["status"] == "draft"
        assert repo.get_for_user(project["project_id"], 1) is not None
        assert repo.get_for_user(project["project_id"], 2) is None

        with db.connect() as conn:
            audit = conn.execute(
                "SELECT action, target_id FROM ar_audit_logs WHERE project_id = ?",
                (project["project_id"],),
            ).fetchone()
        assert audit["action"] == "project.created"
        assert audit["target_id"] == project["project_id"]
    finally:
        db.close()


def test_project_list_is_scoped_to_membership(tmp_path: Path) -> None:
    db = _database(tmp_path)
    try:
        repo = AssetReviewProjectRepository(db)
        repo.create(owner_user_id=1, values={"name": "项目一"})
        repo.create(owner_user_id=2, values={"name": "项目二"})

        assert [row["name"] for row in repo.list_for_user(1)] == ["项目一"]
        assert [row["name"] for row in repo.list_for_user(2)] == ["项目二"]
    finally:
        db.close()


def test_project_updates_require_editor_membership(tmp_path: Path) -> None:
    db = _database(tmp_path)
    try:
        repo = AssetReviewProjectRepository(db)
        project = repo.create(owner_user_id=1, values={"name": "项目一"})
        updated = repo.update_for_user(
            project["project_id"],
            1,
            {"description": "已补充项目说明", "status": "in_progress"},
        )
        assert updated is not None
        assert updated["description"] == "已补充项目说明"
        assert updated["status"] == "in_progress"

        with db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO ar_project_members (
                    project_id, user_id, member_role, added_by_user_id, created_at
                ) VALUES (?, 2, 'viewer', 1, 1)
                """,
                (project["project_id"],),
            )
        with pytest.raises(PermissionError):
            repo.update_for_user(
                project["project_id"], 2, {"description": "不应被写入"}
            )
    finally:
        db.close()


def test_owner_can_manage_project_members_and_member_can_read(tmp_path: Path) -> None:
    db = _database(tmp_path)
    try:
        repo = AssetReviewProjectRepository(db)
        project = repo.create(owner_user_id=1, values={"name": "协作项目"})
        repo.upsert_member_for_owner(
            project["project_id"], 1, 2, "reviewer"
        )

        member_project = repo.get_for_user(project["project_id"], 2)
        assert member_project is not None
        assert member_project["member_role"] == "reviewer"
        members = repo.list_members_for_user(project["project_id"], 1)
        assert members is not None
        assert {member["user_id"] for member in members} == {1, 2}

        with pytest.raises(PermissionError):
            repo.upsert_member_for_owner(project["project_id"], 2, 1, "viewer")

        repo.remove_member_for_owner(project["project_id"], 1, 2)
        assert repo.get_for_user(project["project_id"], 2) is None
    finally:
        db.close()
