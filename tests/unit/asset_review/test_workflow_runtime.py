from __future__ import annotations

from pathlib import Path

import pytest

from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.asset_review.workflow_orchestrator import WorkflowWorker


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
    with pytest.raises(ValueError, match="different workflow payload"):
        repo.create_workflow_run(
            workflow_config=_config(),
            input_data={"document_bundle_id": "different"},
            created_by=owner_id,
            project_id=project_id,
            idempotency_key="request-1",
        )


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


def test_claim_enforces_configured_per_workflow_concurrency(workflow_repo) -> None:
    _pool, repo, owner_id, project_id = workflow_repo
    run = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "concurrency-limit",
            "max_concurrency": 1,
            "nodes": [
                {"node_id": "first", "agent_type": "worker"},
                {"node_id": "second", "agent_type": "worker"},
            ],
        },
        input_data={},
        created_by=owner_id,
        project_id=project_id,
    )
    first = repo.claim_workflow_node(worker_id="worker-a", lease_seconds=30)
    assert first is not None
    assert first["node_id"] == "first"
    # A second independent node is ready but must wait for the configured slot.
    assert repo.claim_workflow_node(worker_id="worker-b", lease_seconds=30) is None
    repo.finish_workflow_node(
        node_execution_id=first["node_execution_id"],
        lease_token=first["lease_token"],
        output={"done": True},
        worker_id="worker-a",
    )
    second = repo.claim_workflow_node(worker_id="worker-b", lease_seconds=30)
    assert second is not None
    assert second["node_id"] == "second"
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
        workflow_config={"workflow_id": "lease-test", "max_concurrency": 1, "nodes": [
            {"node_id": "task", "agent_type": "worker", "retry": {"max_attempts": 2}},
            {"node_id": "next", "agent_type": "worker"},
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
    assert not repo.heartbeat_workflow_node(
        node_execution_id=first["node_execution_id"],
        lease_token=first["lease_token"],
        lease_seconds=30,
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
    next_node = repo.claim_workflow_node(worker_id="worker-next")
    assert next_node is not None
    assert next_node["node_id"] == "next"


def test_fail_workflow_node_rejects_unknown_error_category(workflow_repo) -> None:
    _pool, repo, owner_id, project_id = workflow_repo
    repo.create_workflow_run(
        workflow_config=_config(), input_data={}, created_by=owner_id, project_id=project_id,
    )
    claimed = repo.claim_workflow_node(worker_id="worker-a")
    assert claimed is not None
    with pytest.raises(ValueError, match="error category"):
        repo.fail_workflow_node(
            node_execution_id=claimed["node_execution_id"],
            lease_token=claimed["lease_token"],
            error="bad category",
            worker_id="worker-a",
            error_category="arbitrary-client-value",
        )


def test_cancel_workflow_run_cancels_pending_nodes_and_records_event(workflow_repo) -> None:
    _pool, repo, owner_id, project_id = workflow_repo
    run = repo.create_workflow_run(
        workflow_config=_config(), input_data={}, created_by=owner_id, project_id=project_id,
    )
    cancelled = repo.cancel_workflow_run(run_id=run["run_id"], actor_user_id=owner_id)
    assert cancelled["status"] == "cancelled"
    assert {node["status"] for node in cancelled["nodes"]} == {"cancelled"}
    node_events = [
        event for event in cancelled["events"] if event["event_type"] == "node_cancelled"
    ]
    assert len(node_events) == len(cancelled["nodes"])
    assert all(event["actor"] == str(owner_id) for event in node_events)
    assert all(event["payload"]["reason"] == "workflow_cancelled_by_user" for event in node_events)
    assert cancelled["events"][-1]["event_type"] == "workflow_cancelled"
    assert cancelled["events"][-1]["payload"]["cancelled_node_count"] == len(cancelled["nodes"])


@pytest.mark.asyncio
async def test_durable_worker_executes_dependency_chain_from_persisted_state(workflow_repo) -> None:
    _pool, repo, owner_id, project_id = workflow_repo
    run = repo.create_workflow_run(
        workflow_config=_config(),
        input_data={"document_id": "doc-42"},
        created_by=owner_id,
        project_id=project_id,
    )
    observed = {}

    async def source_handler(context):
        observed["source"] = context
        return {"manifest": {"sha256": "manifest-42"}}

    async def writer_handler(context):
        observed["writer"] = context
        return {"draft_id": "draft-42"}

    worker = WorkflowWorker(
        repository=repo,
        handlers={"source_agent": source_handler, "writer_agent": writer_handler},
        worker_id="runtime-worker",
        lease_seconds=9,
    )
    first = await worker.run_once()
    assert first["status"] == "succeeded"
    second = await worker.run_once()
    assert second["status"] == "succeeded"
    final = repo.get_workflow_run(run["run_id"])
    assert final["status"] == "succeeded"
    assert observed["source"]["input"]["document_id"] == "doc-42"
    assert observed["writer"]["input"]["manifest"]["sha256"] == "manifest-42"


@pytest.mark.asyncio
async def test_worker_service_loop_stops_gracefully(workflow_repo) -> None:
    _pool, repo, owner_id, project_id = workflow_repo
    repo.create_workflow_run(
        workflow_config={
            "workflow_id": "worker-service-loop",
            "nodes": [{"node_id": "single", "agent_type": "single_agent"}],
        },
        input_data={},
        created_by=owner_id,
        project_id=project_id,
    )
    import asyncio

    stop_event = asyncio.Event()
    handled = []

    async def handler(context):
        handled.append(context["node_id"])
        stop_event.set()
        return {"completed": True}

    worker = WorkflowWorker(
        repository=repo,
        handlers={"single_agent": handler},
        worker_id="service-loop-worker",
        lease_seconds=9,
    )
    await asyncio.wait_for(
        worker.run_forever(stop_event=stop_event, idle_poll_seconds=0.05),
        timeout=1,
    )
    assert handled == ["single"]


@pytest.mark.asyncio
async def test_durable_worker_applies_persisted_timeout_and_retry_policy(workflow_repo) -> None:
    _pool, repo, owner_id, project_id = workflow_repo
    run = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "timeout-test",
            "nodes": [{
                "node_id": "slow",
                "agent_type": "slow_agent",
                "timeout_seconds": 0.01,
                "retry": {"max_attempts": 2, "delay_seconds": 0},
            }],
        },
        input_data={},
        created_by=owner_id,
        project_id=project_id,
    )

    async def slow_handler(_context):
        import asyncio
        await asyncio.sleep(0.1)
        return {"too_late": True}

    worker = WorkflowWorker(
        repository=repo,
        handlers={"slow_agent": slow_handler},
        worker_id="timeout-worker",
        lease_seconds=9,
    )
    result = await worker.run_once()
    assert result["status"] == "failed"
    current = repo.get_workflow_run(run["run_id"])
    assert current["nodes"][0]["status"] == "retry_wait"
    assert current["nodes"][0]["attempts"] == 1
    failure_event = next(
        event for event in current["events"]
        if event["event_type"] == "node_retry_scheduled"
    )
    assert failure_event["payload"]["error_category"] == "timeout"


def test_independent_branch_remains_claimable_after_sibling_failure(workflow_repo) -> None:
    _pool, repo, owner_id, project_id = workflow_repo
    run = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "branch-failure",
            "nodes": [
                {"node_id": "bad", "agent_type": "bad"},
                {"node_id": "blocked", "agent_type": "blocked", "depends_on": ["bad"]},
                {"node_id": "independent", "agent_type": "independent"},
            ],
        },
        input_data={},
        created_by=owner_id,
        project_id=project_id,
    )
    bad = repo.claim_workflow_node(worker_id="worker")
    assert bad is not None and bad["node_id"] == "bad"
    repo.fail_workflow_node(
        node_execution_id=bad["node_execution_id"],
        lease_token=bad["lease_token"],
        error="branch failure",
        worker_id="worker",
    )
    independent = repo.claim_workflow_node(worker_id="worker")
    assert independent is not None
    assert independent["node_id"] == "independent"
    assert repo.get_workflow_run(run["run_id"])["status"] == "running"
