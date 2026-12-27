from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers import asset_review
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _active_package(
    repo: AssetReviewRepo,
    *,
    owner_id: int,
    package_id: str,
    source_sha: str,
) -> dict:
    package = repo.create_standard_package(
        package_id=package_id,
        owner_user_id=owner_id,
        name=package_id,
        source_filename=f"{package_id}.xlsx",
        source_sha256=source_sha,
        source_storage_key=f"standard/{package_id}.xlsx",
        summary={
            "profile_schema_version": 3,
            "profile_sha256": "f" * 64,
            "role_coverage": {"dictionary": {"present": True, "item_count": 1}},
            "technical_rule_count": 0,
            "technical_rule_pending_count": 0,
            "warning_count": 0,
            "error_count": 0,
            "blocking_error_count": 0,
        },
        items=[
            {
                "sheet_name": "02_数据字典",
                "sheet_role": "dictionary",
                "canonical_field_code": f"FIELD_{package_id}",
                "row_number": 2,
                "item_key": f"字段编码=FIELD_{package_id}",
                "payload": {"标准字段编码（Field Code）": f"FIELD_{package_id}"},
            },
            {
                "sheet_name": "05_CEL审核规则",
                "sheet_role": "cel_rule",
                "row_number": 2,
                "item_key": f"规则ID=RULE-{package_id}",
                "payload": {"规则ID": f"RULE-{package_id}"},
            },
        ],
        created_by=owner_id,
    )
    items = repo.list_standard_package_items(package_id)
    repo.review_standard_items(
        package_id=package_id,
        item_ids=[item["item_id"] for item in items],
        decision="confirmed",
        comment="机构专业确认",
        reviewed_by=owner_id,
    )
    return repo.activate_standard_package(package_id, activated_by=owner_id)


