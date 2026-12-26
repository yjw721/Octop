from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import (
    WorkflowRunCreate,
    cancel_workflow_run,
    create_project_workflow_run,
    get_workflow_run_detail,
    list_project_workflow_runs,
)
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int) -> User:
    return User(
        id=user_id,
        username=f"workflow-api-user-{user_id}",
        role="user",
        display_name=None,
    )


@pytest.mark.asyncio
async def test_workflow_run_api_enforces_project_membership_and_creator_cancel(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "workflow-runtime-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="workflow-api-owner", password_hash="hash", role="user"
    )
    outsider_id = users.create(
        username="workflow-api-outsider", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Workflow API project",
        project_type="configurable",
    )
    project_id = str(project["project_id"])
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    body = WorkflowRunCreate(
        workflow_config={
            "workflow_id": "api-test",
            "nodes": [{"node_id": "node-a", "agent_type": "configured-agent"}],
        },
        input_data={"bundle": "bundle-1"},
        idempotency_key="api-idempotency-1",
    )
    try:
        with pytest.raises(HTTPException) as denied:
            await create_project_workflow_run(
                project_id, body, server=server, user=_user(outsider_id)
            )
        assert denied.value.status_code == 404

        created = await create_project_workflow_run(
            project_id, body, server=server, user=_user(owner_id)
        )
        run_id = created["run"]["run_id"]
        assert created["run"]["status"] == "queued"

        listed = await list_project_workflow_runs(
            project_id, server=server, user=_user(owner_id)
        )
        assert [item["run_id"] for item in listed["items"]] == [run_id]

        detail = await get_workflow_run_detail(
            run_id, server=server, user=_user(owner_id)
        )
        assert detail["run"]["input"]["bundle"] == "bundle-1"

        with pytest.raises(HTTPException) as hidden:
            await get_workflow_run_detail(
                run_id, server=server, user=_user(outsider_id)
            )
        assert hidden.value.status_code == 404

        with pytest.raises(HTTPException) as cannot_cancel:
            await cancel_workflow_run(
                run_id, server=server, user=_user(outsider_id)
            )
        assert cannot_cancel.value.status_code == 404

        cancelled = await cancel_workflow_run(
            run_id, server=server, user=_user(owner_id)
        )
        assert cancelled["run"]["status"] == "cancelled"
    finally:
        pool.close()
