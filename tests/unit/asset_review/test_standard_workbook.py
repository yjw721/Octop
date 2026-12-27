"""Tests for the institution workbook parser."""

from __future__ import annotations

import zipfile
from io import BytesIO

import pytest
from openpyxl import Workbook

from octop.infra.asset_review.standard_workbook import (
    WorkbookImportProfile,
    parse_standard_workbook,
)


def _workbook_bytes() -> bytes:
    workbook = Workbook()
    overview = workbook.active
    overview.title = "00_总览"
    overview.append(["总览说明"])
    sheet = workbook.create_sheet("02_数据字典")
    sheet.append(["标题"])
    sheet.append(["说明"])
    sheet.append(["填写提示"])
    sheet.append(["填写责任", "评估机构填写", "双方协同", "评估机构填写"])
    sheet.append(["标准字段编码（Field Code）", "字段中文名称", "数据类型", "确认状态"])
    sheet.append(["EXAMPLE", "示例字段", "文本", "已确认"])
    sheet.append(["FIELD_A", "评估基准日", "日期", "待机构确认"])
    sheet.append(["FIELD_B", "评估结论", "Decimal", "待机构确认"])
    sample = workbook.create_sheet("18_填写样例")
    sample.append(["示例内容"])
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def test_default_profile_maps_all_institution_workbook_v22_roles() -> None:
    workbook = Workbook()
    workbook.remove(workbook.active)
    expected_roles = {
        "01_项目范围": "project_scope",
        "02_数据字典": "dictionary",
        "03_字段映射": "field_mapping",
        "04_字段关系": "field_relation",
        "05_CEL审核规则": "cel_rule",
        "06_计算校验规则": "calculation_rule",
        "07_金标准项目": "gold_standard_project",
        "08_审核问题标注": "review_issue_annotation",
        "09_报告章节映射": "report_section_mapping",
        "10_知识库目录": "knowledge_base_catalog",
        "11_流程与权限": "workflow_permission",
        "12_审核问题状态机": "issue_state_machine",
        "13_文件样本清单": "file_sample",
        "14_验收指标": "acceptance_metric",
        "15_例外事项": "exception",
        "16_版本变更": "version_change",
        "17_交付检查清单": "delivery_checklist",
        "19_受控词表": "controlled_vocabulary",
        "20_准则规则表": "standard_rule",
    }
    workbook.create_sheet("00_总览").append(["总览"])
    workbook.create_sheet("18_填写样例").append(["示例"])
    for sheet_name in expected_roles:
        sheet = workbook.create_sheet(sheet_name)
        if sheet_name == "02_数据字典":
            sheet.append(["标准字段编码（Field Code）", "字段中文名称", "数据类型"])
            sheet.append(["FIELD_A", "评估基准日", "日期"])
        elif sheet_name == "03_字段映射":
            sheet.append(["映射ID", "目标标准字段编码（Field Code）", "源字段名称"])
            sheet.append(["MAP_A", "FIELD_A", "基准日"])
        elif sheet_name == "09_报告章节映射":
            sheet.append(["模板ID", "章节编码", "章节名称"])
            sheet.append(["TPL-001", "CH-001", "基本事项"])
        elif sheet_name == "19_受控词表":
            sheet.append(["词表类型", "取值", "含义说明", "适用字段"])
            sheet.append(["确认状态", "已确认", "专业人员确认通过", "全部"])
        else:
            sheet.append(["记录ID", "名称", "说明"])
            sheet.append([f"{sheet_name}_001", "测试记录", "测试数据"])

    output = BytesIO()
    workbook.save(output)
    result = parse_standard_workbook(output.getvalue(), "institution-v2.2.xlsx")

    assert result["summary"]["sheet_roles"] == expected_roles
    assert result["summary"]["sheet_count"] == len(expected_roles)
    assert result["summary"]["item_count"] == len(expected_roles)
    assert result["summary"]["excluded_sheets"] == ["00_总览", "18_填写样例"]
    assert not any(
        warning["code"] == "unknown_dictionary_reference"
        for warning in result["summary"]["warnings"]
    )


