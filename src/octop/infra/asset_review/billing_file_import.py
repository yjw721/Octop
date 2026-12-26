"""Parse provider billing exports into neutral row records.

The parser deliberately does not infer provider schemas. Column names are preserved
verbatim so the project-scoped, versioned field mapping remains the sole authority
for normalization.
"""
from __future__ import annotations

import csv
import io
import zipfile
from pathlib import PurePath
from typing import Any

from openpyxl import load_workbook


SUPPORTED_SUFFIXES = {".csv", ".xlsx"}
DEFAULT_MAX_ROWS = 10000
DEFAULT_MAX_COLUMNS = 500
DEFAULT_MAX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_FILE_BYTES = 64 * 1024 * 1024


def inspect_billing_workbook(
    content: bytes,
    *,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_BYTES,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> dict[str, Any]:
    """Inspect non-empty worksheet names without importing or persisting rows."""
    if not content:
        raise ValueError("billing file is empty")
    if max_uncompressed_bytes < 1 or max_file_bytes < 1:
        raise ValueError("billing parser limits must be positive")
    if len(content) > max_file_bytes:
        raise ValueError("billing file exceeds the configured file-size limit")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            members = archive.infolist()
            if sum(item.file_size for item in members) > max_uncompressed_bytes:
                raise ValueError("XLSX file exceeds the configured expanded-size limit")
            if any(item.filename.lower().endswith("vbaproject.bin") for item in members):
                raise ValueError("macro-enabled workbooks are not supported")
    except zipfile.BadZipFile as exc:
        raise ValueError("XLSX file is not a valid ZIP workbook") from exc
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:
        raise ValueError("XLSX workbook could not be opened") from exc
    try:
        worksheets = [
            {"name": worksheet.title, "state": worksheet.sheet_state}
            for worksheet in workbook.worksheets
            if worksheet.max_row and worksheet.max_column
        ]
        if not worksheets:
            raise ValueError("XLSX workbook contains no non-empty worksheets")
        return {
            "worksheets": worksheets,
            "requires_selection": len(worksheets) > 1,
            "worksheet_count": len(worksheets),
        }
    finally:
        workbook.close()


def parse_billing_file(
    content: bytes,
    *,
    filename: str,
    sheet_name: str | None = None,
    max_rows: int = DEFAULT_MAX_ROWS,
    max_columns: int = DEFAULT_MAX_COLUMNS,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_BYTES,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> list[dict[str, Any]]:
    """Return header-keyed records from a CSV or XLSX file."""
    suffix = PurePath(filename).suffix.casefold()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError("unsupported billing file type; upload CSV or XLSX")
    if not content:
        raise ValueError("billing file is empty")
    if max_rows < 1 or max_columns < 1 or max_uncompressed_bytes < 1 or max_file_bytes < 1:
        raise ValueError("billing parser limits must be positive")
    if len(content) > max_file_bytes:
        raise ValueError("billing file exceeds the configured file-size limit")

    if suffix == ".csv":
        return _parse_csv(content, max_rows=max_rows, max_columns=max_columns)
    return _parse_xlsx(
        content,
        sheet_name=sheet_name,
        max_rows=max_rows,
        max_columns=max_columns,
        max_uncompressed_bytes=max_uncompressed_bytes,
    )


def _records_from_rows(
    rows: Any, *, max_rows: int, max_columns: int
) -> list[dict[str, Any]]:
    iterator = iter(rows)
    try:
        headers_raw = next(iterator)
    except StopIteration as exc:
        raise ValueError("billing file has no header row") from exc

    headers: list[str] = []
    for index, value in enumerate(headers_raw):
        header = str(value).strip() if value is not None else ""
        if not header:
            if any(cell is not None and str(cell).strip() for cell in headers_raw[index + 1 :]):
                raise ValueError("billing file contains a blank column header")
            break
        headers.append(header)
    if not headers:
        raise ValueError("billing file has no usable column headers")
    if len(headers) > max_columns:
        raise ValueError("billing file exceeds the configured column limit")
    if len(set(headers)) != len(headers):
        raise ValueError("billing file contains duplicate column headers")

    records: list[dict[str, Any]] = []
    for row_number, row in enumerate(iterator, start=2):
        if row_number - 1 > max_rows:
            raise ValueError("billing file exceeds the configured row limit")
        row_values = list(row)
        if any(
            value is not None and str(value).strip()
            for value in row_values[len(headers) :]
        ):
            raise ValueError(
                "billing row contains values beyond the declared header columns"
            )
        values = row_values[: len(headers)]
        if len(values) < len(headers):
            values.extend([None] * (len(headers) - len(values)))
        if not any(value is not None and str(value).strip() for value in values):
            continue
        records.append({
            header: _normalize_cell(value)
            for header, value in zip(headers, values, strict=True)
        })
    if not records:
        raise ValueError("billing file contains no data rows")
    return records


def _normalize_cell(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (str, int, float, bool)):
        return value.strip() if isinstance(value, str) else value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _parse_csv(content: bytes, *, max_rows: int, max_columns: int) -> list[dict[str, Any]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV encoding must be UTF-8 or UTF-8 with BOM") from exc
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    try:
        return _records_from_rows(
            csv.reader(io.StringIO(text, newline=""), dialect),
            max_rows=max_rows,
            max_columns=max_columns,
        )
    except csv.Error as exc:
        raise ValueError("CSV file is malformed") from exc


def _parse_xlsx(
    content: bytes,
    *,
    sheet_name: str | None,
    max_rows: int,
    max_columns: int,
    max_uncompressed_bytes: int,
) -> list[dict[str, Any]]:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            total_size = sum(item.file_size for item in archive.infolist())
            if total_size > max_uncompressed_bytes:
                raise ValueError("XLSX file exceeds the configured expanded-size limit")
            if any(item.filename.lower().endswith("vbaproject.bin") for item in archive.infolist()):
                raise ValueError("macro-enabled workbooks are not supported")
    except zipfile.BadZipFile as exc:
        raise ValueError("XLSX file is not a valid ZIP workbook") from exc

    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:
        raise ValueError("XLSX workbook could not be opened") from exc
    try:
        if sheet_name:
            if sheet_name not in workbook.sheetnames:
                raise ValueError("requested worksheet does not exist")
            worksheet = workbook[sheet_name]
        else:
            non_empty = [
                name for name in workbook.sheetnames
                if workbook[name].max_row and workbook[name].max_column
            ]
            if len(non_empty) != 1:
                raise ValueError(
                    "XLSX must contain exactly one non-empty worksheet or specify sheet_name"
                )
            worksheet = workbook[non_empty[0]]
        return _records_from_rows(
            worksheet.iter_rows(values_only=True),
            max_rows=max_rows,
            max_columns=max_columns,
        )
    finally:
        workbook.close()
