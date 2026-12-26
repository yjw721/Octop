#!/usr/bin/env python3
"""Append protected, metadata-only PostgreSQL restore audit events."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import secrets
import stat
import sys
from pathlib import Path
from typing import Any


def _audit_path() -> Path:
    configured = os.environ.get("OCTOP_RESTORE_AUDIT_LOG")
    if configured:
        return Path(configured).expanduser()
    octop_home = os.environ.get("OCTOP_HOME")
    if octop_home:
        return Path(octop_home).expanduser() / "logs" / "asset-review-restores.jsonl"
    home = os.environ.get("HOME")
    if not home:
        raise RuntimeError("HOME or OCTOP_RESTORE_AUDIT_LOG must be configured")
    return Path(home).expanduser() / ".octop" / "logs" / "asset-review-restores.jsonl"


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _append_event(event: dict[str, Any]) -> None:
    path = _audit_path()
    if not path.is_absolute():
        raise RuntimeError("restore audit log path must be absolute")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

    if os.name != "posix":
        raise RuntimeError(
            "restore audit logging requires POSIX no-follow file support"
        )
    directory_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if (
        nofollow is None
        or not hasattr(os, "supports_dir_fd")
        or os.open not in os.supports_dir_fd
    ):
        raise RuntimeError(
            "restore audit logging requires directory-relative O_NOFOLLOW support"
        )

    directory_fd = os.open(path.parent, directory_flags | nofollow)
    try:
        directory_info = os.fstat(directory_fd)
        if (
            not stat.S_ISDIR(directory_info.st_mode)
            or directory_info.st_uid != os.geteuid()
        ):
            raise RuntimeError("restore audit directory must be an owned directory")
        os.fchmod(directory_fd, 0o700)

        file_flags = (
            os.O_WRONLY
            | os.O_APPEND
            | os.O_CREAT
            | getattr(os, "O_CLOEXEC", 0)
            | nofollow
        )
        file_fd = os.open(path.name, file_flags, 0o600, dir_fd=directory_fd)
        try:
            file_info = os.fstat(file_fd)
            if not stat.S_ISREG(file_info.st_mode):
                raise RuntimeError("restore audit target must be a regular file")
            if file_info.st_uid != os.geteuid() or file_info.st_nlink != 1:
                raise RuntimeError(
                    "restore audit target ownership or link count is unsafe"
                )
            os.fchmod(file_fd, 0o600)
            serialized = json.dumps(
                event, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
            payload = (serialized + "\n").encode("utf-8")
            offset = 0
            while offset < len(payload):
                offset += os.write(file_fd, payload[offset:])
        finally:
            os.close(file_fd)
    finally:
        os.close(directory_fd)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    start = subparsers.add_parser("start")
    start.add_argument("--backup-sha256", required=True)
    start.add_argument("--safety-sha256")
    finish = subparsers.add_parser("finish")
    finish.add_argument("--operation-id", required=True)
    finish.add_argument("--backup-sha256", required=True)
    finish.add_argument("--safety-sha256")
    finish.add_argument("--outcome", choices=("succeeded", "failed"), required=True)
    finish.add_argument("--stage", required=True)
    finish.add_argument("--exit-code", type=int, required=True)
    finish.add_argument("--duration-seconds", type=int, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if not re.fullmatch(r"[0-9a-f]{64}", args.backup_sha256):
        raise SystemExit("backup SHA-256 must be 64 lowercase hexadecimal characters")
    if args.safety_sha256 and not re.fullmatch(r"[0-9a-f]{64}", args.safety_sha256):
        raise SystemExit("safety snapshot SHA-256 must be 64 lowercase hexadecimal characters")
    if args.command == "start":
        operation_id = secrets.token_hex(16)
        event = {
            "event": "restore_started",
            "operation_id": operation_id,
            "occurred_at": _utc_now(),
            "backup_sha256": args.backup_sha256,
        }
        if args.safety_sha256:
            event["safety_snapshot_sha256"] = args.safety_sha256
        _append_event(event)
        print(operation_id)
        return 0

    if not re.fullmatch(r"[0-9a-f]{32}", args.operation_id):
        raise SystemExit("operation ID is invalid")
    if (
        not args.stage
        or len(args.stage) > 80
        or not re.fullmatch(r"[a-z0-9_]+", args.stage)
    ):
        raise SystemExit("restore stage is invalid")
    if args.duration_seconds < 0:
        raise SystemExit("duration must not be negative")
    event = {
        "event": "restore_finished",
        "operation_id": args.operation_id,
        "occurred_at": _utc_now(),
        "outcome": args.outcome,
        "backup_sha256": args.backup_sha256,
        "stage": args.stage,
        "exit_code": args.exit_code,
        "duration_seconds": args.duration_seconds,
    }
    if args.safety_sha256:
        event["safety_snapshot_sha256"] = args.safety_sha256
    _append_event(event)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except OSError as exc:
        print(f"restore audit write failed ({type(exc).__name__})", file=sys.stderr)
        raise SystemExit(1) from None
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from None