def test_parser_validates_report_section_field_references() -> None:
    workbook = Workbook()
    workbook.remove(workbook.active)
    dictionary = workbook.create_sheet("02_数据字典")
    dictionary.append(["标准字段编码（Field Code）", "字段中文名称", "数据类型"])
    dictionary.append(["FIELD_A", "评估基准日", "日期"])
    chapters = workbook.create_sheet("09_报告章节映射")
    chapters.append(["模板编码", "业务类型", "章节编码", "章节名称", "所需统一字段编码"])
    chapters.append(["GOODWILL", "goodwill_impairment", "C1", "基本事项", "field_a，FIELD_MISSING"])

    output = BytesIO()
    workbook.save(output)
    result = parse_standard_workbook(output.getvalue(), "chapter-reference.xlsx")

    warnings = [
        warning
        for warning in result["summary"]["warnings"]
        if warning["code"] == "unknown_dictionary_reference"
    ]
    assert len(warnings) == 1
    assert "FIELD_MISSING" in warnings[0]["message"]
    assert warnings[0]["row_number"] == 2


def test_parser_skips_metadata_and_example_rows_and_keeps_source_status() -> None:
    result = parse_standard_workbook(_workbook_bytes(), "institution.xlsx")
    assert result["summary"]["sheet_count"] == 1
    assert result["summary"]["item_count"] == 2
    assert result["summary"]["excluded_sheets"] == ["00_总览", "18_填写样例"]
    first = result["items"][0]
    assert first["row_number"] == 7
    assert first["item_key"] == "字段编码=FIELD_A"
    assert first["source_status"] == "待机构确认"
    assert first["review_state"] == "pending"
    assert first["responsibility"][1] == "评估机构填写"


def test_parser_persists_deterministic_import_profile_snapshot() -> None:
    content = _workbook_bytes()
    first = parse_standard_workbook(content, "institution.xlsx")["summary"]
    second = parse_standard_workbook(content, "institution.xlsx")["summary"]
    changed = parse_standard_workbook(
        content,
        "institution.xlsx",
        profile={"status_column_priority": ["确认状态"]},
    )["summary"]

    assert first["profile_schema_version"] == 3
    assert isinstance(first["profile_snapshot"]["sheet_roles"]["dictionary"], list)
    assert first["profile_snapshot"]["max_workbook_bytes"] == 20 * 1024 * 1024
    assert first["profile_snapshot"]["role_composite_key_columns"]["report_section_mapping"] == [
        ["模板ID", "模板编码", "Template ID"],
        ["章节编码", "Chapter Code"],
    ]
    assert first["profile_snapshot"]["reference_prefixes"]["dictionary"]["cel_rule"] == [
        "RULE-"
    ]
    assert first["profile_sha256"] == second["profile_sha256"]
    assert first["profile_sha256"] != changed["profile_sha256"]


def test_parser_reports_all_v22_role_coverage_and_cross_sheet_aliases() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    dictionary.append(["标准字段编码（Field Code）", "字段中文名称", "数据类型"])
    dictionary.append(["FIELD_A", "评估基准日", "日期"])

    relation = workbook.create_sheet("04_字段关系")
    relation.append(["关系ID", "源字段编码", "目标字段编码"])
    relation.append(["REL_001", "FIELD_MISSING", "FIELD_MISSING_TARGET"])

    output = BytesIO()
    workbook.save(output)
    result = parse_standard_workbook(output.getvalue(), "institution-v2.2.xlsx")

    coverage = result["summary"]["role_coverage"]
    assert coverage["dictionary"]["present"] is True
    assert coverage["field_relation"]["present"] is True
    assert coverage["cel_rule"]["present"] is False
    assert "cel_rule" in result["summary"]["missing_optional_roles"]
    errors = [
        item for item in result["summary"]["warnings"]
        if item["code"] == "unknown_cross_sheet_reference"
    ]
    assert {(item["target_role"], item["reference"]) for item in errors} == {
        ("dictionary", "FIELD_MISSING"),
        ("dictionary", "FIELD_MISSING_TARGET"),
    }