def test_project_standard_package_binding_freezes_versions_and_supports_rollback(
    tmp_path,
) -> None:
    pool = SqlitePool(tmp_path / "project-standard-bindings.sqlite3")
    try:
        run_migrations(pool)
        users = UserRepo(pool)
        owner_id = users.create(
            username="standard-binding-owner",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        project = repo.create_project(
            owner_user_id=owner_id,
            name="Standard binding project",
            project_type="enterprise_value",
        )

        first_package = _active_package(
            repo,
            owner_id=owner_id,
            package_id="pkg-binding-v1",
            source_sha="1" * 64,
        )
        first_binding = repo.bind_project_standard_package(
            project["project_id"], first_package["package_id"], bound_by=owner_id
        )
        repeated = repo.bind_project_standard_package(
            project["project_id"], first_package["package_id"], bound_by=owner_id
        )
        assert repeated["binding_id"] == first_binding["binding_id"]
        assert first_binding["package_version_number"] == 1
        assert first_binding["package_snapshot"]["package_id"] == first_package["package_id"]
        assert first_binding["package_snapshot"]["source_sha256"] == "1" * 64

        second_package = _active_package(
            repo,
            owner_id=owner_id,
            package_id="pkg-binding-v2",
            source_sha="2" * 64,
        )
        second_binding = repo.bind_project_standard_package(
            project["project_id"], second_package["package_id"], bound_by=owner_id
        )
        assert second_binding["package_version_number"] == 2
        assert second_binding["package_status"] == "active"

        rollback = repo.rollback_project_standard_package_binding(
            project["project_id"],
            first_binding["binding_id"],
            rolled_back_by=owner_id,
        )
        current = repo.get_current_project_standard_package_binding(project["project_id"])
        history = repo.list_project_standard_package_bindings(
            project["project_id"], limit=10, offset=0
        )
        assert current is not None
        assert current["binding_id"] == rollback["binding_id"]
        assert rollback["binding_action"] == "rollback"
        assert rollback["rollback_target_binding_id"] == first_binding["binding_id"]
        assert rollback["package_id"] == first_package["package_id"]
        assert rollback["package_status"] == "archived"
        with pool.connect() as conn:
            conn.execute(
                "UPDATE asset_review_standard_items SET technical_state = 'passed' "
                "WHERE package_id = ? AND sheet_role = 'cel_rule'",
                (first_package["package_id"],),
            )
        project_rules = repo.list_project_executable_standard_rules(project["project_id"])
        assert len(project_rules) == 1
        assert project_rules[0]["package_id"] == first_package["package_id"]
        assert project_rules[0]["package_version_number"] == 1
        assert project_rules[0]["sheet_role"] == "cel_rule"
        assert repo.list_executable_standard_rules(first_package["package_id"]) == []
        assert len(history) == 3
        assert [item["binding_sequence"] for item in history] == [3, 2, 1]
        assert repo.count_project_standard_package_bindings(project["project_id"]) == 3
    finally:
        pool.close()


def test_project_standard_package_binding_rejects_cross_institution_and_mutation(
    tmp_path,
) -> None:
    pool = SqlitePool(tmp_path / "project-standard-binding-security.sqlite3")
    try:
        run_migrations(pool)
        users = UserRepo(pool)
        owner_id = users.create(
            username="standard-binding-owner-two",
            password_hash="hash",
            role="user",
        )
        other_owner_id = users.create(
            username="standard-binding-other-owner",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        project = repo.create_project(
            owner_user_id=owner_id,
            name="Owner project",
            project_type="enterprise_value",
        )
        other_package = _active_package(
            repo,
            owner_id=other_owner_id,
            package_id="pkg-other-owner",
            source_sha="3" * 64,
        )
        with pytest.raises(ValueError, match="different institution"):
            repo.bind_project_standard_package(
                project["project_id"], other_package["package_id"], bound_by=owner_id
            )

        own_package = _active_package(
            repo,
            owner_id=owner_id,
            package_id="pkg-own-owner",
            source_sha="4" * 64,
        )
        binding = repo.bind_project_standard_package(
            project["project_id"], own_package["package_id"], bound_by=owner_id
        )
        with pool.connect() as conn:
            with pytest.raises(Exception, match="append-only"):
                conn.execute(
                    "UPDATE asset_review_project_standard_bindings SET bound_at = 0 "
                    "WHERE binding_id = ?",
                    (binding["binding_id"],),
                )
            with pytest.raises(Exception, match="append-only"):
                conn.execute(
                    "DELETE FROM asset_review_project_standard_bindings WHERE binding_id = ?",
                    (binding["binding_id"],),
                )
    finally:
        pool.close()



def _user(user_id: int) -> User:
    return User(
        id=user_id,
        username=f"project-standard-user-{user_id}",
        role="user",
        display_name=None,
    )


@pytest.mark.asyncio
async def test_project_standard_package_binding_api_supports_available_bind_and_rollback(
    tmp_path,
) -> None:
    pool = SqlitePool(tmp_path / "project-standard-binding-api.sqlite3")
    try:
        run_migrations(pool)
        owner_id = UserRepo(pool).create(
            username="standard-binding-api-owner",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        project = repo.create_project(
            owner_user_id=owner_id,
            name="Binding API project",
            project_type="enterprise_value",
        )
        first = _active_package(
            repo,
            owner_id=owner_id,
            package_id="pkg-api-binding-v1",
            source_sha="5" * 64,
        )
        server = SimpleNamespace(services=SimpleNamespace(db=pool))
        user = _user(owner_id)

        available = await asset_review.list_project_available_standard_packages(
            project["project_id"], limit=10, offset=0, server=server, user=user
        )
        assert [item["package_id"] for item in available["items"]] == [
            first["package_id"]
        ]
        bound = await asset_review.bind_standard_package_to_project(
            project["project_id"],
            asset_review.ProjectStandardPackageBind(package_id=first["package_id"]),
            server=server,
            user=user,
        )
        assert bound["binding"]["package_id"] == first["package_id"]

        second = _active_package(
            repo,
            owner_id=owner_id,
            package_id="pkg-api-binding-v2",
            source_sha="6" * 64,
        )
        available = await asset_review.list_project_available_standard_packages(
            project["project_id"], limit=10, offset=0, server=server, user=user
        )
        assert [item["package_id"] for item in available["items"]] == [
            second["package_id"]
        ]

        rebound = await asset_review.bind_standard_package_to_project(
            project["project_id"],
            asset_review.ProjectStandardPackageBind(package_id=second["package_id"]),
            server=server,
            user=user,
        )
        assert rebound["binding"]["package_id"] == second["package_id"]

        history = await asset_review.list_project_standard_package_bindings(
            project["project_id"], limit=10, offset=0, server=server, user=user
        )
        assert history["total"] == 2
        assert history["has_more"] is False

        rolled_back = await asset_review.rollback_project_standard_package_binding(
            project["project_id"],
            asset_review.ProjectStandardPackageRollback(
                binding_id=bound["binding"]["binding_id"]
            ),
            server=server,
            user=user,
        )
        current = await asset_review.get_project_standard_package_binding(
            project["project_id"], server=server, user=user
        )
        assert rolled_back["binding"]["binding_action"] == "rollback"
        assert current["binding"]["package_id"] == first["package_id"]
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_project_standard_package_binding_api_requires_project_manager(
    tmp_path,
) -> None:
    pool = SqlitePool(tmp_path / "project-standard-binding-permission.sqlite3")
    try:
        run_migrations(pool)
        users = UserRepo(pool)
        owner_id = users.create(
            username="standard-binding-api-project-owner",
            password_hash="hash",
            role="user",
        )
        member_id = users.create(
            username="standard-binding-api-member",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        project = repo.create_project(
            owner_user_id=owner_id,
            name="Manager-only binding project",
            project_type="enterprise_value",
        )
        repo.add_project_member(
            project_id=project["project_id"],
            user_id=member_id,
            role="preparer",
            added_by=owner_id,
        )
        package = _active_package(
            repo,
            owner_id=owner_id,
            package_id="pkg-api-binding-permission",
            source_sha="7" * 64,
        )
        server = SimpleNamespace(services=SimpleNamespace(db=pool))
        with pytest.raises(HTTPException) as error:
            await asset_review.bind_standard_package_to_project(
                project["project_id"],
                asset_review.ProjectStandardPackageBind(package_id=package["package_id"]),
                server=server,
                user=_user(member_id),
            )
        assert error.value.status_code == 403
    finally:
        pool.close()



@pytest.mark.asyncio
async def test_project_binding_api_hides_cross_institution_package_ids(tmp_path) -> None:
    pool = SqlitePool(tmp_path / "project-standard-binding-cross-owner-api.sqlite3")
    try:
        run_migrations(pool)
        users = UserRepo(pool)
        owner_id = users.create(
            username="standard-binding-cross-owner-project",
            password_hash="hash",
            role="user",
        )
        other_owner_id = users.create(
            username="standard-binding-cross-owner-package",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        project = repo.create_project(
            owner_user_id=owner_id,
            name="Cross owner binding project",
            project_type="enterprise_value",
        )
        foreign_package = _active_package(
            repo,
            owner_id=other_owner_id,
            package_id="pkg-cross-owner-binding",
            source_sha="8" * 64,
        )
        server = SimpleNamespace(services=SimpleNamespace(db=pool))
        with pytest.raises(HTTPException) as error:
            await asset_review.bind_standard_package_to_project(
                project["project_id"],
                asset_review.ProjectStandardPackageBind(
                    package_id=foreign_package["package_id"]
                ),
                server=server,
                user=_user(owner_id),
            )
        assert error.value.status_code == 404
        assert error.value.detail == "standard package not found"
    finally:
        pool.close()
