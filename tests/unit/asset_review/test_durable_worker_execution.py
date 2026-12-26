from __future__ import annotations

from pathlib import Path

import pytest

from octop.infra.asset_review.workflow_orchestrator import WorkflowWorker
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo


@pytest.mark.asyncio
async def test_durable_worker_claims_executes_and_persists_node_result(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "durable-worker-execution.sqlite3")
    run_migrations(pool)
    repo = AssetReviewRepo(pool)
    observed: list[dict] = []

    async def handler(context):
        observed.append(dict(context))
        return {
            "draft_id": "draft-from-worker",
            "status": "draft_created",
            "workflow_run_id": context["workflow_run_id"],
            "node_execution_id": context["node_execution_id"],
        }

    workflow = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "durable-worker-integration",
            "max_concurrency": 1,
            "nodes": [
                {
                    "node_id": "generate-section",
                    "agent_type": "asset_review.chapter_generation",
                    "timeout_seconds": 30,
                    "retry": {"max_attempts": 1, "delay_seconds": 0},
                }
            ],
        },
        input_data={
            "report_id": "report-integration",
            "section_code": "section-overview",
            "actor_user_id": 23,
        },
        created_by=23,
        idempotency_key="durable-worker-integration-1",
    )
    worker = WorkflowWorker(
        repository=repo,
        handlers={"asset_review.chapter_generation": handler},
        worker_id="integration-worker",
        lease_seconds=30,
    )

    try:
        result = await worker.run_once()

        assert result is not None
        assert result["status"] == "succeeded"
        assert len(observed) == 1
        assert observed[0]["input"] == {
            "report_id": "report-integration",
            "section_code": "section-overview",
            "actor_user_id": 23,
        }
        assert observed[0]["workflow_run_id"] == workflow["run_id"]
        assert observed[0]["node_execution_id"] == workflow["nodes"][0]["node_execution_id"]

        persisted = repo.get_workflow_run(workflow["run_id"])
        assert persisted is not None
        assert persisted["status"] == "succeeded"
        assert persisted["nodes"][0]["status"] == "succeeded"
        assert persisted["nodes"][0]["output"] == {
            "draft_id": "draft-from-worker",
            "status": "draft_created",
            "workflow_run_id": workflow["run_id"],
            "node_execution_id": workflow["nodes"][0]["node_execution_id"],
        }
        assert any(event["event_type"] == "node_succeeded" for event in persisted["events"])

        assert await worker.run_once() is None
        assert len(observed) == 1
    finally:
        pool.close()


def test_expired_single_attempt_lease_is_terminal_and_not_replayed(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "durable-worker-lease-expiry.sqlite3")
    run_migrations(pool)
    repo = AssetReviewRepo(pool)
    workflow = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "single-attempt-lease",
            "max_concurrency": 1,
            "nodes": [
                {
                    "node_id": "generate-section",
                    "agent_type": "asset_review.chapter_generation",
                    "retry": {"max_attempts": 1, "delay_seconds": 0},
                }
            ],
        },
        input_data={"report_id": "report-lease", "section_code": "section-a"},
        created_by=31,
        idempotency_key="single-attempt-lease-1",
    )

    try:
        claimed = repo.claim_workflow_node(worker_id="worker-before-crash", lease_seconds=30)
        assert claimed is not None
        assert claimed["run_id"] == workflow["run_id"]

        # Simulate a process crash after claim. The lease expires before the
        # business handler is invoked or acknowledged.
        with pool.transaction() as conn:
            conn.execute(
                "UPDATE asset_review_workflow_nodes SET lease_expires_at = 0 "
                "WHERE node_execution_id = ?",
                (claimed["node_execution_id"],),
            )

        assert repo.claim_workflow_node(worker_id="worker-after-crash", lease_seconds=30) is None
        persisted = repo.get_workflow_run(workflow["run_id"])
        assert persisted is not None
        assert persisted["status"] == "failed"
        assert persisted["nodes"][0]["status"] == "failed"
        assert persisted["nodes"][0]["attempts"] == 1
        assert any(
            event["event_type"] == "node_lease_exhausted"
            for event in persisted["events"]
        )
    finally:
        pool.close()