def test_parser_uses_actual_v22_rule_and_chapter_reference_columns() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    dictionary.append(["标准字段编码（Field Code）", "字段中文名称", "关联规则ID"])
    dictionary.append(["BIZ_PURPOSE", "评估目的", "STD-008;RULE-001"])

    rules = workbook.create_sheet("05_CEL审核规则")
    rules.append(["规则ID", "输入字段编码", "金标准案例ID"])
    rules.append(["RULE-001", "report.purpose", "待确认"])

    standards = workbook.create_sheet("20_准则规则表")
    standards.append(["规则ID", "来源文件", "文号"])
    standards.append(["STD-008", "资产评估基本准则", ""])

    chapters = workbook.create_sheet("09_报告章节映射")
    chapters.append(
        ["模板ID", "业务类型", "章节编码", "章节名称", "所需统一字段编码", "章节审核规则ID"]
    )
    chapters.append(
        ["TPL-001", "企业价值评估", "CH-01", "评估目的", "BIZ_PURPOSE", "STD-008;RULE-001"]
    )

    exceptions = workbook.create_sheet("15_例外事项")
    exceptions.append(["exception_id", "关联规则ID", "关联金标准case_id"])
    exceptions.append(["EXC-001", "STD-008;RULE-001", "待确认"])

    output = BytesIO()
    workbook.save(output)
    result = parse_standard_workbook(output.getvalue(), "institution-v2.2.xlsx")

    chapter = next(
        item for item in result["items"] if item["sheet_role"] == "report_section_mapping"
    )
    assert chapter["item_key"] == "模板ID=TPL-001|章节编码=CH-01"
    assert not any(
        item["code"] == "unknown_cross_sheet_reference"
        and item["reference"] == "report.purpose"
        for item in result["summary"]["warnings"]
    )
    assert not any(
        item["code"] == "unknown_cross_sheet_reference"
        and item["reference"] in {"STD-008", "RULE-001", "report.purpose", "待确认"}
        for item in result["summary"]["warnings"]
    )
    assert result["summary"]["technical_rule_count"] == 1
    assert result["summary"]["technical_rule_pending_count"] == 1
    assert result["summary"]["reference_edge_count"] > 0
    assert any(
        edge["source_role"] == "dictionary" and edge["target_role"] == "cel_rule"
        for edge in result["summary"]["reference_graph"]
    )


def test_parser_blocks_v22_unresolved_field_and_rule_placeholders() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    dictionary.append(["标准字段编码（Field Code）", "字段中文名称", "关联规则ID"])
    dictionary.append(["FIELD_A", "评估基准日", "STD-008;RULE-001"])

    rules = workbook.create_sheet("05_CEL审核规则")
    rules.append(["规则ID", "金标准案例ID"])
    rules.append(["RULE-001", "待确认"])

    standards = workbook.create_sheet("20_准则规则表")
    standards.append(["规则ID", "来源文件"])
    standards.append(["STD-008", "资产评估基本准则"])

    chapters = workbook.create_sheet("09_报告章节映射")
    chapters.append(["模板ID", "章节编码", "所需统一字段编码", "章节审核规则ID"])
    chapters.append(["TPL-001", "CH-01", "待确认", "STD-008;RULE-001"])

    exceptions = workbook.create_sheet("15_例外事项")
    exceptions.append(["exception_id", "关联规则ID", "关联金标准case_id"])
    exceptions.append(["EXC-001", "STD-008;RULE-?", "待确认"])

    output = BytesIO()
    workbook.save(output)
    result = parse_standard_workbook(output.getvalue(), "institution-v2.2.xlsx")

    diagnostics = result["summary"]["warnings"]
    assert any(
        item["code"] == "unknown_dictionary_reference" and item["reference"] == "待确认"
        for item in diagnostics
    )
    assert any(
        item["code"] == "unknown_cross_sheet_reference"
        and item["reference"] == "RULE-?"
        and item["target_role"] == "cel_rule"
        for item in diagnostics
    )
    assert not any(
        item.get("reference") == "待确认" and item.get("target_role") == "gold_standard_project"
        for item in diagnostics
    )
    assert result["summary"]["blocking_error_count"] == 2


def test_parser_validates_v22_cross_sheet_references() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    dictionary.append(["标准字段编码（Field Code）", "字段中文名称", "数据类型"])
    dictionary.append(["FIELD_A", "评估基准日", "日期"])

    rules = workbook.create_sheet("05_CEL审核规则")
    rules.append(["规则ID", "输入字段编码", "金标准案例ID"])
    rules.append(["RULE_001", "FIELD_MISSING", "CASE_MISSING"])

    cases = workbook.create_sheet("07_金标准项目")
    cases.append(["case_id", "项目类型", "评估方法"])
    cases.append(["CASE_001", "企业价值评估", "收益法"])

    mappings = workbook.create_sheet("06_计算校验规则")
    mappings.append(["计算规则ID", "输入字段编码", "公式/代码"])
    mappings.append(["CALC_001", "FIELD_A;FIELD_MISSING", "x"])

    output = BytesIO()
    workbook.save(output)
    result = parse_standard_workbook(output.getvalue(), "institution-v2.2.xlsx")

    diagnostics = [
        item
        for item in result["summary"]["warnings"]
        if item["code"] == "unknown_cross_sheet_reference"
    ]
    assert {
        (item["target_role"], item["reference"]) for item in diagnostics
    } == {
        ("dictionary", "FIELD_MISSING"),
        ("gold_standard_project", "CASE_MISSING"),
    }
    assert result["summary"]["blocking_error_count"] == 2
    assert result["summary"]["error_count"] == 2
    assert result["summary"]["technical_rule_count"] == 2
    assert result["summary"]["technical_rule_pending_count"] == 2


