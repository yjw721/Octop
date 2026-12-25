"""Configuration-driven importer for institution asset-review workbooks."""

from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict
from datetime import date, datetime
from io import BytesIO
from typing import Any

from openpyxl import load_workbook

_META_SHEET_TOKENS = ("总览", "填写样例", "说明")
_REFERENCE_SHEET_TOKENS = ("受控词表",)
_REQUIRED_SHEETS = ("02_数据字典",)
_MAX_WORKBOOK_BYTES = 20 * 1024 * 1024
_MAX_SHEETS = 80
_MAX_ROWS_PER_SHEET = 20_000
_MAX_TOTAL_ITEMS = 50_000


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    return str(value)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _is_meta_sheet(title: str) -> bool:
    return any(token in title for token in _META_SHEET_TOKENS)


def _header_row_index(rows: list[tuple[Any, ...]], title: str) -> int:
    if any(token in title for token in _REFERENCE_SHEET_TOKENS):
        return 0
    for index, row in enumerate(rows[:8]):
        if row and _text(row[0]) == "填写责任":
            header_index = index + 1
            if header_index < len(rows):
                return header_index
    for index, row in enumerate(rows[:8]):
        if sum(bool(_text(value)) for value in row) >= 3:
            return index
    raise ValueError(f"工作表 {title} 未识别到有效表头")


def _key_column_indices(headers: list[str], data_rows: list[tuple[Any, ...]]) -> list[int]:
    candidates = [
        index
        for index, header in enumerate(headers)
        if any(token in header.casefold() for token in ("id", "编码", "编号", "code"))
    ]
    if candidates:
        scored = []
        for index in candidates:
            values = {
                _text(row[index]) for row in data_rows if index < len(row) and _text(row[index])
            }
            scored.append((len(values), -index, index))
        return [max(scored)[2]]
    return list(range(min(2, len(headers))))


def _item_key(
    headers: list[str], payload: dict[str, Any], row_number: int, key_indices: list[int]
) -> str:
    parts = [
        f"{headers[index]}={_text(payload.get(headers[index]))}"
        for index in key_indices
        if index < len(headers) and _text(payload.get(headers[index]))
    ]
    return "|".join(parts) if parts else f"row:{row_number}"


def _source_status(headers: list[str], payload: dict[str, Any]) -> str:
    status_priority = (
        "专业确认状态",
        "确认状态",
        "核验状态",
        "规则状态",
        "标注状态",
        "质量状态",
        "当前有效状态",
        "状态",
    )
    for header in status_priority:
        if header in headers:
            return _text(payload.get(header))
    return ""


