"""Config-driven extraction, reconciliation and deterministic report assembly."""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from octop.infra.asset_review.standard_workbook import validate_xlsx_container
from octop.infra.asset_review.template_registry import (
    DOCX_VARIABLE_RE,
    validate_docx_template_container,
)


@dataclass(frozen=True)
class SourceBlock:
    text: str
    locator: dict[str, Any]
    block_type: str = "text"


@dataclass(frozen=True)
class ExtractionProposal:
    field_code: str
    value: str
    source_locator: dict[str, Any]
    matched_alias: str
    confidence: float = 0.65
    status: str = "pending"
    context_locator: dict[str, Any] | None = None
    context_text: str = ""


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


_NUMBER_WITH_UNIT_RE = re.compile(
    r"^\s*([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*"
    r"(人民币万元|人民币亿元|人民币元|万元|亿元|千元|万美元|美元|港元|欧元|百分比|平方米|㎡|亩|吨|台|辆|股|%|元)\s*$"
)


def split_candidate_value_and_unit(value: str) -> tuple[str, str]:
    """Separate an unambiguous numeric value/unit pair without converting precision."""
    match = _NUMBER_WITH_UNIT_RE.fullmatch(value)
    if match is None:
        return value.strip(), ""
    return match.group(1).replace(",", ""), match.group(2)


def apply_confirmed_field_mapping(
    value: str,
    unit: str,
    mapping: Mapping[str, Any] | None,
    *,
    currency: str = "",
) -> tuple[str, str, dict[str, Any]]:
    """Apply only explicit, confirmed and lossless transformations from a mapping row."""
    config = mapping or {}
    conversion_rule = str(config.get("unit_currency_conversion") or "").strip()
    data_type_rule = str(config.get("data_type_conversion") or "").strip()
    normalization_rule = str(config.get("normalization_rule") or "").strip()
    result_value = value.strip()
    result_unit = unit.strip()
    audit: dict[str, Any] = {
        "source_value": result_value,
        "source_unit": result_unit,
        "mapping_code": str(config.get("mapping_code") or ""),
        "data_type_conversion": data_type_rule,
        "unit_currency_rule": conversion_rule,
        "normalization_rule": normalization_rule,
        "applied_operations": [],
        "warnings": [],
    }

    if "千分位" in normalization_rule and "," in result_value:
        candidate = result_value.replace(",", "")
        try:
            Decimal(candidate)
        except InvalidOperation:
            audit["warnings"].append("数值无法解析，未执行千分位清理")
        else:
            result_value = candidate
            audit["applied_operations"].append("remove_thousands_separator")

    if "数值" in data_type_rule and "decimal" in data_type_rule.casefold():
        try:
            decimal_value = Decimal(result_value)
        except InvalidOperation:
            audit["warnings"].append("来源值无法按Decimal解析，未执行数值类型转换")
        else:
            result_value = format(decimal_value.normalize(), "f")
            audit["applied_operations"].append("decimal_normalization")

    supported_data_type = (
        ("数值" in data_type_rule and "decimal" in data_type_rule.casefold())
        or ("日期" in data_type_rule and "iso8601" in data_type_rule.casefold())
    )
    if data_type_rule and not supported_data_type:
        audit["warnings"].append(
            "数据类型转换规则未自动执行，需专业人员按机构规则核验"
        )

    if (
        normalization_rule
        and "千分位" not in normalization_rule
        and "空白不得自动转为0" not in normalization_rule
    ):
        audit["warnings"].append(
            "标准化/清洗规则未自动执行，需专业人员按机构规则核验"
        )

    if "日期" in data_type_rule and "iso8601" in data_type_rule.casefold():
        date_patterns = (
            r"^(\d{4})年(\d{1,2})月(\d{1,2})日?$",
            r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$",
        )
        normalized_date = None
        for pattern in date_patterns:
            match = re.fullmatch(pattern, result_value)
            if match:
                year, month, day = (int(part) for part in match.groups())
                try:
                    normalized_date = date(year, month, day).isoformat()
                except ValueError:
                    audit["warnings"].append("来源日期不是有效日历日期，保留原值")
                break
        if normalized_date:
            result_value = normalized_date
            audit["applied_operations"].append("date_to_iso8601")
        elif result_value:
            audit["warnings"].append("来源日期无法识别为明确日期，保留原值")

    normalized_conversion = re.sub(r"\s+", "", conversion_rule).casefold()
    supported_unit_conversion = (
        "元转换为万元" in conversion_rule
        and (
            "原值/10000" in normalized_conversion
            or "原值÷10000" in normalized_conversion
            or "除以10000" in normalized_conversion
        )
    )
    if conversion_rule and not supported_unit_conversion:
        audit["warnings"].append(
            "单位/币种转换规则未自动执行，需专业人员按机构规则核验"
        )
    if (
        "元转换为万元" in conversion_rule
        and (
            "原值/10000" in normalized_conversion
            or "原值÷10000" in normalized_conversion
            or "除以10000" in normalized_conversion
        )
    ):
        currency_value = currency.strip().upper()
        if currency_value in {"RMB", "人民币"}:
            currency_value = "CNY"
        effective_currency = currency_value or (
            "CNY" if result_unit == "人民币元" else ""
        )
        if result_unit not in {"元", "人民币元"}:
            audit["warnings"].append("来源单位不是元，未执行元转万元规则")
        elif effective_currency != "CNY":
            audit["warnings"].append(
                "元转万元规则要求确认人民币币种，当前币种未确认或不匹配"
            )
        else:
            try:
                converted = Decimal(result_value) / Decimal("10000")
            except InvalidOperation:
                audit["warnings"].append("来源数值无法按Decimal解析，未执行元转万元规则")
            else:
                result_value = format(converted.normalize(), "f")
                result_unit = "万元"
                audit["applied_operations"].append("yuan_to_ten_thousand_yuan")

    audit["applied"] = bool(audit["applied_operations"])
    audit["target_value"] = result_value
    audit["target_unit"] = result_unit
    return result_value, result_unit, audit

