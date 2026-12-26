from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import analyze_workflow_run_recovery
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int) -> User:
    return User(
        id=user_id,
        username=f"workflow-recovery-user-{user_id}",
        role="user",
        display_name=None,
    )


@pytest.mark.asyncio
async def test_recovery_analysis_api_is_read_only_and_project_scoped(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "workflow-recovery-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="workflow-recovery-owner", password_hash="hash", role="user"
    )
    outsider_id = users.create(
        username="workflow-recovery-outsider", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Recovery analysis project",
        project_type="configurable",
    )
    run = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "recovery-api",
            "nodes": [
                {"node_id": "source", "agent_type": "extract"},
                {
                    "node_id": "writer",
                    "agent_type": "writer",
                    "depends_on": ["source"],
                },
                {
                    "node_id": "assemble",
                    "agent_type": "assemble",
                    "depends_on": ["writer"],
                },
                {"node_id": "independent", "agent_type": "other"},
            ],
        },
        input_data={"private_input": "must not be returned"},
        created_by=owner_id,
        project_id=str(project["project_id"]),
    )
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_workflow_nodes SET status = 'failed', attempts = 1, "
            "error_text = 'provider failed', output_json = ? "
            "WHERE run_id = ? AND node_id = 'writer'",
            ('{"sensitive":"node output"}', run["run_id"]),
        )
        conn.execute(
            "UPDATE asset_review_workflow_runs SET status = 'failed' WHERE run_id = ?",
            (run["run_id"],),
        )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))

    try:
        with pytest.raises(HTTPException) as denied:
            await analyze_workflow_run_recovery(
                run["run_id"], server=server, user=_user(outsider_id)
            )
        assert denied.value.status_code == 404

        response = await analyze_workflow_run_recovery(
            run["run_id"], server=server, user=_user(owner_id)
        )
        analysis = response["analysis"]
        assert analysis["failed_node_ids"] == ["writer"]
        assert analysis["affected_node_ids"] == ["writer", "assemble"]
        assert analysis["candidate_pending_node_ids"] == ["assemble"]
        assert analysis["unaffected_node_ids"] == ["independent", "source"]
        assert analysis["automatic_replay_permitted"] is False
        assert analysis["requires_operator_approval"] is True
        assert "private_input" not in str(response)
        assert "sensitive" not in str(response)
        assert "provider failed" not in str(response)

        unchanged = repo.get_workflow_run(run["run_id"])
        assert unchanged is not None
        assert unchanged["status"] == "failed"
        assert next(node for node in unchanged["nodes"] if node["node_id"] == "writer")[
            "status"
        ] == "failed"
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_recovery_analysis_api_returns_conflict_for_inconsistent_persisted_dag(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "workflow-recovery-invalid.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="workflow-recovery-invalid-owner", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    run = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "recovery-invalid",
            "nodes": [{"node_id": "configured", "agent_type": "agent"}],
        },
        input_data={},
        created_by=owner_id,
    )
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_workflow_runs SET config_json = ? WHERE run_id = ?",
            ('{"workflow_id":"broken","nodes":[]}', run["run_id"]),
        )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    try:
        with pytest.raises(HTTPException) as invalid:
            await analyze_workflow_run_recovery(
                run["run_id"], server=server, user=_user(owner_id)
            )
        assert invalid.value.status_code == 409
        assert "nodes" not in str(invalid.value.detail)
    finally:
        pool.close()