def parse_standard_workbook(content: bytes, filename: str) -> dict[str, Any]:
    """Parse a workbook into a reviewable draft; no imported row is auto-approved.

    Headers are discovered per sheet, source column names and row numbers are
    retained, and explanatory/example tabs are excluded.
    """
    if not content:
        raise ValueError("工作簿内容为空")
    if len(content) > _MAX_WORKBOOK_BYTES:
        raise ValueError("工作簿超过 20 MB 导入上限")
    if not filename.lower().endswith(".xlsx"):
        raise ValueError("目前仅支持 .xlsx 格式的机构填报工作簿")

    try:
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=False)
    except Exception as exc:
        raise ValueError("无法读取 Excel 工作簿，请检查文件是否损坏或格式是否正确") from exc

    try:
        if len(workbook.sheetnames) > _MAX_SHEETS:
            raise ValueError("工作簿工作表数量超过限制")
        missing = [name for name in _REQUIRED_SHEETS if name not in workbook.sheetnames]
        if missing:
            raise ValueError(f"缺少必要工作表：{', '.join(missing)}")

        items: list[dict[str, Any]] = []
        sheet_summaries: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        seen_keys: dict[str, set[str]] = defaultdict(set)

        for worksheet in workbook.worksheets:
            title = worksheet.title.strip()
            if _is_meta_sheet(title):
                continue
            # Guard before materializing worksheet rows: read_only mode limits
            # cell objects, but list(iter_rows()) can still exhaust memory on a
            # maliciously inflated worksheet dimension.
            if worksheet.max_row and worksheet.max_row > _MAX_ROWS_PER_SHEET + 8:
                raise ValueError(f"工作表 {title} 数据行超过限制")
            rows = list(worksheet.iter_rows(values_only=True))
            if not rows:
                continue
            header_index = _header_row_index(rows, title)
            headers = [_text(value) for value in rows[header_index]]
            while headers and not headers[-1]:
                headers.pop()
            if not headers or sum(bool(header) for header in headers) < 2:
                warnings.append(
                    {
                        "sheet_name": title,
                        "row_number": header_index + 1,
                        "code": "invalid_header",
                        "message": "有效表头列不足",
                    }
                )
                continue

            responsibility = []
            if header_index > 0:
                preceding = rows[header_index - 1]
                if preceding and _text(preceding[0]) == "填写责任":
                    responsibility = [_text(value) for value in preceding[: len(headers)]]

            first_data_index = header_index + 1
            if (
                header_index > 0
                and rows[header_index - 1]
                and _text(rows[header_index - 1][0]) == "填写责任"
            ):
                first_data_index += 1

            sheet_count = 0
            data_rows = rows[first_data_index:]
            key_indices = _key_column_indices(headers, data_rows)
            if len(rows) - first_data_index > _MAX_ROWS_PER_SHEET:
                raise ValueError(f"工作表 {title} 数据行超过限制")

            for row_index in range(first_data_index, len(rows)):
                row = rows[row_index]
                values = list(row[: len(headers)])
                if not any(value is not None and _text(value) for value in values):
                    continue
                payload = {
                    header: _json_value(values[column_index])
                    for column_index, header in enumerate(headers)
                    if header
                }
                key = _item_key(headers, payload, row_index + 1, key_indices)
                if title == "02_数据字典":
                    canonical_code = next(
                        (
                            _text(payload.get(column))
                            for column in (
                                "标准字段编码（Field Code）",
                                "标准字段编码",
                                "字段编码",
                                "Field Code",
                            )
                            if _text(payload.get(column))
                        ),
                        "",
                    )
                    if canonical_code:
                        # Dictionary identity is the canonical field code, not an
                        # auxiliary mapping ID or another descriptive identifier.
                        key = f"字段编码={canonical_code}"
                if key.startswith("row:"):
                    warnings.append(
                        {
                            "sheet_name": title,
                            "row_number": row_index + 1,
                            "code": "missing_item_key",
                            "message": "该行缺少标识，已使用工作表行号作为临时标识",
                        }
                    )
                if key in seen_keys[title]:
                    warnings.append(
                        {
                            "sheet_name": title,
                            "row_number": row_index + 1,
                            "code": "duplicate_item_key",
                            "message": f"标识 {key} 在本工作表重复出现",
                        }
                    )
                seen_keys[title].add(key)
                items.append(
                    {
                        "sheet_name": title,
                        "row_number": row_index + 1,
                        "item_key": key,
                        "payload": payload,
                        "responsibility": responsibility,
                        "source_status": _source_status(headers, payload),
                        "review_state": "pending",
                    }
                )
                sheet_count += 1
                if len(items) > _MAX_TOTAL_ITEMS:
                    raise ValueError("工作簿有效数据行总数超过限制")

            sheet_summaries.append(
                {
                    "sheet_name": title,
                    "header_row": header_index + 1,
                    "column_count": len(headers),
                    "item_count": sheet_count,
                    "headers": headers,
                }
            )

        if not items:
            raise ValueError("工作簿中没有发现可导入的数据行")

        dictionary_code_columns = (
            "标准字段编码（Field Code）",
            "标准字段编码",
            "字段编码",
            "Field Code",
        )
        dictionary = {
            _text(
                next(
                    (
                        item["payload"].get(column)
                        for column in dictionary_code_columns
                        if _text(item["payload"].get(column))
                    ),
                    "",
                )
            )
            for item in items
            if item["sheet_name"] == "02_数据字典"
        }
        dictionary.discard("")
        mapping_target_columns = (
            "目标标准字段编码（Field Code）",
            "目标标准字段编码",
            "目标字段编码",
            "Target Field Code",
        )
        for item in items:
            if item["sheet_name"] != "03_字段映射":
                continue
            target = _text(
                next(
                    (
                        item["payload"].get(column)
                        for column in mapping_target_columns
                        if _text(item["payload"].get(column))
                    ),
                    "",
                )
            )
            if target and target not in dictionary:
                warnings.append(
                    {
                        "sheet_name": item["sheet_name"],
                        "row_number": item["row_number"],
                        "code": "unknown_dictionary_reference",
                        "message": f"目标字段编码 {target} 未在 02_数据字典中找到",
                    }
                )

        counts = Counter(item["sheet_name"] for item in items)
        summary = {
            "filename": filename,
            "sha256": hashlib.sha256(content).hexdigest(),
            "sheet_count": len(sheet_summaries),
            "item_count": len(items),
            "pending_count": len(items),
            "warning_count": len(warnings),
            "sheet_counts": dict(counts),
            "sheets": sheet_summaries,
            "warnings": warnings,
            "excluded_sheets": [name for name in workbook.sheetnames if _is_meta_sheet(name)],
        }
        return {"summary": summary, "items": items}
    finally:
        workbook.close()
