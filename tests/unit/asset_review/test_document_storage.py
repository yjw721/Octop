"""Tests for private asset-review document storage and path isolation."""

from __future__ import annotations

from pathlib import Path

import pytest

from octop.infra.asset_review.storage import (
    delete_document_files,
    delete_extracted,
    read_extracted,
    read_source,
    write_extracted,
    write_source,
)


def test_document_storage_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_STORAGE_DIR", str(tmp_path / "private"))
    document_id = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    assert write_source(document_id, b"private source") == f"{document_id}/source.bin"
    assert read_source(document_id) == b"private source"

    write_extracted(document_id, [{"text": "项目名称", "locator": {"page": 1}}])
    assert read_extracted(document_id) == [{"text": "项目名称", "locator": {"page": 1}}]
    delete_document_files(document_id)
    assert not (tmp_path / "private" / document_id).exists()


def test_document_storage_rejects_path_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_STORAGE_DIR", str(tmp_path / "private"))
    with pytest.raises(ValueError):
        write_source("../outside", b"not allowed")


def test_claim_scoped_extractions_do_not_overwrite_each_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_STORAGE_DIR", str(tmp_path / "private"))
    document_id = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    first_token = "01ARZ3NDEKTSV4RRFFQ69G5FA0"
    second_token = "01ARZ3NDEKTSV4RRFFQ69G5FA1"
    first_key = write_extracted(
        document_id,
        [{"text": "first attempt", "locator": {"line": 1}, "block_type": "text"}],
        claim_token=first_token,
    )
    second_key = write_extracted(
        document_id,
        [{"text": "second attempt", "locator": {"line": 1}, "block_type": "text"}],
        claim_token=second_token,
    )

    assert first_key != second_key
    assert read_extracted(document_id, first_key)[0]["text"] == "first attempt"
    assert read_extracted(document_id, second_key)[0]["text"] == "second attempt"
    delete_extracted(document_id, first_key)
    assert read_extracted(document_id, second_key)[0]["text"] == "second attempt"
