from __future__ import annotations

from io import BytesIO

from docx import Document
from openpyxl import Workbook

from octop.infra.asset_review.report_pipeline import (
    SourceBlock,
    apply_confirmed_field_mapping,
    assemble_report_context,
    build_render_values,
    detect_fact_conflicts,
    extract_source_blocks,
    infer_document_scope,
    propose_field_matches,
    render_docx_template,
    render_docx_with_chapter_sections,
    source_location_matches,
    split_candidate_value_and_unit,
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
    assert rows[0].matched_alias == "评估基准日"
    assert rows[0].confidence == 0.85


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



def test_source_extraction_preserves_text_and_csv_coordinates() -> None:
    text_blocks = extract_source_blocks(
        "source.txt",
        "评估基准日：2026-06-30\n\n评估对象：商誉资产组".encode("utf-8"),
    )
    assert [item.locator for item in text_blocks] == [{"line": 1}, {"line": 3}]
    csv_blocks = extract_source_blocks(
        "financial.csv",
        "科目,金额\n营业收入,1200".encode("utf-8"),
    )
    assert csv_blocks[1].text == "营业收入 | 1200"
    assert csv_blocks[1].locator == {"row": 2}


def test_source_extraction_validates_docx_container_and_extracts_table_locations() -> None:
    import pytest

    with pytest.raises(ValueError, match="不是有效的 OOXML"):
        extract_source_blocks("malformed.docx", b"not a docx")
    document = Document()
    heading = document.add_paragraph("第三部分 资产评估说明")
    heading.style = "Heading 1"
    document.add_paragraph("评估基准日：2026-06-30")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "营业收入"
    table.cell(0, 1).text = "1200"
    output = BytesIO()
    document.save(output)

    blocks = extract_source_blocks("source.docx", output.getvalue())
    assert blocks[0].locator == {"paragraph": 1, "section": ""}
    assert blocks[1].locator == {
        "paragraph": 2,
        "section": "第三部分 资产评估说明",
    }
    assert blocks[2].locator == {
        "table": 1,
        "row": 1,
        "section": "第三部分 资产评估说明",
    }
    assert blocks[1].text == "营业收入 | 1200"


def test_source_extraction_rejects_non_xlsx_zip_and_unsupported_types() -> None:
    import pytest

    with pytest.raises(ValueError, match="不是有效的 XLSX"):
        extract_source_blocks("malformed.xlsx", b"not a workbook")
    with pytest.raises(ValueError, match="unsupported document type"):
        extract_source_blocks("archive.zip", b"content")


def test_source_extraction_rejects_oversized_input_before_parsing(
    monkeypatch,
) -> None:
    import pytest

    monkeypatch.setattr(
        "octop.infra.asset_review.report_pipeline._MAX_SOURCE_BYTES",
        4,
    )
    with pytest.raises(ValueError, match="100 MiB parsing limit"):
        extract_source_blocks("source.txt", b"12345")



def test_source_extraction_preserves_xlsx_sheet_and_cell_coordinates() -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "财务数据"
    worksheet.append(["科目", "金额"])
    worksheet.append(["营业收入", 1200])
    output = BytesIO()
    workbook.save(output)

    blocks = extract_source_blocks("financial.xlsx", output.getvalue())
    assert blocks[1].text == "营业收入 | 1200"
    assert blocks[1].locator == {
        "sheet": "财务数据",
        "row": 2,
        "cells": ["A2", "B2"],
    }



def test_text_extraction_stops_at_block_limit_without_building_all_blocks(
    monkeypatch,
) -> None:
    import pytest

    monkeypatch.setattr(
        "octop.infra.asset_review.report_pipeline._MAX_SOURCE_BLOCKS",
        1,
    )
    with pytest.raises(ValueError, match="100,000-block parsing limit"):
        extract_source_blocks("source.txt", b"first\nsecond\nthird")


def test_csv_extraction_stops_at_total_text_limit(monkeypatch) -> None:
    import pytest

    monkeypatch.setattr(
        "octop.infra.asset_review.report_pipeline._MAX_TOTAL_EXTRACTED_CHARS",
        5,
    )
    with pytest.raises(ValueError, match="20-million-character limit"):
        extract_source_blocks("source.csv", b"field,value\nname,abcdef")

def test_xlsx_extraction_enforces_total_text_limit_incrementally(monkeypatch) -> None:
    import pytest

    monkeypatch.setattr(
        "octop.infra.asset_review.report_pipeline._MAX_TOTAL_EXTRACTED_CHARS",
        5,
    )
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.append(["字段", "较长的字段值"])
    output = BytesIO()
    workbook.save(output)

    with pytest.raises(ValueError, match="20-million-character limit"):
        extract_source_blocks("oversized-text.xlsx", output.getvalue())


def test_source_extraction_rejects_encrypted_pdf() -> None:
    import pytest
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.encrypt("test-password")
    output = BytesIO()
    writer.write(output)

    with pytest.raises(ValueError, match="encrypted source PDF"):
        extract_source_blocks("encrypted.pdf", output.getvalue())



def test_candidate_value_unit_split_is_lossless_and_conservative() -> None:
    assert split_candidate_value_and_unit("1,200.50万元") == ("1200.50", "万元")
    assert split_candidate_value_and_unit("25人民币万元") == ("25", "人民币万元")
    assert split_candidate_value_and_unit("3.5万美元") == ("3.5", "万美元")
    assert split_candidate_value_and_unit("-12.5%") == ("-12.5", "%")
    assert split_candidate_value_and_unit("2026-06-30") == ("2026-06-30", "")
    assert split_candidate_value_and_unit("约1200万元") == ("约1200万元", "")


def test_conflict_detection_separates_currency_consolidation_and_units() -> None:
    conflicts = detect_fact_conflicts(
        [
            {
                "field_code": "REVENUE",
                "subject_key": "GROUP_A",
                "period_key": "FY2025",
                "value": "1200",
                "unit": "万元",
                "currency": "CNY",
                "consolidation_scope": "合并",
                "source_priority": 90,
            },
            {
                "field_code": "REVENUE",
                "subject_key": "GROUP_A",
                "period_key": "FY2025",
                "value": "1300",
                "unit": "万元",
                "currency": "CNY",
                "consolidation_scope": "合并",
                "source_priority": 50,
            },
            {
                "field_code": "REVENUE",
                "subject_key": "GROUP_A",
                "period_key": "FY2025",
                "value": "900",
                "unit": "万元",
                "currency": "CNY",
                "consolidation_scope": "母公司",
                "source_priority": 100,
            },
            {
                "field_code": "REVENUE",
                "subject_key": "GROUP_A",
                "period_key": "FY2025",
                "value": "180",
                "unit": "万美元",
                "currency": "USD",
                "consolidation_scope": "合并",
                "source_priority": 100,
            },
        ]
    )
    assert len(conflicts) == 1
    assert conflicts[0]["currency"] == "CNY"
    assert conflicts[0]["consolidation_scope"] == "合并"
    assert conflicts[0]["unit"] == "万元"
    assert conflicts[0]["source_priority_ceiling"] == 90


def test_final_docx_renderer_inserts_accepted_chapter_content_after_heading() -> None:
    from io import BytesIO

    from docx import Document

    template = Document()
    heading = template.add_paragraph("一、基本事项")
    heading.style = "Heading 1"
    template.add_paragraph("评估对象：{{SUBJECT_NAME}}")
    output = BytesIO()
    template.save(output)

    rendered = render_docx_with_chapter_sections(
        output.getvalue(),
        {"SUBJECT_NAME": "测试企业"},
        {"SUBJECT_NAME": "SUBJECT_NAME"},
        [
            {
                "section_code": "C1",
                "section_name": "基本事项",
                "ordinal": 1,
                "content_markdown": "本次评估对象为测试企业。\n- 评估范围已核实。",
            }
        ],
    )
    result = Document(BytesIO(rendered))
    texts = [paragraph.text for paragraph in result.paragraphs]
    assert texts == [
        "一、基本事项",
        "本次评估对象为测试企业。",
        "评估范围已核实。",
        "评估对象：测试企业",
    ]
    assert result.paragraphs[1].style.name == "Normal"
    assert result.paragraphs[2].style.name == "List Bullet"


def test_final_docx_renderer_rejects_unmapped_chapter_heading() -> None:
    from io import BytesIO

    from docx import Document

    template = Document()
    template.add_paragraph("模板中不存在的章节")
    output = BytesIO()
    template.save(output)

    with pytest.raises(ValueError, match="report template heading not found"):
        render_docx_with_chapter_sections(
            output.getvalue(),
            {},
            {},
            [
                {
                    "section_code": "C2",
                    "section_name": "资产基础法评估说明",
                    "ordinal": 1,
                    "content_markdown": "内容",
                }
            ],
        )


def test_draft_and_final_report_artifacts_are_stored_separately(
    tmp_path, monkeypatch
) -> None:
    from octop.infra.asset_review.storage import (
        delete_report,
        read_report,
        write_report,
    )

    monkeypatch.setenv("OCTOP_ASSET_REVIEW_STORAGE_DIR", str(tmp_path / "private"))
    project_id = "01ARZ3NDEKTSV4RRFFQ69G5FAZ"
    report_id = "01ARZ3NDEKTSV4RRFFQ69G5FB"
    draft = b"draft report"
    final = b"final report"
    assert write_report(project_id, report_id, draft) == (
        f"reports/{project_id}/{report_id}.docx"
    )
    assert write_report(project_id, report_id, final, stage="final") == (
        f"reports/{project_id}/{report_id}-final.docx"
    )
    assert read_report(project_id, report_id) == draft
    assert read_report(project_id, report_id, stage="final") == final
    delete_report(project_id, report_id, stage="final")
    assert read_report(project_id, report_id) == draft


def test_final_docx_renderer_preserves_markdown_tables() -> None:
    from io import BytesIO

    from docx import Document

    template = Document()
    heading = template.add_paragraph("财务分析")
    heading.style = "Heading 1"
    output = BytesIO()
    template.save(output)
    rendered = render_docx_with_chapter_sections(
        output.getvalue(),
        {},
        {},
        [
            {
                "section_code": "C2",
                "section_name": "财务分析",
                "ordinal": 2,
                "content_markdown": (
                    "核心数据：\n| 指标 | 金额 |\n| --- | --- |\n| 营业收入 | 100万元 |"
                ),
            }
        ],
    )
    result = Document(BytesIO(rendered))
    assert len(result.tables) == 1
    assert result.tables[0].rows[0].cells[0].text == "指标"
    assert result.tables[0].rows[1].cells[1].text == "100万元"


def test_final_docx_renderer_rejects_unresolved_chapter_placeholders() -> None:
    from io import BytesIO

    from docx import Document

    template = Document()
    heading = template.add_paragraph("基本事项")
    heading.style = "Heading 1"
    output = BytesIO()
    template.save(output)
    with pytest.raises(ValueError, match="unresolved template variables"):
        render_docx_with_chapter_sections(
            output.getvalue(),
            {},
            {},
            [
                {
                    "section_code": "C1",
                    "section_name": "基本事项",
                    "ordinal": 1,
                    "content_markdown": "估值结论：{{VALUATION_RESULT}}",
                }
            ],
        )


def test_final_docx_renderer_skips_earlier_unstyled_toc_heading() -> None:
    from io import BytesIO

    from docx import Document

    template = Document()
    template.add_paragraph("基本事项")
    template.add_paragraph("目录后正文")
    template.add_paragraph("基本事项")
    template.add_paragraph("正文原有内容")
    output = BytesIO()
    template.save(output)
    rendered = render_docx_with_chapter_sections(
        output.getvalue(),
        {},
        {},
        [
            {
                "section_code": "C1",
                "section_name": "基本事项",
                "ordinal": 1,
                "content_markdown": "正文章节内容",
            }
        ],
    )
    result = Document(BytesIO(rendered))
    texts = [paragraph.text for paragraph in result.paragraphs]
    assert texts.index("正文章节内容") > texts.index("目录后正文")
    assert texts.index("正文章节内容") < texts.index("正文原有内容")


def test_final_docx_renderer_matches_real_appraisal_template_heading_patterns() -> None:
    from io import BytesIO

    from docx import Document

    template = Document()
    first = template.add_paragraph("一、委托人、产权持有人及其他资产评估报告使用人概况")
    first.style = "Heading 1"
    second = template.add_paragraph("说明一 评估对象与评估范围说明")
    second.style = "Heading 1"
    output = BytesIO()
    template.save(output)
    rendered = render_docx_with_chapter_sections(
        output.getvalue(),
        {},
        {},
        [
            {
                "section_code": "CH-01",
                "section_name": "委托人、产权持有人及其他资产评估报告使用人概况",
                "ordinal": 1,
                "content_markdown": "委托人与产权持有人信息已经核实。",
            },
            {
                "section_code": "NOTE-01",
                "section_name": "评估对象与评估范围说明",
                "ordinal": 2,
                "content_markdown": "评估对象和评估范围已按委托资料确认。",
            },
        ],
    )
    result = Document(BytesIO(rendered))
    texts = [paragraph.text for paragraph in result.paragraphs]
    assert "委托人与产权持有人信息已经核实。" in texts
    assert "评估对象和评估范围已按委托资料确认。" in texts


def test_confirmed_field_mapping_applies_only_explicit_numeric_date_and_unit_rules() -> None:
    value, unit, audit = apply_confirmed_field_mapping(
        "12,000,000",
        "元",
        {
            "mapping_code": "MAP-REVENUE-01",
            "data_type_conversion": "数值转Decimal",
            "normalization_rule": "去除千分位分隔符；空白不得自动转为0",
            "unit_currency_conversion": "元转换为万元：原值/10000；保留原币种和原单位元数据",
        },
        currency="CNY",
    )
    assert value == "1200"
    assert unit == "万元"
    assert audit["applied"] is True
    assert audit["source_value"] == "12,000,000"
    assert audit["source_unit"] == "元"
    assert audit["mapping_code"] == "MAP-REVENUE-01"
    assert audit["applied_operations"] == [
        "remove_thousands_separator",
        "decimal_normalization",
        "yuan_to_ten_thousand_yuan",
    ]

    foreign_value, foreign_unit, foreign_audit = apply_confirmed_field_mapping(
        "12000000",
        "元",
        {"unit_currency_conversion": "元转换为万元：原值/10000"},
        currency="USD",
    )
    assert foreign_value == "12000000"
    assert foreign_unit == "元"
    assert "人民币币种" in foreign_audit["warnings"][0]

    date_value, date_unit, date_audit = apply_confirmed_field_mapping(
        "2025年6月30日",
        "",
        {"data_type_conversion": "日期转ISO8601"},
    )
    assert date_value == "2025-06-30"
    assert date_unit == ""
    assert "date_to_iso8601" in date_audit["applied_operations"]

    invalid_date, _, invalid_audit = apply_confirmed_field_mapping(
        "2025年2月31日",
        "",
        {"data_type_conversion": "日期转ISO8601"},
    )
    assert invalid_date == "2025年2月31日"
    assert "来源日期不是有效日历日期，保留原值" in invalid_audit["warnings"]


def test_confirmed_field_mapping_does_not_infer_unknown_source_units() -> None:
    value, unit, audit = apply_confirmed_field_mapping(
        "12000000",
        "",
        {
            "unit_currency_conversion": "元转换为万元：原值/10000",
        },
    )
    assert value == "12000000"
    assert unit == ""
    assert audit["applied"] is False


def test_confirmed_table_header_mapping_extracts_value_from_same_column() -> None:
    blocks = [
        SourceBlock(
            "项目名称 | 评估基准日",
            {"sheet": "基本信息", "row": 1, "cells": ["A1", "B1"]},
            "row",
        ),
        SourceBlock(
            "测试企业 | 2025-12-31",
            {"sheet": "基本信息", "row": 2, "cells": ["A2", "B2"]},
            "row",
        ),
    ]
    proposals = propose_field_matches(
        blocks,
        [
            {
                "field_code": "VALUATION_DATE",
                "field_name": "评估基准日",
                "mapping_configs": [
                    {
                        "extraction_method": "表格定位+表头匹配",
                        "aliases": ["评估基准日"],
                    }
                ],
            }
        ],
    )
    assert len(proposals) == 1
    assert proposals[0].value == "2025-12-31"
    assert proposals[0].source_locator == {
        "sheet": "基本信息",
        "row": 2,
        "cells": ["A2", "B2"],
    }
    assert proposals[0].context_locator == {
        "sheet": "基本信息",
        "row": 1,
        "cells": ["A1", "B1"],
    }


def test_confirmed_row_label_mapping_extracts_adjacent_cell_value() -> None:
    block = SourceBlock(
        "评估基准日 | 2025-12-31",
        {"sheet": "基本信息", "row": 2, "cells": ["A2", "B2"]},
        "row",
    )
    proposals = propose_field_matches(
        [block],
        [
            {
                "field_code": "VALUATION_DATE",
                "field_name": "评估基准日",
                "mapping_configs": [
                    {
                        "extraction_method": "表格定位+行标签匹配",
                        "aliases": ["评估基准日"],
                    }
                ],
            }
        ],
    )
    assert len(proposals) == 1
    assert proposals[0].value == "2025-12-31"
    assert proposals[0].source_locator == block.locator
    assert proposals[0].context_locator == block.locator


def test_confirmed_docx_table_header_mapping_extracts_column_value() -> None:
    blocks = [
        SourceBlock(
            "项目名称 | 评估基准日",
            {"table": 1, "row": 1, "section": "第三部分 资产评估说明"},
            "table_row",
        ),
        SourceBlock(
            "测试企业 | 2025-12-31",
            {"table": 1, "row": 2, "section": "第三部分 资产评估说明"},
            "table_row",
        ),
    ]
    proposals = propose_field_matches(
        blocks,
        [
            {
                "field_code": "VALUATION_DATE",
                "field_name": "评估基准日",
                "mapping_configs": [
                    {
                        "extraction_method": "表格定位+表头匹配",
                        "aliases": ["评估基准日"],
                        "source_sheet_or_section": "资产评估说明",
                    }
                ],
            }
        ],
    )
    assert len(proposals) == 1
    assert proposals[0].value == "2025-12-31"
    assert proposals[0].source_locator == {"table": 1, "row": 2, "section": "第三部分 资产评估说明"}
    assert proposals[0].context_locator == {"table": 1, "row": 1, "section": "第三部分 资产评估说明"}


def test_document_scope_separates_client_from_appraisal_subject_and_requires_labels(
) -> None:
    suggestions = infer_document_scope(
        [
            SourceBlock(
                "委托人名称：甲方公司\n"
                "被评估单位名称：乙方公司\n"
                "本报告参考人民币政策及美元市场信息。",
                {"page": 2},
            )
        ]
    )
    assert suggestions["subject_name_candidates"][0]["value"] == "乙方公司"
    assert suggestions["client_name_candidates"][0]["value"] == "甲方公司"
    assert suggestions["currency_candidates"] == []
    assert suggestions["subject_name_candidates"][0]["source_locator"] == {"page": 2}
    assert suggestions["subject_name_candidates"][0]["matched_label"] == "被评估单位名称"
    assert "乙方公司" in suggestions["subject_name_candidates"][0]["source_text"]
    assert suggestions["client_name_candidates"][0]["matched_label"] == "委托人名称"
    assert suggestions["requires_professional_confirmation"] is True


def test_document_scope_inference_returns_candidates_without_auto_confirmation(
) -> None:
    suggestions = infer_document_scope(
        [
            SourceBlock(
                "被评估单位名称：甲公司\n报告期：2025年度\n"
                "评估基准日：2025-12-31\n币种：人民币万元\n合并口径",
                {"line": 1},
            )
        ]
    )
    assert suggestions["subject_name_candidates"][0]["value"] == "甲公司"
    assert suggestions["subject_name_candidates"][0]["matched_label"] == "被评估单位名称"
    assert "甲公司" in suggestions["subject_name_candidates"][0]["source_text"]
    assert suggestions["period_candidates"][0]["value"] == "2025年度"
    assert suggestions["valuation_date_candidates"][0]["value"] == "2025-12-31"
    assert suggestions["currency_candidates"][0]["value"] == "CNY"
    assert suggestions["currency_candidates"][0]["matched_label"] == "币种"
    assert suggestions["consolidation_scope_candidates"][0]["value"] == "合并口径"
    assert suggestions["requires_professional_confirmation"] is True


def test_confirmed_mapping_is_restricted_to_its_source_worksheet() -> None:
    blocks = [
        SourceBlock(
            "项目名称 | 评估基准日",
            {"sheet": "利润表", "row": 1, "cells": ["A1", "B1"]},
            "row",
        ),
        SourceBlock(
            "测试企业 | 2025-12-31",
            {"sheet": "利润表", "row": 2, "cells": ["A2", "B2"]},
            "row",
        ),
    ]
    proposals = propose_field_matches(
        blocks,
        [
            {
                "field_code": "VALUATION_DATE",
                "field_name": "评估基准日",
                "mapping_configs": [
                    {
                        "aliases": ["评估基准日"],
                        "extraction_method": "表格定位+表头匹配",
                        "source_sheet_or_section": "基本信息",
                    }
                ],
            }
        ],
    )
    assert proposals == []


def test_docx_template_render_fills_body_tables_headers_footers_and_textboxes() -> None:
    from docx.oxml import OxmlElement

    document = Document()
    document.add_paragraph("委托人：{{client_name}}")
    textbox_paragraph = document.add_paragraph()
    textbox_run = textbox_paragraph.add_run()
    pict = OxmlElement("w:pict")
    shape = OxmlElement("v:shape")
    textbox = OxmlElement("v:textbox")
    textbox_content = OxmlElement("w:txbxContent")
    textbox_p = OxmlElement("w:p")
    textbox_r = OxmlElement("w:r")
    textbox_t = OxmlElement("w:t")
    textbox_t.text = "文本框委托人：{{client_name}}"
    textbox_r.append(textbox_t)
    textbox_p.append(textbox_r)
    textbox_content.append(textbox_p)
    textbox.append(textbox_content)
    shape.append(textbox)
    pict.append(shape)
    textbox_run._r.append(pict)
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "被评估单位：{{subject_name}}"
    document.sections[0].header.paragraphs[0].text = "报告：{{report_no}}"
    document.sections[0].footer.paragraphs[0].text = "基准日：{{valuation_date}}"

    template_bytes = _document_bytes(document)
    unresolved = unresolved_docx_variables(template_bytes, {}, {})
    assert {
        "client_name",
        "subject_name",
        "report_no",
        "valuation_date",
    }.issubset(unresolved)

    output = render_docx_template(
        template_bytes,
        {
            "CLIENT": "甲方公司",
            "SUBJECT": "乙方公司",
            "REPORT_NO": "评报字〔2026〕001号",
            "VALUATION_DATE": "2026-12-31",
        },
        {
            "client_name": "CLIENT",
            "subject_name": "SUBJECT",
            "report_no": "REPORT_NO",
            "valuation_date": "VALUATION_DATE",
        },
    )
    rendered = Document(BytesIO(output))
    assert rendered.paragraphs[0].text == "委托人：甲方公司"
    assert rendered.tables[0].cell(0, 0).text == "被评估单位：乙方公司"
    assert rendered.sections[0].header.paragraphs[0].text == (
        "报告：评报字〔2026〕001号"
    )
    assert rendered.sections[0].footer.paragraphs[0].text == (
        "基准日：2026-12-31"
    )
    textbox_values = rendered.element.xpath(".//w:txbxContent//w:t")
    assert [item.text for item in textbox_values] == ["文本框委托人：甲方公司"]


def test_chapter_docx_render_inserts_markdown_table_after_page_break_heading() -> None:
    document = Document()
    heading = document.add_heading("评估结论", level=1)
    heading.paragraph_format.page_break_before = True
    document.add_paragraph("后续模板固定说明")

    output = render_docx_with_chapter_sections(
        _document_bytes(document),
        {},
        {},
        [
            {
                "section_code": "CONCLUSION",
                "section_name": "评估结论",
                "ordinal": 1,
                "content_markdown": (
                    "经专业人员复核，形成如下事实汇总。\n\n"
                    "| 项目 | 金额（万元） |\n"
                    "| --- | --- |\n"
                    "| 账面价值 | 100.00 |"
                ),
            }
        ],
    )
    rendered = Document(BytesIO(output))
    rendered_heading = next(
        paragraph
        for paragraph in rendered.paragraphs
        if paragraph.text == "评估结论"
    )
    assert rendered_heading.paragraph_format.page_break_before is True
    assert "经专业人员复核，形成如下事实汇总。" in [
        paragraph.text for paragraph in rendered.paragraphs
    ]
    assert len(rendered.tables) == 1
    assert rendered.tables[0].rows[1].cells[0].text == "账面价值"
    assert rendered.tables[0].rows[1].cells[1].text == "100.00"
    assert "后续模板固定说明" in [
        paragraph.text for paragraph in rendered.paragraphs
    ]


def _document_bytes(document: Document) -> bytes:
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def test_docx_source_extraction_preserves_textbox_evidence_locator() -> None:
    from docx.oxml import OxmlElement

    document = Document()
    document.add_heading("第三部分 资产评估说明", level=1)
    paragraph = document.add_paragraph()
    run = paragraph.add_run()
    pict = OxmlElement("w:pict")
    shape = OxmlElement("v:shape")
    textbox = OxmlElement("v:textbox")
    content = OxmlElement("w:txbxContent")
    textbox_paragraph = OxmlElement("w:p")
    textbox_run = OxmlElement("w:r")
    textbox_text = OxmlElement("w:t")
    textbox_text.text = "评估基准日：2026-06-30"
    textbox_run.append(textbox_text)
    textbox_paragraph.append(textbox_run)
    content.append(textbox_paragraph)
    textbox.append(content)
    shape.append(textbox)
    pict.append(shape)
    run._r.append(pict)

    blocks = extract_source_blocks("source.docx", _document_bytes(document))
    evidence = next(
        block for block in blocks if block.block_type == "textbox_paragraph"
    )
    assert evidence.text == "评估基准日：2026-06-30"
    assert evidence.locator["part"] == "body_textbox"
    assert evidence.locator["section"] == "第三部分 资产评估说明"


def test_document_scope_inference_recognizes_labeled_period_formats() -> None:
    suggestions = infer_document_scope(
        [
            SourceBlock("报告期：2025", {"line": 1}),
            SourceBlock("财务报表期间：FY2024", {"line": 2}),
            SourceBlock("评估期间：2025年1月1日至2025年12月31日", {"line": 3}),
        ]
    )
    assert [item["value"] for item in suggestions["period_candidates"]] == [
        "2025",
        "FY2024",
        "2025年1月1日至2025年12月31日",
    ]
    assert all(
        item["source_locator"] == {"line": index}
        for index, item in enumerate(suggestions["period_candidates"], 1)
    )
    assert suggestions["requires_professional_confirmation"] is True


def test_source_location_matcher_handles_excel_word_and_pdf_locators() -> None:
    assert source_location_matches(
        {"sheet": "基础信息", "row": 2, "cells": ["A2", "B2"]},
        "B2",
    )
    assert source_location_matches(
        {"sheet": "基础信息", "row": 2, "cells": ["A2", "B2"]},
        "B2:B5",
    )
    assert source_location_matches(
        {"sheet": "基础信息", "row": 2, "cells": ["A2", "B2"]},
        "第2列",
    )
    assert not source_location_matches(
        {"sheet": "基础信息", "row": 2, "cells": ["A2", "B2"]},
        "C列",
    )
    assert source_location_matches({"table": 1, "row": 2}, "表1第2行")
    assert not source_location_matches({"table": 1, "row": 2}, "表1第3行")
    assert source_location_matches({"paragraph": 4}, "第4段")
    assert source_location_matches({"page": 3}, "第3页")
    assert not source_location_matches({"page": 3}, "第4页")


def test_confirmed_mapping_source_location_restricts_target_cell() -> None:
    blocks = [
        SourceBlock(
            "项目 | 评估基准日",
            {"sheet": "基本信息", "row": 1, "cells": ["A1", "B1"]},
            "row",
        ),
        SourceBlock(
            "基准日 | 2025-12-31",
            {"sheet": "基本信息", "row": 2, "cells": ["A2", "B2"]},
            "row",
        ),
        SourceBlock(
            "其他日期 | 2024-12-31",
            {"sheet": "基本信息", "row": 3, "cells": ["A3", "B3"]},
            "row",
        ),
    ]
    proposals = propose_field_matches(
        blocks,
        [
            {
                "field_code": "VALUATION_DATE",
                "field_name": "评估基准日",
                "dictionary_aliases": ["评估基准日"],
                "mapping_configs": [
                    {
                        "aliases": ["评估基准日"],
                        "extraction_method": "表头匹配",
                        "source_sheet_or_section": "基本信息",
                        "source_location": "B2",
                    }
                ],
            }
        ],
    )
    assert len(proposals) == 1
    assert proposals[0].value == "2025-12-31"
    assert proposals[0].source_locator == {
        "sheet": "基本信息",
        "row": 2,
        "cells": ["A2", "B2"],
    }


def test_chapter_renderer_preserves_escaped_pipe_in_markdown_table() -> None:
    source = Document()
    source.add_heading("评估结论", level=1)
    buffer = BytesIO()
    source.save(buffer)

    rendered = render_docx_with_chapter_sections(
        buffer.getvalue(),
        {},
        {},
        [
            {
                "section_code": "CONCLUSION",
                "section_name": "评估结论",
                "ordinal": 1,
                "content_markdown": (
                    "| 指标 | 说明 |\n"
                    "| --- | --- |\n"
                    "| 收益率 | 12\\|13% |\n"
                    "| 路径 | C:\\项目\\资料 |"
                ),
            }
        ],
    )
    output = Document(BytesIO(rendered))
    assert output.tables[0].rows[1].cells[1].text == "12|13%"
    assert output.tables[0].rows[2].cells[1].text == "C:\\项目\\资料"


def test_chapter_renderer_uses_backslash_parity_for_table_delimiters() -> None:
    source = Document()
    source.add_heading("评估结论", level=1)
    buffer = BytesIO()
    source.save(buffer)

    rendered = render_docx_with_chapter_sections(
        buffer.getvalue(),
        {},
        {},
        [
            {
                "section_code": "CONCLUSION",
                "section_name": "评估结论",
                "ordinal": 1,
                "content_markdown": (
                    "| 类型 | 路径 | 说明 |\n"
                    "| --- | --- | --- |\n"
                    r"| 双反斜杠 | C:\\|项目目录 | 分隔符应生效 |"
                ),
            }
        ],
    )
    output = Document(BytesIO(rendered))
    assert output.tables[0].rows[1].cells[1].text == "C:\\"
    assert output.tables[0].rows[1].cells[2].text == "项目目录"


def test_chapter_renderer_preserves_consecutive_backslashes_not_before_pipe() -> None:
    source = Document()
    source.add_heading("评估结论", level=1)
    buffer = BytesIO()
    source.save(buffer)

    rendered = render_docx_with_chapter_sections(
        buffer.getvalue(),
        {},
        {},
        [
            {
                "section_code": "CONCLUSION",
                "section_name": "评估结论",
                "ordinal": 1,
                "content_markdown": (
                    "| 类型 | 路径 |\\n"
                    "| --- | --- |\\n"
                    r"| Windows 路径 | C:\\\\项目\\\\资料 |"
                ),
            }
        ],
    )
    output = Document(BytesIO(rendered))
    assert output.tables[0].rows[1].cells[1].text == "C:\\\\项目\\\\资料"


def test_chapter_renderer_rejects_markdown_table_rows_with_wrong_width() -> None:
    import pytest

    source = Document()
    source.add_heading("评估结论", level=1)
    buffer = BytesIO()
    source.save(buffer)

    with pytest.raises(ValueError, match="different number of cells"):
        render_docx_with_chapter_sections(
            buffer.getvalue(),
            {},
            {},
            [
                {
                    "section_code": "CONCLUSION",
                    "section_name": "评估结论",
                    "ordinal": 1,
                    "content_markdown": (
                        "| 指标 | 说明 |\n"
                        "| --- | --- |\n"
                        "| 收益率 | 12% | 多余单元格 |"
                    ),
                }
            ],
        )
