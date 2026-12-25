"""Tests for private asset-review document storage and path isolation."""

from __future__ import annotations

from pathlib import Path

import pytest

from octop.infra.asset_review.storage import (
    delete_document_files,
    read_extracted,
    read_source,
    write_extracted,
    write_source,
)


def test_document_storage_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_STORAGE_DIR", str(tmp_path / "private"))
    document_id = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    assert write_source(document_id, b"private source") == f"{document_id}/source.bin"
    assert read_source(document_id) == b"private source"

    write_extracted(document_id, [{"text": "项目名称", "locator": {"page": 1}}])
    assert read_extracted(document_id) == [
        {"text": "项目名称", "locator": {"page": 1}}
    ]
    delete_document_files(document_id)
    assert not (tmp_path / "private" / document_id).exists()


def test_document_storage_rejects_path_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCTOP_ASSET_REVIEW_STORAGE_DIR", str(tmp_path / "private"))
    with pytest.raises(ValueError):
        write_source("../outside", b"not allowed")