_MAX_SOURCE_BYTES = 100 * 1024 * 1024
_MAX_SOURCE_BLOCKS = 100_000
_MAX_PDF_PAGES = 5_000
_MAX_PDF_PAGE_TEXT_CHARS = 200_000
_MAX_TOTAL_EXTRACTED_CHARS = 20_000_000
_MAX_XLSX_SHEETS = 80
_MAX_XLSX_CELLS_PER_SHEET = 250_000


def _validate_extracted_blocks(blocks: Sequence[SourceBlock]) -> None:
    if len(blocks) > _MAX_SOURCE_BLOCKS:
        raise ValueError("source document exceeds the 100,000-block parsing limit")
    if sum(len(block.text) for block in blocks) > _MAX_TOTAL_EXTRACTED_CHARS:
        raise ValueError("source document extracted text exceeds the 20-million-character limit")


def extract_source_blocks(filename: str, content: bytes) -> list[SourceBlock]:
    """Extract text blocks with source coordinates under explicit resource ceilings."""
    if not isinstance(content, bytes):
        raise ValueError("source document content must be bytes")
    if len(content) > _MAX_SOURCE_BYTES:
        raise ValueError("source document exceeds the 100 MiB parsing limit")
    suffix = Path(filename).suffix.lower()
    if suffix in {".txt", ".md", ".json", ".xml"}:
        blocks: list[SourceBlock] = []
        total_chars = 0
        for index, line in enumerate(io.StringIO(_decode(content)), 1):
            line = line.rstrip("\r\n")
            if not line.strip():
                continue
            blocks.append(SourceBlock(line, {"line": index}, "text"))
            total_chars += len(line)
            if len(blocks) > _MAX_SOURCE_BLOCKS:
                raise ValueError("source document exceeds the 100,000-block parsing limit")
            if total_chars > _MAX_TOTAL_EXTRACTED_CHARS:
                raise ValueError(
                    "source document extracted text exceeds the 20-million-character limit"
                )
        return blocks
    if suffix == ".csv":
        rows = csv.reader(io.StringIO(_decode(content)))
        blocks = []
        total_chars = 0
        for index, row in enumerate(rows, 1):
            if not any(cell.strip() for cell in row):
                continue
            value = " | ".join(row)
            blocks.append(SourceBlock(value, {"row": index}, "row"))
            total_chars += len(value)
            if len(blocks) > _MAX_SOURCE_BLOCKS:
                raise ValueError("source document exceeds the 100,000-block parsing limit")
            if total_chars > _MAX_TOTAL_EXTRACTED_CHARS:
                raise ValueError(
                    "source document extracted text exceeds the 20-million-character limit"
                )
        return blocks
    if suffix in {".xlsx", ".xlsm"}:
        validate_xlsx_container(content)
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        blocks: list[SourceBlock] = []
        try:
            if len(workbook.worksheets) > _MAX_XLSX_SHEETS:
                raise ValueError("source workbook exceeds the 80-sheet parsing limit")
            total_chars = 0
            for worksheet in workbook.worksheets:
                if worksheet.max_row and worksheet.max_column:
                    if worksheet.max_row * worksheet.max_column > _MAX_XLSX_CELLS_PER_SHEET:
                        raise ValueError(
                            "source worksheet exceeds the 250,000-cell parsing limit"
                        )
                for row in worksheet.iter_rows():
                    values = []
                    coordinates = []
                    for cell in row:
                        if cell.value is None:
                            continue
                        value = str(cell.value).strip()
                        values.append(value)
                        coordinates.append(cell.coordinate)
                        total_chars += len(value)
                        if total_chars > _MAX_TOTAL_EXTRACTED_CHARS:
                            raise ValueError(
                                "source document extracted text exceeds the "
                                "20-million-character limit"
                            )
                    if values:
                        blocks.append(
                            SourceBlock(
                                " | ".join(values),
                                {
                                    "sheet": worksheet.title,
                                    "row": row[0].row,
                                    "cells": coordinates,
                                },
                                "row",
                            )
                        )
                        if len(blocks) > _MAX_SOURCE_BLOCKS:
                            raise ValueError(
                                "source document exceeds the 100,000-block parsing limit"
                            )
        finally:
            workbook.close()
        return blocks
    if suffix == ".docx":
        validate_docx_template_container(content)
        from docx import Document
        from docx.oxml.table import CT_Tbl
        from docx.oxml.text.paragraph import CT_P
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        document = Document(io.BytesIO(content))
        blocks = []
        total_chars = 0
        paragraph_index = 0
        table_index = 0
        current_section = ""
        for child in document.element.body.iterchildren():
            if isinstance(child, CT_P):
                paragraph = Paragraph(child, document._body)
                paragraph_index += 1
                value = paragraph.text
                if value.strip():
                    blocks.append(
                        SourceBlock(
                            value,
                            {
                                "paragraph": paragraph_index,
                                "section": current_section,
                            },
                            "paragraph",
                        )
                    )
                    total_chars += len(value)
                    style_name = str(
                        getattr(paragraph.style, "name", "") or ""
                    ).casefold()
                    if style_name.startswith(("heading", "标题")):
                        current_section = value.strip()
            elif isinstance(child, CT_Tbl):
                table_index += 1
                table = Table(child, document._body)
                for row_index, row in enumerate(table.rows, 1):
                    value = " | ".join(cell.text.strip() for cell in row.cells)
                    if value.strip(" |"):
                        blocks.append(
                            SourceBlock(
                                value,
                                {
                                    "table": table_index,
                                    "row": row_index,
                                    "section": current_section,
                                },
                                "table_row",
                            )
                        )
                        total_chars += len(value)
                        if (
                            len(blocks) > _MAX_SOURCE_BLOCKS
                            or total_chars > _MAX_TOTAL_EXTRACTED_CHARS
                        ):
                            raise ValueError(
                                "DOCX extracted content exceeds parsing resource limits"
                            )
            if (
                len(blocks) > _MAX_SOURCE_BLOCKS
                or total_chars > _MAX_TOTAL_EXTRACTED_CHARS
            ):
                raise ValueError(
                    "DOCX extracted content exceeds parsing resource limits"
                )
        for textbox_index, textbox_element in enumerate(
            document.element.body.xpath(".//w:txbxContent/w:p"), 1
        ):
            paragraph = Paragraph(textbox_element, document._body)
            value = paragraph.text
            if value.strip():
                blocks.append(
                    SourceBlock(
                        value,
                        {
                            "part": "body_textbox",
                            "textbox_paragraph": textbox_index,
                            "section": current_section,
                        },
                        "textbox_paragraph",
                    )
                )
                total_chars += len(value)
                if (
                    len(blocks) > _MAX_SOURCE_BLOCKS
                    or total_chars > _MAX_TOTAL_EXTRACTED_CHARS
                ):
                    raise ValueError(
                        "DOCX extracted content exceeds parsing resource limits"
                    )
        _validate_extracted_blocks(blocks)
        return blocks
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content), strict=True)
        if reader.is_encrypted:
            raise ValueError("encrypted source PDF files are not supported")
        if len(reader.pages) > _MAX_PDF_PAGES:
            raise ValueError("source PDF exceeds the 5,000-page parsing limit")
        blocks = []
        total_chars = 0
        for index, page in enumerate(reader.pages, 1):
            value = page.extract_text() or ""
            if len(value) > _MAX_PDF_PAGE_TEXT_CHARS:
                raise ValueError("source PDF page text exceeds the 200,000-character limit")
            total_chars += len(value)
            if total_chars > _MAX_TOTAL_EXTRACTED_CHARS:
                raise ValueError(
                    "source document extracted text exceeds the 20-million-character limit"
                )
            if value.strip():
                blocks.append(SourceBlock(value, {"page": index}, "page"))
        _validate_extracted_blocks(blocks)
        return blocks
    raise ValueError(f"unsupported document type: {suffix or 'unknown'}")

