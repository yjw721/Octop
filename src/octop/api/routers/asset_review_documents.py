"""Project-scoped appraisal document upload, download and extraction APIs."""
from __future__ import annotations

import asyncio
import hashlib
import io
import mimetypes
import re
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict

from octop.api.deps import current_user, get_server, require_permission
from octop.infra.asset_review.document_parser import parse_document
from octop.infra.asset_review.document_storage import LocalDocumentStorage
from octop.infra.asset_review.documents import AssetReviewDocumentRepository
from octop.infra.server import OctopServer
from octop.infra.users.identity import User
from octop.infra.utils.ulid import new_ulid

router = APIRouter()
_ALLOWED = {
    ".pdf": {"application/pdf", "application/octet-stream"},
    ".docx": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/zip", "application/octet-stream"},
    ".xlsx": {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/zip"},
    ".xls": {"application/vnd.ms-excel", "application/octet-stream"},
    ".csv": {"text/csv", "application/csv", "application/vnd.ms-excel", "text/plain", "application/octet-stream"},
}
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+")


class DocumentParseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ocr: bool = False


def _services(server: OctopServer) -> tuple[AssetReviewDocumentRepository, LocalDocumentStorage, int]:
    if server.services is None:
        raise HTTPException(status_code=503, detail="database is not ready")
    config = server.services.config
    return AssetReviewDocumentRepository(server.services.db), LocalDocumentStorage(), config.max_upload_bytes


def _validate_file(filename: str, content_type: str, data: bytes) -> tuple[str, str]:
    suffix = Path(filename).suffix.lower()
    if suffix not in _ALLOWED:
        raise HTTPException(status_code=415, detail="unsupported file type")
    supplied = (content_type or "").split(";", 1)[0].strip().lower()
    if supplied and supplied not in _ALLOWED[suffix]:
        raise HTTPException(status_code=415, detail="file extension and MIME type do not match")
    if suffix == ".pdf" and not data.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="invalid PDF signature")
    if suffix in {".docx", ".xlsx"}:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                members = archive.infolist()
                if sum(member.file_size for member in members) > 256 * 1024 * 1024:
                    raise HTTPException(status_code=413, detail="Office document expands beyond the safety limit")
                if any(member.file_size > max(len(data), 1) * 100 for member in members):
                    raise HTTPException(status_code=413, detail="Office document compression ratio exceeds the safety limit")
                names = {member.filename for member in members}
        except (zipfile.BadZipFile, OSError) as exc:
            raise HTTPException(status_code=415, detail="invalid Office Open XML container") from exc
        required = "word/document.xml" if suffix == ".docx" else "xl/workbook.xml"
        if "[Content_Types].xml" not in names or required not in names:
            raise HTTPException(status_code=415, detail="Office document contents do not match file extension")
    if suffix == ".xls" and not data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        raise HTTPException(status_code=415, detail="invalid XLS signature")
    if suffix == ".csv":
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=415, detail="CSV must be UTF-8 encoded") from exc
    guessed = mimetypes.guess_type("file" + suffix)[0] or supplied or "application/octet-stream"
    return suffix, guessed


@router.get("/projects/{project_id}/documents", summary="List project documents")
async def list_documents(
    project_id: str,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> list[dict[str, Any]]:
    repo, _, _ = _services(server)
    documents = repo.list_for_user(project_id, user.id)
    if documents is None:
        raise HTTPException(status_code=404, detail="project not found")
    return documents


@router.post("/projects/{project_id}/documents", status_code=201, summary="Upload a project document")
async def upload_document(
    project_id: str,
    request: Request,
    document_type: str = Query(default="source", pattern=r"^(source|legal|financial|asset_inventory|valuation_basis|report|working_paper|other)$"),
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    """Accept the raw file body; X-File-Name carries the URL-encoded display name."""
    repo, storage, max_bytes = _services(server)
    filename = unquote(request.headers.get("x-file-name", "document"))
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > max_bytes:
            raise HTTPException(status_code=413, detail=f"file exceeds upload limit ({max_bytes} bytes)")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise HTTPException(status_code=422, detail="empty files are not allowed")
    original = Path(filename).name
    suffix, mime = _validate_file(original, request.headers.get("content-type", ""), data)
    safe_name = _SAFE_NAME.sub("_", original).strip("._")[:180] or "document" + suffix
    storage_key = f"{new_ulid()}{suffix}"
    digest = hashlib.sha256(data).hexdigest()
    storage.put(storage_key, data)
    try:
        record = repo.create(
            project_id=project_id, user_id=user.id, name=safe_name,
            document_type=document_type, storage_key=storage_key,
            mime_type=mime, file_size=size, checksum=digest,
        )
    except PermissionError as exc:
        storage.delete(storage_key)
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        storage.delete(storage_key)
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception:
        storage.delete(storage_key)
        raise
    return record

@router.get("/projects/{project_id}/documents/{document_id}/download", summary="Download a project document")
async def download_document(
    project_id: str,
    document_id: str,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> Response:
    repo, storage, _ = _services(server)
    record = repo.get_for_user(project_id, document_id, user.id)
    if record is None:
        raise HTTPException(status_code=404, detail="document not found")
    try:
        content = storage.get(record["storage_key"])
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="document content is missing") from exc
    expected = record.get("checksum_sha256")
    if expected and hashlib.sha256(content).hexdigest() != expected:
        raise HTTPException(status_code=500, detail="document integrity check failed")
    filename = str(record["document_name"]).replace('"', "")
    return Response(
        content=content,
        media_type=record["mime_type"] or "application/octet-stream",
        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename), "X-Content-Type-Options": "nosniff"},
    )


