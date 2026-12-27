from __future__ import annotations

from io import BytesIO

from docx import Document

from octop.infra.asset_review.report_pipeline import (
    SourceBlock,
    assemble_report_context,
    build_render_values,
    detect_fact_conflicts,
    propose_field_matches,
    render_docx_template,
    unresolved_docx_variables,
)


def test_proposals_keep_source_and_pending_status() -> None:
    rows = propose_field_matches(
        [SourceBlock("评估基准日：2026-06-30", {"page": 3}, "page")],
        [{"field_code": "VALUATION_DATE", "field_name": "评估基准日"}],
    )
    assert len(rows) == 1
    assert rows[0].status == "pending"
    assert rows[0].source_locator == {"page": 3}


def test_conflict_detection_uses_subject_and_period_dimensions() -> None:
    rows = detect_fact_conflicts(
        [
            {
                "field_code": "REV",
                "subject_key": "A",
                "period_key": "2025",
                "value": "1,000",
                "is_current": True,
            },
            {
                "field_code": "REV",
                "subject_key": "A",
                "period_key": "2025",
                "value": "1200",
                "is_current": True,
            },
            {
                "field_code": "REV",
                "subject_key": "A",
                "period_key": "2024",
                "value": "900",
                "is_current": True,
            },
        ]
    )
    assert len(rows) == 1
    assert rows[0]["status"] == "requires_professional_resolution"


def test_chapter_assembly_excludes_pending_facts() -> None:
    result = assemble_report_context(
        [
            {
                "field_code": "VALUATION_DATE",
                "value": "2026-06-30",
                "review_status": "confirmed",
                "is_current": True,
            },
            {
                "field_code": "DISCOUNT_RATE",
                "value": "0.12",
                "review_status": "pending",
                "is_current": True,
            },
        ],
        [
            {
                "chapter_code": "C1",
                "chapter_name": "基本事项",
                "field_codes": ["VALUATION_DATE", "DISCOUNT_RATE"],
            }
        ],
    )
    assert result["chapters"][0]["missing_field_codes"] == ["DISCOUNT_RATE"]
    assert result["excluded_unconfirmed_count"] == 1


def test_render_values_only_include_confirmed_current_facts() -> None:
    assert build_render_values(
        [
            {
                "field_code": "A",
                "value": 1,
                "review_status": "confirmed",
                "is_current": True,
            },
            {
                "field_code": "B",
                "value": 2,
                "review_status": "pending",
                "is_current": True,
            },
            {
                "field_code": "C",
                "value": 3,
                "review_status": "confirmed",
                "is_current": False,
            },
        ]
    ) == {"A": 1}


def test_docx_render_uses_configured_mapping_and_reports_unresolved() -> None:
    source = Document()
    source.add_paragraph("基准日：{{valuation_date}}；缺失：{{missing_field}}")
    buffer = BytesIO()
    source.save(buffer)
    template = buffer.getvalue()

    unresolved = unresolved_docx_variables(
        template,
        {"valuation_date": "VALUATION_DATE"},
        {"VALUATION_DATE": "2026-06-30"},
    )
    assert unresolved == ["missing_field"]

    rendered = render_docx_template(
        template,
        {"VALUATION_DATE": "2026-06-30"},
        {"valuation_date": "VALUATION_DATE"},
    )
    output = Document(BytesIO(rendered))
    assert "2026-06-30" in output.paragraphs[0].text
    assert "{{missing_field}}" in output.paragraphs[0].text


def test_docx_render_preserves_run_formatting_for_split_placeholders() -> None:
    source = Document()
    paragraph = source.add_paragraph()
    paragraph.add_run("委托人：")
    placeholder_start = paragraph.add_run("{{client_")
    placeholder_start.bold = True
    placeholder_end = paragraph.add_run("name}}")
    placeholder_end.italic = True
    paragraph.add_run("，后续说明。")
    buffer = BytesIO()
    source.save(buffer)

    rendered = render_docx_template(
        buffer.getvalue(),
        {"CLIENT_NAME": "甲方公司"},
        {"client_name": "CLIENT_NAME"},
    )
    output = Document(BytesIO(rendered))
    result = output.paragraphs[0]

    assert result.text == "委托人：甲方公司，后续说明。"
    assert result.runs[1].text == "甲方公司"
    assert result.runs[1].bold is True
    assert result.runs[2].text == ""
    assert result.runs[2].italic is True
    assert result.runs[3].text == "，后续说明。"



def test_docx_preflight_and_render_reject_malformed_archives() -> None:
    import pytest

    with pytest.raises(ValueError, match="不是有效的 OOXML"):
        unresolved_docx_variables(b"not-a-docx", {}, {})
    with pytest.raises(ValueError, match="不是有效的 OOXML"):
        render_docx_template(b"not-a-docx", {}, {})
