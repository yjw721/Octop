from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import (
    ModelBudgetWrite,
    create_project_model_budget,
    list_project_model_budgets,
    list_project_model_budget_revisions,
)
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int) -> User:
    return User(
        id=user_id,
        username=f"budget-api-user-{user_id}",
        role="user",
        display_name=None,
    )


@pytest.mark.asyncio
async def test_model_budget_api_is_project_scoped_and_manager_write_only(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "model-budget-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="budget-api-owner", password_hash="hash", role="user")
    viewer_id = users.create(username="budget-api-viewer", password_hash="hash", role="user")
    outsider_id = users.create(username="budget-api-outsider", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Budget API project",
        project_type="configurable",
    )
    project_id = str(project["project_id"])
    repo.add_project_member(
        project_id=project_id,
        user_id=viewer_id,
        role="viewer",
        added_by=owner_id,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    body = ModelBudgetWrite(
        currency="USD",
        budget_amount="250.00",
        period_start=100,
        period_end=200,
        alert_thresholds=[50, 80, 100],
        enabled=True,
    )

    created = await create_project_model_budget(
        project_id=project_id,
        body=body,
        server=server,
        user=_user(owner_id),
    )
    assert created["budget"]["currency"] == "USD"
    assert created["summary"]["budget_amount"] == "250.00"

    listed = await list_project_model_budgets(
        project_id=project_id,
        server=server,
        user=_user(viewer_id),
    )
    assert len(listed["items"]) == 1

    history = await list_project_model_budget_revisions(
        project_id=project_id,
        budget_id=str(created["budget"]["budget_id"]),
        limit=20,
        offset=0,
        server=server,
        user=_user(viewer_id),
    )
    assert len(history["items"]) == 1
    assert history["items"][0]["action"] == "created"
    assert history["items"][0]["snapshot"]["budget_amount"] == "250.00"

    with pytest.raises(HTTPException) as denied:
        await create_project_model_budget(
            project_id=project_id,
            body=body,
            server=server,
            user=_user(viewer_id),
        )
    assert denied.value.status_code == 403

    with pytest.raises(HTTPException) as hidden:
        await list_project_model_budgets(
            project_id=project_id,
            server=server,
            user=_user(outsider_id),
        )
    assert hidden.value.status_code == 404
    pool.close()
