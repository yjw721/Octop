"""Config-driven extraction, reconciliation and deterministic report assembly."""

from __future__ import annotations

import csv
import io
import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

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


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def extract_source_blocks(filename: str, content: bytes) -> list[SourceBlock]:
    """Extract text blocks while retaining their source coordinates."""
    suffix = Path(filename).suffix.lower()
    if suffix in {".txt", ".md", ".json", ".xml"}:
        return [
            SourceBlock(line, {"line": index}, "text")
            for index, line in enumerate(_decode(content).splitlines(), 1)
            if line.strip()
        ]
    if suffix == ".csv":
        rows = csv.reader(io.StringIO(_decode(content)))
        return [
            SourceBlock(" | ".join(row), {"row": index}, "row")
            for index, row in enumerate(rows, 1)
            if any(cell.strip() for cell in row)
        ]
    if suffix in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        blocks: list[SourceBlock] = []
        for worksheet in workbook.worksheets:
            for row in worksheet.iter_rows():
                values = [str(cell.value).strip() for cell in row if cell.value is not None]
                if values:
                    blocks.append(
                        SourceBlock(
                            " | ".join(values),
                            {
                                "sheet": worksheet.title,
                                "row": row[0].row,
                                "cells": [
                                    cell.coordinate for cell in row if cell.value is not None
                                ],
                            },
                            "row",
                        )
                    )
        workbook.close()
        return blocks
    if suffix == ".docx":
        from docx import Document

        document = Document(io.BytesIO(content))
        blocks = []
        for index, paragraph in enumerate(document.paragraphs, 1):
            if paragraph.text.strip():
                blocks.append(SourceBlock(paragraph.text, {"paragraph": index}, "paragraph"))
        for table_index, table in enumerate(document.tables, 1):
            for row_index, row in enumerate(table.rows, 1):
                value = " | ".join(cell.text.strip() for cell in row.cells)
                if value.strip(" |"):
                    blocks.append(
                        SourceBlock(value, {"table": table_index, "row": row_index}, "table_row")
                    )
        return blocks
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content))
        blocks = []
        for index, page in enumerate(reader.pages, 1):
            value = page.extract_text() or ""
            if value.strip():
                blocks.append(SourceBlock(value, {"page": index}, "page"))
        return blocks
    raise ValueError(f"unsupported document type: {suffix or 'unknown'}")


def propose_field_matches(
    blocks: Sequence[SourceBlock],
    dictionary: Sequence[Mapping[str, Any]],
) -> list[ExtractionProposal]:
    """Suggest field matches from configured aliases; never confirm automatically."""
    proposals: list[ExtractionProposal] = []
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
            {str(alias).strip() for alias in aliases if alias and len(str(alias).strip()) >= 2},
            key=len,
            reverse=True,
        )
        for block in blocks:
            for alias in normalized_aliases:
                match = re.search(
                    re.escape(alias) + r"\s*[:：=]\s*([^\n|；;]{1,240})",
                    block.text,
                    re.IGNORECASE,
                )
                if match:
                    proposals.append(
                        ExtractionProposal(code, match.group(1).strip(), dict(block.locator), alias)
                    )
                    break
    return proposals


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
    groups: dict[tuple[str, str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for fact in facts:
        if fact.get("is_current", True):
            key = (
                str(fact.get("field_code") or ""),
                str(fact.get("subject_key") or ""),
                str(fact.get("period_key") or ""),
            )
            groups[key].append(fact)

    conflicts = []
    for (field_code, subject_key, period_key), items in groups.items():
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
    for paragraph in container.paragraphs:
        _replace_paragraph(paragraph, field_values, variable_mapping)
    for table in container.tables:
        for row in table.rows:
            for cell in row.cells:
                _render_container(cell, field_values, variable_mapping)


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
        for paragraph in container.paragraphs:
            found.update(match.group(1) for match in DOCX_VARIABLE_RE.finditer(paragraph.text))
        for table in container.tables:
            for row in table.rows:
                for cell in row.cells:
                    scan(cell)

    scan(document)
    for section in document.sections:
        scan(section.header)
        scan(section.footer)
    return sorted(
        {name.strip() for name in found if variable_mapping.get(name.strip()) not in field_values}
    )
