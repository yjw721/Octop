from __future__ import annotations

import csv
from io import BytesIO, StringIO

import pytest
from openpyxl import Workbook

from octop.infra.asset_review.billing_file_import import (
    inspect_billing_workbook,
    parse_billing_file,
)


def test_parse_csv_preserves_configurable_headers_and_utf8_bom() -> None:
    stream = StringIO()
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(["Request ID", "Model Name", "Amount"])
    writer.writerow(["req-1", "模型-A", "0.0123"])
    content = b"\xef\xbb\xbf" + stream.getvalue().encode("utf-8")

    rows = parse_billing_file(content, filename="export.CSV")

    assert rows == [{"Request ID": "req-1", "Model Name": "模型-A", "Amount": "0.0123"}]


def test_parse_xlsx_requires_explicit_sheet_when_multiple_sheets_have_data() -> None:
    workbook = Workbook()
    first = workbook.active
    first.title = "Usage"
    first.append(["Request ID", "Amount"])
    first.append(["req-1", 0.1])
    second = workbook.create_sheet("Credits")
    second.append(["Request ID", "Amount"])
    second.append(["req-2", -0.1])
    stream = BytesIO()
    workbook.save(stream)

    with pytest.raises(ValueError, match="exactly one non-empty worksheet"):
        parse_billing_file(stream.getvalue(), filename="export.xlsx")

    rows = parse_billing_file(
        stream.getvalue(), filename="export.xlsx", sheet_name="Usage"
    )
    assert rows == [{"Request ID": "req-1", "Amount": 0.1}]


def test_inspect_workbook_returns_non_empty_sheets_and_selection_requirement() -> None:
    workbook = Workbook()
    first = workbook.active
    first.title = "Usage"
    first.append(["Request ID", "Amount"])
    first.append(["req-1", 0.1])
    second = workbook.create_sheet("Credits")
    second.append(["Request ID", "Amount"])
    second.append(["req-2", -0.1])
    workbook.create_sheet("Empty")
    stream = BytesIO()
    workbook.save(stream)

    result = inspect_billing_workbook(stream.getvalue())

    assert result["worksheet_count"] == 2
    assert result["requires_selection"] is True
    assert [sheet["name"] for sheet in result["worksheets"]] == ["Usage", "Credits"]


def test_inspect_workbook_rejects_invalid_xlsx() -> None:
    with pytest.raises(ValueError, match="valid ZIP workbook"):
        inspect_billing_workbook(b"not-a-workbook")


def test_parser_rejects_duplicate_headers_and_unsupported_files() -> None:
    with pytest.raises(ValueError, match="duplicate column headers"):
        parse_billing_file(b"id,id\n1,2\n", filename="billing.csv")
    with pytest.raises(ValueError, match="unsupported billing file type"):
        parse_billing_file(b"data", filename="billing.xls")


def test_parser_rejects_non_empty_values_beyond_declared_headers() -> None:
    with pytest.raises(ValueError, match="beyond the declared header columns"):
        parse_billing_file(
            b"id,value\n1,accepted,unmapped\n",
            filename="billing.csv",
        )


def test_parser_rejects_file_larger_than_configured_byte_limit() -> None:
    with pytest.raises(ValueError, match="configured file-size limit"):
        parse_billing_file(
            b"id,value\n1,accepted\n",
            filename="billing.csv",
            max_file_bytes=8,
        )


def test_workbook_inspection_enforces_configured_file_byte_limit() -> None:
    with pytest.raises(ValueError, match="configured file-size limit"):
        inspect_billing_workbook(b"not-empty", max_file_bytes=4)


def test_parser_enforces_row_limit() -> None:
    with pytest.raises(ValueError, match="row limit"):
        parse_billing_file(
            b"id,value\n1,a\n2,b\n", filename="billing.csv", max_rows=1
        )
