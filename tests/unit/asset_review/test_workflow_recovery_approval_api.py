from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import (
    WorkflowRecoveryApprovalDecision,
    WorkflowRecoveryApprovalRequest,
    decide_workflow_recovery_approval,
    list_workflow_recovery_approvals,
    request_workflow_recovery_approval,
)
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int, role: str = "user") -> User:
    return User(
        id=user_id,
        username=f"recovery-approval-{user_id}",
        role=role,
        display_name=None,
    )


@pytest.mark.asyncio
async def test_recovery_approval_requires_independent_reviewer_and_never_replays(
    tmp_path: Path,
) -> None:
    pool = SqlitePool(tmp_path / "workflow-recovery-approval-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="recovery-approval-owner", password_hash="hash", role="user"
    )
    reviewer_id = users.create(
        username="recovery-approval-reviewer", password_hash="hash", role="user"
    )
    outsider_id = users.create(
        username="recovery-approval-outsider", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Recovery approval project",
        project_type="configurable",
    )
    project_id = str(project["project_id"])
    repo.add_project_member(
        project_id=project_id,
        user_id=reviewer_id,
        role="independent_reviewer",
        added_by=owner_id,
    )
    run = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "recovery-approval-api",
            "nodes": [
                {"node_id": "extract", "agent_type": "extract"},
                {
                    "node_id": "write",
                    "agent_type": "write",
                    "depends_on": ["extract"],
                },
            ],
        },
        input_data={"sensitive": "not part of approval response"},
        created_by=owner_id,
        project_id=project_id,
    )
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_workflow_nodes SET status = 'failed', attempts = 1 "
            "WHERE run_id = ? AND node_id = 'write'",
            (run["run_id"],),
        )
        conn.execute(
            "UPDATE asset_review_workflow_runs SET status = 'failed' WHERE run_id = ?",
            (run["run_id"],),
        )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    try:
        with pytest.raises(HTTPException) as member_denied:
            await request_workflow_recovery_approval(
                run["run_id"],
                WorkflowRecoveryApprovalRequest(rationale="需要人工核查上游影响"),
                server=server,
                user=_user(reviewer_id),
            )
        assert member_denied.value.status_code == 404

        with pytest.raises(HTTPException) as outsider_denied:
            await request_workflow_recovery_approval(
                run["run_id"],
                WorkflowRecoveryApprovalRequest(rationale="越权请求"),
                server=server,
                user=_user(outsider_id),
            )
        assert outsider_denied.value.status_code == 404

        requested = await request_workflow_recovery_approval(
            run["run_id"],
            WorkflowRecoveryApprovalRequest(rationale="确认下游是否存在外部写入"),
            server=server,
            user=_user(owner_id),
        )
        approval = requested["approval"]
        approval_id = approval["approval_id"]
        assert approval["status"] == "pending"
        assert approval["analysis"]["automatic_replay_permitted"] is False
        assert requested["replay_enqueued"] is False
        assert len(approval["events"]) == 1
        assert approval["events"][0]["event_type"] == "requested"

        owner_view = await list_workflow_recovery_approvals(
            run["run_id"], server=server, user=_user(owner_id)
        )
        reviewer_view = await list_workflow_recovery_approvals(
            run["run_id"], server=server, user=_user(reviewer_id)
        )
        assert owner_view["can_request"] is True
        assert owner_view["items"][0]["can_decide"] is False
        assert reviewer_view["can_request"] is False
        assert reviewer_view["items"][0]["can_decide"] is True

        with pytest.raises(HTTPException) as duplicate:
            await request_workflow_recovery_approval(
                run["run_id"],
                WorkflowRecoveryApprovalRequest(rationale="重复请求"),
                server=server,
                user=_user(owner_id),
            )
        assert duplicate.value.status_code == 409

        with pytest.raises(HTTPException) as self_decision:
            await decide_workflow_recovery_approval(
                approval_id,
                WorkflowRecoveryApprovalDecision(decision="approved"),
                server=server,
                user=_user(owner_id),
            )
        assert self_decision.value.status_code == 404

        with pytest.raises(HTTPException) as outsider_decision:
            await decide_workflow_recovery_approval(
                approval_id,
                WorkflowRecoveryApprovalDecision(decision="approved"),
                server=server,
                user=_user(outsider_id),
            )
        assert outsider_decision.value.status_code == 404

        decided = await decide_workflow_recovery_approval(
            approval_id,
            WorkflowRecoveryApprovalDecision(
                decision="approved",
                comment="已检查节点历史；本次仅记录审批结论，不授权系统重放。",
            ),
            server=server,
            user=_user(reviewer_id),
        )
        assert decided["approval"]["status"] == "approved"
        assert decided["approval"]["decided_by"] == reviewer_id
        assert [event["event_type"] for event in decided["approval"]["events"]] == [
            "requested",
            "approved",
        ]
        assert decided["replay_enqueued"] is False

        persisted = repo.get_workflow_run(run["run_id"])
        assert persisted is not None
        assert persisted["status"] == "failed"
        assert next(node for node in persisted["nodes"] if node["node_id"] == "write")[
            "status"
        ] == "failed"
        assert not any(
            event["event_type"] in {
                "workflow_manual_retry_requested",
                "node_manual_retry_requested",
            }
            for event in persisted["events"]
        )
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_rejected_recovery_approval_requires_comment(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "workflow-recovery-reject.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="recovery-reject-owner", password_hash="hash", role="user"
    )
    reviewer_id = users.create(
        username="recovery-reject-reviewer", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Reject project", project_type="configurable"
    )
    repo.add_project_member(
        project_id=str(project["project_id"]),
        user_id=reviewer_id,
        role="professional_reviewer",
        added_by=owner_id,
    )
    run = repo.create_workflow_run(
        workflow_config={
            "workflow_id": "recovery-reject",
            "nodes": [{"node_id": "node", "agent_type": "agent"}],
        },
        input_data={},
        created_by=owner_id,
        project_id=str(project["project_id"]),
    )
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_workflow_nodes SET status = 'failed' WHERE run_id = ?",
            (run["run_id"],),
        )
        conn.execute(
            "UPDATE asset_review_workflow_runs SET status = 'failed' WHERE run_id = ?",
            (run["run_id"],),
        )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    try:
        requested = await request_workflow_recovery_approval(
            run["run_id"],
            WorkflowRecoveryApprovalRequest(rationale="需要独立复核"),
            server=server,
            user=_user(owner_id),
        )
        approval_id = requested["approval"]["approval_id"]
        with pytest.raises(HTTPException) as missing_comment:
            await decide_workflow_recovery_approval(
                approval_id,
                WorkflowRecoveryApprovalDecision(decision="rejected"),
                server=server,
                user=_user(reviewer_id),
            )
        assert missing_comment.value.status_code == 409
        rejected = await decide_workflow_recovery_approval(
            approval_id,
            WorkflowRecoveryApprovalDecision(
                decision="rejected", comment="存在尚未识别的外部副作用风险"
            ),
            server=server,
            user=_user(reviewer_id),
        )
        assert rejected["approval"]["status"] == "rejected"
        assert rejected["approval"]["decision_comment"] == "存在尚未识别的外部副作用风险"
        assert rejected["replay_enqueued"] is False
    finally:
        pool.close()
