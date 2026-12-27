"""Document parsing API idempotency and transient retry tests."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

import octop.api.routers.asset_review as asset_review_router
from octop.infra.asset_review.storage import read_extracted, write_source
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _parse_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_STORAGE_DIR", str(tmp_path / "private"))
    pool = SqlitePool(tmp_path / "document-parse.sqlite3")
    run_migrations(pool)
    user_id = UserRepo(pool).create(
        username="document-parse-owner",
        password_hash="hash",
        role="user",
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=user_id,
        name="Document parse project",
        project_type="enterprise_value",
    )
    document_id = "01ARZ3NDEKTSV4RRFFQ69G5FAY"
    raw = b"Evaluation source\\nValuation date: 2026-06-30"
    write_source(document_id, raw)
    repo.create_document(
        project_id=str(project["project_id"]),
        filename="source.txt",
        media_type="text/plain",
        byte_size=len(raw),
        sha256=sha256(raw).hexdigest(),
        storage_key=f"{document_id}/source.bin",
        created_by=user_id,
        document_id=document_id,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    user = User(
        id=user_id,
        username="document-parse-owner",
        role="user",
        display_name=None,
    )
    return pool, repo, server, user, document_id


@pytest.mark.asyncio
async def test_document_parse_reuses_persisted_result_idempotently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool, repo, server, user, document_id = _parse_context(tmp_path, monkeypatch)
    original_extract = asset_review_router.extract_source_blocks
    calls = 0

    def counted_extract(filename: str, content: bytes):
        nonlocal calls
        calls += 1
        return original_extract(filename, content)

    monkeypatch.setattr(asset_review_router, "extract_source_blocks", counted_extract)
    try:
        first = await asset_review_router.parse_project_document(
            document_id, server=server, user=user
        )
        second = await asset_review_router.parse_project_document(
            document_id, server=server, user=user
        )
        assert first["parse_status"] == "parsed"
        assert first["reused_existing_result"] is False
        assert first["parse_attempts"] == 1
        assert second["reused_existing_result"] is True
        assert second["parse_attempts"] == 0
        assert calls == 1
        assert len(read_extracted(document_id)) == first["block_count"]
        assert repo.get_document(document_id)["parse_status"] == "parsed"
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_document_parse_retries_transient_os_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool, _repo, server, user, document_id = _parse_context(tmp_path, monkeypatch)
    original_extract = asset_review_router.extract_source_blocks
    calls = 0

    def transient_extract(filename: str, content: bytes):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise OSError("temporary parser storage interruption")
        return original_extract(filename, content)

    monkeypatch.setattr(asset_review_router, "extract_source_blocks", transient_extract)
    try:
        result = await asset_review_router.parse_project_document(
            document_id, server=server, user=user
        )
        assert result["parse_status"] == "parsed"
        assert result["parse_attempts"] == 3
        assert calls == 3
    finally:
        pool.close()
