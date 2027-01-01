"""API tests for report submission, independent review and issue rectification."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from docx import Document
from fastapi import HTTPException

from octop.api.routers.asset_review import (
    ReportFinalize,
    ReportIssueCreate,
    ReportIssueUpdate,
    ReportReview,
    ReportReviewerReassignment,
    ReportSubmit,
    TemplateRenderTest,
    create_report_issue,
    download_report_template_preview,
    finalize_project_report,
    get_chapter_draft_provenance,
    get_project_report,
    list_assigned_report_review_inbox,
    review_report_submission,
    reassign_report_independent_reviewer,
    submit_report_for_review,
    update_report_issue,
)
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int) -> User:
    return User(
        id=user_id,
        username=f"workflow-user-{user_id}",
        role="user",
        display_name=None,
    )


def _report_context(tmp_path: Path):
    pool = SqlitePool(tmp_path / "report-workflow-api.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="report-workflow-owner",
        password_hash="hash",
        role="user",
    )
    reviewer_id = users.create(
        username="report-workflow-reviewer",
        password_hash="hash",
        role="user",
    )
    outsider_id = users.create(
        username="report-workflow-outsider",
        password_hash="hash",
        role="user",
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Workflow API project",
        project_type="goodwill_impairment",
    )
    repo.add_project_member(
        project_id=str(project["project_id"]),
        user_id=reviewer_id,
        role="independent_reviewer",
        added_by=owner_id,
    )
    document = repo.create_document(
        project_id=project["project_id"],
        filename="workflow-template.docx",
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        byte_size=100,
        sha256="f" * 64,
        storage_key="workflow/template.docx",
        created_by=owner_id,
        document_id="01ARZ3NDEKTSV4RRFFQ69G5FAY",
    )
    template = repo.create_report_template(
        project_id=project["project_id"],
        source_document_id=document["document_id"],
        template_code="WORKFLOW-API",
        name="Workflow API template",
        business_type="goodwill_impairment",
        report_type="valuation_report",
        source_sha256=document["sha256"],
        structure={},
        variables=[],
        created_by=owner_id,
    )
    report = repo.create_report_draft(
        report_id="01ARZ3NDEKTSV4RRFFQ69G5FAZ",
        project_id=project["project_id"],
        template_id=template["template_id"],
        template_version=template["version"],
        standard_package_id=None,
        subject_key=None,
        period_key=None,
        file_storage_key="workflow/report.docx",
        file_sha256="a" * 64,
        byte_size=128,
        facts_snapshot=[],
        generation_summary={"report_state": "draft"},
        sections=[
            {
                "section_code": "C1",
                "section_name": "基本事项",
                "ordinal": 1,
                "generation_mode": "manual",
                "required_field_codes": [],
                "available_field_codes": [],
                "missing_field_codes": [],
                "content": "已完成人工审核",
                "status": "reviewed",
            }
        ],
        created_by=owner_id,
        currency="CNY",
        consolidation_scope="合并口径",
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    return pool, server, repo, report, owner_id, reviewer_id, outsider_id


@pytest.mark.asyncio
async def test_report_workflow_api_enforces_reviewer_and_owner_boundaries(
    tmp_path: Path,
) -> None:
    pool, server, repo, report, owner_id, reviewer_id, outsider_id = _report_context(tmp_path)
    report_id = report["report_id"]
    try:
        assert report["currency"] == "CNY"
        assert report["consolidation_scope"] == "合并口径"
        submitted = await submit_report_for_review(
            report_id,
            ReportSubmit(reviewer_user_id=reviewer_id, comment="申请独立审核"),
            server=server,
            user=_user(owner_id),
        )
        assert submitted["report"]["workflow_status"] == "submitted"
        with pytest.raises(ValueError, match="active report assignments"):
            repo.remove_project_member(
                project_id=str(report["project_id"]),
                user_id=reviewer_id,
                removed_by=owner_id,
            )
        with pytest.raises(ValueError, match="active report assignments"):
            repo.update_project_member_role(
                project_id=str(report["project_id"]),
                user_id=reviewer_id,
                role="viewer",
                changed_by=owner_id,
            )
        replacement_reviewer_id = UserRepo(pool).create(
            username="report-workflow-replacement-reviewer",
            password_hash="hash",
            role="user",
        )
        repo.add_project_member(
            project_id=str(report["project_id"]),
            user_id=replacement_reviewer_id,
            role="independent_reviewer",
            added_by=owner_id,
        )
        with pytest.raises(HTTPException) as outsider_handover:
            await reassign_report_independent_reviewer(
                report_id,
                ReportReviewerReassignment(
                    reviewer_user_id=replacement_reviewer_id, comment="转交测试"
                ),
                server=server,
                user=_user(outsider_id),
            )
        assert outsider_handover.value.status_code == 404
        handover = await reassign_report_independent_reviewer(
            report_id,
            ReportReviewerReassignment(
                reviewer_user_id=replacement_reviewer_id,
                comment="原审核人休假，转交其他独立审核人。",
            ),
            server=server,
            user=_user(owner_id),
        )
        assert handover["report"]["reviewer_user_id"] == replacement_reviewer_id
        assert any(event["event_type"] == "reviewer_reassigned" for event in handover["events"])
        with pytest.raises(HTTPException) as same_reviewer:
            await reassign_report_independent_reviewer(
                report_id,
                ReportReviewerReassignment(
                    reviewer_user_id=replacement_reviewer_id, comment="重复转交"
                ),
                server=server,
                user=_user(owner_id),
            )
        assert same_reviewer.value.status_code == 409
        old_inbox = await list_assigned_report_review_inbox(
            server=server, user=_user(reviewer_id)
        )
        assert old_inbox["items"] == []
        inbox = await list_assigned_report_review_inbox(
            server=server, user=_user(replacement_reviewer_id)
        )
        assert [item["report_id"] for item in inbox["items"]] == [report_id]
        with pytest.raises(HTTPException) as former_reviewer_error:
            await review_report_submission(
                report_id,
                ReportReview(decision="approve"),
                server=server,
                user=_user(reviewer_id),
            )
        assert former_reviewer_error.value.status_code == 409

        reviewer_view = await get_project_report(
            report_id,
            server=server,
            user=_user(reviewer_id),
        )
        assert reviewer_view["report"]["reviewer_user_id"] == replacement_reviewer_id

        with pytest.raises(HTTPException) as outsider_error:
            await get_project_report(report_id, server=server, user=_user(outsider_id))
        assert outsider_error.value.status_code == 404

        with pytest.raises(HTTPException) as owner_review_error:
            await review_report_submission(
                report_id,
                ReportReview(decision="approve"),
                server=server,
                user=_user(owner_id),
            )
        assert owner_review_error.value.status_code == 409

        approved = await review_report_submission(
            report_id,
            ReportReview(decision="approve", comment="独立审核通过"),
            server=server,
            user=_user(replacement_reviewer_id),
        )
        assert approved["report"]["workflow_status"] == "approved"
        empty_inbox = await list_assigned_report_review_inbox(
            server=server, user=_user(replacement_reviewer_id)
        )
        assert empty_inbox["items"] == []

        finalized = await finalize_project_report(
            report_id,
            ReportFinalize(comment="批准定稿"),
            server=server,
            user=_user(owner_id),
        )
        assert finalized["report"]["workflow_status"] == "finalized"
        assert finalized["report"]["status"] == "finalized"
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_report_issue_api_requires_response_and_resolution_comment(
    tmp_path: Path,
) -> None:
    pool, server, repo, report, owner_id, reviewer_id, _ = _report_context(tmp_path)
    report_id = report["report_id"]
    try:
        await submit_report_for_review(
            report_id,
            ReportSubmit(reviewer_user_id=reviewer_id),
            server=server,
            user=_user(owner_id),
        )
        created = await create_report_issue(
            report_id,
            ReportIssueCreate(
                title="补充权属证明",
                description="请补充被评估资产权属资料。",
                severity="critical",
                section_code="C1",
            ),
            server=server,
            user=_user(reviewer_id),
        )
        issue_id = created["issue"]["issue_id"]
        preparer_id = UserRepo(pool).create(
            username="report-workflow-preparer",
            password_hash="hash",
            role="user",
        )
        repo.add_project_member(
            project_id=str(report["project_id"]),
            user_id=preparer_id,
            role="preparer",
            added_by=owner_id,
        )

        with pytest.raises(HTTPException) as reviewer_response_error:
            await update_report_issue(
                issue_id,
                ReportIssueUpdate(
                    decision="respond",
                    response_text="审核人不能代替编写人答复。",
                ),
                server=server,
                user=_user(reviewer_id),
            )
        assert reviewer_response_error.value.status_code == 409

        with pytest.raises(HTTPException) as response_error:
            await update_report_issue(
                issue_id,
                ReportIssueUpdate(decision="respond"),
                server=server,
                user=_user(owner_id),
            )
        assert response_error.value.status_code == 409

        with pytest.raises(HTTPException) as outsider_response_error:
            await update_report_issue(
                issue_id,
                ReportIssueUpdate(
                    decision="respond",
                    response_text="无权限的答复。",
                ),
                server=server,
                user=_user(outsider_id),
            )
        assert outsider_response_error.value.status_code == 409

        repo.update_project_member_role(
            project_id=str(report["project_id"]),
            user_id=preparer_id,
            role="viewer",
            changed_by=owner_id,
        )
        with pytest.raises(HTTPException) as revoked_preparer_error:
            await update_report_issue(
                issue_id,
                ReportIssueUpdate(
                    decision="respond",
                    response_text="已失去编写权限的用户不能答复。",
                ),
                server=server,
                user=_user(preparer_id),
            )
        assert revoked_preparer_error.value.status_code == 409
        repo.update_project_member_role(
            project_id=str(report["project_id"]),
            user_id=preparer_id,
            role="preparer",
            changed_by=owner_id,
        )

        responded = await update_report_issue(
            issue_id,
            ReportIssueUpdate(
                decision="respond",
                response_text="项目编写人员已补充权属证明材料。",
            ),
            server=server,
            user=_user(preparer_id),
        )
        assert responded["issue"]["status"] == "responded"

        with pytest.raises(HTTPException) as premature_resolution_error:
            await update_report_issue(
                issue_id,
                ReportIssueUpdate(
                    decision="resolve",
                    comment="不应在待审核状态完成问题复核。",
                ),
                server=server,
                user=_user(reviewer_id),
            )
        assert premature_resolution_error.value.status_code == 409

        requested_changes = await review_report_submission(
            report_id,
            ReportReview(
                decision="request_changes",
                comment="请补充权属证明材料后重新报送。",
            ),
            server=server,
            user=_user(reviewer_id),
        )
        assert requested_changes["report"]["workflow_status"] == "rectification"

        with pytest.raises(HTTPException) as owner_resolution_error:
            await update_report_issue(
                issue_id,
                ReportIssueUpdate(
                    decision="resolve",
                    comment="编写人不能代替独立审核人确认。",
                ),
                server=server,
                user=_user(owner_id),
            )
        assert owner_resolution_error.value.status_code == 409

        with pytest.raises(HTTPException) as resolution_error:
            await update_report_issue(
                issue_id,
                ReportIssueUpdate(decision="resolve"),
                server=server,
                user=_user(reviewer_id),
            )
        assert resolution_error.value.status_code == 409

        resolved = await update_report_issue(
            issue_id,
            ReportIssueUpdate(
                decision="resolve",
                comment="复核材料后确认问题解决。",
            ),
            server=server,
            user=_user(reviewer_id),
        )
        assert resolved["issue"]["status"] == "resolved"
        assert len(repo.list_report_issue_events(issue_id)) == 3
        resubmitted = await submit_report_for_review(
            report_id,
            ReportSubmit(
                reviewer_user_id=reviewer_id,
                comment="整改已完成，申请重新审核。",
            ),
            server=server,
            user=_user(owner_id),
        )
        assert resubmitted["report"]["workflow_status"] == "submitted"
        assert resubmitted["report"]["reviewer_user_id"] == reviewer_id
    finally:
        pool.close()

@pytest.mark.asyncio
async def test_chapter_repository_enforces_preparer_and_professional_reviewer_roles(
    tmp_path: Path,
) -> None:
    pool, _server, repo, report, owner_id, _reviewer_id, outsider_id = _report_context(tmp_path)
    try:
        draft = repo.create_chapter_draft(
            report_id=str(report["report_id"]),
            section_code="C1",
            content_markdown="待审核章节内容。",
            citations=[],
            missing_data=[],
            warnings=[],
            model_ref="local/test",
            prompt_version="test",
            input_snapshot={},
            created_by=owner_id,
        )
        with pytest.raises(ValueError, match="only project owners or preparers"):
            repo.create_chapter_draft(
                report_id=str(report["report_id"]),
                section_code="C1",
                content_markdown="越权写入。",
                citations=[],
                missing_data=[],
                warnings=[],
                model_ref="local/test",
                prompt_version="test",
                input_snapshot={},
                created_by=outsider_id,
            )
        with pytest.raises(ValueError, match="only project owners or professional reviewers"):
            repo.review_chapter_draft(
                draft_id=str(draft["draft_id"]),
                decision="accepted",
                comment="越权审核。",
                reviewed_by=outsider_id,
            )
    finally:
        pool.close()

@pytest.mark.asyncio
async def test_accepted_chapter_can_be_revised_as_a_new_version_during_rectification(
    tmp_path: Path,
) -> None:
    pool, server, repo, report, owner_id, reviewer_id, _outsider_id = _report_context(tmp_path)
    try:
        original = repo.create_chapter_draft(
            report_id=str(report["report_id"]),
            section_code="C1",
            content_markdown="初稿章节内容。",
            citations=[],
            missing_data=[],
            warnings=[],
            model_ref="local/test",
            prompt_version="test",
            input_snapshot={},
            created_by=owner_id,
        )
        accepted = repo.review_chapter_draft(
            draft_id=str(original["draft_id"]),
            decision="accepted",
            comment="初稿专业审核通过。",
            reviewed_by=owner_id,
        )
        assert accepted is not None and accepted["status"] == "accepted"
        await submit_report_for_review(
            str(report["report_id"]),
            ReportSubmit(reviewer_user_id=reviewer_id),
            server=server,
            user=_user(owner_id),
        )
        await review_report_submission(
            str(report["report_id"]),
            ReportReview(
                decision="request_changes",
                comment="章节需补充关键评估依据。",
            ),
            server=server,
            user=_user(reviewer_id),
        )
        revised = repo.create_chapter_draft(
            report_id=str(report["report_id"]),
            section_code="C1",
            content_markdown="整改后的章节内容，补充评估依据。",
            citations=[],
            missing_data=[],
            warnings=[],
            model_ref="human/revision",
            prompt_version="test",
            input_snapshot={
                "revision_of": original["draft_id"],
                "revision_reason": "补充关键评估依据",
            },
            created_by=owner_id,
        )
        assert revised["version"] == 2
        assert repo.get_chapter_draft(str(original["draft_id"]))["status"] == "accepted"
        assert repo.get_report(str(report["report_id"]))["sections"][0]["status"] == "drafted"
        revised_accepted = repo.review_chapter_draft(
            draft_id=str(revised["draft_id"]),
            decision="accepted",
            comment="整改章节复核通过。",
            reviewed_by=owner_id,
        )
        assert revised_accepted is not None and revised_accepted["status"] == "accepted"
        assert (
            repo.get_report(str(report["report_id"]))["sections"][0]["status"]
            == "reviewed"
        )
    finally:
        pool.close()

@pytest.mark.asyncio
async def test_chapter_provenance_api_returns_only_project_member_evidence(
    tmp_path: Path,
) -> None:
    pool, server, repo, report, owner_id, _reviewer_id, outsider_id = _report_context(tmp_path)
    try:
        manifest = {
            "schema_version": 1,
            "fact_count": 1,
            "facts": [
                {
                    "fact_version_id": "FACT-V1",
                    "field_code": "SUBJECT_NAME",
                    "value": "测试资产组",
                    "source_document_id": "DOC-1",
                    "source_locator": {"page": 3},
                }
            ],
            "sha256": "evidence-hash",
        }
        draft = repo.create_chapter_draft(
            report_id=str(report["report_id"]),
            section_code="C1",
            content_markdown="评估对象为测试资产组。",
            citations=[{"fact_version_id": "FACT-V1", "field_code": "SUBJECT_NAME"}],
            missing_data=[],
            warnings=[],
            model_ref="local/test-model",
            prompt_version="profile-a@1",
            input_snapshot={
                "evidence_manifest": manifest,
                "prompt_sha256": "prompt-hash",
                "prompt_profile_sha256": "profile-hash",
            },
            created_by=owner_id,
        )
        result = await get_chapter_draft_provenance(
            str(draft["draft_id"]), server=server, user=_user(owner_id)
        )
        provenance = result["provenance"]
        assert provenance["evidence_manifest_sha256"] == "evidence-hash"
        assert provenance["traceable_citation_count"] == 1
        assert provenance["citations"][0]["evidence"]["value"] == "测试资产组"
        with pytest.raises(HTTPException) as denied:
            await get_chapter_draft_provenance(
                str(draft["draft_id"]), server=server, user=_user(outsider_id)
            )
        assert denied.value.status_code == 404
    finally:
        pool.close()



@pytest.mark.asyncio
async def test_template_preview_returns_rendered_docx_without_persisting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool, server, repo, report, owner_id, _, _ = _report_context(tmp_path)
    source = Document()
    source.add_paragraph("资产评估报告模板预览")
    output = BytesIO()
    source.save(output)
    source_bytes = output.getvalue()
    document_id = "01ARZ3NDEKTSV4RRFFQ69G5FB0"
    try:
        repo.create_document(
            project_id=str(report["project_id"]),
            filename="preview-template.docx",
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            byte_size=len(source_bytes),
            sha256=sha256(source_bytes).hexdigest(),
            storage_key="preview/template.docx",
            created_by=owner_id,
            document_id=document_id,
        )
        template = repo.create_report_template(
            project_id=str(report["project_id"]),
            source_document_id=document_id,
            template_code="PREVIEW-ONLY",
            name="Preview only",
            business_type="goodwill_impairment",
            report_type="valuation_report",
            source_sha256=sha256(source_bytes).hexdigest(),
            structure={},
            variables=[],
            created_by=owner_id,
        )
        monkeypatch.setattr(
            "octop.api.routers.asset_review.read_source",
            lambda requested_id: source_bytes if requested_id == document_id else b"",
        )
        response = await download_report_template_preview(
            template["template_id"],
            TemplateRenderTest(field_values={}),
            server=server,
            user=_user(owner_id),
        )
        rendered_bytes = b"".join([chunk async for chunk in response.body_iterator])
        rendered = Document(BytesIO(rendered_bytes))
        assert rendered.paragraphs[0].text == "资产评估报告模板预览"
        assert response.media_type == (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        stored = repo.get_report_template(template["template_id"])
        assert stored is not None
        assert stored["status"] == "draft"
    finally:
        pool.close()



@pytest.mark.asyncio
async def test_template_preview_rejects_unmapped_variables(tmp_path: Path) -> None:
    pool, server, repo, report, owner_id, _, _ = _report_context(tmp_path)
    document_id = "01ARZ3NDEKTSV4RRFFQ69G5FB1"
    try:
        repo.create_document(
            project_id=str(report["project_id"]),
            filename="pending-preview-template.docx",
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            byte_size=100,
            sha256="c" * 64,
            storage_key="preview/pending-template.docx",
            created_by=owner_id,
            document_id=document_id,
        )
        template = repo.create_report_template(
            project_id=str(report["project_id"]),
            source_document_id=document_id,
            template_code="PENDING-PREVIEW",
            name="Pending preview",
            business_type="goodwill_impairment",
            report_type="valuation_report",
            source_sha256="c" * 64,
            structure={},
            variables=[{"name": "valuation_date", "occurrence_count": 1, "locations": []}],
            created_by=owner_id,
        )
        with pytest.raises(HTTPException) as error:
            await download_report_template_preview(
                template["template_id"],
                TemplateRenderTest(field_values={}),
                server=server,
                user=_user(owner_id),
            )
        assert error.value.status_code == 409
    finally:
        pool.close()


def test_fact_change_marks_active_report_snapshot_stale_and_blocks_submission(
    tmp_path: Path,
) -> None:
    pool, server, repo, report, owner_id, reviewer_id, outsider_id = _report_context(
        tmp_path
    )
    try:
        repo.create_fact_version(
            project_id=str(report["project_id"]),
            field_code="VALUATION_DATE",
            subject_key="ENTITY_A",
            period_key="FY2025",
            value="2025-12-31",
            unit="",
            source_document_id=None,
            source_locator={},
            created_by=owner_id,
        )
        stale = repo.get_report(str(report["report_id"]))
        assert stale is not None
        assert stale["is_stale"] is True
        assert "事实版本新增" in stale["stale_reason"]
        with pytest.raises(ValueError, match="report fact snapshot is stale"):
            repo.submit_report_for_review(
                report_id=str(report["report_id"]),
                reviewer_user_id=reviewer_id,
                submitted_by=owner_id,
            )
    finally:
        pool.close()


def test_only_latest_chapter_draft_version_can_be_reviewed(
    tmp_path: Path,
) -> None:
    pool, _server, repo, report, owner_id, _reviewer_id, _outsider_id = _report_context(
        tmp_path
    )
    try:
        original = repo.create_chapter_draft(
            report_id=str(report["report_id"]),
            section_code="C1",
            content_markdown="第一版章节内容。",
            citations=[],
            missing_data=[],
            warnings=[],
            model_ref="local/test",
            prompt_version="test",
            input_snapshot={},
            created_by=owner_id,
        )
        revised = repo.create_chapter_draft(
            report_id=str(report["report_id"]),
            section_code="C1",
            content_markdown="第二版章节内容。",
            citations=[],
            missing_data=[],
            warnings=[],
            model_ref="human/revision",
            prompt_version="test",
            input_snapshot={
                "revision_of": original["draft_id"],
                "revision_reason": "修正章节内容",
            },
            created_by=owner_id,
        )

        assert revised["version"] == original["version"] + 1
        with pytest.raises(
            ValueError, match="only the latest chapter draft can be reviewed"
        ):
            repo.review_chapter_draft(
                draft_id=str(original["draft_id"]),
                decision="accepted",
                comment="不应接受过期版本。",
                reviewed_by=owner_id,
            )

        accepted = repo.review_chapter_draft(
            draft_id=str(revised["draft_id"]),
            decision="accepted",
            comment="已复核最新版本。",
            reviewed_by=owner_id,
        )
        assert accepted is not None and accepted["status"] == "accepted"
        assert repo.get_chapter_draft(str(original["draft_id"]))["status"] == "draft"
        assert repo.get_report(str(report["report_id"]))["sections"][0]["status"] == "reviewed"
    finally:
        pool.close()


def test_stale_report_blocks_chapter_review_after_fact_change(
    tmp_path: Path,
) -> None:
    pool, _server, repo, report, owner_id, _reviewer_id, _outsider_id = _report_context(
        tmp_path
    )
    try:
        draft = repo.create_chapter_draft(
            report_id=str(report["report_id"]),
            section_code="C1",
            content_markdown="基于报告事实快照生成的章节内容。",
            citations=[],
            missing_data=[],
            warnings=[],
            model_ref="local/test",
            prompt_version="test",
            input_snapshot={},
            created_by=owner_id,
        )
        repo.create_fact_version(
            project_id=str(report["project_id"]),
            field_code="VALUATION_DATE",
            subject_key="ENTITY_A",
            period_key="FY2025",
            value="2025-12-31",
            unit="",
            source_document_id=None,
            source_locator={},
            created_by=owner_id,
        )

        stale = repo.get_report(str(report["report_id"]))
        assert stale is not None and stale["is_stale"] is True
        with pytest.raises(ValueError, match="report fact snapshot is stale"):
            repo.review_chapter_draft(
                draft_id=str(draft["draft_id"]),
                decision="accepted",
                comment="不得审核过期快照。",
                reviewed_by=owner_id,
            )
        assert repo.get_chapter_draft(str(draft["draft_id"]))["status"] == "draft"
    finally:
        pool.close()