@router.post("/projects/{project_id}/documents/{document_id}/parse", summary="Parse a project document")
async def parse_project_document(
    project_id: str,
    document_id: str,
    body: DocumentParseBody,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, Any]:
    repo, storage, _ = _services(server)
    record = repo.get_for_user(project_id, document_id, user.id)
    if record is None:
        raise HTTPException(status_code=404, detail="document not found")
    if record["parse_status"] == "processing":
        raise HTTPException(status_code=409, detail="document is already being parsed")
    try:
        repo.require_write_access(project_id, user.id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    repo.set_parse_result(
        project_id, document_id, user.id, status="processing",
        extracted_text_key=None, page_count=None, extracted_char_count=0,
        parse_error=None, parser=None,
    )
    try:
        source = await asyncio.to_thread(storage.get, record["storage_key"])
        result = await asyncio.to_thread(
            parse_document, record["document_name"], source, enable_ocr=body.ocr
        )
        text_content = str(result["text"])
        text_key = f"{new_ulid()}.txt"
        await asyncio.to_thread(storage.put, text_key, text_content.encode("utf-8"))
        repo.set_parse_result(
            project_id, document_id, user.id, status="completed",
            extracted_text_key=text_key, page_count=result.get("page_count"),
            extracted_char_count=len(text_content), parse_error=None,
            parser=result.get("parser"), ocr_used=bool(result.get("ocr_used")),
        )
        return {
            "document_id": document_id, "parse_status": "completed",
            "page_count": result.get("page_count"),
            "extracted_char_count": len(text_content),
            "parser": result.get("parser"), "ocr_used": bool(result.get("ocr_used")),
            "text_preview": text_content[:2000],
        }
    except Exception as exc:
        repo.set_parse_result(
            project_id, document_id, user.id, status="failed",
            extracted_text_key=None, page_count=None, extracted_char_count=0,
            parse_error=str(exc)[:1000], parser=None,
        )
        raise HTTPException(status_code=422, detail=f"document parsing failed: {exc}") from exc


@router.get("/projects/{project_id}/documents/{document_id}/text", summary="Read extracted document text")
async def read_document_text(
    project_id: str,
    document_id: str,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> dict[str, str]:
    repo, storage, _ = _services(server)
    record = repo.get_for_user(project_id, document_id, user.id)
    if record is None or not record.get("extracted_text_key"):
        raise HTTPException(status_code=404, detail="extracted text not found")
    try:
        content = await asyncio.to_thread(storage.get, record["extracted_text_key"])
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="extracted text is missing") from exc
    return {"document_id": document_id, "text": content.decode("utf-8")}


@router.delete("/projects/{project_id}/documents/{document_id}", status_code=204, summary="Delete a project document")
async def delete_document(
    project_id: str,
    document_id: str,
    user: User = Depends(current_user),
    _permission: User = Depends(require_permission("asset_review")),
    server: OctopServer = Depends(get_server),
) -> Response:
    repo, storage, _ = _services(server)
    try:
        record = repo.delete(project_id, document_id, user.id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(status_code=404, detail="document not found")
    storage.delete(record["storage_key"])
    if record.get("extracted_text_key"):
        storage.delete(record["extracted_text_key"])
    return Response(status_code=204)
