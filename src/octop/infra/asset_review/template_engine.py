"""Data-driven appraisal report-template inspection and import helpers."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from io import BytesIO
from typing import Any

from docx import Document
from openpyxl import load_workbook

_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z][A-Za-z0-9_.-]*)\s*\}\}")
_FIELD_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{1,127}$")


@dataclass(frozen=True)
class WorkbookImportProfile:
    """Configurable source-sheet names and header labels for a data dictionary."""
    dictionary_sheet: str = "02_数据字典"
    chapter_mapping_sheet: str = "09_报告章节映射"
    field_code_header: str = "字段编码"
    field_name_header: str = "字段中文名称"
    system_name_header: str = "英文/系统字段名（可选）"
    definition_header: str = "业务定义/统计口径"
    domain_header: str = "数据域"
    data_type_header: str = "数据类型"
    unit_header: str = "单位"
    currency_header: str = "币种"
    precision_header: str = "精度/小数位"
    nullable_header: str = "是否允许为空"
    normalization_header: str = "标准化/清洗规则"
    sensitivity_header: str = "敏感等级"
    business_types_header: str = "适用业务类型"
    source_priority_header: str = "权威来源/来源优先级"
    related_rules_header: str = "关联规则ID"
    confirmation_header: str = "确认状态"
    confirmation_values: tuple[str, ...] = ("已确认", "confirmed", "published")
    placeholder_field_aliases: dict[str, str] | None = None


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    result = str(value).strip()
    return result or None


def _split_values(value: str | None) -> list[str]:
    return [part.strip() for part in re.split(r"[;；、|]", value or "") if part.strip()]


def _find_header_row(sheet: Any, required: set[str]) -> tuple[int, dict[str, int]]:
    for row_index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
        headers = {_clean(value): index for index, value in enumerate(row) if _clean(value)}
        if required.issubset(headers):
            return row_index, {str(key): value for key, value in headers.items() if key is not None}
    raise ValueError(f"sheet {sheet.title!r} lacks required headers: {', '.join(sorted(required))}")


def read_field_dictionary(
    workbook_bytes: bytes,
    *,
    source_document_id: str | None = None,
    profile: WorkbookImportProfile | None = None,
) -> list[dict[str, Any]]:
    """Read institution field definitions; sample/example rows are excluded."""
    config = profile or WorkbookImportProfile()
    workbook = load_workbook(BytesIO(workbook_bytes), read_only=True, data_only=True)
    if config.dictionary_sheet not in workbook.sheetnames:
        raise ValueError(f"dictionary sheet {config.dictionary_sheet!r} was not found")
    sheet = workbook[config.dictionary_sheet]
    header_row, columns = _find_header_row(sheet, {config.field_code_header, config.field_name_header})
    fields: list[dict[str, Any]] = []
    for row_number, values in enumerate(sheet.iter_rows(min_row=header_row + 1, values_only=True), start=header_row + 1):
        code = _clean(values[columns[config.field_code_header]])
        name = _clean(values[columns[config.field_name_header]])
        if not code or not name or code.upper().startswith("EXAMPLE_"):
            continue
        if not _FIELD_CODE.fullmatch(code):
            raise ValueError(f"invalid field code at {config.dictionary_sheet}!row {row_number}: {code}")

        def cell(header: str) -> str | None:
            index = columns.get(header)
            return _clean(values[index]) if index is not None and index < len(values) else None

        precision = cell(config.precision_header)
        precision_value = int(precision) if precision and precision.isdigit() else None
        confirmed = (cell(config.confirmation_header) or "").casefold() in {
            item.casefold() for item in config.confirmation_values
        }
        fields.append({
            "field_code": code, "field_name": name,
            "system_name": cell(config.system_name_header),
            "business_definition": cell(config.definition_header),
            "data_domain": cell(config.domain_header),
            "data_type": cell(config.data_type_header) or "Text",
            "unit": cell(config.unit_header), "currency": cell(config.currency_header),
            "precision_scale": precision_value,
            "nullable": (cell(config.nullable_header) or "").strip().lower() not in {"否", "no", "false", "0"},
            "normalization": {"description": cell(config.normalization_header)},
            "sensitivity_level": cell(config.sensitivity_header),
            "applicable_business_types": _split_values(cell(config.business_types_header)),
            "source_priority": cell(config.source_priority_header),
            "related_rule_ids": _split_values(cell(config.related_rules_header)),
            "confirmation_status": "confirmed" if confirmed else "pending",
            "source_document_id": source_document_id,
            "source_sheet": config.dictionary_sheet, "source_row": row_number,
        })
    workbook.close()
    return fields


def read_chapter_mappings(
    workbook_bytes: bytes,
    *,
    template_code: str,
    template_name: str,
    business_type: str,
    profile: WorkbookImportProfile | None = None,
) -> list[dict[str, Any]]:
    """Read only chapter rows explicitly matching this template or business type."""
    config = profile or WorkbookImportProfile()
    workbook = load_workbook(BytesIO(workbook_bytes), read_only=True, data_only=True)
    if config.chapter_mapping_sheet not in workbook.sheetnames:
        workbook.close()
        return []
    sheet = workbook[config.chapter_mapping_sheet]
    try:
        header_row, columns = _find_header_row(
            sheet, {"模板ID", "业务类型", "章节编码", "章节名称"}
        )
    except ValueError:
        workbook.close()
        return []
    selected: list[dict[str, Any]] = []
    for values in sheet.iter_rows(min_row=header_row + 1, values_only=True):
        row = {
            header: _clean(values[index]) if index < len(values) else None
            for header, index in columns.items()
        }
        if not row.get("章节编码") or not row.get("章节名称"):
            continue
        row_template = (row.get("模板ID") or "").casefold()
        row_name = (row.get("报告模板名称/版本") or "").casefold()
        row_business = (row.get("业务类型") or "").casefold()
        if (
            row_template == template_code.casefold()
            or row_name == template_name.casefold()
            or row_business == business_type.casefold()
        ):
            selected.append(row)
    workbook.close()
    return selected


def inspect_docx_template(
    document_bytes: bytes, *, template_name: str, template_code: str,
    business_type: str, source_document_id: str | None = None,
) -> dict[str, Any]:
    """Extract headings, tables and variable occurrences without changing source DOCX."""
    document = Document(BytesIO(document_bytes))
    sections: list[dict[str, Any]] = []
    current_section: dict[str, Any] | None = None
    occurrences: dict[str, list[dict[str, Any]]] = {}

    def add_text(text: str, location: dict[str, Any]) -> None:
        for match in _PLACEHOLDER.finditer(text or ""):
            occurrences.setdefault(match.group(1), []).append(location)

    for index, paragraph in enumerate(document.paragraphs):
        text = paragraph.text.strip()
        style_name = paragraph.style.name if paragraph.style else ""
        if text and (style_name.startswith("Heading") or style_name in {"Title", "Subtitle"}):
            current_section = {
                "section_code": f"SEC_{len(sections) + 1:03d}", "title": text,
                "style": style_name, "paragraph_index": index,
                "required": True, "generation_mode": "assisted", "human_review_required": True,
            }
            sections.append(current_section)
        add_text(paragraph.text, {
            "container": "paragraph", "paragraph_index": index,
            "section_code": current_section["section_code"] if current_section else None,
        })

    for table_index, table in enumerate(document.tables):
        for row_index, row in enumerate(table.rows):
            for cell_index, cell in enumerate(row.cells):
                add_text(cell.text, {
                    "container": "table_cell", "table_index": table_index,
                    "row_index": row_index, "cell_index": cell_index, "section_code": None,
                })

    header_footer_counts = {"headers": 0, "footers": 0}
    for section_index, section in enumerate(document.sections):
        for part_name in ("header", "footer"):
            part = getattr(section, part_name)
            header_footer_counts["headers" if part_name == "header" else "footers"] += 1
            for paragraph_index, paragraph in enumerate(part.paragraphs):
                add_text(paragraph.text, {
                    "container": part_name + "_paragraph",
                    "section_index": section_index,
                    "paragraph_index": paragraph_index,
                    "section_code": None,
                })
            for table_index, table in enumerate(part.tables):
                for row_index, row in enumerate(table.rows):
                    for cell_index, cell in enumerate(row.cells):
                        add_text(cell.text, {
                            "container": part_name + "_table_cell",
                            "section_index": section_index,
                            "table_index": table_index,
                            "row_index": row_index,
                            "cell_index": cell_index,
                            "section_code": None,
                        })

    placeholders = [
        {"placeholder_key": key, "occurrences": locations, "occurrence_count": len(locations)}
        for key, locations in sorted(occurrences.items())
    ]
    return {
        "template_code": template_code, "template_name": template_name,
        "business_type": business_type, "source_document_id": source_document_id,
        "source_format": "docx",
        "structure": {
            "sections": sections,
            "tables": [
                {"table_index": index, "row_count": len(table.rows),
                 "column_count": max((len(row.cells) for row in table.rows), default=0)}
                for index, table in enumerate(document.tables)
            ],
            "paragraph_count": len(document.paragraphs), "table_count": len(document.tables),
            "header_footer_parts": header_footer_counts,
        },
        "placeholders": placeholders,
    }


def build_template_import(
    *, docx_bytes: bytes, dictionary_xlsx_bytes: bytes,
    template_name: str, template_code: str, business_type: str,
    template_document_id: str, dictionary_document_id: str,
    profile: WorkbookImportProfile | None = None,
) -> dict[str, Any]:
    """Join template variables to canonical fields using configured system-name keys."""
    fields = read_field_dictionary(
        dictionary_xlsx_bytes, source_document_id=dictionary_document_id, profile=profile
    )
    template = inspect_docx_template(
        docx_bytes, template_name=template_name, template_code=template_code,
        business_type=business_type, source_document_id=template_document_id,
    )
    by_system_name: dict[str, dict[str, Any]] = {}
    by_code: dict[str, dict[str, Any]] = {}
    for field in fields:
        if field.get("system_name"):
            by_system_name[str(field["system_name"]).casefold()] = field
        by_code[str(field["field_code"]).casefold()] = field

    mappings: list[dict[str, Any]] = []
    missing: list[dict[str, str]] = []
    prefix = re.sub(r"[^A-Za-z0-9]+", "_", template_code).strip("_").upper()
    for placeholder in template["placeholders"]:
        key = placeholder["placeholder_key"]
        aliases = (profile or WorkbookImportProfile()).placeholder_field_aliases or {}
        alias_code = aliases.get(key)
        field = (
            by_code.get(alias_code.casefold()) if alias_code
            else by_system_name.get(key.casefold()) or by_code.get(key.casefold())
        )
        if field:
            field_code = field["field_code"]
            status = field["confirmation_status"]
            mapping_status = "mapped"
        else:
            # Stable variable-derived identity; do not invent a professional definition.
            field_code = f"{prefix}_{re.sub(r'[^A-Za-z0-9]+', '_', key).strip('_').upper()}"
            status = "pending"
            mapping_status = "dictionary_missing"
            missing.append({
                "placeholder_key": key, "suggested_field_code": field_code,
                "confirmation_status": "pending",
            })
        mappings.append({
            "field_code": field_code, "placeholder_key": key,
            "source_document_id": template_document_id,
            "source_location": {"occurrences": placeholder["occurrences"]},
            "extraction_strategy": "manual_or_ai", "required": bool(field and not field.get("nullable", True)),
            "human_review_required": True, "confirmation_status": status,
            "mapping_status": mapping_status,
        })

    template["field_definitions"] = fields
    template["field_mappings"] = mappings
    template["missing_dictionary_fields"] = missing
    chapter_mappings = read_chapter_mappings(
        dictionary_xlsx_bytes, template_code=template_code,
        template_name=template_name, business_type=business_type, profile=profile,
    )
    template["chapter_mappings"] = chapter_mappings
    template["chapter_mapping_status"] = "matched" if chapter_mappings else "no_matching_rows"
    template["import_profile"] = asdict(profile or WorkbookImportProfile())
    return template


def to_json(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
