from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import (
    ModelBudgetAlertEventStatusWrite,
    evaluate_project_model_budget_alert_events,
    list_project_model_budget_alert_event_history,
    list_project_model_budget_alert_events,
    update_project_model_budget_alert_event_status,
)
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int) -> User:
    return User(
        id=user_id,
        username=f"budget-alert-api-{user_id}",
        role="user",
        display_name=None,
    )


@pytest.mark.asyncio
async def test_budget_alert_api_enforces_project_manager_writes(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "model-budget-alert-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="budget-alert-api-owner", password_hash="hash", role="user"
    )
    viewer_id = users.create(
        username="budget-alert-api-viewer", password_hash="hash", role="user"
    )
    outsider_id = users.create(
        username="budget-alert-api-outsider", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Budget alert API project",
        project_type="configurable",
    )
    project_id = str(project["project_id"])
    repo.add_project_member(
        project_id=project_id,
        user_id=viewer_id,
        role="viewer",
        added_by=owner_id,
    )
    repo.save_model_budget(
        project_id=project_id,
        actor_user_id=owner_id,
        currency="USD",
        budget_amount="1.00",
        period_start=100,
        period_end=200,
        alert_thresholds=[50],
    )
    repo.record_model_invocation(
        project_id=project_id,
        report_id=None,
        actor_user_id=owner_id,
        model_ref="local/model",
        operation="chapter_generation",
        status="succeeded",
        latency_ms=10,
        input_tokens=10,
        output_tokens=10,
        total_tokens=20,
        pricing_version="price-v1",
        pricing_currency="USD",
        pricing_snapshot={"pricing_version": "price-v1"},
        input_cost="0.60",
        output_cost="0",
        cached_input_cost="0",
        total_cost="0.60",
        pricing_status="estimated",
        created_at=150,
        finished_at=151,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))

    evaluated = await evaluate_project_model_budget_alert_events(
        project_id=project_id,
        server=server,
        user=_user(owner_id),
    )
    assert evaluated["created_count"] == 1
    event_id = evaluated["items"][0]["event_id"]

    listed = await list_project_model_budget_alert_events(
        project_id=project_id,
        status="open",
        limit=10,
        offset=0,
        server=server,
        user=_user(viewer_id),
    )
    assert listed["total"] == 1

    with pytest.raises(HTTPException) as denied_evaluate:
        await evaluate_project_model_budget_alert_events(
            project_id=project_id,
            server=server,
            user=_user(viewer_id),
        )
    assert denied_evaluate.value.status_code == 403

    with pytest.raises(HTTPException) as denied_update:
        await update_project_model_budget_alert_event_status(
            project_id=project_id,
            event_id=event_id,
            body=ModelBudgetAlertEventStatusWrite(
                status="acknowledged", comment="Reviewed"
            ),
            server=server,
            user=_user(viewer_id),
        )
    assert denied_update.value.status_code == 403

    updated = await update_project_model_budget_alert_event_status(
        project_id=project_id,
        event_id=event_id,
        body=ModelBudgetAlertEventStatusWrite(
            status="acknowledged", comment="Manager reviewed"
        ),
        server=server,
        user=_user(owner_id),
    )
    assert updated["event"]["status"] == "acknowledged"
    history = await list_project_model_budget_alert_event_history(
        project_id=project_id,
        event_id=event_id,
        limit=10,
        offset=0,
        server=server,
        user=_user(viewer_id),
    )
    assert history["items"][0]["action"] == "acknowledged"

    with pytest.raises(HTTPException) as hidden:
        await list_project_model_budget_alert_events(
            project_id=project_id,
            server=server,
            user=_user(outsider_id),
        )
    assert hidden.value.status_code == 404
    pool.close()