def source_location_matches(
    locator: Mapping[str, Any],
    source_location: Any,
) -> bool:
    """Match an institution's explicit cell/page/paragraph/table location."""
    raw = str(source_location or "").strip()
    if not raw or raw.casefold() in {
        "不限", "不限定", "未限定", "无", "全部", "全表", "全文", "any"
    }:
        return True
    value = re.sub(r"\s+", "", raw).replace("$", "").upper()
    matched = False

    def column_number(column: str) -> int:
        number = 0
        for character in column:
            number = number * 26 + ord(character) - 64
        return number

    cells = [
        str(cell).replace("$", "").upper()
        for cell in (locator.get("cells") or [])
        if isinstance(cell, str)
    ]
    cell_range = re.search(
        r"([A-Z]{1,3})(\d+):([A-Z]{1,3})(\d+)", value
    )
    if cell_range:
        start_col, start_row, end_col, end_row = cell_range.groups()
        start = (column_number(start_col), int(start_row))
        end = (column_number(end_col), int(end_row))
        if not any(
            (match := re.fullmatch(r"([A-Z]{1,3})(\d+)", cell))
            and start[0] <= column_number(match.group(1)) <= end[0]
            and start[1] <= int(match.group(2)) <= end[1]
            for cell in cells
        ):
            return False
        matched = True
    else:
        cell_refs = re.findall(
            r"(?<![A-Z0-9])\$?([A-Z]{1,3})\$?(\d+)(?![A-Z0-9])",
            value,
        )
        if cell_refs:
            expected = {f"{column}{row}" for column, row in cell_refs}
            if not expected.intersection(cells):
                return False
            matched = True

    column_labels = re.findall(
        r"(?:第)?([A-Z]{1,3})(?:列|COL(?:UMN)?)", value
    )
    if column_labels:
        actual_columns = {
            match.group(1)
            for cell in cells
            if (match := re.fullmatch(r"([A-Z]{1,3})\d+", cell))
        }
        if not set(column_labels).intersection(actual_columns):
            return False
        matched = True

    numeric_columns = re.findall(r"第(\d+)列", value)
    if numeric_columns:
        actual_numbers = {
            column_number(match.group(1))
            for cell in cells
            if (match := re.fullmatch(r"([A-Z]{1,3})\d+", cell))
        }
        if not set(map(int, numeric_columns)).intersection(actual_numbers):
            return False
        matched = True

    table_match = re.search(
        r"(?:表格?|TABLE)(?:序号)?(\d+)|第(\d+)张表", value
    )
    if table_match:
        expected_table = int(next(group for group in table_match.groups() if group))
        if int(locator.get("table") or 0) != expected_table:
            return False
        matched = True

    row_match = re.search(r"(?:第)?(\d+)(?:行|ROW)|ROW(\d+)", value)
    if row_match:
        expected_row = int(row_match.group(1) or row_match.group(2))
        if int(locator.get("row") or 0) != expected_row:
            return False
        matched = True

    paragraph_match = re.search(
        r"(?:第)?(\d+)(?:段落|段|PARAGRAPH)"
        r"|PARAGRAPH(\d+)|段落(\d+)", value
    )
    if paragraph_match:
        paragraph_number = int(
            locator.get("paragraph")
            or locator.get("textbox_paragraph")
            or 0
        )
        expected_paragraph = int(
            paragraph_match.group(1)
            or paragraph_match.group(2)
            or paragraph_match.group(3)
        )
        if paragraph_number != expected_paragraph:
            return False
        matched = True

    page_match = re.search(
        r"(?:第)?(\d+)(?:页|PAGE)|PAGE(\d+)|P(\d+)", value
    )
    if page_match:
        expected_page = int(
            page_match.group(1) or page_match.group(2) or page_match.group(3)
        )
        if int(locator.get("page") or 0) != expected_page:
            return False
        matched = True

    if not matched:
        section = str(locator.get("section") or "").replace(" ", "").upper()
        return bool(section and value in section)
    return True


