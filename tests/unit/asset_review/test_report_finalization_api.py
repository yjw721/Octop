"""API integration test for assembling accepted chapter drafts into the final DOCX."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from docx import Document

from octop.api.routers.asset_review import ReportFinalize, finalize_project_report
from octop.infra.asset_review.storage import read_report, write_report, write_source
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int) -> User:
    return User(
        id=user_id,
        username=f"finalize-user-{user_id}",
        role="user",
        display_name=None,
    )


@pytest.mark.asyncio
async def test_finalize_renders_latest_accepted_chapter_drafts_into_final_docx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_STORAGE_DIR", str(tmp_path / "private"))
    pool = SqlitePool(tmp_path / "final-report.sqlite3")
    run_migrations(pool)
    users = UserRepo(pool)
    owner_id = users.create(
        username="final-docx-owner",
        password_hash="hash",
        role="user",
    )
    reviewer_id = users.create(
        username="final-docx-reviewer",
        password_hash="hash",
        role="user",
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=owner_id,
        name="Final DOCX integration",
        project_type="enterprise_value",
    )
    project_id = str(project["project_id"])

    template_document = Document()
    heading = template_document.add_paragraph("一、基本事项")
    heading.style = "Heading 1"
    template_document.add_paragraph("评估对象：{{SUBJECT_NAME}}")
    template_bytes_io = BytesIO()
    template_document.save(template_bytes_io)
    template_bytes = template_bytes_io.getvalue()

    source_document_id = "01ARZ3NDEKTSV4RRFFQ69G5FAY"
    write_source(source_document_id, template_bytes)
    repo.create_document(
        project_id=project_id,
        filename="valuation-template.docx",
        media_type=(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ),
        byte_size=len(template_bytes),
        sha256=sha256(template_bytes).hexdigest(),
        storage_key=f"{source_document_id}/source.bin",
        created_by=owner_id,
        document_id=source_document_id,
    )
    template = repo.create_report_template(
        project_id=project_id,
        source_document_id=source_document_id,
        template_code="FINAL-DOCX-01",
        name="Final DOCX template",
        business_type="enterprise_value",
        report_type="valuation_report",
        source_sha256=sha256(template_bytes).hexdigest(),
        structure={},
        variables=[
            {
                "variable_name": "SUBJECT_NAME",
                "mapping_status": "mapped",
                "field_code": "SUBJECT_NAME",
                "comment": "项目主体名称",
                "locations": [],
            }
        ],
        created_by=owner_id,
    )
    # A confirmed fact is pinned into the report snapshot at draft creation.
    fact = repo.create_fact_version(
        project_id=project_id,
        field_code="SUBJECT_NAME",
        subject_key="ENTITY_A",
        period_key="FY2025",
        value="测试企业",
        unit="",
        source_document_id=None,
        source_locator={},
        created_by=owner_id,
    )
    repo.review_fact(
        fact_version_id=fact["fact_version_id"],
        decision="confirmed",
        comment="核实主体名称",
        reviewed_by=owner_id,
    )
    confirmed_fact = repo.get_fact_version(fact["fact_version_id"])
    report_id = "01ARZ3NDEKTSV4RRFFQ69G5FAZ"
    draft_storage_key = write_report(project_id, report_id, template_bytes)
    report = repo.create_report_draft(
        report_id=report_id,
        project_id=project_id,
        template_id=str(template["template_id"]),
        template_version=int(template["version"]),
        standard_package_id=None,
        subject_key="ENTITY_A",
        period_key="FY2025",
        file_storage_key=draft_storage_key,
        file_sha256=sha256(template_bytes).hexdigest(),
        byte_size=len(template_bytes),
        facts_snapshot=[confirmed_fact],
        generation_summary={"report_state": "draft"},
        sections=[
            {
                "section_code": "C1",
                "section_name": "基本事项",
                "ordinal": 1,
                "generation_mode": "template",
                "required_field_codes": ["SUBJECT_NAME"],
                "available_field_codes": ["SUBJECT_NAME"],
                "missing_field_codes": [],
                "content": "",
                "status": "pending_content",
            }
        ],
        created_by=owner_id,
    )
    chapter = repo.create_chapter_draft(
        report_id=report_id,
        section_code="C1",
        content_markdown="本次评估对象为测试企业。\n- 主体名称已核验。",
        citations=[
            {"fact_version_id": fact["fact_version_id"], "field_code": "SUBJECT_NAME"}
        ],
        missing_data=[],
        warnings=[],
        model_ref="local/test-model",
        prompt_version="test-prompt-v1",
        input_snapshot={"evidence_manifest": {"fact_count": 1}},
        created_by=owner_id,
    )
    accepted = repo.review_chapter_draft(
        draft_id=chapter["draft_id"],
        decision="accepted",
        comment="章节内容及引用已复核",
        reviewed_by=owner_id,
    )
    assert accepted["status"] == "accepted"

    repo.add_project_member(
        project_id=project_id,
        user_id=reviewer_id,
        role="independent_reviewer",
        added_by=owner_id,
    )
    repo.submit_report_for_review(
        report_id=report_id,
        reviewer_user_id=reviewer_id,
        submitted_by=owner_id,
    )
    repo.review_report_submission(
        report_id=report_id,
        decision="approve",
        comment="审核通过",
        reviewed_by=reviewer_id,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    try:
        result = await finalize_project_report(
            report_id,
            ReportFinalize(comment="正式定稿"),
            server=server,
            user=_user(owner_id),
        )
        finalized = result["report"]
        assert finalized["workflow_status"] == "finalized"
        assert finalized["file_storage_key"].endswith("-final.docx")
        final_bytes = read_report(project_id, report_id, stage="final")
        final_doc = Document(BytesIO(final_bytes))
        paragraphs = [paragraph.text for paragraph in final_doc.paragraphs]
        assert "本次评估对象为测试企业。" in paragraphs
        assert "主体名称已核验。" in paragraphs
        assert "评估对象：测试企业" in paragraphs
        assert finalized["file_sha256"] == sha256(final_bytes).hexdigest()
    finally:
        pool.close()
