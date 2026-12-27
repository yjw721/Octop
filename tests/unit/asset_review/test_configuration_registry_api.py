"""Access-control and lifecycle API tests for the configuration registry."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers import asset_review
from octop.infra.asset_review.configuration_validation import ConfigurationSchemaRegistry
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int, role: str = "user") -> User:
    return User(
        id=user_id,
        username=f"user-{user_id}",
        role=role,
        display_name=None,
    )


@pytest.mark.asyncio
async def test_configuration_registry_api_lifecycle_and_project_binding(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "configuration-api.sqlite3")
    try:
        run_migrations(pool)
        owner_id = UserRepo(pool).create(
            username="configuration-owner",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        project = repo.create_project(
            owner_user_id=owner_id,
            name="Configuration API project",
            project_type="configurable",
        )
        schemas = ConfigurationSchemaRegistry()
        schemas.register(
            config_type="report_template",
            schema_version=1,
            validator_version="template-validator/1",
            validator=lambda value: (
                []
                if isinstance(value.get("sections"), list) and value["sections"]
                else [{"code": "sections_required", "severity": "error"}]
            ),
        )
        server = SimpleNamespace(
            services=SimpleNamespace(db=pool),
            asset_review_configuration_schemas=schemas,
        )
        admin = _user(999, role="admin")
        created = await asset_review.create_configuration_revision(
            asset_review.ConfigurationRevisionCreate(
                owner_user_id=owner_id,
                config_type="report_template",
                config_key="goodwill_report",
                schema_version=1,
                configuration={"sections": ["overview"]},
            ),
            server=server,
            user=admin,
        )
        revision_id = created["revision"]["revision_id"]
        assert created["revision"]["status"] == "draft"
        all_revisions = await asset_review.list_configuration_revisions(
            server=server,
            user=admin,
        )
        assert any(
            item["revision_id"] == revision_id
            for item in all_revisions["revisions"]
        )

        testing = await asset_review.start_configuration_testing(
            revision_id, server=server, user=admin
        )
        assert testing["revision"]["status"] == "testing"
        validation = await asset_review.validate_configuration_revision(
            revision_id, server=server, user=admin
        )
        assert validation["validation_run"]["status"] == "passed"
        submitted = await asset_review.submit_configuration_for_approval(
            revision_id,
            asset_review.ConfigurationLifecycleComment(comment="validated"),
            server=server,
            user=admin,
        )
        assert submitted["revision"]["status"] == "pending_approval"
        published = await asset_review.publish_configuration_revision(
            revision_id,
            asset_review.ConfigurationLifecycleComment(comment="approved"),
            server=server,
            user=admin,
        )
        assert published["revision"]["status"] == "published"
        project_options = await asset_review.list_project_available_configuration_revisions(
            project["project_id"],
            server=server,
            user=_user(owner_id),
        )
        assert any(
            item["revision_id"] == revision_id
            for item in project_options["revisions"]
        )

        binding = await asset_review.bind_configuration_to_project(
            project["project_id"],
            revision_id,
            server=server,
            user=admin,
        )
        assert binding["binding"]["configuration_snapshot"] == {"sections": ["overview"]}
        current_binding = await asset_review.get_project_configuration_binding(
            project["project_id"],
            "report_template",
            "goodwill_report",
            server=server,
            user=admin,
        )
        assert current_binding["binding"]["binding_id"] == binding["binding"]["binding_id"]
        listed = await asset_review.list_project_configuration_bindings(
            project["project_id"],
            server=server,
            user=admin,
        )
        assert len(listed["bindings"]) == 1

        detail = await asset_review.get_configuration_revision(
            revision_id, server=server, user=admin
        )
        assert detail["revision"]["status"] == "published"
        assert len(detail["validation_runs"]) == 1

        rollback = await asset_review.rollback_configuration_revision(
            revision_id, server=server, user=admin
        )
        assert rollback["revision"]["version"] == 2
        assert rollback["revision"]["status"] == "draft"
        retired = await asset_review.retire_configuration_revision(
            revision_id,
            asset_review.ConfigurationLifecycleComment(comment="retired after rollback"),
            server=server,
            user=admin,
        )
        assert retired["revision"]["status"] == "retired"
        historical = await asset_review.get_configuration_revision(
            revision_id, server=server, user=admin
        )
        assert historical["revision"]["status"] == "retired"

        schema_body = asset_review.ConfigurationRevisionCreate(
            owner_user_id=owner_id,
            config_type="configuration_schema",
            config_key="new_valuation_type",
            schema_version=1,
            configuration={
                "target_config_type": "new_valuation_type",
                "target_schema_version": 1,
                "json_schema": {
                    "type": "object",
                    "required": ["asset_name"],
                    "properties": {"asset_name": {"type": "string", "minLength": 1}},
                },
            },
        )
        schema_draft = await asset_review.create_configuration_revision(
            schema_body, server=server, user=admin
        )
        schema_id = schema_draft["revision"]["revision_id"]
        await asset_review.start_configuration_testing(
            schema_id, server=server, user=admin
        )
        schema_check = await asset_review.validate_configuration_revision(
            schema_id, server=server, user=admin
        )
        assert schema_check["validation_run"]["status"] == "passed"
        await asset_review.submit_configuration_for_approval(
            schema_id,
            asset_review.ConfigurationLifecycleComment(),
            server=server,
            user=admin,
        )
        await asset_review.publish_configuration_revision(
            schema_id,
            asset_review.ConfigurationLifecycleComment(),
            server=server,
            user=admin,
        )

        dynamic_draft = await asset_review.create_configuration_revision(
            asset_review.ConfigurationRevisionCreate(
                owner_user_id=owner_id,
                config_type="new_valuation_type",
                config_key="project_facts",
                schema_version=1,
                configuration={"asset_name": "Factory"},
            ),
            server=server,
            user=admin,
        )
        dynamic_id = dynamic_draft["revision"]["revision_id"]
        await asset_review.start_configuration_testing(
            dynamic_id, server=server, user=admin
        )
        dynamic_check = await asset_review.validate_configuration_revision(
            dynamic_id, server=server, user=admin
        )
        assert dynamic_check["validation_run"]["status"] == "passed"
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_configuration_registry_api_rejects_non_admin_management(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "configuration-api-access.sqlite3")
    try:
        run_migrations(pool)
        owner_id = UserRepo(pool).create(
            username="configuration-api-user",
            password_hash="hash",
            role="user",
        )
        server = SimpleNamespace(
            services=SimpleNamespace(db=pool),
            asset_review_configuration_schemas=ConfigurationSchemaRegistry(),
        )
        body = asset_review.ConfigurationRevisionCreate(
            config_type="field_dictionary",
            config_key="standard-fields",
            schema_version=1,
            configuration={},
        )
        with pytest.raises(HTTPException) as error:
            await asset_review.create_configuration_revision(
                body,
                server=server,
                user=_user(owner_id),
            )
        assert error.value.status_code == 403

        owned = AssetReviewRepo(pool).create_configuration_revision(
            owner_user_id=owner_id,
            config_type="field_dictionary",
            config_key="own-fields",
            configuration={"fields": []},
            schema_version=1,
            created_by=owner_id,
        )
        own_list = await asset_review.list_configuration_revisions(
            owner_user_id=owner_id,
            server=server,
            user=_user(owner_id),
        )
        assert any(
            item["revision_id"] == owned["revision_id"]
            for item in own_list["revisions"]
        )
        own_detail = await asset_review.get_configuration_revision(
            owned["revision_id"],
            server=server,
            user=_user(owner_id),
        )
        assert own_detail["revision"]["revision_id"] == owned["revision_id"]
        with pytest.raises(HTTPException) as unscoped:
            await asset_review.list_configuration_revisions(
                server=server,
                user=_user(owner_id),
            )
        assert unscoped.value.status_code == 403
        with pytest.raises(HTTPException) as cross_owner:
            await asset_review.list_configuration_revisions(
                owner_user_id=owner_id + 1,
                server=server,
                user=_user(owner_id),
            )
        assert cross_owner.value.status_code == 403
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_project_owner_cannot_bind_another_owners_configuration(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "configuration-api-cross-owner.sqlite3")
    try:
        run_migrations(pool)
        owner_id = UserRepo(pool).create(
            username="configuration-project-owner",
            password_hash="hash",
            role="user",
        )
        other_owner_id = UserRepo(pool).create(
            username="configuration-other-owner",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        project = repo.create_project(
            owner_user_id=owner_id,
            name="Owner scoped project",
            project_type="configurable",
        )
        revision = repo.create_configuration_revision(
            owner_user_id=other_owner_id,
            config_type="field_dictionary",
            config_key="foreign-fields",
            configuration={"fields": []},
            schema_version=1,
            created_by=other_owner_id,
        )
        repo.transition_configuration_revision(
            revision["revision_id"],
            target_status="testing",
            actor_user_id=other_owner_id,
        )
        repo.record_configuration_validation(
            revision["revision_id"],
            validator_version="field-validator/1",
            passed=True,
            diagnostics=[],
            executed_by=other_owner_id,
        )
        repo.transition_configuration_revision(
            revision["revision_id"],
            target_status="pending_approval",
            actor_user_id=other_owner_id,
        )
        repo.transition_configuration_revision(
            revision["revision_id"],
            target_status="published",
            actor_user_id=other_owner_id,
        )
        with pytest.raises(ValueError, match="configuration owner must match project owner"):
            repo.bind_project_configuration(
                project_id=project["project_id"],
                revision_id=revision["revision_id"],
                bound_by=owner_id,
            )
        server = SimpleNamespace(
            services=SimpleNamespace(db=pool),
            asset_review_configuration_schemas=ConfigurationSchemaRegistry(),
        )

        with pytest.raises(HTTPException) as error:
            await asset_review.bind_configuration_to_project(
                project["project_id"],
                revision["revision_id"],
                server=server,
                user=_user(owner_id),
            )
        assert error.value.status_code == 404
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_project_viewer_can_read_but_cannot_bind_configuration(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "configuration-api-viewer.sqlite3")
    try:
        run_migrations(pool)
        owner_id = UserRepo(pool).create(
            username="configuration-viewer-project-owner",
            password_hash="hash",
            role="user",
        )
        viewer_id = UserRepo(pool).create(
            username="configuration-viewer-member",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        project = repo.create_project(
            owner_user_id=owner_id,
            name="Viewer access project",
            project_type="configurable",
        )
        repo.add_project_member(
            project_id=project["project_id"],
            user_id=viewer_id,
            role="viewer",
            added_by=owner_id,
        )
        revision = repo.create_configuration_revision(
            owner_user_id=owner_id,
            config_type="field_dictionary",
            config_key="viewer-visible-fields",
            configuration={"fields": []},
            schema_version=1,
            created_by=owner_id,
        )
        repo.transition_configuration_revision(
            revision["revision_id"],
            target_status="testing",
            actor_user_id=owner_id,
        )
        repo.record_configuration_validation(
            revision["revision_id"],
            validator_version="field-validator/1",
            passed=True,
            diagnostics=[],
            executed_by=owner_id,
        )
        repo.transition_configuration_revision(
            revision["revision_id"],
            target_status="pending_approval",
            actor_user_id=owner_id,
        )
        repo.transition_configuration_revision(
            revision["revision_id"],
            target_status="published",
            actor_user_id=owner_id,
        )
        server = SimpleNamespace(
            services=SimpleNamespace(db=pool),
            asset_review_configuration_schemas=ConfigurationSchemaRegistry(),
        )

        available = await asset_review.list_project_available_configuration_revisions(
            project["project_id"],
            server=server,
            user=_user(viewer_id),
        )
        assert [item["revision_id"] for item in available["revisions"]] == [
            revision["revision_id"]
        ]
        history = await asset_review.list_project_configuration_bindings(
            project["project_id"],
            server=server,
            user=_user(viewer_id),
        )
        assert history["bindings"] == []

        with pytest.raises(HTTPException) as denied:
            await asset_review.bind_configuration_to_project(
                project["project_id"],
                revision["revision_id"],
                server=server,
                user=_user(viewer_id),
            )
        assert denied.value.status_code == 403
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_configuration_registry_api_paginates_revision_history(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "configuration-api-pagination.sqlite3")
    try:
        run_migrations(pool)
        owner_id = UserRepo(pool).create(
            username="configuration-pagination-owner",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        for index in range(5):
            repo.create_configuration_revision(
                owner_user_id=owner_id,
                config_type="field_dictionary",
                config_key=f"fields-{index}",
                configuration={"index": index},
                schema_version=1,
                created_by=owner_id,
            )
        server = SimpleNamespace(services=SimpleNamespace(db=pool))
        admin = _user(999, role="admin")

        first = await asset_review.list_configuration_revisions(
            limit=2,
            offset=0,
            server=server,
            user=admin,
        )
        second = await asset_review.list_configuration_revisions(
            limit=2,
            offset=2,
            server=server,
            user=admin,
        )
        last = await asset_review.list_configuration_revisions(
            limit=2,
            offset=4,
            server=server,
            user=admin,
        )

        assert len(first["revisions"]) == 2
        assert first["has_more"] is True
        assert second["has_more"] is True
        assert len(second["revisions"]) == 2
        assert len(last["revisions"]) == 1
        assert last["has_more"] is False
        ids = [
            item["revision_id"]
            for page in (first, second, last)
            for item in page["revisions"]
        ]
        assert len(ids) == len(set(ids)) == 5
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_project_configuration_apis_paginate_available_and_bound_revisions(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "configuration-project-pagination.sqlite3")
    try:
        run_migrations(pool)
        owner_id = UserRepo(pool).create(
            username="configuration-project-pagination-owner",
            password_hash="hash",
            role="user",
        )
        repo = AssetReviewRepo(pool)
        project = repo.create_project(
            owner_user_id=owner_id,
            name="Project configuration pagination",
            project_type="configurable",
        )
        for index in range(3):
            revision = repo.create_configuration_revision(
                owner_user_id=owner_id,
                config_type="field_dictionary",
                config_key=f"paged-fields-{index}",
                configuration={"index": index},
                schema_version=1,
                created_by=owner_id,
            )
            repo.transition_configuration_revision(
                revision["revision_id"], target_status="testing", actor_user_id=owner_id
            )
            repo.record_configuration_validation(
                revision["revision_id"],
                validator_version="pagination-validator/1",
                passed=True,
                diagnostics=[],
                executed_by=owner_id,
            )
            repo.transition_configuration_revision(
                revision["revision_id"],
                target_status="pending_approval",
                actor_user_id=owner_id,
            )
            repo.transition_configuration_revision(
                revision["revision_id"],
                target_status="published",
                actor_user_id=owner_id,
            )
            repo.bind_project_configuration(
                project_id=project["project_id"],
                revision_id=revision["revision_id"],
                bound_by=owner_id,
            )

        server = SimpleNamespace(services=SimpleNamespace(db=pool))
        user = _user(owner_id)
        first_available = await asset_review.list_project_available_configuration_revisions(
            project["project_id"],
            limit=2,
            offset=0,
            server=server,
            user=user,
        )
        second_available = await asset_review.list_project_available_configuration_revisions(
            project["project_id"],
            limit=2,
            offset=2,
            server=server,
            user=user,
        )
        assert len(first_available["revisions"]) == 2
        assert first_available["has_more"] is True
        assert len(second_available["revisions"]) == 1
        assert second_available["has_more"] is False

        first_history = await asset_review.list_project_configuration_bindings(
            project["project_id"],
            limit=2,
            offset=0,
            server=server,
            user=user,
        )
        second_history = await asset_review.list_project_configuration_bindings(
            project["project_id"],
            limit=2,
            offset=2,
            server=server,
            user=user,
        )
        assert len(first_history["bindings"]) == 2
        assert first_history["has_more"] is True
        assert len(second_history["bindings"]) == 1
        assert second_history["has_more"] is False
    finally:
        pool.close()
