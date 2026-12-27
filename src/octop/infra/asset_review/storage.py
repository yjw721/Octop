"""Private local storage for asset-review source documents."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from octop.infra.utils.ulid import new_ulid

_DOCUMENT_ID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")


def storage_root() -> Path:
    configured = os.environ.get("OCTOP_ASSET_REVIEW_STORAGE_DIR", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path.home() / ".octop" / "asset-review" / "documents").resolve()


def _document_dir(document_id: str) -> Path:
    if not _DOCUMENT_ID_RE.fullmatch(document_id):
        raise ValueError("invalid asset-review document id")
    root = storage_root()
    path = (root / document_id).resolve()
    if path.parent != root:
        raise ValueError("invalid document storage path")
    return path


def allocate_document_id() -> str:
    return new_ulid()


def write_source(document_id: str, content: bytes) -> str:
    root = storage_root()
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    directory = _document_dir(document_id)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    target = directory / "source.bin"
    temporary = directory / "source.tmp"
    with temporary.open("xb") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(temporary, 0o600)
    temporary.replace(target)
    os.chmod(target, 0o600)
    return f"{document_id}/source.bin"


def read_source(document_id: str) -> bytes:
    return (_document_dir(document_id) / "source.bin").read_bytes()


def write_extracted(
    document_id: str,
    blocks: list[dict[str, Any]],
    *,
    claim_token: str | None = None,
) -> str:
    root = storage_root()
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    directory = _document_dir(document_id)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    if claim_token is not None and not _DOCUMENT_ID_RE.fullmatch(claim_token):
        raise ValueError("invalid document parse claim token")
    target_name = (
        f"extracted-{claim_token}.json"
        if claim_token is not None
        else "extracted.json"
    )
    target = directory / target_name
    temporary = directory / f"{target_name}.{new_ulid()}.tmp"
    payload = json.dumps(blocks, ensure_ascii=False, separators=(",", ":"))
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        temporary.replace(target)
        os.chmod(target, 0o600)
    finally:
        if temporary.exists():
            temporary.unlink()
    return f"{document_id}/{target_name}"


def read_extracted(
    document_id: str,
    storage_key: str | None = None,
) -> list[dict[str, Any]]:
    directory = _document_dir(document_id)
    if storage_key is None:
        filename = "extracted.json"
    else:
        prefix = f"{document_id}/"
        if not storage_key.startswith(prefix):
            raise ValueError("invalid extracted document storage key")
        filename = storage_key[len(prefix):]
        if not re.fullmatch(
            r"extracted(?:-[0-9A-HJKMNP-TV-Z]{26})?\\.json",
            filename,
        ):
            raise ValueError("invalid extracted document storage key")
    payload = json.loads((directory / filename).read_text(encoding="utf-8"))
    return payload if isinstance(payload, list) else []


def delete_extracted(document_id: str, storage_key: str) -> None:
    directory = _document_dir(document_id)
    prefix = f"{document_id}/"
    if not storage_key.startswith(prefix):
        raise ValueError("invalid extracted document storage key")
    filename = storage_key[len(prefix):]
    if not re.fullmatch(
        r"extracted(?:-[0-9A-HJKMNP-TV-Z]{26})?\\.json",
        filename,
    ):
        raise ValueError("invalid extracted document storage key")
    (directory / filename).unlink(missing_ok=True)


def source_path(document_id: str) -> Path:
    path = _document_dir(document_id) / "source.bin"
    if not path.is_file():
        raise FileNotFoundError(document_id)
    return path


def delete_document_files(document_id: str) -> None:
    directory = _document_dir(document_id)
    if directory.exists():
        for entry in directory.iterdir():
            if entry.is_file():
                entry.unlink()
        directory.rmdir()


_REPORT_ID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")


def _report_path(project_id: str, report_id: str, stage: str = "draft") -> Path:
    if (
        not _DOCUMENT_ID_RE.fullmatch(project_id)
        or not _REPORT_ID_RE.fullmatch(report_id)
        or stage not in {"draft", "final"}
    ):
        raise ValueError("invalid report storage identifier or stage")
    root = (storage_root() / "reports").resolve()
    directory = (root / project_id).resolve()
    if directory.parent != root:
        raise ValueError("invalid report storage path")
    suffix = "" if stage == "draft" else "-final"
    path = (directory / f"{report_id}{suffix}.docx").resolve()
    if path.parent != directory:
        raise ValueError("invalid report storage path")
    return path


def write_report(
    project_id: str, report_id: str, content: bytes, *, stage: str = "draft"
) -> str:
    path = _report_path(project_id, report_id, stage)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    temporary = path.with_suffix(".tmp")
    with temporary.open("xb") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(temporary, 0o600)
    temporary.replace(path)
    os.chmod(path, 0o600)
    suffix = "" if stage == "draft" else "-final"
    return f"reports/{project_id}/{report_id}{suffix}.docx"


def read_report(
    project_id: str, report_id: str, *, stage: str = "draft"
) -> bytes:
    return _report_path(project_id, report_id, stage).read_bytes()


def delete_report(
    project_id: str, report_id: str, *, stage: str = "draft"
) -> None:
    _report_path(project_id, report_id, stage).unlink(missing_ok=True)
