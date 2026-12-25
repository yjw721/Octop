from __future__ import annotations

from io import BytesIO

from docx import Document

from octop.infra.asset_review.template_registry import (
    inspect_docx_template,
    suggest_variable_mappings,
)


def test_inspect_docx_collects_variables_from_body_tables_headers_and_footers() -> None:
    document = Document()
    document.add_heading("评估基本事项", level=1)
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
    assert set(names) == {"client_name", "valuation_date", "report_no", "report_date"}
    assert names["client_name"]["occurrence_count"] == 1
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
    assert result["report_date"] == ["REPORT_DATE"]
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
