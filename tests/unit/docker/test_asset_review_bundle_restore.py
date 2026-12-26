from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
HELPER = REPO_ROOT / "deploy" / "docker" / "restore_asset_review_bundle.py"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_bundle(
    root: Path,
    *,
    archive_entries: list[tuple[str, bytes | None, str]] | None = None,
) -> Path:
    batch = root / "asset-review-test-batch"
    batch.mkdir()
    database = batch / "database.dump"
    database.write_bytes(b"synthetic PostgreSQL custom archive")
    documents = batch / "documents.tar.gz"
    with tarfile.open(documents, "w:gz") as archive:
        entries = archive_entries or [
            ("./", None, "dir"),
            ("./reports", None, "dir"),
            ("./reports/report.txt", b"valuation report draft", "file"),
        ]
        for name, payload, kind in entries:
            info = tarfile.TarInfo(name)
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                archive.addfile(info)
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = "../outside"
                archive.addfile(info)
            elif kind == "hardlink":
                info.type = tarfile.LNKTYPE
                info.linkname = "reports/report.txt"
                archive.addfile(info)
            else:
                data = payload or b""
                info.size = len(data)
                archive.addfile(info, __import__("io").BytesIO(data))

    manifest = {
        "manifest_version": 1,
        "batch_id": batch.name,
        "database": {
            "file": database.name,
            "sha256": _sha256(database),
            "size_bytes": database.stat().st_size,
            "dialect": "postgresql",
            "schema_current_version": 67,
            "schema_latest_version": 67,
        },
        "documents": {
            "file": documents.name,
            "sha256": _sha256(documents),
            "size_bytes": documents.stat().st_size,
            "volume_alias": "asset-review-documents",
            "mount_target": "/data/asset-review-documents",
        },
    }
    manifest_path = batch / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    (batch / "manifest.json.sha256").write_text(
        f"{_sha256(manifest_path)}  manifest.json\n", encoding="ascii"
    )
    return batch


def _run_verify(batch: Path, extract_dir: Path, expected_batch_id: str | None = None):
    return subprocess.run(
        [
            sys.executable,
            str(HELPER),
            "verify",
            "--batch-dir",
            str(batch),
            "--expected-batch-id",
            expected_batch_id or batch.name,
            "--extract-dir",
            str(extract_dir),
        ],
        check=False,
        capture_output=True,
        text=True,
    )


def test_bundle_verifier_checks_manifest_and_extracts_regular_documents(tmp_path: Path) -> None:
    batch = _make_bundle(tmp_path)
    extracted = tmp_path / "extracted"
    result = _run_verify(batch, extracted)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["batch_id"] == batch.name
    assert payload["documents_volume_alias"] == "asset-review-documents"
    assert (extracted / "reports" / "report.txt").read_bytes() == b"valuation report draft"


def test_bundle_verifier_rejects_a_mismatched_batch_confirmation(tmp_path: Path) -> None:
    batch = _make_bundle(tmp_path)
    result = _run_verify(batch, tmp_path / "extracted", "another-batch")
    assert result.returncode != 0
    assert "confirmation does not match" in result.stderr


def test_bundle_verifier_rejects_manifest_checksum_tampering(tmp_path: Path) -> None:
    batch = _make_bundle(tmp_path)
    with (batch / "manifest.json").open("a", encoding="utf-8") as stream:
        stream.write(" ")
    result = _run_verify(batch, tmp_path / "extracted")
    assert result.returncode != 0
    assert "manifest SHA-256 verification failed" in result.stderr


@pytest.mark.parametrize(
    "entry",
    [
        ("../outside.txt", b"escape", "file"),
        ("/absolute.txt", b"absolute", "file"),
        ("reports/linked.txt", None, "symlink"),
        ("reports/hard-linked.txt", None, "hardlink"),
    ],
)
def test_bundle_verifier_rejects_unsafe_tar_members(
    tmp_path: Path, entry: tuple[str, bytes | None, str]
) -> None:
    batch = _make_bundle(
        tmp_path,
        archive_entries=[("./", None, "dir"), entry],
    )
    result = _run_verify(batch, tmp_path / "extracted")
    assert result.returncode != 0
    assert not (tmp_path / "outside.txt").exists()



def test_bundle_verifier_has_bounded_extraction_and_no_follow_file_creation() -> None:
    source = HELPER.read_text(encoding="utf-8")
    assert "OCTOP_RESTORE_MAX_DOCUMENT_FILES" in source
    assert "OCTOP_RESTORE_MAX_DOCUMENT_BYTES" in source
    assert "O_NOFOLLOW" in source
    assert "member.issym()" not in source
    assert "member.islnk()" not in source
    assert "object_pairs_hook=_unique_object" in source
