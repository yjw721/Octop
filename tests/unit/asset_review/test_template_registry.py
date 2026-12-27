from __future__ import annotations

from io import BytesIO
import zipfile

from docx import Document
from docx.oxml import OxmlElement

import octop.infra.asset_review.template_registry as template_registry

from octop.infra.asset_review.template_registry import (
    inspect_docx_template,
    suggest_variable_mappings,
)


def test_inspect_docx_collects_variables_from_body_tables_headers_footers_and_textboxes() -> None:
    document = Document()
    document.add_heading("评估基本事项", level=1)
    textbox_paragraph = document.add_paragraph()
    textbox_run = textbox_paragraph.add_run()
    pict = OxmlElement("w:pict")
    shape = OxmlElement("v:shape")
    textbox = OxmlElement("v:textbox")
    textbox_content = OxmlElement("w:txbxContent")
    textbox_p = OxmlElement("w:p")
    textbox_r = OxmlElement("w:r")
    textbox_t = OxmlElement("w:t")
    textbox_t.text = "文本框变量：{{text_box_field}}"
    textbox_r.append(textbox_t)
    textbox_p.append(textbox_r)
    textbox_content.append(textbox_p)
    textbox.append(textbox_content)
    shape.append(textbox)
    pict.append(shape)
    textbox_run._r.append(pict)
    paragraph = document.add_paragraph()
    paragraph.add_run("委托人：{{client_")
    paragraph.add_run("name}}")
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "评估基准日 {{valuation_date}}"
    document.sections[0].header.paragraphs[0].text = "报告编号 {{report_no}}"
    document.sections[0].footer.paragraphs[0].text = "报告日 {{report_date}}"
    output = BytesIO()
    document.save(output)

    result = inspect_docx_template(output.getvalue())
    names = {item["name"]: item for item in result["variables"]}
    assert set(names) == {
        "client_name",
        "valuation_date",
        "report_no",
        "report_date",
        "text_box_field",
    }
    assert names["client_name"]["occurrence_count"] == 1
    assert names["text_box_field"]["occurrence_count"] == 1
    assert names["text_box_field"]["occurrences"][0]["textbox_paragraph"] == 1
    assert result["structure"]["table_count"] == 1
    assert any(item["text"] == "评估基本事项" for item in result["structure"]["headings"])


def test_variable_suggestions_only_return_exact_confirmed_dictionary_identifiers() -> None:
    result = suggest_variable_mappings(
        ["valuation_date", "valuation_conclusion", "report_date", "similar_name"],
        [
            {
                "review_state": "confirmed",
                "payload": {
                    "标准字段编码（Field Code）": "VALUATION_DATE",
                    "英文/系统字段名（可选）": "valuation_date",
                },
            },
            {
                "review_state": "pending",
                "payload": {
                    "标准字段编码（Field Code）": "REPORT_DATE",
                    "英文/系统字段名（可选）": "report_date",
                },
            },
        ],
    )
    assert result["valuation_date"] == ["VALUATION_DATE"]
    assert result["valuation_conclusion"] == []
    assert result["report_date"] == []
    assert result["similar_name"] == []


def test_inspect_docx_collects_placeholders_from_nested_tables() -> None:
    document = Document()
    outer = document.add_table(rows=1, cols=1)
    nested = outer.cell(0, 0).add_table(rows=1, cols=1)
    nested.cell(0, 0).text = "嵌套表格变量 {{nested_value}}"
    output = BytesIO()
    document.save(output)

    result = inspect_docx_template(output.getvalue())
    variables = {item["name"] for item in result["variables"]}
    assert "nested_value" in variables


def test_variable_suggestions_use_canonical_codes_and_configured_name_columns() -> None:
    result = suggest_variable_mappings(
        ["impairment_rate", "FIELD_IMPAIRMENT_RATE"],
        [
            {
                "review_state": "confirmed",
                "canonical_field_code": "FIELD_IMPAIRMENT_RATE",
                "payload": {"机构自定义英文别名": "impairment_rate"},
            }
        ],
        field_code_columns=("机构字段编码",),
        field_name_columns=("机构自定义英文别名",),
    )

    assert result == {
        "impairment_rate": ["FIELD_IMPAIRMENT_RATE"],
        "FIELD_IMPAIRMENT_RATE": ["FIELD_IMPAIRMENT_RATE"],
    }



def test_inspect_docx_rejects_non_zip_payload() -> None:
    import pytest

    with pytest.raises(ValueError, match="不是有效的 OOXML"):
        inspect_docx_template(b"not-a-docx")


def test_inspect_docx_rejects_archive_without_required_parts() -> None:
    import pytest

    output = BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("readme.txt", "not an OOXML document")

    with pytest.raises(ValueError, match="缺少必要的 OOXML"):
        inspect_docx_template(output.getvalue())


def test_inspect_docx_rejects_unsafe_archive_paths() -> None:
    import pytest

    output = BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")
        archive.writestr("../outside.xml", "unsafe")

    with pytest.raises(ValueError, match="不安全的 ZIP 路径"):
        inspect_docx_template(output.getvalue())


def test_inspect_docx_enforces_compressed_size_limit(monkeypatch) -> None:
    import pytest

    document = Document()
    output = BytesIO()
    document.save(output)
    monkeypatch.setattr(template_registry, "_MAX_DOCX_BYTES", 1)

    with pytest.raises(ValueError, match="50 MiB 安全上限"):
        inspect_docx_template(output.getvalue())



