from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import list_workflow_run_side_effects
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int) -> User:
    return User(
        id=user_id,
        username=f"side-effect-user-{user_id}",
        role="user",
        display_name=None,
    )


@pytest.mark.asyncio
async def test_side_effect_status_api_is_project_scoped_and_redacts_provider_keys(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "workflow-side-effect-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="side-effect-owner", password_hash="hash", role="user"
    )
    outsider_id = users.create(
        username="side-effect-outsider", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Side effect project", project_type="configurable"
    )
    run = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "side-effect-api",
            "nodes": [
                {
                    "node_id": "provider-write",
                    "agent_type": "provider-agent",
                    "recovery_policy": {
                        "side_effect_class": "idempotent_write",
                        "idempotency_strategy": "provider-key",
                        "idempotency_scope": "project",
                    },
                }
            ],
        },
        input_data={},
        created_by=owner_id,
        project_id=str(project["project_id"]),
    )
    node_execution_id = run["nodes"][0]["node_execution_id"]
    prepared = repo.prepare_workflow_side_effect(
        run_id=run["run_id"],
        node_execution_id=node_execution_id,
        effect_key="provider-submit",
        effect_type="valuation_submit",
        provider_ref="provider-config",
        provider_idempotency_key="sensitive-provider-key",
        request_sha256="a" * 64,
    )
    repo.mark_workflow_side_effect_submitted(effect_id=prepared["effect_id"])
    repo.finish_workflow_side_effect(
        effect_id=prepared["effect_id"],
        status="unknown",
        error_category="ambiguous_timeout",
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    try:
        with pytest.raises(HTTPException) as denied:
            await list_workflow_run_side_effects(
                run["run_id"], server=server, user=_user(outsider_id)
            )
        assert denied.value.status_code == 404

        result = await list_workflow_run_side_effects(
            run["run_id"], server=server, user=_user(owner_id)
        )
        assert result["reconciliation"]["requires_provider_adapter"] is True
        assert result["reconciliation"]["automatic_replay_permitted"] is False
        assert result["items"][0]["status"] == "unknown"
        assert "provider_idempotency_key" not in result["items"][0]
        assert "request_sha256" not in result["items"][0]
        assert "response_sha256" not in result["items"][0]
        assert [event["event_type"] for event in result["items"][0]["events"]] == [
            "prepared",
            "submitted",
            "unknown",
        ]
    finally:
        pool.close()
