from __future__ import annotations

from pathlib import Path

import pytest

from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo


def _project(tmp_path: Path) -> tuple[SqlitePool, AssetReviewRepo, int, str]:
    pool = SqlitePool(tmp_path / "model-budgets.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="model-budget-owner", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Budget project",
        project_type="configurable",
    )
    return pool, repo, owner_id, str(project["project_id"])


def test_model_budget_tracks_estimated_cost_by_currency_and_threshold(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _project(tmp_path)
    budget = repo.save_model_budget(
        project_id=project_id,
        actor_user_id=owner_id,
        currency="usd",
        budget_amount="1.00",
        period_start=100,
        period_end=200,
        alert_thresholds=[50, 80, 100],
    )
    snapshot = {
        "model_ref": "local/model",
        "pricing_version": "v1",
    }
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
        pricing_version="v1",
        pricing_currency="USD",
        pricing_snapshot=snapshot,
        input_cost="0.30000000",
        output_cost="0.30000000",
        cached_input_cost="0.00000000",
        total_cost="0.60000000",
        pricing_status="estimated",
        created_at=150,
        finished_at=151,
    )
    # Outside the half-open budget period: excluded.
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
        pricing_version="v1",
        pricing_currency="USD",
        pricing_snapshot=snapshot,
        input_cost="0.50000000",
        output_cost="0.50000000",
        cached_input_cost="0.00000000",
        total_cost="1.00000000",
        pricing_status="estimated",
        created_at=200,
        finished_at=201,
    )
    # A non-estimated call is not interpreted as zero-cost usage.
    repo.record_model_invocation(
        project_id=project_id,
        report_id=None,
        actor_user_id=owner_id,
        model_ref="unpriced/model",
        operation="chapter_generation",
        status="succeeded",
        latency_ms=10,
        pricing_status="pricing_unavailable",
        created_at=160,
        finished_at=161,
    )

    updated = repo.save_model_budget(
        project_id=project_id,
        budget_id=str(budget["budget_id"]),
        actor_user_id=owner_id,
        currency="USD",
        budget_amount="1.50",
        period_start=100,
        period_end=200,
        alert_thresholds=[60, 90],
    )
    assert updated["budget_amount"] == "1.50"
    revisions = repo.list_model_budget_revisions(
        project_id=project_id,
        budget_id=str(budget["budget_id"]),
    )
    revisions_by_action = {item["action"]: item for item in revisions}
    assert set(revisions_by_action) == {"created", "updated"}
    assert revisions_by_action["updated"]["actor_user_id"] == owner_id
    assert revisions_by_action["updated"]["snapshot"]["budget_amount"] == "1.50"
    assert revisions_by_action["created"]["snapshot"]["budget_amount"] == "1.00"

    result = repo.summarize_model_budget(budget=budget)
    assert result["currency"] == "USD"
    assert result["budget_amount"] == "1.00"
    assert result["consumed_amount"] == "0.60000000"
    assert result["remaining_amount"] == "0.40000000"
    assert result["consumption_percent"] == 60.0
    assert result["reached_thresholds"] == [50.0]
    assert result["estimated_invocation_count"] == 1
    assert result["over_budget"] is False
    pool.close()


def test_enabled_budgets_for_same_currency_cannot_overlap(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _project(tmp_path)
    repo.save_model_budget(
        project_id=project_id,
        actor_user_id=owner_id,
        currency="CNY",
        budget_amount="100",
        period_start=100,
        period_end=300,
        alert_thresholds=[80, 100],
    )
    with pytest.raises(ValueError, match="cannot overlap"):
        repo.save_model_budget(
            project_id=project_id,
            actor_user_id=owner_id,
            currency="CNY",
            budget_amount="200",
            period_start=200,
            period_end=400,
            alert_thresholds=[75],
        )
    # Different currencies have independent budgets over the same period.
    other = repo.save_model_budget(
        project_id=project_id,
        actor_user_id=owner_id,
        currency="USD",
        budget_amount="200",
        period_start=200,
        period_end=400,
        alert_thresholds=[75],
    )
    assert other["currency"] == "USD"
    pool.close()


def test_model_budget_rejects_invalid_amount_period_and_thresholds(tmp_path: Path) -> None:
    pool, repo, owner_id, project_id = _project(tmp_path)
    common = {
        "project_id": project_id,
        "actor_user_id": owner_id,
        "currency": "USD",
        "budget_amount": "100",
        "period_start": 100,
        "period_end": 200,
        "alert_thresholds": [80],
    }
    for change in (
        {"budget_amount": "NaN"},
        {"budget_amount": "-1"},
        {"period_end": 100},
        {"alert_thresholds": [0]},
        {"alert_thresholds": [101]},
        {"currency": "USDX"},
    ):
        with pytest.raises(ValueError):
            repo.save_model_budget(**(common | change))
    pool.close()