def test_inspect_docx_bounds_total_placeholder_occurrences(monkeypatch) -> None:
    import pytest

    document = Document()
    document.add_paragraph("{{first}} {{second}}")
    output = BytesIO()
    document.save(output)
    monkeypatch.setattr(template_registry, "_MAX_VARIABLE_OCCURRENCES", 1)

    with pytest.raises(ValueError, match="变量出现次数超过安全限制"):
        inspect_docx_template(output.getvalue())


def test_inspect_docx_bounds_table_cell_inspection(monkeypatch) -> None:
    import pytest

    document = Document()
    document.add_table(rows=1, cols=1)
    output = BytesIO()
    document.save(output)
    monkeypatch.setattr(template_registry, "_MAX_TABLE_CELLS", 0)

    with pytest.raises(ValueError, match="表格单元格数量超过安全限制"):
        inspect_docx_template(output.getvalue())


def test_inspect_docx_rejects_duplicate_archive_member_paths() -> None:
    import pytest

    output = BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")
        archive.writestr("word/document.xml", "<document/>")

    with pytest.raises(ValueError, match="重复的 ZIP 成员路径"):
        inspect_docx_template(output.getvalue())



def test_inspect_docx_rejects_overlong_placeholder_names() -> None:
    import pytest

    document = Document()
    document.add_paragraph("{{" + "x" * 129 + "}}")
    output = BytesIO()
    document.save(output)

    with pytest.raises(ValueError, match="变量名称超过 128 个字符"):
        inspect_docx_template(output.getvalue())


def test_inspect_docx_does_not_join_multiline_placeholder_tokens() -> None:
    document = Document()
    document.add_paragraph("{{first_line\nsecond_line}}")
    output = BytesIO()
    document.save(output)

    result = inspect_docx_template(output.getvalue())
    assert result["variable_count"] == 0



def test_inspect_docx_recognizes_goodwill_report_and_explanation_placeholders() -> None:
    document = Document()
    document.add_paragraph(
        "{{client_name}} {{client_short_name}} {{property_holder_name}} "
        "{{valuation_date}} {{appraisal_method_selected}}"
    )
    document.add_paragraph(
        "{{conclusion_adopted_method}} {{valuation_conclusion}} "
        "{{report_date}} {{report_cover_date}} {{appraisal_report_no}}"
    )
    document.add_paragraph(
        "{{client_legal_address}} {{client_legal_representative}} "
        "{{client_registered_capital}} {{client_credit_code}} "
        "{{client_establish_date}} {{client_enterprise_type}} {{client_business_scope}}"
    )
    document.add_paragraph(
        "{{property_holder_legal_address}} {{property_holder_legal_representative}} "
        "{{property_holder_registered_capital}} {{property_holder_credit_code}} "
        "{{property_holder_establish_date}} {{property_holder_enterprise_type}} "
        "{{property_holder_business_scope}}"
    )
    document.add_paragraph(
        "{{evaluated_entity_mgmt_structure}} {{goodwill_asset_group_type}} "
        "{{goodwill_asset_group_operation_analysis}} {{goodwill_initial_amount}} "
        "{{goodwill_book_balance}}"
    )
    table = document.add_table(rows=1, cols=3)
    table.cell(0, 0).text = "{{pre2_revenue}} {{pre2_total_asset}} {{pre2_net_asset}}"
    table.cell(0, 1).text = "{{pre1_revenue}} {{pre1_total_asset}} {{pre1_net_asset}} {{pre1_total_profit}}"
    table.cell(0, 2).text = "{{base_revenue}} {{pre2_net_profit}} {{pre1_net_profit}}"
    document.sections[0].header.paragraphs[0].text = "{{pre2_year}} {{pre1_year}} {{base_year}}"
    output = BytesIO()
    document.save(output)

    result = inspect_docx_template(output.getvalue())
    names = {item["name"] for item in result["variables"]}
    assert {
        "client_name",
        "client_short_name",
        "property_holder_name",
        "valuation_date",
        "appraisal_method_selected",
        "conclusion_adopted_method",
        "valuation_conclusion",
        "report_date",
        "report_cover_date",
        "appraisal_report_no",
        "pre2_revenue",
        "pre1_revenue",
        "base_revenue",
        "pre2_year",
        "pre1_year",
        "base_year",
        "client_legal_address",
        "client_legal_representative",
        "client_registered_capital",
        "client_credit_code",
        "client_establish_date",
        "client_enterprise_type",
        "client_business_scope",
        "property_holder_legal_address",
        "property_holder_legal_representative",
        "property_holder_registered_capital",
        "property_holder_credit_code",
        "property_holder_establish_date",
        "property_holder_enterprise_type",
        "property_holder_business_scope",
        "evaluated_entity_mgmt_structure",
        "goodwill_asset_group_type",
        "goodwill_asset_group_operation_analysis",
        "goodwill_initial_amount",
        "goodwill_book_balance",
        "pre2_total_asset",
        "pre1_total_asset",
        "pre2_net_asset",
        "pre1_net_asset",
        "pre1_total_profit",
        "pre2_net_profit",
        "pre1_net_profit",
    }.issubset(names)
