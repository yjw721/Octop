from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import (
    WorkflowRunCreate,
    cancel_workflow_run,
    create_project_workflow_run,
    enqueue_report_section_generation,
    get_workflow_run_detail,
    list_project_workflow_runs,
    list_project_model_invocation_cost_summary,
    list_project_model_invocation_summary,
    retry_workflow_run,
)
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int) -> User:
    return User(
        id=user_id,
        username=f"workflow-api-user-{user_id}",
        role="user",
        display_name=None,
    )


@pytest.mark.asyncio
async def test_workflow_run_api_enforces_project_membership_and_creator_cancel(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "workflow-runtime-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="workflow-api-owner", password_hash="hash", role="user"
    )
    outsider_id = users.create(
        username="workflow-api-outsider", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Workflow API project",
        project_type="configurable",
    )
    project_id = str(project["project_id"])
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    body = WorkflowRunCreate(
        workflow_config={
            "workflow_id": "api-test",
            "nodes": [{"node_id": "node-a", "agent_type": "configured-agent"}],
        },
        input_data={"bundle": "bundle-1"},
        idempotency_key="api-idempotency-1",
    )
    try:
        with pytest.raises(HTTPException) as denied:
            await create_project_workflow_run(
                project_id, body, server=server, user=_user(outsider_id)
            )
        assert denied.value.status_code == 404

        created = await create_project_workflow_run(
            project_id, body, server=server, user=_user(owner_id)
        )
        run_id = created["run"]["run_id"]
        assert created["run"]["status"] == "queued"

        second_run = repo.create_workflow_run(
            workflow_config={
                "workflow_id": "api-test-second",
                "nodes": [{"node_id": "node-b", "agent_type": "configured-agent"}],
            },
            input_data={"bundle": "bundle-2"},
            created_by=owner_id,
            project_id=project_id,
        )
        listed_page_one = await list_project_workflow_runs(
            project_id, limit=1, offset=0, server=server, user=_user(owner_id)
        )
        listed_page_two = await list_project_workflow_runs(
            project_id, limit=1, offset=1, server=server, user=_user(owner_id)
        )
        assert len(listed_page_one["items"]) == 1
        assert listed_page_one["has_more"] is True
        assert listed_page_one["limit"] == 1
        assert listed_page_one["offset"] == 0
        assert len(listed_page_two["items"]) == 1
        assert listed_page_two["has_more"] is False
        assert {
            listed_page_one["items"][0]["run_id"],
            listed_page_two["items"][0]["run_id"],
        } == {run_id, second_run["run_id"]}
        summary = next(
            item for item in [*listed_page_one["items"], *listed_page_two["items"]]
            if item["run_id"] == run_id
        )
        assert summary["node_count"] == 1
        assert summary["pending_nodes"] == 1
        assert summary["succeeded_nodes"] == 0
        assert summary["latest_event_at"] is not None
        assert "input" not in summary
        assert "config" not in summary
        assert "nodes" not in summary
        assert "events" not in summary
        with pytest.raises(HTTPException) as invalid_limit:
            await list_project_workflow_runs(
                project_id, limit=101, server=server, user=_user(owner_id)
            )
        assert invalid_limit.value.status_code == 422
        with pytest.raises(HTTPException) as invalid_offset:
            await list_project_workflow_runs(
                project_id, offset=-1, server=server, user=_user(owner_id)
            )
        assert invalid_offset.value.status_code == 422

        detail = await get_workflow_run_detail(
            run_id, server=server, user=_user(owner_id)
        )
        assert detail["run"]["input"]["bundle"] == "bundle-1"

        with pytest.raises(HTTPException) as hidden:
            await get_workflow_run_detail(
                run_id, server=server, user=_user(outsider_id)
            )
        assert hidden.value.status_code == 404

        with pytest.raises(HTTPException) as cannot_cancel:
            await cancel_workflow_run(
                run_id, server=server, user=_user(outsider_id)
            )
        assert cannot_cancel.value.status_code == 404

        cancelled = await cancel_workflow_run(
            run_id, server=server, user=_user(owner_id)
        )
        assert cancelled["run"]["status"] == "cancelled"
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_async_chapter_generation_uses_server_owned_workflow_and_idempotency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import octop.api.routers.asset_review as api

    pool = SqlitePool(tmp_path / "async-chapter-generation.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="async-chapter-owner", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Async chapter project",
        project_type="configurable",
    )
    document = repo.create_document(
        project_id=str(project["project_id"]),
        filename="async-template.docx",
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        byte_size=100,
        sha256="b" * 64,
        storage_key="async/template.docx",
        created_by=owner_id,
        document_id="01ARZ3NDEKTSV4RRFFQ69G5FAY",
    )
    template = repo.create_report_template(
        project_id=str(project["project_id"]),
        source_document_id=document["document_id"],
        template_code="ASYNC-CHAPTER",
        name="Async chapter template",
        business_type="configurable",
        report_type="valuation_report",
        source_sha256=document["sha256"],
        structure={},
        variables=[],
        created_by=owner_id,
    )
    report = repo.create_report_draft(
        report_id="01ARZ3NDEKTSV4RRFFQ69G5FAZ",
        project_id=str(project["project_id"]),
        template_id=template["template_id"],
        template_version=template["version"],
        standard_package_id=None,
        subject_key=None,
        period_key=None,
        file_storage_key="async/report.docx",
        file_sha256="c" * 64,
        byte_size=100,
        facts_snapshot=[],
        generation_summary={},
        sections=[
            {
                "section_code": "S-INTRO",
                "section_name": "项目概况",
                "ordinal": 1,
                "generation_mode": "ai",
                "required_field_codes": [],
                "available_field_codes": [],
                "missing_field_codes": [],
                "content": "",
                "status": "drafted",
            }
        ],
        created_by=owner_id,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    monkeypatch.setattr(api, "_choose_chapter_model", lambda *_args: (object(), "local/test"))
    try:
        first = await enqueue_report_section_generation(
            str(report["report_id"]),
            "S-INTRO",
            api.ChapterGenerate(model_ref="local/test", allow_remote_model=False),
            idempotency_key="chapter-job-1",
            server=server,
            user=_user(owner_id),
        )
        second = await enqueue_report_section_generation(
            str(report["report_id"]),
            "S-INTRO",
            api.ChapterGenerate(model_ref="local/test", allow_remote_model=False),
            idempotency_key="chapter-job-1",
            server=server,
            user=_user(owner_id),
        )
        assert first["run"]["run_id"] == second["run"]["run_id"]
        assert first["run"]["status"] == "queued"
        assert first["run"]["config"]["nodes"][0]["agent_type"] == (
            api.DEFAULT_CHAPTER_GENERATION_AGENT_TYPE
        )
        assert first["run"]["config"]["nodes"][0]["recovery_policy"] == {
            "side_effect_class": "non_idempotent_write",
        }
        assert first["run"]["nodes"][0]["recovery_policy"] == {
            "side_effect_class": "non_idempotent_write",
            "idempotency_strategy": None,
            "idempotency_scope": None,
        }
        assert first["run"]["input"] == {
            "report_id": str(report["report_id"]),
            "section_code": "S-INTRO",
            "actor_user_id": owner_id,
            "model_ref": "local/test",
            "allow_remote_model": False,
        }
        assert len(first["run"]["nodes"]) == 1
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_manual_retry_is_authorized_audited_and_limited_to_single_node(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "workflow-manual-retry.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="manual-retry-owner", password_hash="hash", role="user"
    )
    outsider_id = users.create(
        username="manual-retry-outsider", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Manual retry project", project_type="configurable"
    )
    project_id = str(project["project_id"])
    server = SimpleNamespace(services=SimpleNamespace(db=pool))

    def fail_run(run_id: str) -> None:
        with pool.transaction() as conn:
            conn.execute(
                "UPDATE asset_review_workflow_nodes SET status = 'failed', attempts = 1, "
                "error_text = 'provider unavailable', finished_at = 100 "
                "WHERE run_id = ?",
                (run_id,),
            )
            conn.execute(
                "UPDATE asset_review_workflow_runs SET status = 'failed', finished_at = 100 "
                "WHERE run_id = ?",
                (run_id,),
            )

    try:
        single = repo.create_workflow_run(
            workflow_config={
                "workflow_id": "manual-retry-single",
                "nodes": [{"node_id": "only-node", "agent_type": "test-agent"}],
            },
            input_data={"safe": True}, created_by=owner_id, project_id=project_id,
        )
        fail_run(single["run_id"])

        with pytest.raises(HTTPException) as denied:
            await retry_workflow_run(
                single["run_id"], server=server, user=_user(outsider_id)
            )
        assert denied.value.status_code == 404

        retried = await retry_workflow_run(
            single["run_id"], server=server, user=_user(owner_id)
        )
        assert retried["run"]["status"] == "queued"
        node = retried["run"]["nodes"][0]
        assert node["status"] == "pending"
        assert node["attempts"] == 0
        assert node["error_text"] == ""
        assert node["output"] == {}
        assert any(
            event["event_type"] == "node_manual_retry_requested"
            and event["actor"] == str(owner_id)
            for event in retried["run"]["events"]
        )
        assert any(
            event["event_type"] == "workflow_manual_retry_requested"
            for event in retried["run"]["events"]
        )

        multi = repo.create_workflow_run(
            workflow_config={
                "workflow_id": "manual-retry-multi",
                "nodes": [
                    {"node_id": "first", "agent_type": "test-agent"},
                    {"node_id": "second", "agent_type": "test-agent", "depends_on": ["first"]},
                ],
            },
            input_data={}, created_by=owner_id, project_id=project_id,
        )
        fail_run(multi["run_id"])
        with pytest.raises(HTTPException) as unsupported:
            await retry_workflow_run(
                multi["run_id"], server=server, user=_user(owner_id)
            )
        assert unsupported.value.status_code == 409
        unchanged = repo.get_workflow_run(multi["run_id"])
        assert unchanged is not None
        assert unchanged["status"] == "failed"
        assert all(item["status"] == "failed" for item in unchanged["nodes"])
    finally:
        pool.close()



@pytest.mark.asyncio
async def test_cancelled_chapter_generation_records_ambiguous_provider_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import octop.api.routers.asset_review as api

    pool = SqlitePool(tmp_path / "cancelled-chapter-generation.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="cancelled-chapter-owner", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Cancelled chapter project",
        project_type="configurable",
    )
    project_id = str(project["project_id"])
    document = repo.create_document(
        project_id=project_id,
        filename="cancelled-template.docx",
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        byte_size=100,
        sha256="d" * 64,
        storage_key="cancelled/template.docx",
        created_by=owner_id,
        document_id="01ARZ3NDEKTSV4RRFFQ69G5FB0",
    )
    template = repo.create_report_template(
        project_id=project_id,
        source_document_id=document["document_id"],
        template_code="CANCELLED-CHAPTER",
        name="Cancelled chapter template",
        business_type="configurable",
        report_type="valuation_report",
        source_sha256=document["sha256"],
        structure={},
        variables=[],
        created_by=owner_id,
    )
    report = repo.create_report_draft(
        report_id="01ARZ3NDEKTSV4RRFFQ69G5FB1",
        project_id=project_id,
        template_id=template["template_id"],
        template_version=template["version"],
        standard_package_id=None,
        subject_key=None,
        period_key=None,
        file_storage_key="cancelled/report.docx",
        file_sha256="e" * 64,
        byte_size=100,
        facts_snapshot=[],
        generation_summary={},
        sections=[
            {
                "section_code": "S-CANCEL",
                "section_name": "取消测试章节",
                "ordinal": 1,
                "generation_mode": "ai",
                "required_field_codes": [],
                "available_field_codes": [],
                "missing_field_codes": [],
                "content": "",
                "status": "drafted",
            }
        ],
        created_by=owner_id,
    )
    entered_provider = asyncio.Event()

    class _BlockingModel:
        async def ainvoke(self, _messages):
            entered_provider.set()
            await asyncio.Event().wait()

    monkeypatch.setattr(
        api, "_choose_chapter_model", lambda *_args: (_BlockingModel(), "local/test")
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    try:
        task = asyncio.create_task(
            api.generate_report_section(
                str(report["report_id"]),
                "S-CANCEL",
                api.ChapterGenerate(model_ref="local/test", allow_remote_model=False),
                server=server,
                user=_user(owner_id),
            )
        )
        await asyncio.wait_for(entered_provider.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        invocations = repo.list_model_invocations(project_id=project_id)
        assert len(invocations) == 1
        assert invocations[0]["status"] == "timed_out"
        assert invocations[0]["error_category"] == "cancelled_outcome_unknown"
        assert invocations[0]["workflow_run_id"] is None
        assert invocations[0]["node_execution_id"] is None
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_model_invocation_summary_api_enforces_project_scope(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "model-invocation-summary-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="model-summary-owner", password_hash="hash", role="user"
    )
    outsider_id = users.create(
        username="model-summary-outsider", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Model summary API project",
        project_type="configurable",
    )
    project_id = str(project["project_id"])
    repo.record_model_invocation(
        project_id=project_id, report_id=None, actor_user_id=owner_id,
        model_ref="configured-local/model", operation="chapter_generation",
        status="succeeded", latency_ms=125, input_tokens=4, output_tokens=6,
        total_tokens=10,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    try:
        result = await list_project_model_invocation_summary(
            project_id, server=server, user=_user(owner_id)
        )
        assert result["summary"]["invocation_count"] == 1
        assert result["summary"]["total_tokens"] == 10
        assert result["summary"]["by_model"][0]["model_ref"] == "configured-local/model"
        with pytest.raises(HTTPException) as denied:
            await list_project_model_invocation_summary(
                project_id, server=server, user=_user(outsider_id)
            )
        assert denied.value.status_code == 404
        with pytest.raises(HTTPException) as invalid:
            await list_project_model_invocation_summary(
                project_id, created_after=200, created_before=100,
                server=server, user=_user(owner_id),
            )
        assert invalid.value.status_code == 422
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_model_invocation_cost_summary_api_is_project_scoped_and_currency_safe(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "model-invocation-cost-summary-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="model-cost-owner", password_hash="hash", role="user"
    )
    outsider_id = users.create(
        username="model-cost-outsider", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Model cost API project", project_type="configurable"
    )
    project_id = str(project["project_id"])
    for currency, price, version in (("USD", "0.00400000", "usd-v1"), ("EUR", "0.00600000", "eur-v1")):
        repo.record_model_invocation(
            project_id=project_id, report_id=None, actor_user_id=owner_id,
            model_ref="configured/model", operation="chapter_generation",
            status="succeeded", latency_ms=50, input_tokens=10, output_tokens=20,
            total_tokens=30, pricing_version=version, pricing_currency=currency,
            pricing_snapshot={"input_per_million": "1", "output_per_million": "2"},
            pricing_effective_at=100, input_cost="0.00001000",
            output_cost="0.00004000", cached_input_cost="0.00000000",
            total_cost=price, pricing_status="estimated",
        )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    try:
        result = await list_project_model_invocation_cost_summary(
            project_id, server=server, user=_user(owner_id)
        )
        currencies = {
            item["currency"]: item["total_cost"]
            for item in result["summary"]["estimated_by_currency"]
        }
        assert currencies == {"USD": "0.00400000", "EUR": "0.00600000"}
        assert len(currencies) == 2
        with pytest.raises(HTTPException) as denied:
            await list_project_model_invocation_cost_summary(
                project_id, server=server, user=_user(outsider_id)
            )
        assert denied.value.status_code == 404
    finally:
        pool.close()
