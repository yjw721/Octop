"""DOCX template inspection and conservative field-mapping suggestions."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from io import BytesIO
from typing import Any

_VARIABLE_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_MAX_VARIABLES = 5000
_MAX_PARAGRAPHS = 100_000


def _normal(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def inspect_docx_template(content: bytes) -> dict[str, Any]:
    """Inspect headings, tables and placeholders without changing the DOCX."""
    from docx import Document

    document = Document(BytesIO(content))
    occurrences: dict[str, list[dict[str, Any]]] = {}
    headings: list[dict[str, Any]] = []
    paragraph_count = 0
    table_count = 0

    def scan_container(container: Any, location: dict[str, Any]) -> None:
        nonlocal paragraph_count, table_count
        for index, paragraph in enumerate(container.paragraphs, 1):
            paragraph_count += 1
            if paragraph_count > _MAX_PARAGRAPHS:
                raise ValueError("DOCX 模板段落数量超过安全限制")
            text = paragraph.text or ""
            style_name = getattr(getattr(paragraph, "style", None), "name", "") or ""
            if style_name.casefold().startswith(("heading", "标题")) and text.strip():
                headings.append(
                    {
                        "text": text.strip()[:500],
                        "style": style_name[:100],
                        "locator": {**location, "paragraph": index},
                    }
                )
            for match in _VARIABLE_RE.finditer(text):
                name = match.group(1).strip()
                if not name:
                    continue
                occurrences.setdefault(name, []).append(
                    {
                        **location,
                        "paragraph": index,
                        "style": style_name[:100],
                    }
                )
        for table_index, table in enumerate(container.tables, 1):
            table_count += 1
            for row_index, row in enumerate(table.rows, 1):
                for cell_index, cell in enumerate(row.cells, 1):
                    for paragraph_index, paragraph in enumerate(cell.paragraphs, 1):
                        paragraph_count += 1
                        if paragraph_count > _MAX_PARAGRAPHS:
                            raise ValueError("DOCX 模板段落数量超过安全限制")
                        for match in _VARIABLE_RE.finditer(paragraph.text or ""):
                            name = match.group(1).strip()
                            if name:
                                occurrences.setdefault(name, []).append(
                                    {
                                        **location,
                                        "table": table_index,
                                        "row": row_index,
                                        "cell": cell_index,
                                        "paragraph": paragraph_index,
                                    }
                                )

    scan_container(document, {"part": "body"})
    for section_index, section in enumerate(document.sections, 1):
        scan_container(section.header, {"part": "header", "section": section_index})
        scan_container(section.footer, {"part": "footer", "section": section_index})

    if len(occurrences) > _MAX_VARIABLES:
        raise ValueError("DOCX 模板变量数量超过安全限制")

    variables = [
        {
            "name": name,
            "occurrence_count": len(locations),
            "locations": locations[:100],
            "mapping_status": "pending",
            "field_code": None,
        }
        for name, locations in sorted(occurrences.items(), key=lambda item: item[0].casefold())
    ]
    return {
        "structure": {
            "headings": headings,
            "table_count": table_count,
            "paragraph_count": paragraph_count,
            "section_count": len(document.sections),
        },
        "variables": variables,
        "variable_count": len(variables),
    }


def suggest_variable_mappings(
    variables: Iterable[str],
    dictionary_items: Iterable[Mapping[str, Any]],
) -> dict[str, list[str]]:
    """Return exact identifier matches only; suggestions never confirm mappings."""
    candidates: dict[str, set[str]] = {}
    for item in dictionary_items:
        review_state = item.get("review_state")
        if review_state is not None and review_state != "confirmed":
            continue
        payload = item.get("payload") or {}
        if not isinstance(payload, Mapping):
            continue
        field_code = str(
            payload.get("标准字段编码（Field Code）")
            or payload.get("标准字段编码")
            or payload.get("字段编码")
            or payload.get("Field Code")
            or ""
        ).strip()
        if not field_code:
            continue
        names = [
            field_code,
            payload.get("英文/系统字段名（可选）"),
            payload.get("系统字段名"),
            payload.get("英文名称"),
            payload.get("English Name"),
        ]
        for name in names:
            normalized = _normal(name)
            if normalized:
                candidates.setdefault(normalized, set()).add(field_code)
    result: dict[str, list[str]] = {}
    for variable in variables:
        matches = sorted(candidates.get(_normal(variable), set()))
        result[variable] = matches
    return result