def propose_field_matches(
    blocks: Sequence[SourceBlock],
    dictionary: Sequence[Mapping[str, Any]],
) -> list[ExtractionProposal]:
    """Suggest pending facts from configured text labels and confirmed table mappings."""
    proposals: list[ExtractionProposal] = []
    table_rows: dict[
        str, list[tuple[SourceBlock, list[str], list[str]]]
    ] = defaultdict(list)
    docx_table_rows: dict[
        int, list[tuple[SourceBlock, list[str]]]
    ] = defaultdict(list)
    for block in blocks:
        locator = block.locator
        if block.block_type == "table_row" and locator.get("table") is not None:
            try:
                table_id = int(locator["table"])
            except (TypeError, ValueError):
                table_id = 0
            row_values = [part.strip() for part in block.text.split(" | ")]
            if table_id > 0 and row_values:
                docx_table_rows[table_id].append((block, row_values))
        sheet = str(locator.get("sheet") or "")
        cells = locator.get("cells")
        if not sheet or not isinstance(cells, list) or not cells:
            continue
        values = [part.strip() for part in block.text.split(" | ")]
        if len(values) == len(cells):
            table_rows[sheet].append((block, values, [str(cell) for cell in cells]))
    for rows in table_rows.values():
        rows.sort(key=lambda item: int(item[0].locator.get("row") or 0))
    for rows in docx_table_rows.values():
        rows.sort(key=lambda item: int(item[0].locator.get("row") or 0))

    def excel_column_number(coordinate: str) -> int | None:
        match = re.match(r"^([A-Z]+)", coordinate.upper())
        if match is None:
            return None
        number = 0
        for character in match.group(1):
            number = number * 26 + ord(character) - 64
        return number

    seen: set[tuple[str, str, str]] = set()
    for field in dictionary:
        code = str(field.get("field_code") or field.get("字段编码") or "").strip()
        if not code:
            continue
        aliases = [
            field.get("field_name"),
            field.get("system_field_name"),
            field.get("display_name"),
            field.get("中文名称"),
        ]
        aliases.extend(field.get("aliases") or [])
        normalized_aliases = sorted(
            {
                str(alias).strip()
                for alias in aliases
                if alias and len(str(alias).strip()) >= 2
            },
            key=len,
            reverse=True,
        )
        mapping_configs = field.get("mapping_configs") or []
        dictionary_aliases = set(
            field.get("dictionary_aliases")
            or [field.get("field_name"), *(field.get("aliases") or [])]
        )

        for block in blocks:
            for alias in normalized_aliases:
                sheet_name = str(
                    block.locator.get("sheet")
                    or block.locator.get("section")
                    or ""
                )
                alias_configs = []
                for config in mapping_configs:
                    if not isinstance(config, Mapping):
                        continue
                    if alias not in (config.get("aliases") or []):
                        continue
                    source_scope = str(
                        config.get("source_sheet_or_section") or ""
                    ).strip()
                    if source_scope and (
                        not sheet_name
                        or (
                            source_scope.casefold() not in sheet_name.casefold()
                            and sheet_name.casefold() not in source_scope.casefold()
                        )
                    ):
                        continue
                    alias_configs.append(config)
                alias_is_mapped = any(
                    isinstance(config, Mapping)
                    and alias in (config.get("aliases") or [])
                    for config in mapping_configs
                )
                if mapping_configs and not alias_configs and (
                    alias_is_mapped or alias not in dictionary_aliases
                ):
                    continue
                extraction_methods = [
                    str(config.get("extraction_method") or "")
                    for config in alias_configs
                ]
                header_mode = any(
                    "表头匹配" in method or "header match" in method.casefold()
                    for method in extraction_methods
                )
                row_label_mode = any(
                    "行标签匹配" in method or "row label" in method.casefold()
                    for method in extraction_methods
                )
                inline_match = re.search(
                    re.escape(alias) + r"\s*[:：=]\s*([^\n|；;]{1,240})",
                    block.text,
                    re.IGNORECASE,
                )
                if inline_match:
                    if alias_configs and not any(
                        source_location_matches(
                            block.locator, config.get("source_location")
                        )
                        for config in alias_configs
                    ):
                        continue
                    key = (code, str(block.locator), alias)
                    if key not in seen:
                        primary_name = str(field.get("field_name") or "").strip()
                        confidence = 0.85 if alias == primary_name else 0.72
                        proposals.append(
                            ExtractionProposal(
                                code,
                                inline_match.group(1).strip(),
                                dict(block.locator),
                                alias,
                                confidence=confidence,
                            )
                        )
                        seen.add(key)
                    break

                if (
                    block.block_type == "table_row"
                    and block.locator.get("table") is not None
                ):
                    try:
                        table_id = int(block.locator["table"])
                    except (TypeError, ValueError):
                        table_id = 0
                    current_values = block.text.split(" | ")
                    alias_indexes = [
                        index
                        for index, value in enumerate(current_values)
                        if alias.casefold() in value.strip().casefold()
                    ]
                    if table_id > 0 and alias_indexes:
                        if header_mode:
                            row_number = int(block.locator.get("row") or 0)
                            for alias_index in alias_indexes:
                                for value_block, value_cells in docx_table_rows.get(
                                    table_id, []
                                ):
                                    if (
                                        int(value_block.locator.get("row") or 0)
                                        <= row_number
                                    ):
                                        continue
                                    if alias_index >= len(value_cells):
                                        continue
                                    if alias_configs and not any(
                                        source_location_matches(
                                            value_block.locator,
                                            config.get("source_location"),
                                        )
                                        for config in alias_configs
                                    ):
                                        continue
                                    candidate = value_cells[alias_index].strip()
                                    if not candidate:
                                        continue
                                    key = (code, str(value_block.locator), alias)
                                    if key in seen:
                                        continue
                                    proposals.append(
                                        ExtractionProposal(
                                            code,
                                            candidate,
                                            dict(value_block.locator),
                                            alias,
                                            confidence=0.82,
                                            context_locator=dict(block.locator),
                                            context_text=block.text,
                                        )
                                    )
                                    seen.add(key)
                            break
                        if row_label_mode:
                            if alias_configs and not any(
                                source_location_matches(
                                    block.locator, config.get("source_location")
                                )
                                for config in alias_configs
                            ):
                                continue
                            for alias_index in alias_indexes:
                                if alias_index + 1 >= len(current_values):
                                    continue
                                candidate = current_values[alias_index + 1].strip()
                                if not candidate:
                                    continue
                                key = (code, str(block.locator), alias)
                                if key in seen:
                                    continue
                                proposals.append(
                                    ExtractionProposal(
                                        code,
                                        candidate,
                                        dict(block.locator),
                                        alias,
                                        confidence=0.84,
                                        context_locator=dict(block.locator),
                                        context_text=block.text,
                                    )
                                )
                                seen.add(key)
                            break

                sheet = str(block.locator.get("sheet") or "")
                cells = block.locator.get("cells")
                rows = table_rows.get(sheet, [])
                if not sheet or not isinstance(cells, list) or not rows:
                    continue
                current_values = block.text.split(" | ")
                if len(current_values) != len(cells):
                    continue
                alias_indexes = [
                    index
                    for index, value in enumerate(current_values)
                    if alias.casefold() in value.strip().casefold()
                ]
                if not alias_indexes:
                    continue

                if header_mode:
                    row_number = int(block.locator.get("row") or 0)
                    for alias_index in alias_indexes:
                        column_number = excel_column_number(str(cells[alias_index]))
                        if column_number is None:
                            continue
                        for value_block, value_cells, value_coordinates in rows:
                            value_row = int(value_block.locator.get("row") or 0)
                            if value_row <= row_number:
                                continue
                            if alias_configs and not any(
                                source_location_matches(
                                    value_block.locator,
                                    config.get("source_location"),
                                )
                                for config in alias_configs
                            ):
                                continue
                            candidate = ""
                            for cell_value, coordinate in zip(
                                value_cells, value_coordinates, strict=False
                            ):
                                if excel_column_number(coordinate) == column_number:
                                    candidate = cell_value.strip()
                                    break
                            if not candidate:
                                continue
                            key = (code, str(value_block.locator), alias)
                            if key in seen:
                                continue
                            proposals.append(
                                ExtractionProposal(
                                    code,
                                    candidate,
                                    dict(value_block.locator),
                                    alias,
                                    confidence=0.82,
                                    context_locator=dict(block.locator),
                                    context_text=block.text,
                                )
                            )
                            seen.add(key)
                    break

                if row_label_mode:
                    if alias_configs and not any(
                        source_location_matches(
                            block.locator, config.get("source_location")
                        )
                        for config in alias_configs
                    ):
                        continue
                    for alias_index in alias_indexes:
                        if alias_index + 1 >= len(current_values):
                            continue
                        candidate = current_values[alias_index + 1].strip()
                        if not candidate:
                            continue
                        key = (code, str(block.locator), alias)
                        if key in seen:
                            continue
                        proposals.append(
                            ExtractionProposal(
                                code,
                                candidate,
                                dict(block.locator),
                                alias,
                                confidence=0.84,
                                context_locator=dict(block.locator),
                                context_text=block.text,
                            )
                        )
                        seen.add(key)
                    break
    return proposals


