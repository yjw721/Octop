from __future__ import annotations

from io import BytesIO

from docx import Document
from openpyxl import Workbook

from octop.infra.asset_review.template_engine import (
    build_template_import,
    inspect_docx_template,
    read_field_dictionary,
)


def _dictionary_workbook() -> bytes:
    workbook = Workbook()
    fields = workbook.active
    fields.title = "02_数据字典"
    fields.append(["字段编码", "字段中文名称", "英文/系统字段名（可选）", "业务定义/统计口径",
                   "数据域", "数据类型", "单位", "币种", "精度/小数位",
                   "是否允许为空", "标准化/清洗规则", "敏感等级", "适用业务类型",
                   "权威来源/来源优先级", "关联规则ID", "业务负责人", "确认状态", "备注"])
    fields.append(["EXAMPLE_DEMO", "示例字段", "demo", "不应导入", "测试", "Text", None, None, None,
                   "是", None, None, None, None, None, None, "待确认", None])
    fields.append(["VALUATION_DATE", "评估基准日", "valuation_date", "报告基准日",
                   "项目基础", "Date", None, None, None, "否", "YYYY-MM-DD",
                   "L2", "商誉减值测试", "委托合同", "RULE-002", "业务负责人", "已确认", None])
    chapters = workbook.create_sheet("09_报告章节映射")
    chapters.append(["模板ID", "业务类型", "报告模板名称/版本", "章节编码", "章节名称",
                     "章节属性", "所需统一字段编码", "资料来源/证据", "生成方式"])
    chapters.append(["TPL-EV-01", "企业价值评估", "企业价值报告V1", "CH-01",
                     "评估目的", "必备", "BIZ_PURPOSE", "委托合同", "辅助生成"])
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def _template_docx() -> bytes:
    document = Document()
    document.add_heading("评估报告", level=1)
    document.sections[0].header.paragraphs[0].text = "委托人：{{client_name}}"
    document.add_paragraph("评估基准日：{{valuation_date}}")
    document.add_paragraph("商誉余额：{{goodwill_book_balance}}")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "委托人"
    table.cell(0, 1).text = "{{client_name}}"
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def test_dictionary_import_skips_example_rows_and_preserves_confirmed_status() -> None:
    fields = read_field_dictionary(_dictionary_workbook(), source_document_id="dictionary-doc")
    assert len(fields) == 1
    assert fields[0]["field_code"] == "VALUATION_DATE"
    assert fields[0]["system_name"] == "valuation_date"
    assert fields[0]["confirmation_status"] == "confirmed"
    assert fields[0]["nullable"] is False
    assert fields[0]["source_document_id"] == "dictionary-doc"


def test_docx_inspection_extracts_sections_and_placeholder_locations() -> None:
    result = inspect_docx_template(
        _template_docx(), template_name="Goodwill report", template_code="GOODWILL_V1",
        business_type="商誉减值测试",
    )
    assert result["structure"]["sections"][0]["title"] == "评估报告"
    assert {item["placeholder_key"] for item in result["placeholders"]} == {
        "valuation_date", "goodwill_book_balance", "client_name"
    }
    assert any(
        occurrence["container"] == "table_cell"
        for item in result["placeholders"] for occurrence in item["occurrences"]
    )
    assert any(
        occurrence["container"] == "header_paragraph"
        for item in result["placeholders"] for occurrence in item["occurrences"]
    )


def test_template_import_maps_by_system_name_and_does_not_import_unrelated_chapters() -> None:
    result = build_template_import(
        docx_bytes=_template_docx(),
        dictionary_xlsx_bytes=_dictionary_workbook(),
        template_name="Goodwill report",
        template_code="GOODWILL_V1",
        business_type="商誉减值测试",
        template_document_id="template-doc",
        dictionary_document_id="dictionary-doc",
    )
    mappings = {item["placeholder_key"]: item for item in result["field_mappings"]}
    assert mappings["valuation_date"]["field_code"] == "VALUATION_DATE"
    assert mappings["valuation_date"]["mapping_status"] == "mapped"
    assert mappings["goodwill_book_balance"]["mapping_status"] == "dictionary_missing"
    assert result["chapter_mapping_status"] == "no_matching_rows"
    assert result["chapter_mappings"] == []
    assert result["missing_dictionary_fields"][0]["placeholder_key"] in {
        "goodwill_book_balance", "client_name"
    }
