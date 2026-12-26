from __future__ import annotations

from pathlib import Path

import pytest

from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo


@pytest.fixture
def workflow_repo(tmp_path: Path):
    pool = SqlitePool(tmp_path / "workflow-runtime.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="workflow-runtime-owner",
        password_hash="hash",
        role="user",
    )
    project = AssetReviewRepo(pool).create_project(
        owner_user_id=owner_id,
        name="Workflow runtime project",
        project_type="configurable_type",
    )
    yield pool, AssetReviewRepo(pool), owner_id, str(project["project_id"])
    pool.close()


def _config():
    return {
        "workflow_id": "runtime-test",
        "max_concurrency": 2,
        "nodes": [
            {
                "node_id": "source",
                "agent_type": "source_agent",
                "retry": {"max_attempts": 2, "delay_seconds": 0},
            },
            {
                "node_id": "writer",
                "agent_type": "writer_agent",
                "depends_on": ["source"],
                "input_mapping": {"manifest": "$nodes.source.manifest"},
            },
        ],
    }


def test_create_workflow_run_persists_config_nodes_and_idempotency(workflow_repo) -> None:
    _pool, repo, owner_id, project_id = workflow_repo
    first = repo.create_workflow_run(
        workflow_config=_config(),
        input_data={"document_bundle_id": "bundle-1"},
        created_by=owner_id,
        project_id=project_id,
        idempotency_key="request-1",
    )
    second = repo.create_workflow_run(
        workflow_config=_config(),
        input_data={"document_bundle_id": "bundle-1"},
        created_by=owner_id,
        project_id=project_id,
        idempotency_key="request-1",
    )
    assert first["run_id"] == second["run_id"]
    assert first["status"] == "queued"
    assert [node["node_id"] for node in first["nodes"]] == ["source", "writer"]
    assert len(first["events"]) == 1
    assert first["config"]["workflow_id"] == "runtime-test"


def test_claim_respects_dependencies_and_lease_token(workflow_repo) -> None:
    _pool, repo, owner_id, project_id = workflow_repo
    run = repo.create_workflow_run(
        workflow_config=_config(), input_data={"x": 1},
        created_by=owner_id, project_id=project_id,
    )
    source = repo.claim_workflow_node(worker_id="worker-a", lease_seconds=30)
    assert source is not None
    assert source["node_id"] == "source"
    assert source["attempts"] == 1
    assert repo.claim_workflow_node(worker_id="worker-b") is None

    assert repo.heartbeat_workflow_node(
        node_execution_id=source["node_execution_id"],
        lease_token=source["lease_token"],
        lease_seconds=30,
    )
    completed = repo.finish_workflow_node(
        node_execution_id=source["node_execution_id"],
        lease_token=source["lease_token"],
        output={"manifest": {"sha256": "evidence-hash"}},
        worker_id="worker-a",
    )
    assert completed["nodes"][0]["status"] == "succeeded"

    writer = repo.claim_workflow_node(worker_id="worker-b")
    assert writer is not None
    assert writer["node_id"] == "writer"
    assert writer["depends_on"] == ["source"]
    assert writer["attempts"] == 1
    assert repo.get_workflow_run(run["run_id"])["status"] == "running"


def test_failed_node_retries_then_marks_run_failed_and_skips_descendants(workflow_repo) -> None:
    _pool, repo, owner_id, project_id = workflow_repo
    config = _config()
    run = repo.create_workflow_run(
        workflow_config=config, input_data={}, created_by=owner_id, project_id=project_id,
    )
    source = repo.claim_workflow_node(worker_id="worker-a")
    assert source is not None
    retrying = repo.fail_workflow_node(
        node_execution_id=source["node_execution_id"],
        lease_token=source["lease_token"],
        error="temporary upstream error",
        worker_id="worker-a",
    )
    assert retrying["nodes"][0]["status"] == "retry_wait"

    source_retry = repo.claim_workflow_node(worker_id="worker-a")
    assert source_retry is not None
    assert source_retry["node_id"] == "source"
    assert source_retry["attempts"] == 2
    failed = repo.fail_workflow_node(
        node_execution_id=source_retry["node_execution_id"],
        lease_token=source_retry["lease_token"],
        error="permanent upstream error",
        worker_id="worker-a",
    )
    assert failed["nodes"][0]["status"] == "failed"

    assert repo.claim_workflow_node(worker_id="worker-b") is None
    final = repo.get_workflow_run(run["run_id"])
    assert final["status"] == "failed"
    assert next(node for node in final["nodes"] if node["node_id"] == "writer")["status"] == "skipped"
    assert any(event["event_type"] == "node_failed" for event in final["events"])


def test_expired_lease_can_be_reclaimed_but_old_worker_cannot_complete(workflow_repo) -> None:
    pool, repo, owner_id, project_id = workflow_repo
    repo.create_workflow_run(
        workflow_config={"workflow_id": "lease-test", "nodes": [
            {"node_id": "task", "agent_type": "worker", "retry": {"max_attempts": 2}}
        ]},
        input_data={}, created_by=owner_id, project_id=project_id,
    )
    first = repo.claim_workflow_node(worker_id="worker-old", lease_seconds=5)
    assert first is not None
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_workflow_nodes SET lease_expires_at = 0 "
            "WHERE node_execution_id = ?",
            (first["node_execution_id"],),
        )
    second = repo.claim_workflow_node(worker_id="worker-new", lease_seconds=30)
    assert second is not None
    assert second["node_execution_id"] == first["node_execution_id"]
    assert second["attempts"] == 2
    with pytest.raises(ValueError, match="lease"):
        repo.finish_workflow_node(
            node_execution_id=first["node_execution_id"],
            lease_token=first["lease_token"],
            output={"unsafe": True},
            worker_id="worker-old",
        )
    repo.finish_workflow_node(
        node_execution_id=second["node_execution_id"],
        lease_token=second["lease_token"],
        output={"ok": True},
        worker_id="worker-new",
    )


def test_cancel_workflow_run_cancels_pending_nodes_and_records_event(workflow_repo) -> None:
    _pool, repo, owner_id, project_id = workflow_repo
    run = repo.create_workflow_run(
        workflow_config=_config(), input_data={}, created_by=owner_id, project_id=project_id,
    )
    cancelled = repo.cancel_workflow_run(run_id=run["run_id"], actor_user_id=owner_id)
    assert cancelled["status"] == "cancelled"
    assert {node["status"] for node in cancelled["nodes"]} == {"cancelled"}
    assert cancelled["events"][-1]["event_type"] == "workflow_cancelled"
