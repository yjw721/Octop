

@pytest.mark.asyncio
async def test_recovery_approval_rejects_stale_analysis_snapshot(tmp_path: Path) -> None:
    pool = SqlitePool(tmp_path / "workflow-recovery-stale.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="recovery-stale-owner", password_hash="hash", role="user"
    )
    reviewer_id = users.create(
        username="recovery-stale-reviewer", password_hash="hash", role="user"
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id, name="Stale analysis project", project_type="configurable"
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
            "workflow_id": "stale-analysis",
            "nodes": [
                {"node_id": "failed", "agent_type": "agent"},
                {
                    "node_id": "downstream",
                    "agent_type": "agent",
                    "depends_on": ["failed"],
                },
            ],
        },
        input_data={},
        created_by=owner_id,
        project_id=project_id,
    )
    with pool.transaction() as conn:
        conn.execute(
            "UPDATE asset_review_workflow_nodes SET status = 'failed', attempts = 1 "
            "WHERE run_id = ? AND node_id = 'failed'",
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
            WorkflowRecoveryApprovalRequest(rationale="提交审批时的分析快照"),
            server=server,
            user=_user(owner_id),
        )
        with pool.transaction() as conn:
            conn.execute(
                "UPDATE asset_review_workflow_nodes SET status = 'succeeded' "
                "WHERE run_id = ? AND node_id = 'downstream'",
                (run["run_id"],),
            )
        with pytest.raises(HTTPException) as stale:
            await decide_workflow_recovery_approval(
                requested["approval"]["approval_id"],
                WorkflowRecoveryApprovalDecision(
                    decision="approved", comment="审批人尝试使用过期分析"
                ),
                server=server,
                user=_user(reviewer_id),
            )
        assert stale.value.status_code == 409
        unchanged = repo.get_workflow_recovery_approval(
            requested["approval"]["approval_id"]
        )
        assert unchanged is not None
        assert unchanged["status"] == "pending"
    finally:
        pool.close()
