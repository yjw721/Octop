"""Deterministic text extraction adapters for common appraisal source documents."""
from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path
from typing import Any


def parse_document(filename: str, content: bytes, *, enable_ocr: bool = False) -> dict[str, Any]:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content), strict=False)
        pages = [page.extract_text() or "" for page in reader.pages]
        text = "\n\n".join(f"[第 {index + 1} 页]\n{page}" for index, page in enumerate(pages))
        ocr_used = False
        if enable_ocr and not text.strip():
            text = _ocr_pdf(content)
            ocr_used = bool(text.strip())
        return {"text": text, "page_count": len(pages), "parser": "pypdf", "ocr_used": ocr_used}
    if suffix == ".docx":
        from docx import Document

        document = Document(io.BytesIO(content))
        blocks = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
        for table_index, table in enumerate(document.tables, start=1):
            blocks.append(f"[表格 {table_index}]")
            blocks.extend(" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows)
        return {"text": "\n".join(blocks), "page_count": None, "parser": "python-docx", "ocr_used": False}
    if suffix == ".xlsx":
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        blocks: list[str] = []
        try:
            for sheet in workbook.worksheets:
                blocks.append(f"[工作表：{sheet.title}]")
                for row in sheet.iter_rows(values_only=True):
                    values = ["" if value is None else str(value) for value in row]
                    if any(value.strip() for value in values):
                        blocks.append(" | ".join(values))
        finally:
            workbook.close()
        return {"text": "\n".join(blocks), "page_count": None, "parser": "openpyxl", "ocr_used": False}
    if suffix == ".csv":
        decoded = content.decode("utf-8-sig")
        rows = csv.reader(io.StringIO(decoded))
        text = "\n".join(" | ".join(row) for row in rows)
        return {"text": text, "page_count": None, "parser": "csv", "ocr_used": False}
    if suffix == ".xls":
        import xlrd

        book = xlrd.open_workbook(file_contents=content)
        blocks = []
        for sheet in book.sheets():
            blocks.append(f"[工作表：{sheet.name}]")
            for row in range(sheet.nrows):
                blocks.append(" | ".join(str(value) for value in sheet.row_values(row)))
        return {"text": "\n".join(blocks), "page_count": None, "parser": "xlrd", "ocr_used": False}
    raise ValueError(f"unsupported document type: {suffix}")


def _ocr_pdf(content: bytes) -> str:
    """Optional RapidOCR adapter. OCR dependencies are installed via [knowledge-ocr]."""
    try:
        import fitz
        from rapidocr import RapidOCR
    except ImportError as exc:
        raise RuntimeError("OCR is not installed; install the knowledge-ocr extra") from exc

    engine = RapidOCR()
    document = fitz.open(stream=content, filetype="pdf")
    output: list[str] = []
    try:
        for page_number, page in enumerate(document, start=1):
            pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            result = engine(pixmap.tobytes("png"))
            lines: list[str] = []
            if result and result[0]:
                lines = [str(item[1]) for item in result[0] if len(item) > 1]
            output.append(f"[第 {page_number} 页]\n" + "\n".join(lines))
    finally:
        document.close()
    return "\n\n".join(output)
