"""Inspect and apply database schema migrations from an operator-controlled CLI."""

from __future__ import annotations

import json
import os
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
    descriptor = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
    try:
        os.write(descriptor, payload)
    finally:
        os.close(descriptor)


def _timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@click.command("database-migrate")
@click.option("--apply", "apply_changes", is_flag=True,
              help="Apply pending migrations. Without this flag the command is read-only.")
@click.option("--json", "json_output", is_flag=True, help="Emit status as JSON.")
def database_migrate(apply_changes: bool, json_output: bool) -> None:
    """Inspect the schema version or explicitly apply pending database migrations."""
    from octop.infra.db.migrate import migration_status, run_migrations

    db = None
    try:
        db, log_dir = _open_runtime_database()
        before = migration_status(db)
        if not apply_changes:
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
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        if db is not None:
            db.close()
