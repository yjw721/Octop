"""API tests for document-backed fact evidence provenance."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import (
    FactCreate,
    create_project_fact,
    propose_document_facts,
)
from octop.infra.asset_review.storage import write_extracted, write_source
from octop.infra.db.migrate import run_migrations
from octop.infra.db.pool import SqlitePool
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.db.repos.users import UserRepo
from octop.infra.users.identity import User


def _user(user_id: int) -> User:
    return User(
        id=user_id,
        username=f"fact-provenance-user-{user_id}",
        role="user",
        display_name=None,
    )


def _fact_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_STORAGE_DIR", str(tmp_path / "private"))
    pool = SqlitePool(tmp_path / "fact-provenance.sqlite3")
    run_migrations(pool)
    user_id = UserRepo(pool).create(
        username="fact-provenance-owner",
        password_hash="hash",
        role="user",
    )
    repo = AssetReviewRepo(pool)
    project = repo.create_project(
        owner_user_id=user_id,
        name="Fact provenance project",
        project_type="goodwill_impairment",
    )
    document_id = "01ARZ3NDEKTSV4RRFFQ69G5FAY"
    write_source(document_id, b"Project source evidence")
    repo.create_document(
        project_id=str(project["project_id"]),
        filename="source.txt",
        media_type="text/plain",
        byte_size=23,
        sha256=sha256(b"Project source evidence").hexdigest(),
        storage_key=f"{document_id}/source.bin",
        created_by=user_id,
        document_id=document_id,
    )
    server = SimpleNamespace(services=SimpleNamespace(db=pool))
    return pool, repo, server, user_id, str(project["project_id"]), document_id


@pytest.mark.asyncio
async def test_document_backed_fact_requires_successfully_parsed_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool, repo, server, user_id, project_id, document_id = _fact_context(
        tmp_path, monkeypatch
    )
    try:
        with pytest.raises(HTTPException) as pending:
            await create_project_fact(
                project_id,
                FactCreate(
                    field_code="REVENUE",
                    value=1200,
                    unit="万元",
                    source_document_id=document_id,
                    source_locator={"line": 1},
                ),
                server=server,
                user=_user(user_id),
            )
        assert pending.value.status_code == 422
        assert repo.list_current_facts(project_id) == []
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_document_backed_fact_requires_locator_from_extracted_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool, repo, server, user_id, project_id, document_id = _fact_context(
        tmp_path, monkeypatch
    )
    try:
        locator = {"line": 1, "block": 0}
        extracted_key = write_extracted(
            document_id,
            [{"text": "营业收入：1200万元", "locator": locator, "block_type": "line"}],
        )
        repo.update_document_parse(
            document_id=document_id,
            status="parsed",
            block_count=1,
            extracted_key=extracted_key,
        )

        with pytest.raises(HTTPException) as invalid_locator:
            await create_project_fact(
                project_id,
                FactCreate(
                    field_code="REVENUE",
                    value=1200,
                    unit="万元",
                    source_document_id=document_id,
                    source_locator={"line": 99, "block": 9},
                ),
                server=server,
                user=_user(user_id),
            )
        assert invalid_locator.value.status_code == 422
        assert repo.list_current_facts(project_id) == []

        created = await create_project_fact(
            project_id,
            FactCreate(
                field_code="REVENUE",
                value=1200,
                unit="万元",
                source_document_id=document_id,
                source_locator=locator,
            ),
            server=server,
            user=_user(user_id),
        )
        assert created["fact"]["status"] == "pending"
        assert created["fact"]["source_locator"] == locator
        assert len(repo.list_current_facts(project_id)) == 1
    finally:
        pool.close()

@pytest.mark.asyncio
async def test_document_backed_fact_rejects_source_file_integrity_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool, repo, server, user_id, project_id, document_id = _fact_context(
        tmp_path, monkeypatch
    )
    try:
        locator = {"line": 1}
        extracted_key = write_extracted(
            document_id,
            [{"text": "营业收入：1200万元", "locator": locator, "block_type": "line"}],
        )
        repo.update_document_parse(
            document_id=document_id,
            status="parsed",
            block_count=1,
            extracted_key=extracted_key,
        )
        (tmp_path / "private" / document_id / "source.bin").write_bytes(b"tampered")

        with pytest.raises(HTTPException) as integrity_error:
            await create_project_fact(
                project_id,
                FactCreate(
                    field_code="REVENUE",
                    value=1200,
                    unit="万元",
                    source_document_id=document_id,
                    source_locator=locator,
                ),
                server=server,
                user=_user(user_id),
            )
        assert integrity_error.value.status_code == 422
        assert "integrity" in str(integrity_error.value.detail)
        assert repo.list_current_facts(project_id) == []
    finally:
        pool.close()




@pytest.mark.asyncio
async def test_fact_proposals_require_parsed_project_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool, repo, server, user_id, project_id, document_id = _fact_context(
        tmp_path, monkeypatch
    )
    try:
        with pytest.raises(HTTPException) as pending:
            await propose_document_facts(
                project_id,
                document_id,
                server=server,
                user=_user(user_id),
            )
        assert pending.value.status_code == 409
        assert "parsing is not complete" in str(pending.value.detail)
    finally:
        pool.close()