def test_default_reference_columns_respect_custom_role_subset() -> None:
    profile = WorkbookImportProfile.from_mapping(
        {
            "sheet_roles": {
                "dictionary": ["Field Catalog"],
                "cel_rule": ["Review Rules"],
            }
        }
    )
    assert profile.reference_columns == {"dictionary": {"cel_rule": ("关联规则ID",)}}
    assert profile.reference_prefixes == {"dictionary": {"cel_rule": ("RULE-",)}}


def test_profile_composite_identity_columns_are_configurable() -> None:
    profile = WorkbookImportProfile.from_mapping(
        {
            "role_composite_key_columns": {
                "report_section_mapping": [["Template"], ["Chapter"]],
            }
        }
    )
    assert profile.role_composite_key_columns["report_section_mapping"] == (
        ("Template",),
        ("Chapter",),
    )
    with pytest.raises(ValueError, match="unknown role"):
        WorkbookImportProfile.from_mapping(
            {"role_composite_key_columns": {"unknown": [["ID"]]}}
        )


def test_profile_reference_prefixes_are_configurable_and_validated() -> None:
    profile = WorkbookImportProfile.from_mapping(
        {
            "reference_prefixes": {
                "exception": {"standard_rule": ["STD-", "STD_"]},
            }
        }
    )
    assert profile.reference_prefixes["exception"]["standard_rule"] == ("STD-", "STD_")
    with pytest.raises(ValueError, match="unknown target role"):
        WorkbookImportProfile.from_mapping(
            {"reference_prefixes": {"exception": {"unknown": ["X-"]}}}
        )


def test_profile_reference_columns_are_configurable_and_validated() -> None:
    profile = WorkbookImportProfile.from_mapping(
        {
            "reference_columns": {
                "field_mapping": {
                    "dictionary": ["Target Field", "Canonical Field"],
                }
            }
        }
    )
    assert profile.reference_columns["field_mapping"]["dictionary"] == (
        "Target Field",
        "Canonical Field",
    )
    with pytest.raises(ValueError, match="unknown target role"):
        WorkbookImportProfile.from_mapping(
            {
                "reference_columns": {
                    "field_mapping": {"unknown_role": ["Target Field"]},
                }
            }
        )


def test_parser_rejects_missing_required_dictionary_sheet() -> None:
    workbook = Workbook()
    workbook.active.title = "01_项目范围"
    output = BytesIO()
    workbook.save(output)
    with pytest.raises(ValueError, match="缺少必要工作表"):
        parse_standard_workbook(output.getvalue(), "institution.xlsx")


def test_parser_rejects_unsupported_extension() -> None:
    with pytest.raises(ValueError, match="仅支持 .xlsx"):
        parse_standard_workbook(_workbook_bytes(), "institution.xls")


def test_parser_prefers_professional_confirmation_over_rule_draft_status() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    for row in [
        ["标题"],
        ["说明"],
        ["填写提示"],
        ["填写责任", "评估机构填写"],
        ["标准字段编码（Field Code）", "字段中文名称"],
        ["示例", "示例"],
        ["FIELD_A", "基准日"],
    ]:
        dictionary.append(row)
    rules = workbook.create_sheet("05_CEL审核规则")
    for row in [
        ["标题"],
        ["说明"],
        ["填写提示"],
        ["填写责任", "评估机构填写", "评估机构填写"],
        ["规则ID", "规则状态", "专业确认状态"],
        ["示例", "草拟", "已确认"],
        ["RULE-001", "草拟", "待机构确认"],
    ]:
        rules.append(row)
    output = BytesIO()
    workbook.save(output)
    result = parse_standard_workbook(output.getvalue(), "institution.xlsx")
    rule = next(item for item in result["items"] if item["sheet_name"] == "05_CEL审核规则")
    assert rule["source_status"] == "待机构确认"