def infer_document_scope(
    blocks: Sequence[SourceBlock],
) -> dict[str, Any]:
    """Suggest evidence-backed scope dimensions without applying them automatically."""
    suggestions: dict[str, list[dict[str, Any]]] = {
        "client_name_candidates": [],
        "subject_name_candidates": [],
        "period_candidates": [],
        "valuation_date_candidates": [],
        "currency_candidates": [],
        "consolidation_scope_candidates": [],
    }
    patterns = {
        "client_name_candidates": re.compile(
            r"(?:委托人名称|委托方名称|委托人)"
            r"\s*[:：=]\s*([^\n|；;，,]{2,100})"
        ),
        "subject_name_candidates": re.compile(
            r"(?:被评估单位名称|被评估单位|评估对象名称|评估对象|产权持有人名称|产权持有人)"
            r"\s*[:：=]\s*([^\n|；;，,]{2,100})"
        ),
        "period_candidates": re.compile(
            r"(?:报告期|评估期间|财务报表期间|会计期间)"
            r"\s*[:：=]\s*("
            r"20\d{2}年\d{1,2}月\d{1,2}日?"
            r"(?:至|到|[-~—])20\d{2}年\d{1,2}月\d{1,2}日?"
            r"|20\d{2}年度|20\d{2}年"
            r"|(?:FY)?20\d{2}(?:[-/]20\d{2}|年(?:至|到|[-~—])20\d{2}年?)?"
            r")"
        ),
        "valuation_date_candidates": re.compile(
            r"(?:评估基准日|评估基准日期|基准日)"
            r"\s*[:：=]\s*((?:19|20)\d{2}[-/.年]\d{1,2}(?:[-/.月]\d{1,2}日?)?)"
        ),
    }
    currency_label = re.compile(
        r"(?:币种|货币单位|货币|计价币种|金额单位|currency)\s*[:：=]\s*"
        r"(人民币万元|人民币元|人民币亿元|万元人民币|人民币|RMB|CNY|美元|USD|US\$|港币|港元|HKD|欧元|EUR)",
        re.IGNORECASE,
    )
    currency_amount = re.compile(
        r"(?<![A-Za-z0-9])\d[\d,]*(?:\.\d+)?\s*"
        r"(人民币万元|人民币元|人民币亿元|万元人民币|美元|港币|港元|欧元)"
    )
    currency_codes = {
        "人民币": "CNY",
        "人民币元": "CNY",
        "人民币万元": "CNY",
        "人民币亿元": "CNY",
        "万元人民币": "CNY",
        "RMB": "CNY",
        "CNY": "CNY",
        "美元": "USD",
        "USD": "USD",
        "US$": "USD",
        "港币": "HKD",
        "港元": "HKD",
        "HKD": "HKD",
        "欧元": "EUR",
        "EUR": "EUR",
    }
    consolidation_tokens = (
        "合并口径",
        "母公司口径",
        "单体口径",
        "个别报表口径",
    )
    def add_candidate(
        key: str,
        value: str,
        block: SourceBlock,
        match_label: str,
        source_text: str,
    ) -> None:
        if value and not any(
            item["value"] == value for item in suggestions[key]
        ):
            suggestions[key].append(
                {
                    "value": value,
                    "matched_label": match_label,
                    "source_text": source_text,
                    "source_locator": dict(block.locator),
                }
            )

    for block in blocks:
        for key, pattern in patterns.items():
            for match in pattern.finditer(block.text):
                value = match.group(1).strip().strip("。；;，,")
                label_end = match.start(1) - match.start(0)
                match_label = match.group(0)[:label_end].strip(" :：=")
                add_candidate(key, value, block, match_label, match.group(0))
        for match in currency_label.finditer(block.text):
            currency_name = match.group(1)
            currency_key = currency_name.upper()
            currency = currency_codes.get(
                currency_key, currency_codes.get(currency_name, "")
            )
            label_end = match.start(1) - match.start(0)
            match_label = match.group(0)[:label_end].strip(" :：=")
            add_candidate(
                "currency_candidates",
                currency,
                block,
                match_label,
                match.group(0),
            )
        for match in currency_amount.finditer(block.text):
            currency = currency_codes[match.group(1)]
            add_candidate(
                "currency_candidates",
                currency,
                block,
                match.group(1),
                match.group(0),
            )
        for scope in consolidation_tokens:
            match = re.search(re.escape(scope), block.text)
            if match:
                add_candidate(
                    "consolidation_scope_candidates",
                    scope,
                    block,
                    scope,
                    match.group(0),
                )
    return {
        **suggestions,
        "requires_professional_confirmation": True,
    }


