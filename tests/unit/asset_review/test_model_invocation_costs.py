from __future__ import annotations

from pathlib import Path

from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo


def test_model_cost_summary_attributes_estimates_to_workflow_and_operation(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "model-invocation-costs.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(username="cost-summary-owner", password_hash="hash", role="user")
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Cost attribution project",
        project_type="configurable",
    )
    project_id = str(project["project_id"])
    workflow = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "cost-attribution-test",
            "nodes": [{"node_id": "chapter", "agent_type": "test.chapter"}],
        },
        input_data={},
        created_by=owner_id,
        project_id=project_id,
    )
    workflow_run_id = str(workflow["run_id"])
    node_execution_id = str(workflow["nodes"][0]["node_execution_id"])
    pricing_snapshot = {"model_ref": "local/model", "pricing_version": "v1"}

    repo.record_model_invocation(
        project_id=project_id,
        report_id=None,
        workflow_run_id=workflow_run_id,
        node_execution_id=node_execution_id,
        actor_user_id=owner_id,
        model_ref="local/model",
        operation="chapter_generation",
        status="succeeded",
        latency_ms=100,
        input_tokens=100,
        output_tokens=50,
        total_tokens=150,
        pricing_version="v1",
        pricing_currency="USD",
        pricing_snapshot=pricing_snapshot,
        input_cost="0.00010000",
        output_cost="0.00020000",
        cached_input_cost="0.00000000",
        total_cost="0.00030000",
        pricing_status="estimated",
        created_at=100,
        finished_at=101,
    )
    repo.record_model_invocation(
        project_id=project_id,
        report_id=None,
        actor_user_id=owner_id,
        model_ref="local/model",
        operation="manual_validation",
        status="succeeded",
        latency_ms=80,
        input_tokens=20,
        output_tokens=10,
        total_tokens=30,
        pricing_version="v1",
        pricing_currency="USD",
        pricing_snapshot=pricing_snapshot,
        input_cost="0.00005000",
        output_cost="0.00005000",
        cached_input_cost="0.00000000",
        total_cost="0.00010000",
        pricing_status="estimated",
        created_at=110,
        finished_at=111,
    )
    repo.record_model_invocation(
        project_id=project_id,
        report_id=None,
        actor_user_id=owner_id,
        model_ref="unpriced/model",
        operation="chapter_generation",
        status="succeeded",
        latency_ms=50,
        input_tokens=None,
        output_tokens=None,
        pricing_status="usage_incomplete",
        created_at=120,
        finished_at=121,
    )

    summary = repo.summarize_model_invocation_costs(project_id=project_id)

    assert summary["estimated_by_currency"] == [{
        "currency": "USD",
        "invocation_count": 2,
        "total_cost": "0.00040000",
    }]
    workflow_groups = summary["estimated_by_workflow_run_and_operation"]
    assert sorted(workflow_groups, key=lambda item: item["operation"]) == [{
        "currency": "USD",
        "workflow_run_id": workflow_run_id,
        "operation": "chapter_generation",
        "invocation_count": 1,
        "total_cost": "0.00030000",
    }, {
        "currency": "USD",
        "workflow_run_id": None,
        "operation": "manual_validation",
        "invocation_count": 1,
        "total_cost": "0.00010000",
    }]
    assert sorted(summary["estimated_by_agent_node"], key=lambda item: item["operation"]) == [
        {
            "currency": "USD",
            "workflow_run_id": workflow_run_id,
            "node_execution_id": node_execution_id,
            "node_id": "chapter",
            "agent_type": "test.chapter",
            "model_ref": "local/model",
            "pricing_version": "v1",
            "operation": "chapter_generation",
            "invocation_count": 1,
            "total_cost": "0.00030000",
        },
        {
            "currency": "USD",
            "workflow_run_id": None,
            "node_execution_id": None,
            "node_id": None,
            "agent_type": None,
            "model_ref": "local/model",
            "pricing_version": "v1",
            "operation": "manual_validation",
            "invocation_count": 1,
            "total_cost": "0.00010000",
        },
    ]
    assert sorted(summary["estimated_by_operation"], key=lambda item: item["operation"]) == [
        {
            "currency": "USD",
            "operation": "chapter_generation",
            "invocation_count": 1,
            "total_cost": "0.00030000",
        },
        {
            "currency": "USD",
            "operation": "manual_validation",
            "invocation_count": 1,
            "total_cost": "0.00010000",
        },
    ]
    assert summary["pricing_status_counts"]["usage_incomplete"] == 1
    pool.close()


def test_model_invocation_details_filter_and_paginate_without_prompt_content(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "model-invocation-details.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="invocation-details-owner", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Invocation detail project",
        project_type="configurable",
    )
    project_id = str(project["project_id"])
    workflow = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "invocation-detail-workflow",
            "nodes": [{"node_id": "writer", "agent_type": "test.writer"}],
        },
        input_data={},
        created_by=owner_id,
        project_id=project_id,
    )
    workflow_run_id = str(workflow["run_id"])
    node_execution_id = str(workflow["nodes"][0]["node_execution_id"])
    first = repo.record_model_invocation(
        project_id=project_id,
        report_id=None,
        workflow_run_id=workflow_run_id,
        node_execution_id=node_execution_id,
        actor_user_id=owner_id,
        model_ref="local/model-a",
        operation="chapter_generation",
        provider_request_id="provider-request-unique",
        status="succeeded",
        latency_ms=100,
        input_tokens=10,
        output_tokens=5,
        total_tokens=15,
        pricing_version="price-v1",
        pricing_currency="USD",
        pricing_snapshot={"version": "price-v1"},
        input_cost="0.01",
        output_cost="0.02",
        cached_input_cost="0",
        total_cost="0.03",
        pricing_status="estimated",
        created_at=100,
        finished_at=101,
    )
    repo.record_model_invocation(
        project_id=project_id,
        report_id=None,
        actor_user_id=owner_id,
        model_ref="remote/model-b",
        operation="validation",
        status="failed",
        latency_ms=200,
        pricing_status="pricing_unavailable",
        created_at=110,
        finished_at=111,
    )
    result = repo.list_model_invocation_details(
        project_id=project_id,
        workflow_run_id=workflow_run_id,
        node_execution_id=node_execution_id,
        status="succeeded",
        pricing_status="estimated",
        model_ref="local/model-a",
        created_after=90,
        created_before=105,
        limit=1,
        offset=0,
    )
    assert result["total"] == 1
    assert result["limit"] == 1
    assert result["offset"] == 0
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["invocation_id"] == first["invocation_id"]
    assert item["provider_request_id"] == "provider-request-unique"
    assert item["workflow_run_id"] == workflow_run_id
    assert item["node_execution_id"] == node_execution_id
    assert item["pricing_snapshot"] == {"version": "price-v1"}
    assert item["total_cost"] == "0.03"
    assert "prompt" not in item
    assert "response" not in item

    page = repo.list_model_invocation_details(
        project_id=project_id, limit=1, offset=1
    )
    assert page["total"] == 2
    assert len(page["items"]) == 1
    pool.close()