def test_mapping_reference_validation_uses_canonical_field_code_not_mapping_id() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    for row in [
        ["标题"],
        ["说明"],
        ["填写提示"],
        ["填写责任", "程序员填写", "评估机构填写"],
        ["映射ID", "标准字段编码（Field Code）", "字段中文名称"],
        ["示例ID", "EXAMPLE", "示例字段"],
        ["MAP-001", "FIELD_A", "评估基准日"],
    ]:
        dictionary.append(row)

    mappings = workbook.create_sheet("03_字段映射")
    for row in [
        ["标题"],
        ["说明"],
        ["填写提示"],
        ["填写责任", "评估机构填写", "程序员填写"],
        ["映射ID", "目标标准字段编码（Field Code）", "源字段名称"],
        ["示例映射", "EXAMPLE", "示例"],
        ["MAP-002", "FIELD_A", "基准日"],
    ]:
        mappings.append(row)

    output = BytesIO()
    workbook.save(output)
    result = parse_standard_workbook(output.getvalue(), "institution.xlsx")

    assert not any(
        warning["code"] == "unknown_dictionary_reference"
        for warning in result["summary"]["warnings"]
    )
    dictionary_row = next(item for item in result["items"] if item["sheet_name"] == "02_数据字典")
    assert dictionary_row["item_key"] == "字段编码=FIELD_A"


def test_v22_mapping_code_is_distinct_from_target_field_code() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    dictionary.append(["标准字段编码（Field Code）", "字段中文名称", "数据类型"])
    dictionary.append(["FIELD_A", "评估基准日"])

    mappings = workbook.create_sheet("03_字段映射")
    mappings.append(
        [
            "字段映射编码（Mapping Code）",
            "目标标准字段编码（Field Code）",
            "源字段名称/表头",
        ]
    )
    mappings.append(["MAP_001", "FIELD_A", "评估基准日"])

    output = BytesIO()
    workbook.save(output)
    result = parse_standard_workbook(output.getvalue(), "institution-v2.2.xlsx")

    mapping = next(item for item in result["items"] if item["sheet_role"] == "field_mapping")
    assert mapping["item_key"] == "字段映射编码（Mapping Code）=MAP_001"
    assert mapping["payload"]["目标标准字段编码（Field Code）"] == "FIELD_A"
    assert not any(
        item["code"] == "unknown_dictionary_reference"
        for item in result["summary"]["warnings"]
    )


def test_duplicate_dictionary_codes_share_the_same_stable_item_key() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    for row in [
        ["标题"],
        ["说明"],
        ["填写提示"],
        ["填写责任", "程序员填写", "评估机构填写"],
        ["映射ID", "标准字段编码（Field Code）", "字段中文名称"],
        ["MAP-EXAMPLE", "EXAMPLE", "示例字段"],
        ["MAP-001", "FIELD_DUP", "字段一"],
        ["MAP-002", "FIELD_DUP", "字段二"],
    ]:
        dictionary.append(row)
    output = BytesIO()
    workbook.save(output)

    result = parse_standard_workbook(output.getvalue(), "institution.xlsx")
    rows = [item for item in result["items"] if item["sheet_name"] == "02_数据字典"]
    duplicate_warnings = [
        warning
        for warning in result["summary"]["warnings"]
        if warning["code"] == "duplicate_item_key"
    ]
    assert rows[-2]["item_key"] == rows[-1]["item_key"] == "字段编码=FIELD_DUP"
    assert len(duplicate_warnings) == 1


def test_parser_never_trusts_source_confirmation_status() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    for row in [
        ["标题"],
        ["说明"],
        ["填写提示"],
        ["填写责任", "评估机构填写", "评估机构填写"],
        ["标准字段编码（Field Code）", "字段中文名称", "专业确认状态"],
        ["示例", "示例", "示例"],
        ["FIELD_A", "评估基准日", "已确认"],
    ]:
        dictionary.append(row)
    output = BytesIO()
    workbook.save(output)

    result = parse_standard_workbook(output.getvalue(), "institution.xlsx")
    imported = result["items"][0]
    assert imported["source_status"] == "已确认"
    assert imported["review_state"] == "pending"


def test_parser_rejects_oversized_worksheet_before_reading_all_rows() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    for row in [
        ["标题"],
        ["说明"],
        ["填写提示"],
        ["填写责任", "评估机构填写"],
        ["标准字段编码（Field Code）", "字段中文名称"],
        ["示例", "示例"],
    ]:
        dictionary.append(row)
    dictionary.cell(row=20_009, column=1, value="dimension sentinel")
    output = BytesIO()
    workbook.save(output)

    with pytest.raises(ValueError, match="数据行超过限制"):
        parse_standard_workbook(output.getvalue(), "institution.xlsx")