def _canonical(value: Any) -> str:
    if value is None:
        return ""
    try:
        normalized = Decimal(str(value).replace(",", "").strip()).normalize()
        return str(normalized)
    except (InvalidOperation, ValueError):
        return re.sub(r"\s+", "", str(value)).casefold()


def detect_fact_conflicts(
    facts: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Find differing values within the same field, subject and period."""
    groups: dict[
        tuple[str, str, str, str, str, str], list[Mapping[str, Any]]
    ] = defaultdict(list)
    for fact in facts:
        if fact.get("is_current", True):
            key = (
                str(fact.get("field_code") or ""),
                str(fact.get("subject_key") or ""),
                str(fact.get("period_key") or ""),
                str(fact.get("currency") or ""),
                str(fact.get("consolidation_scope") or ""),
                str(fact.get("unit") or ""),
            )
            groups[key].append(fact)

    conflicts = []
    for (
        field_code,
        subject_key,
        period_key,
        currency,
        consolidation_scope,
        unit,
    ), items in groups.items():
        values: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in items:
            value = item.get("value")
            if value is None and item.get("value_json"):
                try:
                    value = json.loads(item["value_json"])
                except (TypeError, json.JSONDecodeError):
                    value = item["value_json"]
            values[_canonical(value)].append(dict(item))
        values = {key: rows for key, rows in values.items() if key}
        if len(values) > 1:
            conflicts.append(
                {
                    "field_code": field_code,
                    "subject_key": subject_key,
                    "period_key": period_key,
                    "currency": currency,
                    "consolidation_scope": consolidation_scope,
                    "unit": unit,
                    "source_priority_ceiling": max(
                        int(item.get("source_priority") or 0) for item in items
                    ),
                    "values": [
                        {"canonical_value": key, "facts": rows} for key, rows in values.items()
                    ],
                    "status": "requires_professional_resolution",
                }
            )
    return conflicts


def assemble_report_context(
    facts: Sequence[Mapping[str, Any]],
    chapters: Sequence[Mapping[str, Any]],
    *,
    require_confirmed: bool = True,
) -> dict[str, Any]:
    """Assemble configured report chapters from current, optionally confirmed facts."""
    usable = [
        dict(fact)
        for fact in facts
        if fact.get("is_current", True)
        and (not require_confirmed or fact.get("review_status", fact.get("status")) == "confirmed")
    ]
    index: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fact in usable:
        index[str(fact.get("field_code") or "")].append(fact)

    output = []
    for chapter in chapters:
        codes = list(chapter.get("field_codes") or [])
        output.append(
            {
                "chapter_code": chapter.get("chapter_code"),
                "chapter_name": chapter.get("chapter_name"),
                "generation_mode": chapter.get("generation_mode", "template"),
                "fields": {str(code): index.get(str(code), []) for code in codes},
                "missing_field_codes": [code for code in codes if not index.get(str(code))],
            }
        )

    excluded = sum(
        1
        for fact in facts
        if fact.get("is_current", True)
        and fact.get("review_status", fact.get("status")) != "confirmed"
    )
    return {
        "chapters": output,
        "fact_count": len(usable),
        "excluded_unconfirmed_count": excluded,
    }


def build_render_values(facts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Return only confirmed current facts for template rendering."""
    return {
        str(fact["field_code"]): fact.get("value")
        for fact in facts
        if fact.get("is_current", True)
        and fact.get("review_status", fact.get("status")) == "confirmed"
        and fact.get("field_code")
    }


def _replace_paragraph(
    paragraph: Any,
    field_values: Mapping[str, Any],
    variable_mapping: Mapping[str, str],
) -> None:
    """Replace mapped placeholders while retaining unaffected run formatting."""
    runs = list(paragraph.runs)
    original = "".join(run.text for run in runs)
    if "{{" not in original:
        return

    matches = list(DOCX_VARIABLE_RE.finditer(original))
    replacements: list[tuple[int, int, str]] = []
    for match in matches:
        variable = match.group(1).strip()
        field_code = variable_mapping.get(variable)
        if field_code is None or field_code not in field_values:
            continue
        value = field_values[field_code]
        replacements.append((match.start(), match.end(), "" if value is None else str(value)))

    # Work from right to left so offsets for earlier placeholders remain stable.
    for start_offset, end_offset, value in reversed(replacements):
        cursor = 0
        start_index = start_local = end_index = end_local = -1
        for index, run in enumerate(runs):
            run_end = cursor + len(run.text)
            if start_index < 0 and cursor <= start_offset < run_end:
                start_index = index
                start_local = start_offset - cursor
            if cursor < end_offset <= run_end:
                end_index = index
                end_local = end_offset - cursor
                break
            cursor = run_end

        if start_index < 0 or end_index < 0:
            # Empty or non-text-only paragraphs are left untouched rather than
            # flattening the paragraph and risking embedded Word objects.
            continue

        affected = runs[start_index : end_index + 1]
        if any(
            run._r.xpath(".//w:drawing | .//w:object | .//w:fldChar | .//w:instrText")
            for run in affected
        ):
            continue

        if start_index == end_index:
            run = runs[start_index]
            run.text = run.text[:start_local] + value + run.text[end_local:]
            continue

        first = runs[start_index]
        last = runs[end_index]
        first.text = first.text[:start_local] + value
        for run in runs[start_index + 1 : end_index]:
            run.text = ""
        last.text = last.text[end_local:]


def _render_container(
    container: Any,
    field_values: Mapping[str, Any],
    variable_mapping: Mapping[str, str],
) -> None:
    """Render every paragraph in a Word part, including nested tables/text boxes."""
    from docx.text.paragraph import Paragraph

    element = getattr(container, "_element", None)
    if element is None:
        element = getattr(container, "element", None)
    if element is None:
        return
    for paragraph_element in element.xpath(".//w:p"):
        paragraph = Paragraph(paragraph_element, container)
        _replace_paragraph(paragraph, field_values, variable_mapping)


def render_docx_template(
    template_bytes: bytes,
    field_values: Mapping[str, Any],
    variable_mapping: Mapping[str, str],
) -> bytes:
    """Render configured variables in DOCX body, tables, headers and footers."""
    validate_docx_template_container(template_bytes)
    from docx import Document

    document = Document(io.BytesIO(template_bytes))
    _render_container(document, field_values, variable_mapping)
    for section in document.sections:
        _render_container(section.header, field_values, variable_mapping)
        _render_container(section.footer, field_values, variable_mapping)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _split_markdown_table_row(line: str) -> list[str]:
    """Split a Markdown table row using backslash parity for escaped pipes."""
    value = line.strip()
    if value.startswith("|"):
        value = value[1:]
    if value.endswith("|"):
        trailing_slashes = 0
        cursor = len(value) - 2
        while cursor >= 0 and value[cursor] == "\\":
            trailing_slashes += 1
            cursor -= 1
        if trailing_slashes % 2 == 0:
            value = value[:-1]

    cells: list[str] = []
    current: list[str] = []
    index = 0
    while index < len(value):
        if value[index] != "\\":
            if value[index] == "|":
                cells.append("".join(current).strip())
                current = []
            else:
                current.append(value[index])
            index += 1
            continue

        run_end = index
        while run_end < len(value) and value[run_end] == "\\":
            run_end += 1
        slash_count = run_end - index
        current.extend("\\" * (slash_count // 2))
        if run_end < len(value) and value[run_end] == "|":
            if slash_count % 2:
                current.append("|")
            else:
                cells.append("".join(current).strip())
                current = []
            index = run_end + 1
        else:
            if slash_count % 2:
                current.append("\\")
            index = run_end

    cells.append("".join(current).strip())
    return cells

def render_docx_with_chapter_sections(
    template_bytes: bytes,
    field_values: Mapping[str, Any],
    variable_mapping: Mapping[str, str],
    sections: Sequence[Mapping[str, Any]],
) -> bytes:
    """Render confirmed chapter text beneath its matching template heading."""
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    rendered = render_docx_template(template_bytes, field_values, variable_mapping)
    document = Document(io.BytesIO(rendered))
    update_fields = document.settings.element.find(qn("w:updateFields"))
    if update_fields is None:
        update_fields = OxmlElement("w:updateFields")
        document.settings.element.append(update_fields)
    update_fields.set(qn("w:val"), "true")

    def iter_paragraphs(container: Any) -> Iterable[Any]:
        yield from container.paragraphs
        for table in container.tables:
            for row in table.rows:
                for cell in row.cells:
                    yield from iter_paragraphs(cell)

    def normalize_heading(value: str) -> str:
        normalized = re.sub(
            r"^\s*(?:第[一二三四五六七八九十百0-9]+部分|说明[一二三四五六七八九十百0-9]+)\s*",
            "",
            value,
        )
        normalized = re.sub(
            r"^\s*[一二三四五六七八九十百0-9]+[、.．)）]\s*",
            "",
            normalized,
        )
        return re.sub(r"\s+", "", normalized).casefold()

    headings: dict[str, list[Any]] = defaultdict(list)
    styled_headings: dict[str, list[Any]] = defaultdict(list)
    for paragraph in iter_paragraphs(document):
        key = normalize_heading(paragraph.text.strip())
        if key:
            headings[key].append(paragraph)
            style_name = str(getattr(paragraph.style, "name", "") or "").casefold()
            if style_name.startswith(("heading", "标题")):
                styled_headings[key].append(paragraph)
    used: dict[str, int] = defaultdict(int)

    for section in sorted(sections, key=lambda item: int(item.get("ordinal") or 0)):
        section_name = str(section.get("section_name") or "").strip()
        content = str(section.get("content_markdown") or "").strip()
        if not section_name or not content:
            raise ValueError("every finalized report section must have a title and accepted content")
        key = normalize_heading(section_name)
        preferred = styled_headings.get(key, [])
        candidates = preferred or headings.get(key, [])
        index = used[key] if preferred else len(candidates) - 1 - used[key]
        if index < 0 or index >= len(candidates):
            raise ValueError(
                f"report template heading not found for section {section.get('section_code')}: "
                f"{section_name}"
            )
        heading = candidates[index]
        used[key] += 1
        if DOCX_VARIABLE_RE.search(content):
            raise ValueError(
                f"chapter {section.get('section_code')} contains unresolved template variables"
            )
        cursor = heading._p
        lines = content.splitlines()
        line_index = 0
        while line_index < len(lines):
            line = lines[line_index].strip()
            if not line:
                line_index += 1
                continue
            if (
                line.startswith("|")
                and line_index + 1 < len(lines)
                and re.fullmatch(
                    r"\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?",
                    lines[line_index + 1].strip(),
                )
            ):
                headers = _split_markdown_table_row(line)
                if hasattr(heading._parent, "_tc"):
                    table = heading._parent.add_table(rows=1, cols=len(headers))
                else:
                    table = document.add_table(rows=1, cols=len(headers))
                try:
                    table.style = "Table Grid"
                except KeyError:
                    pass
                for column, header in enumerate(headers):
                    table.rows[0].cells[column].text = header
                cursor.addnext(table._tbl)
                cursor = table._tbl
                line_index += 2
                while line_index < len(lines) and lines[line_index].strip().startswith("|"):
                    cells = _split_markdown_table_row(lines[line_index])
                    if len(cells) != len(headers):
                        raise ValueError(
                            f"chapter {section.get('section_code')} contains a Markdown "
                            "table row with a different number of cells than its header"
                        )
                    row = table.add_row()
                    for column, cell in enumerate(cells):
                        row.cells[column].text = cell
                    line_index += 1
                continue

            style_name = None
            if line.startswith("### "):
                style_name, line = "Heading 3", line[4:].strip()
            elif line.startswith("## "):
                style_name, line = "Heading 2", line[3:].strip()
            elif line.startswith("# "):
                style_name, line = "Heading 2", line[2:].strip()
            elif line.startswith(("- ", "* ")):
                style_name, line = "List Bullet", line[2:].strip()
            elif re.match(r"^\d+[.)、]\s+", line):
                style_name, line = "List Number", re.sub(r"^\d+[.)、]\s+", "", line)
            paragraph_xml = OxmlElement("w:p")
            cursor.addnext(paragraph_xml)
            paragraph = Paragraph(paragraph_xml, heading._parent)
            if style_name:
                try:
                    paragraph.style = style_name
                except KeyError:
                    pass
            paragraph.add_run(line)
            cursor = paragraph_xml
            line_index += 1

    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def unresolved_docx_variables(
    template_bytes: bytes,
    variable_mapping: Mapping[str, str],
    field_values: Mapping[str, Any],
) -> list[str]:
    """Return placeholders that could not be resolved before rendering."""
    validate_docx_template_container(template_bytes)
    from docx import Document

    document = Document(io.BytesIO(template_bytes))
    found: set[str] = set()

    def scan(container: Any) -> None:
        from docx.text.paragraph import Paragraph

        element = getattr(container, "_element", None)
        if element is None:
            element = getattr(container, "element", None)
        if element is None:
            return
        for paragraph_element in element.xpath(".//w:p"):
            paragraph = Paragraph(paragraph_element, container)
            found.update(
                match.group(1)
                for match in DOCX_VARIABLE_RE.finditer(paragraph.text)
            )

    scan(document)
    for section in document.sections:
        scan(section.header)
        scan(section.footer)
    return sorted(
        {name.strip() for name in found if variable_mapping.get(name.strip()) not in field_values}
    )
