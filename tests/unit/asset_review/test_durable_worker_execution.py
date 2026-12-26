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