def test_parser_uses_institution_profile_for_sheet_roles_and_field_aliases() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "Institution Field Catalog"
    for row in [
        ["说明"],
        ["Owner", "Institution", "Developer"],
        ["Canonical Code", "Field Name", "Professional State"],
        ["EXAMPLE", "Sample", "Approved"],
        ["ASSET_001", "Asset value", "Pending"],
    ]:
        dictionary.append(row)

    mappings = workbook.create_sheet("Mapping Register")
    for row in [
        ["说明"],
        ["Owner", "Institution", "Developer"],
        ["Mapping Key", "Target Code", "Source Name"],
        ["MAP-001", "ASSET_001", "Asset amount"],
    ]:
        mappings.append(row)

    profile = {
        "sheet_roles": {
            "dictionary": ["Institution Field Catalog"],
            "field_mapping": ["Mapping Register"],
        },
        "required_sheet_roles": ["dictionary"],
        "metadata_sheet_tokens": ["说明"],
        "responsibility_header": "Owner",
        "field_code_columns": ["Canonical Code"],
        "mapping_target_columns": ["Target Code"],
        "role_key_columns": {"field_mapping": ["Mapping Key"]},
        "status_column_priority": ["Professional State"],
        "key_column_tokens": ["code", "key"],
    }
    output = BytesIO()
    workbook.save(output)

    result = parse_standard_workbook(output.getvalue(), "institution.xlsx", profile=profile)

    assert result["summary"]["sheet_roles"] == {
        "Institution Field Catalog": "dictionary",
        "Mapping Register": "field_mapping",
    }
    dictionary_item = next(item for item in result["items"] if item["sheet_role"] == "dictionary")
    assert dictionary_item["item_key"] == "字段编码=ASSET_001"
    assert dictionary_item["source_status"] == "Pending"
    assert not any(
        warning["code"] == "unknown_dictionary_reference"
        for warning in result["summary"]["warnings"]
    )


@pytest.mark.parametrize(
    "value",
    [True, 1.5, "10", None, 0, -1],
)
def test_profile_rejects_non_integer_or_non_positive_limits(value: object) -> None:
    with pytest.raises(ValueError, match="must be an integer|must be positive"):
        WorkbookImportProfile.from_mapping({"max_rows_per_sheet": value})


