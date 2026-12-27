"""API tests for document-backed fact evidence provenance."""

from __future__ import annotations

import asyncio
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import (
    FactCreate,
    _parse_document_artifact,
    _public_document_metadata,
    create_project_fact,
    enqueue_project_document_parse,
    parse_project_document,
    propose_document_facts,
)
from octop.infra.asset_review.storage import (
    read_extracted,
    write_extracted,
    write_source,
)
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


@pytest.mark.asyncio
async def test_document_parse_endpoint_reuses_verified_extraction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool, repo, server, user_id, _project_id, document_id = _fact_context(
        tmp_path, monkeypatch
    )
    try:
        extracted_key = write_extracted(
            document_id,
            [{"text": "项目名称：甲公司", "locator": {"line": 1}, "block_type": "text"}],
        )
        repo.update_document_parse(
            document_id=document_id,
            status="parsed",
            block_count=1,
            extracted_key=extracted_key,
        )
        result = await parse_project_document(
            document_id, server=server, user=_user(user_id)
        )
        assert result["parse_status"] == "parsed"
        assert result["reused"] is True
        assert result["block_count"] == 1
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_document_parse_endpoint_marks_success_and_retries_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool, repo, server, user_id, _project_id, document_id = _fact_context(
        tmp_path, monkeypatch
    )
    try:
        import octop.api.routers.asset_review as asset_review_api

        original_extract = asset_review_api.extract_source_blocks
        attempts = {"count": 0}

        def fail_once(filename: str, content: bytes):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise ValueError("temporary parser failure")
            return original_extract(filename, content)

        monkeypatch.setattr(asset_review_api, "extract_source_blocks", fail_once)
        with pytest.raises(HTTPException) as failed:
            await parse_project_document(
                document_id, server=server, user=_user(user_id)
            )
        assert failed.value.status_code == 422
        assert repo.get_document(document_id)["parse_status"] == "failed"

        result = await parse_project_document(
            document_id, server=server, user=_user(user_id)
        )
        assert result["parse_status"] == "parsed"
        assert result["reused"] is False
        assert repo.get_document(document_id)["parse_status"] == "parsed"
        assert attempts["count"] == 2
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_document_parse_endpoint_rejects_an_active_parse_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool, repo, server, user_id, _project_id, document_id = _fact_context(
        tmp_path, monkeypatch
    )
    try:
        claim = repo.claim_document_parse(document_id)
        assert claim is not None and claim["state"] == "claimed"
        with pytest.raises(HTTPException) as active:
            await parse_project_document(
                document_id, server=server, user=_user(user_id)
            )
        assert active.value.status_code == 409
        document = repo.get_document(document_id)
        assert document["parse_status"] == "pending"
        assert document["parse_claim_token"] == claim["token"]
    finally:
        pool.close()


def test_document_parser_retries_transient_io_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import errno
    import octop.api.routers.asset_review as asset_review_api

    monkeypatch.setenv("OCTOP_ASSET_REVIEW_STORAGE_DIR", str(tmp_path / "private"))
    document_id = "01ARZ3NDEKTSV4RRFFQ69G5FAZ"
    write_source(document_id, b"项目名称：甲公司")
    original_read = asset_review_api.read_source
    attempts = {"count": 0}

    def transient_read(source_id: str) -> bytes:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise OSError(errno.EAGAIN, "temporary storage contention")
        return original_read(source_id)

    monkeypatch.setattr(asset_review_api, "read_source", transient_read)
    expected_hash = sha256(b"项目名称：甲公司").hexdigest()
    serialized, extracted_key = _parse_document_artifact(
        document_id,
        "source.txt",
        expected_hash,
        "01ARZ3NDEKTSV4RRFFQ69G5FA0",
    )
    assert attempts["count"] == 2
    assert serialized[0]["text"] == "项目名称：甲公司"
    assert extracted_key == (
        f"{document_id}/extracted-01ARZ3NDEKTSV4RRFFQ69G5FA0.json"
    )


@pytest.mark.asyncio
async def test_document_parse_repairs_incomplete_persisted_extraction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool, repo, server, user_id, _project_id, document_id = _fact_context(
        tmp_path, monkeypatch
    )
    try:
        extracted_key = write_extracted(
            document_id,
            [{"unexpected": "shape"}],
        )
        repo.update_document_parse(
            document_id=document_id,
            status="parsed",
            block_count=1,
            extracted_key=extracted_key,
        )
        result = await parse_project_document(
            document_id, server=server, user=_user(user_id)
        )
        assert result["parse_status"] == "parsed"
        assert result["reused"] is False
        document = repo.get_document(document_id)
        blocks = read_extracted(document_id, document["extracted_key"])
        assert blocks == [
            {
                "text": "项目名称：甲公司",
                "locator": {"line": 1},
                "block_type": "text",
            }
        ]
    finally:
        pool.close()


def test_public_document_metadata_hides_internal_parse_claim_fields() -> None:
    payload = _public_document_metadata(
        {
            "document_id": "document-a",
            "parse_status": "pending",
            "parse_claim_token": "internal-fencing-token",
            "parse_claimed_at": 123,
        }
    )
    assert payload == {
        "document_id": "document-a",
        "parse_status": "pending",
    }


@pytest.mark.asyncio
async def test_document_parse_can_be_enqueued_as_an_idempotent_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool, repo, server, user_id, _project_id, document_id = _fact_context(
        tmp_path, monkeypatch
    )
    try:
        first = await enqueue_project_document_parse(
            document_id, server=server, user=_user(user_id)
        )
        second = await enqueue_project_document_parse(
            document_id, server=server, user=_user(user_id)
        )
        assert first["queued"] is True
        assert first["run"]["status"] == "queued"
        assert second["run"]["run_id"] == first["run"]["run_id"]
        assert first["run"]["config"]["workflow_id"] == (
            "asset_review.document_parse"
        )
        assert first["run"]["config"]["nodes"][0]["agent_type"] == (
            "asset_review.document_parse"
        )
        assert first["run"]["input"]["document_id"] == document_id
    finally:
        pool.close()


@pytest.mark.asyncio
async def test_cancelled_document_parse_releases_its_fenced_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool, repo, server, user_id, _project_id, document_id = _fact_context(
        tmp_path, monkeypatch
    )
    try:
        import octop.api.routers.asset_review as asset_review_api

        async def cancel_parse(*_args, **_kwargs):
            raise asyncio.CancelledError()

        monkeypatch.setattr(asset_review_api.asyncio, "to_thread", cancel_parse)
        with pytest.raises(asyncio.CancelledError):
            await parse_project_document(
                document_id, server=server, user=_user(user_id)
            )
        document = repo.get_document(document_id)
        assert document["parse_status"] == "failed"
        assert document["parse_claim_token"] is None
        assert document["parse_claimed_at"] is None
    finally:
        pool.close()
