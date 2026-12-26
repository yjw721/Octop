#!/usr/bin/env python3
"""Validate an Asset Review coordinated backup and safely unpack its document archive."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import stat
import sys
import tarfile
from pathlib import Path, PurePosixPath
from typing import Any

_SHA256 = re.compile(r"[0-9a-f]{64}")
_BATCH_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def _open_regular(path: Path) -> tuple[int, os.stat_result]:
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise ValueError("safe recovery input requires O_NOFOLLOW support")
    flags = os.O_RDONLY | nofollow | getattr(os, "O_CLOEXEC", 0)
    descriptor = os.open(path, flags)
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        os.close(descriptor)
        raise ValueError(f"recovery artifact is not a singly-linked regular file: {path.name}")
    return descriptor, info


def _regular_file(path: Path) -> os.stat_result:
    descriptor, info = _open_regular(path)
    os.close(descriptor)
    return info


def _digest(path: Path) -> tuple[str, int]:
    descriptor, _ = _open_regular(path)
    hasher = hashlib.sha256()
    size = 0
    with os.fdopen(descriptor, "rb") as stream:
        while chunk := stream.read(1024 * 1024):
            hasher.update(chunk)
            size += len(chunk)
    return hasher.hexdigest(), size


def _read_text(path: Path, encoding: str) -> str:
    descriptor, _ = _open_regular(path)
    with os.fdopen(descriptor, "r", encoding=encoding) as stream:
        return stream.read()


def _read_limited_text(path: Path, encoding: str, *, max_bytes: int, label: str) -> str:
    descriptor, info = _open_regular(path)
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        os.close(descriptor)
        raise ValueError(f"{label} must be owned by the operator and not group/world writable")
    if info.st_size > max_bytes:
        os.close(descriptor)
        raise ValueError(f"{label} exceeds the {max_bytes}-byte validation limit")
    with os.fdopen(descriptor, "rb") as stream:
        raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"{label} exceeds the {max_bytes}-byte validation limit")
    try:
        return raw.decode(encoding)
    except UnicodeDecodeError as exc:
        raise ValueError(f"{label} must use {encoding}") from exc


def _safe_basename(value: Any, expected: str) -> str:
    if not isinstance(value, str) or value != expected or Path(value).name != value:
        raise ValueError(f"manifest component filename must be {expected!r}")
    if value in {"", ".", ".."} or "/" in value or "\\" in value:
        raise ValueError("manifest contains an unsafe component filename")
    return value


def _verify_component(batch_dir: Path, item: Any, expected_name: str) -> Path:
    if not isinstance(item, dict):
        raise ValueError("manifest component must be an object")
    filename = _safe_basename(item.get("file"), expected_name)
    digest = item.get("sha256")
    size = item.get("size_bytes")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise ValueError(f"manifest SHA-256 is invalid for {filename}")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise ValueError(f"manifest size is invalid for {filename}")
    path = batch_dir / filename
    _regular_file(path)
    actual_digest, actual_size = _digest(path)
    if actual_digest != digest or actual_size != size:
        raise ValueError(f"component integrity check failed for {filename}")
    return path


def _safe_member_name(name: str) -> PurePosixPath:
    if not name or "\\" in name or name.startswith("/"):
        raise ValueError("document archive contains an absolute or malformed path")
    normalized = name[2:] if name.startswith("./") else name
    path = PurePosixPath(normalized)
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        if normalized in {"", "."}:
            return PurePosixPath(".")
        raise ValueError("document archive contains a path traversal entry")
    if any(":" in part for part in path.parts):
        raise ValueError("document archive contains a platform-ambiguous path")
    return path


def _extract_documents(archive_path: Path, destination: Path) -> dict[str, int]:
    if destination.exists() or destination.is_symlink():
        raise ValueError("document extraction destination must not already exist")
    destination.mkdir(mode=0o700, parents=False)
    root = destination.resolve(strict=True)
    entries = 0
    total_bytes = 0
    max_entries = int(os.environ.get("OCTOP_RESTORE_MAX_DOCUMENT_FILES", "100000"))
    max_bytes = int(os.environ.get("OCTOP_RESTORE_MAX_DOCUMENT_BYTES", str(100 * 1024**3)))
    if max_entries < 1 or max_bytes < 1:
        raise ValueError("document archive extraction limits must be positive")

    try:
        with tarfile.open(archive_path, mode="r:gz") as archive:
            seen: set[str] = set()
            for member in archive:
                entries += 1
                if entries > max_entries:
                    raise ValueError("document archive exceeds the configured entry limit")
                relative = _safe_member_name(member.name)
                if str(relative) == ".":
                    if not member.isdir():
                        raise ValueError("document archive root entry must be a directory")
                    continue
                key = relative.as_posix()
                if key in seen:
                    raise ValueError("document archive contains duplicate paths")
                seen.add(key)
                if not (member.isdir() or member.isfile()):
                    raise ValueError("document archive contains a link or special file")
                target = root.joinpath(*relative.parts)
                parent = target.parent
                parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                resolved_parent = parent.resolve(strict=True)
                if resolved_parent != root and root not in resolved_parent.parents:
                    raise ValueError("document archive path escapes extraction directory")
                if member.isdir():
                    target.mkdir(mode=0o700, exist_ok=True)
                    continue
                if member.size < 0:
                    raise ValueError("document archive contains a negative file size")
                total_bytes += member.size
                if total_bytes > max_bytes:
                    raise ValueError("document archive exceeds the configured uncompressed-size limit")
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError("document archive regular file has no data stream")
                nofollow = getattr(os, "O_NOFOLLOW", None)
                if nofollow is None:
                    raise ValueError("safe document extraction requires O_NOFOLLOW support")
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow
                descriptor = os.open(target, flags, 0o600)
                try:
                    with os.fdopen(descriptor, "wb", closefd=True) as output:
                        remaining = member.size
                        while remaining:
                            chunk = source.read(min(1024 * 1024, remaining))
                            if not chunk:
                                raise ValueError("document archive file ended before its declared size")
                            output.write(chunk)
                            remaining -= len(chunk)
                finally:
                    source.close()
                os.chmod(target, 0o600)
        return {"entries": entries, "regular_file_bytes": total_bytes}
    except Exception:
        # The caller owns the private staging root; partial extraction is never
        # accepted as a verified tree and will be removed by the operator shell.
        raise


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON input contains duplicate object keys")
        result[key] = value
    return result


def verify(args: argparse.Namespace) -> int:
    batch_dir = Path(args.batch_dir)
    if batch_dir.is_symlink() or not batch_dir.is_dir():
        raise ValueError("backup batch path must be a real directory")
    batch_info = batch_dir.stat()
    if batch_info.st_uid != os.geteuid() or batch_info.st_mode & 0o022:
        raise ValueError(
            "backup batch directory must be owned by the operator "
            "and not group/world writable"
        )
    batch_dir = batch_dir.resolve(strict=True)
    batch_id = batch_dir.name
    if not _BATCH_ID.fullmatch(batch_id):
        raise ValueError("backup batch directory name is invalid")
    if args.expected_batch_id != batch_id:
        raise ValueError("explicit batch confirmation does not match the selected backup batch")

    manifest_path = batch_dir / "manifest.json"
    checksum_path = batch_dir / "manifest.json.sha256"
    _regular_file(manifest_path)
    _regular_file(checksum_path)
    checksum_line = _read_limited_text(
        checksum_path, "ascii", max_bytes=256, label="manifest checksum sidecar"
    )
    match = re.fullmatch(r"([0-9a-f]{64})  manifest\.json\n?", checksum_line)
    if not match:
        raise ValueError("manifest checksum sidecar format is invalid")
    manifest_info = _regular_file(manifest_path)
    if manifest_info.st_size > 1024 * 1024:
        raise ValueError("backup manifest exceeds the 1 MiB validation limit")
    manifest_digest, manifest_size = _digest(manifest_path)
    if manifest_digest != match.group(1):
        raise ValueError("manifest SHA-256 verification failed")

    manifest_text = _read_limited_text(
        manifest_path, "utf-8", max_bytes=1024 * 1024, label="backup manifest"
    )
    manifest = json.loads(manifest_text, object_pairs_hook=_unique_object)
    if (
        not isinstance(manifest, dict)
        or isinstance(manifest.get("manifest_version"), bool)
        or manifest.get("manifest_version") != 1
    ):
        raise ValueError("unsupported backup manifest version")
    if manifest.get("batch_id") != batch_id:
        raise ValueError("manifest batch ID does not match its directory")
    database_path = _verify_component(batch_dir, manifest.get("database"), "database.dump")
    documents_path = _verify_component(batch_dir, manifest.get("documents"), "documents.tar.gz")
    database = manifest["database"]
    documents = manifest["documents"]
    if database.get("dialect") != "postgresql":
        raise ValueError("backup database dialect is not PostgreSQL")
    if database["schema_current_version"] != database["schema_latest_version"]:
        raise ValueError("backup manifest does not describe an up-to-date database schema")
    for field in ("schema_current_version", "schema_latest_version"):
        value = database.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"manifest database {field} is invalid")
    for field in ("volume_alias", "mount_target"):
        value = documents.get(field)
        if not isinstance(value, str) or not value or len(value) > 512:
            raise ValueError(f"manifest document {field} is invalid")

    extraction = _extract_documents(documents_path, Path(args.extract_dir))
    print(json.dumps({
        "batch_id": batch_id,
        "manifest_sha256": manifest_digest,
        "manifest_size_bytes": manifest_size,
        "database_file": database_path.name,
        "documents_file": documents_path.name,
        "documents_volume_alias": documents["volume_alias"],
        "documents_mount_target": documents["mount_target"],
        "schema_current_version": database["schema_current_version"],
        "schema_latest_version": database["schema_latest_version"],
        "extraction": extraction,
    }, sort_keys=True))
    return 0


def _read_schema_status(path: Path) -> dict[str, Any]:
    descriptor, info = _open_regular(path)
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        os.close(descriptor)
        raise ValueError(
            "schema status file must be owned by the operator "
            "and not group/world writable"
        )
    if info.st_size > 1024 * 1024:
        os.close(descriptor)
        raise ValueError("schema status file exceeds the 1 MiB validation limit")
    with os.fdopen(descriptor, "rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("schema status file exceeds the 1 MiB validation limit")
    try:
        status = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object,
        )
    except UnicodeDecodeError as exc:
        raise ValueError("schema status file must be UTF-8 JSON") from exc
    if not isinstance(status, dict):
        raise ValueError("schema status must be a JSON object")
    return status


def seal_snapshot(args: argparse.Namespace) -> int:
    batch_dir = Path(args.batch_dir)
    if batch_dir.is_symlink() or not batch_dir.is_dir():
        raise ValueError("safety snapshot path must be a real directory")
    info = batch_dir.stat()
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise ValueError(
            "safety snapshot directory must be owned by the operator "
            "and not group/world writable"
        )
    batch_dir = batch_dir.resolve(strict=True)
    batch_id = batch_dir.name
    if not _BATCH_ID.fullmatch(batch_id):
        raise ValueError("safety snapshot directory name is invalid")
    if not args.documents_volume_alias or len(args.documents_volume_alias) > 255:
        raise ValueError("document volume alias is invalid")
    if (
        not args.documents_mount_target.startswith("/")
        or len(args.documents_mount_target) > 512
    ):
        raise ValueError("document mount target must be an absolute bounded path")

    status = _read_schema_status(Path(args.schema_status_file))
    if status.get("dialect") != "postgresql":
        raise ValueError("safety snapshot schema status is not PostgreSQL")
    if status.get("up_to_date") is not True:
        raise ValueError("refusing to seal a safety snapshot with a non-current database schema")
    current = status.get("current_version")
    latest = status.get("latest_version")
    if any(
        isinstance(value, bool) or not isinstance(value, int) or value < 0
        for value in (current, latest)
    ):
        raise ValueError("safety snapshot schema versions are invalid")
    if current != latest:
        raise ValueError("safety snapshot schema versions are not equal")

    database_path = batch_dir / "database.dump"
    documents_path = batch_dir / "documents.tar.gz"
    database_sha, database_size = _digest(database_path)
    documents_sha, documents_size = _digest(documents_path)
    manifest = {
        "manifest_version": 1,
        "batch_id": batch_id,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "database": {
            "file": database_path.name,
            "sha256": database_sha,
            "size_bytes": database_size,
            "dialect": "postgresql",
            "schema_current_version": current,
            "schema_latest_version": latest,
        },
        "documents": {
            "file": documents_path.name,
            "sha256": documents_sha,
            "size_bytes": documents_size,
            "volume_alias": args.documents_volume_alias,
            "mount_target": args.documents_mount_target,
        },
        "snapshot_kind": "pre_restore_safety",
    }
    manifest_path = batch_dir / "manifest.json"
    checksum_path = batch_dir / "manifest.json.sha256"
    with manifest_path.open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write("\n")
    os.chmod(manifest_path, 0o600)
    manifest_sha, _ = _digest(manifest_path)
    with checksum_path.open("x", encoding="ascii") as stream:
        stream.write(f"{manifest_sha}  manifest.json\n")
    os.chmod(checksum_path, 0o600)
    print(json.dumps({"batch_id": batch_id, "manifest_sha256": manifest_sha}, sort_keys=True))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    verify_command = sub.add_parser("verify")
    verify_command.add_argument("--batch-dir", required=True)
    verify_command.add_argument("--expected-batch-id", required=True)
    verify_command.add_argument("--extract-dir", required=True)
    seal_command = sub.add_parser("seal-snapshot")
    seal_command.add_argument("--batch-dir", required=True)
    seal_command.add_argument("--schema-status-file", required=True)
    seal_command.add_argument("--documents-volume-alias", required=True)
    seal_command.add_argument("--documents-mount-target", required=True)
    args = parser.parse_args()
    try:
        if args.command == "seal-snapshot":
            return seal_snapshot(args)
        return verify(args)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError, tarfile.TarError) as exc:
        print(
            f"Backup bundle operation failed: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