@pytest.mark.parametrize(
    "profile",
    [
        {"field_name_columns": ["Field Name", 7]},
        {"sheet_roles": {"dictionary": ["Field Catalog", 7]}},
        {"sheet_roles": {7: ["Field Catalog"]}},
        {"responsibility_header": ""},
        {"responsibility_header": 7},
    ],
)
def test_profile_rejects_malformed_string_configuration(profile: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        WorkbookImportProfile.from_mapping(profile)


def test_profile_instance_is_validated_instead_of_trusted() -> None:
    invalid_profile = WorkbookImportProfile(max_rows_per_sheet=True)

    with pytest.raises(ValueError, match="max_rows_per_sheet must be an integer"):
        WorkbookImportProfile.from_mapping(invalid_profile)


def test_profile_instance_normalizes_valid_custom_values() -> None:
    configured_profile = WorkbookImportProfile(
        field_name_columns=(" Institution Variable ", "Legacy Variable"),
        max_rows_per_sheet=250,
    )

    normalized = WorkbookImportProfile.from_mapping(configured_profile)

    assert normalized.field_name_columns == ("Institution Variable", "Legacy Variable")
    assert normalized.max_rows_per_sheet == 250


def test_mapping_rows_use_mapping_id_as_identity_not_target_field_code() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    dictionary.append(["标准字段编码（Field Code）", "字段中文名称"])
    dictionary.append(["FIELD_A", "评估基准日"])
    mappings = workbook.create_sheet("03_字段映射")
    mappings.append(["映射ID", "目标标准字段编码（Field Code）", "源字段名称"])
    mappings.append(["MAP-001", "FIELD_A", "基准日"])
    output = BytesIO()
    workbook.save(output)

    result = parse_standard_workbook(output.getvalue(), "institution.xlsx")
    mapping = next(item for item in result["items"] if item["sheet_role"] == "field_mapping")

    assert mapping["item_key"] == "映射ID=MAP-001"
    assert mapping["payload"]["目标标准字段编码（Field Code）"] == "FIELD_A"


def test_parser_rejects_multiple_configured_identity_columns() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "Field Catalog"
    dictionary.append(["Canonical Code", "Field Code", "Name"])
    dictionary.append(["FIELD_A", "FIELD_A", "Asset value"])
    output = BytesIO()
    workbook.save(output)

    with pytest.raises(ValueError, match="多个配置的记录身份列"):
        parse_standard_workbook(
            output.getvalue(),
            "institution.xlsx",
            profile={
                "sheet_roles": {"dictionary": ["Field Catalog"]},
                "required_sheet_roles": ["dictionary"],
                "metadata_sheet_tokens": [],
                "field_code_columns": ["Canonical Code", "Field Code"],
                "role_key_columns": {
                    "dictionary": ["Canonical Code", "Field Code"]
                },
            },
        )


def test_parser_rejects_mapping_sheet_without_mapping_identity_column() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    dictionary.append(["标准字段编码（Field Code）", "字段中文名称"])
    dictionary.append(["FIELD_A", "评估基准日"])
    mappings = workbook.create_sheet("03_字段映射")
    mappings.append(["目标标准字段编码（Field Code）", "源字段名称"])
    mappings.append(["FIELD_A", "基准日"])
    output = BytesIO()
    workbook.save(output)

    with pytest.raises(ValueError, match="缺少配置的记录身份列"):
        parse_standard_workbook(output.getvalue(), "institution.xlsx")


def test_parser_rejects_duplicate_headers_case_insensitively() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    dictionary.append(["Canonical Code", "Field Name", "canonical code"])
    dictionary.append(["FIELD_A", "Asset value", "FIELD_A"])
    output = BytesIO()
    workbook.save(output)

    with pytest.raises(ValueError, match="重复列名"):
        parse_standard_workbook(
            output.getvalue(),
            "institution.xlsx",
            profile={
                "sheet_roles": {"dictionary": ["02_数据字典"]},
                "required_sheet_roles": ["dictionary"],
                "metadata_sheet_tokens": [],
                "minimum_header_columns": 2,
            },
        )


def test_profile_rejects_unknown_configuration_fields() -> None:
    with pytest.raises(ValueError, match="unknown fields"):
        WorkbookImportProfile.from_mapping({"sheet_role": {"dictionary": ["Catalog"]}})


def test_profile_rejects_role_key_columns_for_unknown_role() -> None:
    with pytest.raises(ValueError, match="unknown role"):
        WorkbookImportProfile.from_mapping(
            {
                "sheet_roles": {"dictionary": ["Field Catalog"]},
                "required_sheet_roles": ["dictionary"],
                "role_key_columns": {"field_mapping": ["Mapping ID"]},
            }
        )


def test_profile_configures_dictionary_field_name_columns() -> None:
    profile = WorkbookImportProfile.from_mapping(
        {
            "field_name_columns": ["Institution Variable", "Legacy Variable"],
            "chapter_field_code_columns": ["Required Codes", "Chapter Fields"],
        }
    )

    assert profile.field_name_columns == ("Institution Variable", "Legacy Variable")
    assert profile.chapter_field_code_columns == ("Required Codes", "Chapter Fields")


def test_parser_rejects_profile_with_unknown_required_sheet_role() -> None:
    with pytest.raises(ValueError, match="unknown roles"):
        parse_standard_workbook(
            _workbook_bytes(),
            "institution.xlsx",
            profile={
                "sheet_roles": {"dictionary": ["Field Catalog"]},
                "required_sheet_roles": ["missing_role"],
            },
        )


def test_parser_applies_profile_specific_row_limit() -> None:
    with pytest.raises(ValueError, match="配置的限制"):
        parse_standard_workbook(
            _workbook_bytes(),
            "institution.xlsx",
            profile={"max_rows_per_sheet": 1},
        )


def test_profile_controls_minimum_header_columns_and_fallback_key_columns() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "Field Catalog"
    dictionary.append(["Title"])
    dictionary.append(["Code", "Name"])
    dictionary.append(["ASSET_001", "Asset value"])
    output = BytesIO()
    workbook.save(output)

    result = parse_standard_workbook(
        output.getvalue(),
        "institution.xlsx",
        profile={
            "sheet_roles": {"dictionary": ["Field Catalog"]},
            "required_sheet_roles": ["dictionary"],
            "metadata_sheet_tokens": [],
            "minimum_header_columns": 2,
            "minimum_data_columns": 2,
            "field_code_columns": ["Code"],
            "key_column_tokens": ["unmatched-token"],
            "fallback_key_column_count": 1,
        },
    )

    item = result["items"][0]
    assert item["canonical_field_code"] == "ASSET_001"
    assert item["item_key"] == "字段编码=ASSET_001"


def test_profile_rejects_ambiguous_sheet_role_aliases() -> None:
    workbook = Workbook()
    workbook.active.title = "Dictionary Mapping"
    workbook.active.append(["Code", "Name"])
    workbook.active.append(["FIELD_001", "Asset value"])
    output = BytesIO()
    workbook.save(output)

    with pytest.raises(ValueError, match="同时匹配多个业务角色"):
        parse_standard_workbook(
            output.getvalue(),
            "institution.xlsx",
            profile={
                "sheet_roles": {
                    "dictionary": ["Dictionary"],
                    "field_mapping": ["Mapping"],
                },
                "required_sheet_roles": ["dictionary"],
                "metadata_sheet_tokens": [],
            },
        )


def test_explicit_role_map_does_not_inherit_legacy_sheet_aliases() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "Institution Catalog"
    dictionary.append(["Canonical Code", "Name"])
    dictionary.append(["FIELD_001", "Asset value"])
    legacy_mapping = workbook.create_sheet("03_字段映射")
    legacy_mapping.append(["Mapping ID", "Target Code"])
    legacy_mapping.append(["MAP_001", "FIELD_001"])
    output = BytesIO()
    workbook.save(output)

    result = parse_standard_workbook(
        output.getvalue(),
        "institution.xlsx",
        profile={
            "sheet_roles": {"dictionary": ["Institution Catalog"]},
            "required_sheet_roles": ["dictionary"],
            "metadata_sheet_tokens": [],
            "minimum_header_columns": 2,
            "field_code_columns": ["Canonical Code"],
            "mapping_target_columns": ["Target Code"],
        },
    )

    assert result["summary"]["sheet_roles"] == {"Institution Catalog": "dictionary"}
    legacy_item = next(item for item in result["items"] if item["sheet_name"] == "03_字段映射")
    assert legacy_item["sheet_role"] is None

def test_parser_rejects_workbook_sheet_with_excessive_column_dimension() -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "02_数据字典"
    sheet.append(["标准字段编码（Field Code）", "字段中文名称"])
    sheet.append(["FIELD_A", "评估基准日"])
    sheet.cell(row=3, column=257, value="unexpected")
    output = BytesIO()
    workbook.save(output)

    with pytest.raises(ValueError, match="列数超过安全上限"):
        parse_standard_workbook(output.getvalue(), "institution.xlsx")


def test_parser_rejects_workbook_sheet_with_excessive_cell_dimension() -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "02_数据字典"
    sheet.append(["标准字段编码（Field Code）", "字段中文名称"])
    sheet.append(["FIELD_A", "评估基准日"])
    sheet.cell(row=1001, column=251, value="unexpected")
    output = BytesIO()
    workbook.save(output)

    with pytest.raises(ValueError, match="单元格规模超过安全上限"):
        parse_standard_workbook(output.getvalue(), "institution.xlsx")

@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("max_workbook_bytes", 100 * 1024 * 1024 + 1),
        ("max_sheets", 81),
        ("max_rows_per_sheet", 20_001),
        ("max_total_items", 50_001),
        ("header_scan_rows", 65),
        ("minimum_header_columns", 257),
    ],
)
def test_profile_rejects_import_limits_above_hard_safety_ceilings(
    name: str, value: int
) -> None:
    with pytest.raises(ValueError, match="hard safety ceilings"):
        WorkbookImportProfile.from_mapping({name: value})

