from __future__ import annotations

import hashlib
import io
import os
import stat
import zipfile
from pathlib import Path

import pytest

from octop.api.routers.asset_review_documents import _validate_file
from octop.infra.asset_review.document_parser import parse_document
from octop.infra.asset_review.document_storage import LocalDocumentStorage
from octop.infra.asset_review.documents import AssetReviewDocumentRepository
from octop.infra.asset_review.projects import AssetReviewProjectRepository
from octop.infra.db.pool import SqlitePool


def _database(tmp_path: Path) -> SqlitePool:
    db = SqlitePool(tmp_path / "asset-review-documents.db")
    migrations = Path(__file__).resolve().parents[3] / "src/octop/infra/db/migrations"
    with db.connect() as conn:
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO _schema_version(version) VALUES (32)")
        conn.execute("INSERT INTO users(id) VALUES (1), (2)")
        conn.executescript((migrations / "033_asset_review.sql").read_text(encoding="utf-8"))
        conn.executescript((migrations / "034_asset_review_documents.sql").read_text(encoding="utf-8"))
    return db


def test_document_repository_scopes_records_and_enforces_write_role(tmp_path: Path) -> None:
    db = _database(tmp_path)
    try:
        project = AssetReviewProjectRepository(db).create(owner_user_id=1, values={"name": "资料项目"})
        repo = AssetReviewDocumentRepository(db)
        record = repo.create(
            project_id=project["project_id"], user_id=1, name="评估说明.pdf",
            document_type="source", storage_key="opaque.pdf", mime_type="application/pdf",
            file_size=12, checksum=hashlib.sha256(b"sample").hexdigest(),
        )
        assert record["parse_status"] == "pending"
        with db.transaction() as conn:
            conn.execute(
                """INSERT INTO ar_project_members
                   (project_id, user_id, member_role, added_by_user_id, created_at)
                   VALUES (?, 2, 'reviewer', 1, 1)""",
                (project["project_id"],),
            )
        assert repo.get_for_user(project["project_id"], record["document_id"], 2) is not None
        with pytest.raises(PermissionError):
            repo.require_write_access(project["project_id"], 2)
        with pytest.raises(PermissionError):
            repo.create(
                project_id=project["project_id"], user_id=2, name="x.pdf",
                document_type="source", storage_key="other.pdf", mime_type="application/pdf",
                file_size=1, checksum="x",
            )
        with pytest.raises(PermissionError):
            repo.set_parse_result(
                project["project_id"], record["document_id"], 2, status="completed",
                extracted_text_key="text.txt", page_count=2, extracted_char_count=80,
                parse_error=None, parser="pypdf",
            )
        repo.start_parse(project["project_id"], record["document_id"], 1)
        with pytest.raises(RuntimeError):
            repo.start_parse(project["project_id"], record["document_id"], 1)
        with pytest.raises(RuntimeError):
            repo.delete(project["project_id"], record["document_id"], 1)
        repo.set_parse_result(
            project["project_id"], record["document_id"], 1, status="completed",
            extracted_text_key="text.txt", page_count=2, extracted_char_count=80,
            parse_error=None, parser="pypdf",
        )
        parsed = repo.get_for_user(project["project_id"], record["document_id"], 1)
        assert parsed is not None
        assert parsed["parse_status"] == "completed"
        assert parsed["extracted_text_key"] == "text.txt"
        assert parsed["page_count"] == 2
        assert repo.delete(project["project_id"], record["document_id"], 1) is not None
        assert repo.get_for_user(project["project_id"], record["document_id"], 1) is None
    finally:
        db.close()


def test_local_document_storage_uses_opaque_keys_and_rejects_traversal(tmp_path: Path) -> None:
    storage = LocalDocumentStorage(tmp_path / "private-documents")
    storage.put("01ABC.pdf", b"%PDF-1.7 sample")
    assert storage.get("01ABC.pdf") == b"%PDF-1.7 sample"
    assert storage.exists("01ABC.pdf")
    if os.name == "posix":
        assert stat.S_IMODE(storage.root.stat().st_mode) == 0o700
        assert stat.S_IMODE((storage.root / "01ABC.pdf").stat().st_mode) == 0o600
    with pytest.raises(ValueError):
        storage.get("../secret")
    storage.delete("01ABC.pdf")
    assert not storage.exists("01ABC.pdf")


def test_csv_parser_extracts_rows() -> None:
    result = parse_document("financial.csv", "科目,金额\n营业收入,1000\n".encode("utf-8"))
    assert result["parser"] == "csv"
    assert "营业收入 | 1000" in result["text"]


def test_file_validation_checks_extension_mime_and_signature() -> None:
    assert _validate_file("source.pdf", "application/pdf", b"%PDF-1.7 body")[0] == ".pdf"
    with pytest.raises(Exception):
        _validate_file("source.pdf", "text/plain", b"%PDF-1.7 body")
    with pytest.raises(Exception):
        _validate_file("fake.pdf", "application/pdf", b"not a pdf")


def test_office_file_container_is_validated(tmp_path: Path) -> None:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")
    assert _validate_file("report.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", data.getvalue())[0] == ".docx"
