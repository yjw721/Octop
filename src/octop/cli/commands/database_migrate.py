"""Inspect and apply database schema migrations from an operator-controlled CLI."""

from __future__ import annotations

import errno
import json
import os
import stat
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import click


def _open_runtime_database() -> tuple[Any, Path]:
    from octop.config import load_config
    from octop.infra.db.factory import open_database
    from octop.infra.utils.paths import PathLayout

    paths = PathLayout.from_env()
    config = load_config(paths.config)
    return open_database(config, paths), paths.logs_dir


def _append_migration_log(log_dir: Path, record: dict[str, Any]) -> None:
    """Append one credential-free JSONL event with owner-only file permissions."""
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / "database-migrations.jsonl"
    payload = (json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
    directory_descriptor: int | None = None
    if os.name == "posix":
        nofollow_flag = getattr(os, "O_NOFOLLOW", None)
        directory_flag = getattr(os, "O_DIRECTORY", None)
        if nofollow_flag is None or directory_flag is None or os.open not in os.supports_dir_fd:
            raise OSError(
                errno.ENOTSUP,
                "Migration log cannot be opened safely without directory and symlink protection.",
                str(path),
            )
        directory_flags = directory_flag | nofollow_flag | getattr(os, "O_CLOEXEC", 0)
        directory_descriptor = os.open(log_dir, directory_flags)
        flags |= nofollow_flag
    flags |= getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    try:
        if directory_descriptor is None:
            descriptor = os.open(path, flags, 0o600)
        else:
            descriptor = os.open(path.name, flags, 0o600, dir_fd=directory_descriptor)
    finally:
        if directory_descriptor is not None:
            os.close(directory_descriptor)

    try:
        file_stat = os.fstat(descriptor)
        if not stat.S_ISREG(file_stat.st_mode):
            raise OSError(errno.EINVAL, "Migration log must be a regular file", str(path))
        if os.name == "posix":
            if file_stat.st_uid != os.geteuid():
                raise OSError(errno.EPERM, "Migration log must be owned by the current user", str(path))
            if file_stat.st_nlink != 1:
                raise OSError(errno.EMLINK, "Migration log must not have hard links", str(path))
            os.fchmod(descriptor, 0o600)
        remaining = memoryview(payload)
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise OSError(errno.EIO, "Could not append the complete migration log record")
            remaining = remaining[written:]
    finally:
        os.close(descriptor)


def _timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@click.command("database-migrate")
@click.option("--apply", "apply_changes", is_flag=True,
              help="Apply pending migrations. Without this flag the command is read-only.")
@click.option("--json", "json_output", is_flag=True, help="Emit status as JSON.")
@click.option(
    "--require-up-to-date",
    is_flag=True,
    help="Read-only check that the database schema exactly matches this OCTOP build.",
)
def database_migrate(
    apply_changes: bool, json_output: bool, require_up_to_date: bool
) -> None:
    """Inspect the schema version or explicitly apply pending database migrations."""
    from octop.infra.db.migrate import migration_status, run_migrations

    db = None
    try:
        if require_up_to_date and apply_changes:
            raise click.ClickException("--require-up-to-date is a read-only check and cannot be combined with --apply.")
        db, log_dir = _open_runtime_database()
        before = migration_status(db)
        if not apply_changes:
            if require_up_to_date and not before["up_to_date"]:
                raise click.ClickException(
                    "Database schema is not up to date with this OCTOP build; "
                    "keep application services stopped and resolve version compatibility "
                    "before reopening traffic."
                )
            if json_output:
                click.echo(json.dumps(before, ensure_ascii=False, sort_keys=True))
            else:
                click.echo(
                    f"Database: {before['dialect']} | schema {before['current_version']} "
                    f"/ {before['latest_version']} | pending: {before['pending_count']}"
                )
                if before.get("code_behind_database", False):
                    click.echo(
                        "Incompatible schema: the database is newer than this OCTOP build; "
                        "do not run migrations with this application version.",
                        err=True,
                    )
                elif before["pending_versions"]:
                    click.echo("Pending versions: " + ", ".join(
                        f"{version:03d}" for version in before["pending_versions"]
                    ))
                else:
                    click.echo("Database schema is up to date.")
            return

        started_clock = time.monotonic()
        base_record = {
            "operation_id": f"{os.getpid()}-{time.time_ns()}",
            "started_at": _timestamp(),
            "dialect": before["dialect"],
            "before_version": before["current_version"],
            "target_version": before["latest_version"],
            "pending_versions": before["pending_versions"],
        }
        _append_migration_log(log_dir, {**base_record, "event": "started"})
        try:
            if before.get("code_behind_database"):
                raise RuntimeError(
                    "The database schema is newer than this OCTOP build; "
                    "refusing to run migrations from an older application version."
                )
            run_migrations(db)
            after = migration_status(db)
            if not after["up_to_date"]:
                raise RuntimeError(
                    "Migration runner returned but pending versions remain: "
                    + ", ".join(str(value) for value in after["pending_versions"])
                )
        except Exception as exc:
            _append_migration_log(log_dir, {
                **base_record, "event": "failed", "finished_at": _timestamp(),
                "duration_seconds": round(time.monotonic() - started_clock, 3),
                "error_type": type(exc).__name__,
            })
            raise

        duration = round(time.monotonic() - started_clock, 3)
        _append_migration_log(log_dir, {
            **base_record, "event": "succeeded", "finished_at": _timestamp(),
            "duration_seconds": duration, "after_version": after["current_version"],
            "pending_versions_after": after["pending_versions"],
        })
        result = {"before": before, "after": after, "duration_seconds": duration}
        if json_output:
            click.echo(json.dumps(result, ensure_ascii=False, sort_keys=True))
        else:
            click.echo(
                f"Migration complete: {before['current_version']} → "
                f"{after['current_version']} ({duration:.3f}s)."
            )
            click.echo(f"Execution log: {log_dir / 'database-migrations.jsonl'}")
    except click.ClickException:
        raise
    except Exception as exc:
        # Driver exceptions may embed DSNs, usernames, passwords, or SQL parameters.
        # Keep terminal output safe; the JSONL event records only the exception type.
        raise click.ClickException(
            f"Database migration command failed ({type(exc).__name__}); "
            "inspect the protected migration log and database server logs."
        ) from exc
    finally:
        if db is not None:
            try:
                db.close()
            except Exception as exc:
                # Pool shutdown errors can also contain connection details.
                raise click.ClickException(
                    f"Database migration command could not close its connection ({type(exc).__name__})."
                ) from exc
