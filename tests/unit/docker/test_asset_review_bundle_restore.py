from __future__ import annotations

import hashlib
import io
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
                archive.addfile(info, io.BytesIO(data))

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


def test_bundle_verifier_rejects_oversized_manifest_checksum_sidecar(tmp_path: Path) -> None:
    batch = _make_bundle(tmp_path)
    checksum = batch / "manifest.json.sha256"
    checksum.write_text("0" * 257, encoding="ascii")
    result = _run_verify(batch, tmp_path / "extracted")
    assert result.returncode != 0
    assert "manifest checksum sidecar exceeds the 256-byte validation limit" in result.stderr


def test_bundle_verifier_rejects_group_writable_manifest(tmp_path: Path) -> None:
    batch = _make_bundle(tmp_path)
    (batch / "manifest.json").chmod(0o664)
    result = _run_verify(batch, tmp_path / "extracted")
    assert result.returncode != 0
    assert "backup manifest must be owned by the operator" in result.stderr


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


def test_sealed_pre_restore_snapshot_is_a_reusable_verified_bundle(tmp_path: Path) -> None:
    batch = tmp_path / "pre-restore-snapshot"
    batch.mkdir(mode=0o700)
    (batch / "database.dump").write_bytes(b"pre-restore database")
    with tarfile.open(batch / "documents.tar.gz", "w:gz") as archive:
        info = tarfile.TarInfo("./")
        info.type = tarfile.DIRTYPE
        archive.addfile(info)
        info = tarfile.TarInfo("./report.docx")
        payload = b"pre-restore document"
        info.size = len(payload)
        archive.addfile(info, io.BytesIO(payload))
    status = tmp_path / "schema-status.json"
    status.write_text(
        json.dumps(
            {
                "dialect": "postgresql",
                "current_version": 67,
                "latest_version": 67,
                "up_to_date": True,
            }
        ),
        encoding="utf-8",
    )
    sealed = subprocess.run(
        [
            sys.executable,
            str(HELPER),
            "seal-snapshot",
            "--batch-dir",
            str(batch),
            "--schema-status-file",
            str(status),
            "--documents-volume-alias",
            "asset-review-documents",
            "--documents-mount-target",
            "/data/asset-review-documents",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert sealed.returncode == 0, sealed.stderr
    manifest = json.loads((batch / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["snapshot_kind"] == "pre_restore_safety"
    assert manifest["database"]["schema_current_version"] == 67
    assert (batch / "manifest.json.sha256").read_text(encoding="ascii").endswith(
        "  manifest.json\n"
    )
    assert (batch / "manifest.json").stat().st_mode & 0o777 == 0o600
    assert (batch / "manifest.json.sha256").stat().st_mode & 0o777 == 0o600

    verified = _run_verify(batch, tmp_path / "verified-documents")
    assert verified.returncode == 0, verified.stderr
    assert (
        (tmp_path / "verified-documents" / "report.docx").read_bytes()
        == b"pre-restore document"
    )


def test_safety_snapshot_sealing_rejects_non_current_schema(tmp_path: Path) -> None:
    batch = tmp_path / "pre-restore-snapshot"
    batch.mkdir(mode=0o700)
    (batch / "database.dump").write_bytes(b"database")
    (batch / "documents.tar.gz").write_bytes(b"not-used-before-schema-check")
    status = tmp_path / "schema-status.json"
    status.write_text(
        json.dumps(
            {
                "dialect": "postgresql",
                "current_version": 66,
                "latest_version": 67,
                "up_to_date": False,
            }
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable,
            str(HELPER),
            "seal-snapshot",
            "--batch-dir",
            str(batch),
            "--schema-status-file",
            str(status),
            "--documents-volume-alias",
            "asset-review-documents",
            "--documents-mount-target",
            "/data/asset-review-documents",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "non-current database schema" in result.stderr
    assert not (batch / "manifest.json").exists()



def test_safety_snapshot_sealing_rejects_symlink_schema_status(tmp_path: Path) -> None:
    batch = tmp_path / "pre-restore-snapshot"
    batch.mkdir(mode=0o700)
    (batch / "database.dump").write_bytes(b"database")
    (batch / "documents.tar.gz").write_bytes(b"documents")
    actual = tmp_path / "actual-schema-status.json"
    actual.write_text(
        json.dumps(
            {
                "dialect": "postgresql",
                "current_version": 67,
                "latest_version": 67,
                "up_to_date": True,
            }
        ),
        encoding="utf-8",
    )
    status_link = tmp_path / "schema-status.json"
    status_link.symlink_to(actual)
    result = subprocess.run(
        [
            sys.executable,
            str(HELPER),
            "seal-snapshot",
            "--batch-dir",
            str(batch),
            "--schema-status-file",
            str(status_link),
            "--documents-volume-alias",
            "asset-review-documents",
            "--documents-mount-target",
            "/data/asset-review-documents",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert not (batch / "manifest.json").exists()


def test_safety_snapshot_sealing_rejects_hardlinked_schema_status(tmp_path: Path) -> None:
    batch = tmp_path / "pre-restore-snapshot"
    batch.mkdir(mode=0o700)
    (batch / "database.dump").write_bytes(b"database")
    (batch / "documents.tar.gz").write_bytes(b"documents")
    status = tmp_path / "schema-status.json"
    status.write_text(
        json.dumps(
            {
                "dialect": "postgresql",
                "current_version": 67,
                "latest_version": 67,
                "up_to_date": True,
            }
        ),
        encoding="utf-8",
    )
    hardlink = tmp_path / "schema-status-copy.json"
    hardlink.hardlink_to(status)
    result = subprocess.run(
        [
            sys.executable,
            str(HELPER),
            "seal-snapshot",
            "--batch-dir",
            str(batch),
            "--schema-status-file",
            str(status),
            "--documents-volume-alias",
            "asset-review-documents",
            "--documents-mount-target",
            "/data/asset-review-documents",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "singly-linked regular file" in result.stderr
    assert not (batch / "manifest.json").exists()


def test_safety_snapshot_sealing_rejects_oversized_schema_status(tmp_path: Path) -> None:
    batch = tmp_path / "pre-restore-snapshot"
    batch.mkdir(mode=0o700)
    (batch / "database.dump").write_bytes(b"database")
    (batch / "documents.tar.gz").write_bytes(b"documents")
    status = tmp_path / "schema-status.json"
    status.write_text(" " * (1024 * 1024 + 1), encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            str(HELPER),
            "seal-snapshot",
            "--batch-dir",
            str(batch),
            "--schema-status-file",
            str(status),
            "--documents-volume-alias",
            "asset-review-documents",
            "--documents-mount-target",
            "/data/asset-review-documents",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "1 MiB validation limit" in result.stderr
    assert not (batch / "manifest.json").exists()


def test_safety_snapshot_sealing_rejects_duplicate_schema_status_keys(tmp_path: Path) -> None:
    batch = tmp_path / "pre-restore-snapshot"
    batch.mkdir(mode=0o700)
    (batch / "database.dump").write_bytes(b"database")
    (batch / "documents.tar.gz").write_bytes(b"documents")
    status = tmp_path / "schema-status.json"
    status.write_text(
        '{"dialect":"postgresql","dialect":"sqlite",'
        '"current_version":67,"latest_version":67,"up_to_date":true}',
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable,
            str(HELPER),
            "seal-snapshot",
            "--batch-dir",
            str(batch),
            "--schema-status-file",
            str(status),
            "--documents-volume-alias",
            "asset-review-documents",
            "--documents-mount-target",
            "/data/asset-review-documents",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "duplicate object keys" in result.stderr
    assert not (batch / "manifest.json").exists()

def test_bundle_restore_helper_compiles_as_python() -> None:
    compile(HELPER.read_text(encoding="utf-8"), str(HELPER), "exec")
