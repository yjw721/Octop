"""DOCX template inspection and conservative field-mapping suggestions."""

from __future__ import annotations

import re
import zipfile
from collections.abc import Iterable, Mapping
from io import BytesIO
from typing import Any

DOCX_VARIABLE_RE = re.compile(r"\{\{\s*([^\r\n{}]+?)\s*\}\}")
_VARIABLE_RE = DOCX_VARIABLE_RE
_MAX_VARIABLES = 5000
_MAX_VARIABLE_NAME_LENGTH = 128
_MAX_PARAGRAPHS = 100_000
_MAX_TABLES = 10_000
_MAX_TABLE_CELLS = 250_000
_MAX_VARIABLE_OCCURRENCES = 100_000
_MAX_DOCX_BYTES = 50 * 1024 * 1024
_MAX_DOCX_MEMBERS = 4096
_MAX_DOCX_MEMBER_BYTES = 64 * 1024 * 1024
_MAX_DOCX_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
_MAX_DOCX_COMPRESSION_RATIO = 500


def _validate_docx_container(content: bytes) -> None:
    """Reject malformed or resource-exhausting OOXML containers before parsing."""
    if not isinstance(content, bytes) or not content:
        raise ValueError("DOCX 模板内容为空或类型无效")
    if len(content) > _MAX_DOCX_BYTES:
        raise ValueError("DOCX 模板压缩文件超过 50 MiB 安全上限")
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            members = archive.infolist()
            if len(members) > _MAX_DOCX_MEMBERS:
                raise ValueError("DOCX 模板 ZIP 成员数量超过安全限制")
            names: set[str] = set()
            total_size = 0
            required = {"[content_types].xml", "word/document.xml"}
            for member in members:
                name = member.filename.replace("\\", "/")
                parts = name.split("/")
                if name.startswith("/") or any(part in {".", ".."} for part in parts):
                    raise ValueError("DOCX 模板包含不安全的 ZIP 路径")
                normalized = name.casefold()
                if normalized in names:
                    raise ValueError("DOCX 模板包含重复的 ZIP 成员路径")
                names.add(normalized)
                if member.flag_bits & 0x1:
                    raise ValueError("DOCX 模板不允许加密 ZIP 成员")
                if member.file_size > _MAX_DOCX_MEMBER_BYTES:
                    raise ValueError("DOCX 模板单个 ZIP 成员超过安全上限")
                total_size += member.file_size
                if total_size > _MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise ValueError("DOCX 模板解压后总大小超过安全上限")
                if member.file_size and member.compress_size == 0:
                    raise ValueError("DOCX 模板 ZIP 压缩信息无效")
                if (
                    member.compress_size
                    and member.file_size / member.compress_size > _MAX_DOCX_COMPRESSION_RATIO
                ):
                    raise ValueError("DOCX 模板压缩比超过安全上限")
            missing = required - names
            if missing:
                raise ValueError("DOCX 模板缺少必要的 OOXML 文件")
    except ValueError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, RuntimeError, KeyError) as exc:
        raise ValueError("DOCX 模板不是有效的 OOXML 文件") from exc


def validate_docx_template_container(content: bytes) -> None:
    """Public validation entry point shared by inspection and rendering paths."""
    _validate_docx_container(content)


def _normal(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def inspect_docx_template(content: bytes) -> dict[str, Any]:
    """Inspect headings, tables and placeholders without changing the DOCX."""
    _validate_docx_container(content)
    from docx import Document

    try:
        document = Document(BytesIO(content))
    except (ValueError, OSError, KeyError, zipfile.BadZipFile, RuntimeError) as exc:
        raise ValueError("DOCX 模板解析失败，请检查文件完整性") from exc
    occurrences: dict[str, list[dict[str, Any]]] = {}
    headings: list[dict[str, Any]] = []
    paragraph_count = 0
    table_count = 0
    table_cell_count = 0
    variable_occurrence_count = 0

    def scan_container(container: Any, location: dict[str, Any]) -> None:
        nonlocal paragraph_count, table_count, table_cell_count, variable_occurrence_count
        from docx.text.paragraph import Paragraph

        def record_paragraph(paragraph: Any, locator: dict[str, Any]) -> None:
            nonlocal paragraph_count, variable_occurrence_count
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
                        "locator": locator,
                    }
                )
            for match in _VARIABLE_RE.finditer(text):
                name = match.group(1).strip()
                if not name:
                    continue
                if len(name) > _MAX_VARIABLE_NAME_LENGTH:
                    raise ValueError("DOCX 模板变量名称超过 128 个字符")
                if any(ord(character) < 32 for character in name):
                    raise ValueError("DOCX 模板变量名称包含控制字符")
                variable_occurrence_count += 1
                if variable_occurrence_count > _MAX_VARIABLE_OCCURRENCES:
                    raise ValueError("DOCX 模板变量出现次数超过安全限制")
                occurrences.setdefault(name, []).append(
                    {**locator, "style": style_name[:100]}
                )

        for index, paragraph in enumerate(container.paragraphs, 1):
            record_paragraph(paragraph, {**location, "paragraph": index})
            for textbox_index, textbox_element in enumerate(
                paragraph._p.xpath(".//w:txbxContent/w:p"), 1
            ):
                textbox_paragraph = Paragraph(textbox_element, paragraph._parent)
                record_paragraph(
                    textbox_paragraph,
                    {
                        **location,
                        "paragraph": index,
                        "textbox_paragraph": textbox_index,
                    },
                )
        for table_index, table in enumerate(container.tables, 1):
            table_count += 1
            if table_count > _MAX_TABLES:
                raise ValueError("DOCX 模板表格数量超过安全限制")
            for row_index, row in enumerate(table.rows, 1):
                for cell_index, cell in enumerate(row.cells, 1):
                    table_cell_count += 1
                    if table_cell_count > _MAX_TABLE_CELLS:
                        raise ValueError("DOCX 模板表格单元格数量超过安全限制")
                    scan_container(
                        cell,
                        {
                            **location,
                            "table": table_index,
                            "row": row_index,
                            "cell": cell_index,
                        },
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
    *,
    field_code_columns: Iterable[str] = (
        "标准字段编码（Field Code）",
        "标准字段编码",
        "字段编码",
        "Field Code",
    ),
    field_name_columns: Iterable[str] = (
        "英文/系统字段名（可选）",
        "系统字段名",
        "英文名称",
        "字段英文名称",
        "系统变量名",
        "English Name",
    ),
) -> dict[str, list[str]]:
    """Return exact identifier matches only; suggestions never confirm mappings."""
    code_columns = tuple(field_code_columns)
    name_columns = tuple(field_name_columns)
    candidates: dict[str, set[str]] = {}
    for item in dictionary_items:
        review_state = item.get("review_state")
        if review_state is not None and review_state != "confirmed":
            continue
        payload = item.get("payload") or {}
        if not isinstance(payload, Mapping):
            continue
        field_code = str(
            item.get("canonical_field_code")
            or next((payload.get(column) for column in code_columns if payload.get(column)), "")
            or ""
        ).strip()
        if not field_code:
            continue
        names = [field_code, *(payload.get(column) for column in name_columns)]
        for name in names:
            normalized = _normal(name)
            if normalized:
                candidates.setdefault(normalized, set()).add(field_code)
    result: dict[str, list[str]] = {}
    for variable in variables:
        matches = sorted(candidates.get(_normal(variable), set()))
        result[variable] = matches
    return result
