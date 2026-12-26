from __future__ import annotations

from pathlib import Path

import pytest

from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo


def _project(tmp_path: Path) -> tuple[SqlitePool, AssetReviewRepo, int, str]:
    pool = SqlitePool(tmp_path / "model-budget-alert-events.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="budget-alert-owner", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Budget alert project",
        project_type="configurable",
    )
    return pool, repo, owner_id, str(project["project_id"])


def _record_cost(
    repo: AssetReviewRepo, project_id: str, owner_id: int, *,
    cost: str, currency: str = "USD", created_at: int = 150,
) -> None:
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
        pricing_currency=currency,
        pricing_snapshot={"model_ref": "local/model", "pricing_version": "price-v1"},
        input_cost=cost,
        output_cost="0",
        cached_input_cost="0",
        total_cost=cost,
        pricing_status="estimated",
        created_at=created_at,
        finished_at=created_at + 1,
    )


def test_budget_alert_evaluation_is_idempotent_and_currency_scoped(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _project(tmp_path)
    budget = repo.save_model_budget(
        project_id=project_id,
        actor_user_id=owner_id,
        currency="USD",
        budget_amount="1.00",
        period_start=100,
        period_end=200,
        alert_thresholds=[50, 80],
    )
    _record_cost(repo, project_id, owner_id, cost="1.20")
    _record_cost(repo, project_id, owner_id, cost="50.00", currency="CNY")
    first = repo.evaluate_model_budget_alert_events(
        project_id=project_id, actor_user_id=owner_id
    )
    assert first["created_count"] == 3
    assert {item["event_type"] for item in first["items"]} == {
        "threshold_reached", "over_budget"
    }
    assert {item["threshold_percent"] for item in first["items"] if item["event_type"] == "threshold_reached"} == {
        50.0, 80.0
    }
    assert all(item["currency"] == "USD" for item in first["items"])
    assert all(item["budget_id"] == budget["budget_id"] for item in first["items"])

    second = repo.evaluate_model_budget_alert_events(
        project_id=project_id, actor_user_id=owner_id
    )
    assert second["created_count"] == 0
    assert len(second["items"]) == 3

    page = repo.list_model_budget_alert_events(
        project_id=project_id, status="open", limit=2, offset=0
    )
    assert page["total"] == 3
    assert len(page["items"]) == 2
    assert page["limit"] == 2
    pool.close()


def test_budget_alert_event_status_changes_are_audited(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _project(tmp_path)
    repo.save_model_budget(
        project_id=project_id,
        actor_user_id=owner_id,
        currency="USD",
        budget_amount="1.00",
        period_start=100,
        period_end=200,
        alert_thresholds=[50],
    )
    _record_cost(repo, project_id, owner_id, cost="0.60")
    evaluated = repo.evaluate_model_budget_alert_events(
        project_id=project_id, actor_user_id=owner_id
    )
    event = evaluated["items"][0]
    acknowledged = repo.update_model_budget_alert_event_status(
        project_id=project_id,
        event_id=event["event_id"],
        actor_user_id=owner_id,
        status="acknowledged",
        comment="Reviewed by project manager",
    )
    assert acknowledged["status"] == "acknowledged"
    # Repeating the same status is idempotent and does not create duplicate history.
    repo.update_model_budget_alert_event_status(
        project_id=project_id,
        event_id=event["event_id"],
        actor_user_id=owner_id,
        status="acknowledged",
    )
    closed = repo.update_model_budget_alert_event_status(
        project_id=project_id,
        event_id=event["event_id"],
        actor_user_id=owner_id,
        status="closed",
        comment="Follow-up completed",
    )
    assert closed["status"] == "closed"
    reopened = repo.update_model_budget_alert_event_status(
        project_id=project_id,
        event_id=event["event_id"],
        actor_user_id=owner_id,
        status="open",
        comment="New review required",
    )
    assert reopened["status"] == "open"
    history = repo.list_model_budget_alert_event_history(
        project_id=project_id, event_id=event["event_id"]
    )
    assert {item["action"] for item in history} == {
        "acknowledged", "closed", "reopened"
    }
    assert len(history) == 3
    pool.close()


def test_budget_alert_event_rejects_invalid_status_and_is_project_scoped(
    tmp_path: Path,
) -> None:
    pool, repo, owner_id, project_id = _project(tmp_path)
    other = repo.create_project(
        owner_user_id=owner_id,
        name="Other project",
        project_type="configurable",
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
    _record_cost(repo, project_id, owner_id, cost="0.60")
    event = repo.evaluate_model_budget_alert_events(
        project_id=project_id, actor_user_id=owner_id
    )["items"][0]
    with pytest.raises(ValueError, match="unsupported"):
        repo.update_model_budget_alert_event_status(
            project_id=project_id,
            event_id=event["event_id"],
            actor_user_id=owner_id,
            status="deleted",
        )
    with pytest.raises(LookupError):
        repo.update_model_budget_alert_event_status(
            project_id=str(other["project_id"]),
            event_id=event["event_id"],
            actor_user_id=owner_id,
            status="closed",
        )
    pool.close()