def test_parser_rejects_xlsx_archive_with_too_many_members() -> None:
    output = BytesIO()
    with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for index in range(2049):
            archive.writestr(f"member-{index}.xml", b"x")

    with pytest.raises(ValueError, match="成员数量超过安全上限"):
        parse_standard_workbook(output.getvalue(), "institution.xlsx")


def test_parser_rejects_duplicate_xlsx_archive_member_paths() -> None:
    output = BytesIO()
    with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", b"first")
        archive.writestr("[Content_Types].xml", b"second")
        archive.writestr("xl/workbook.xml", b"workbook")

    with pytest.raises(ValueError, match="重复成员路径"):
        parse_standard_workbook(output.getvalue(), "institution.xlsx")



def test_parser_caps_large_diagnostic_payload_and_keeps_blocking_totals() -> None:
    workbook = Workbook()
    dictionary = workbook.active
    dictionary.title = "02_数据字典"
    dictionary.append(["标准字段编码（Field Code）", "字段中文名称", "数据类型"])
    dictionary.append(["FIELD_A", "评估基准日", "日期"])
    rules = workbook.create_sheet("05_CEL审核规则")
    rules.append(["规则ID", "输入字段编码"])
    for index in range(5001):
        rules.append([f"RULE_{index}", f"MISSING_{index}"])
    output = BytesIO()
    workbook.save(output)

    result = parse_standard_workbook(output.getvalue(), "large-diagnostics.xlsx")
    summary = result["summary"]
    assert summary["warning_count"] == 5001
    assert summary["diagnostics_returned_count"] == 5000
    assert summary["diagnostics_truncated"] is True
    assert summary["blocking_error_count"] == 5001
    assert summary["warnings"][-1]["code"] == "diagnostics_truncated"
