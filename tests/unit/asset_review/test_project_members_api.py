"""API tests for project membership management and role-based access."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import (
    ProjectMemberCreate,
    ProjectMemberRoleUpdate,
    add_project_member,
    list_project_members,
    remove_project_member,
    search_project_user_directory,
    update_project_member_role,
)
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int) -> User:
    return User(
        id=user_id,
        username=f"project-member-user-{user_id}",
        role="user",
        display_name=None,
    )


def _context(tmp_path: Path):
    pool = SqlitePool(tmp_path / "project-members-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="project-members-owner", password_hash="hash", role="user"
    )
    member_id = users.create(
        username="project-members-member", password_hash="hash", role="user"
    )
    outsider_id = users.create(
        username="project-members-outsider", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Project member API",
        project_type="goodwill_impairment",
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    return pool, repo, server, project, owner_id, member_id, outsider_id


@pytest.mark.asyncio
async def test_project_owner_can_manage_members_and_member_can_list_them(
    tmp_path: Path,
) -> None:
    pool, repo, server, project, owner_id, member_id, outsider_id = _context(tmp_path)
    project_id = str(project["project_id"])
    try:
        created = await add_project_member(
            project_id,
            ProjectMemberCreate(user_id=member_id, role="preparer"),
            server=server,
            user=_user(owner_id),
        )
        assert created["member"]["role"] == "preparer"

        listed = await list_project_members(
            project_id, server=server, user=_user(member_id)
        )
        assert {item["user_id"] for item in listed["items"]} == {owner_id, member_id}

        updated = await update_project_member_role(
            project_id,
            member_id,
            ProjectMemberRoleUpdate(role="professional_reviewer"),
            server=server,
            user=_user(owner_id),
        )
        assert updated["member"]["role"] == "professional_reviewer"

        await remove_project_member(
            project_id, member_id, server=server, user=_user(owner_id)
        )
        assert repo.get_project_member_role(project_id, member_id) is None

        with pytest.raises(HTTPException) as error:
            await list_project_members(
                project_id, server=server, user=_user(outsider_id)
            )
        assert error.value.status_code == 404
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_non_owner_project_member_cannot_manage_members(tmp_path: Path) -> None:
    pool, repo, server, project, owner_id, member_id, outsider_id = _context(tmp_path)
    project_id = str(project["project_id"])
    try:
        repo.add_project_member(
            project_id=project_id,
            user_id=member_id,
            role="preparer",
            added_by=owner_id,
        )
        with pytest.raises(HTTPException) as error:
            await add_project_member(
                project_id,
                ProjectMemberCreate(user_id=outsider_id, role="viewer"),
                server=server,
                user=_user(member_id),
            )
        assert error.value.status_code == 403
    finally:
        pool.close()



@pytest.mark.asyncio
async def test_project_owner_can_search_active_nonmember_accounts(tmp_path: Path) -> None:
    (
        pool,
        repo,
        base_server,
        project,
        owner_id,
        member_id,
        outsider_id,
    ) = _context(tmp_path)
    project_id = str(project["project_id"])
    repo.add_project_member(
        project_id=project_id,
        user_id=member_id,
        role="preparer",
        added_by=owner_id,
    )
    active_match = SimpleNamespace(
        id=outsider_id,
        username="valuation.reviewer",
        display_name="Valuation Reviewer",
        email="reviewer@example.test",
    )
    already_member = SimpleNamespace(
        id=member_id,
        username="existing.member",
        display_name="Existing Member",
        email="member@example.test",
    )
    disabled_match = SimpleNamespace(
        id=99999,
        username="disabled.reviewer",
        display_name="Disabled Reviewer",
        email="disabled@example.test",
    )

    class UserManager:
        def list_all(self, *, include_disabled: bool):
            assert include_disabled is False
            return [active_match, already_member, disabled_match]

    server = SimpleNamespace(
        services=base_server.services,
        user_manager=UserManager(),
    )
    try:
        result = await search_project_user_directory(
            project_id,
            q="review",
            server=server,
            user=_user(owner_id),
        )
        assert result["items"] == [
            {
                "user_id": outsider_id,
                "username": "valuation.reviewer",
                "display_name": "Valuation Reviewer",
                "email": "reviewer@example.test",
            }
        ]
        short_query = await search_project_user_directory(
            project_id, q="x", server=server, user=_user(owner_id)
        )
        assert short_query["items"] == []
        with pytest.raises(HTTPException) as error:
            await search_project_user_directory(
                project_id, q="review", server=server, user=_user(outsider_id)
            )
        assert error.value.status_code == 404
    finally:
        pool.close()
