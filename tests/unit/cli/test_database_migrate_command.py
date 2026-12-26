from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from click.testing import CliRunner

from octop.cli.commands.database_migrate import database_migrate


class _FakeDatabase:
    dialect = "sqlite"

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_database_migrate_defaults_to_read_only_status(monkeypatch: Any, tmp_path: Path) -> None:
    db = _FakeDatabase()
    monkeypatch.setattr("octop.cli.commands.database_migrate._open_runtime_database",
                        lambda: (db, tmp_path))
    monkeypatch.setattr("octop.infra.db.migrate.migration_status", lambda _db: {
        "dialect": "sqlite", "current_version": 4, "latest_version": 6,
        "pending_versions": [5, 6], "pending_count": 2, "up_to_date": False,
    })
    result = CliRunner().invoke(database_migrate, ["--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["pending_versions"] == [5, 6]
    assert not (tmp_path / "database-migrations.jsonl").exists()
    assert db.closed


def test_database_migrate_apply_logs_success_and_closes_database(
    monkeypatch: Any, tmp_path: Path
) -> None:
    db = _FakeDatabase()
    monkeypatch.setattr("octop.cli.commands.database_migrate._open_runtime_database",
                        lambda: (db, tmp_path))
    states = iter([
        {"dialect": "postgresql", "current_version": 4, "latest_version": 6,
         "pending_versions": [5, 6], "pending_count": 2, "up_to_date": False},
        {"dialect": "postgresql", "current_version": 6, "latest_version": 6,
         "pending_versions": [], "pending_count": 0, "up_to_date": True},
    ])
    monkeypatch.setattr("octop.infra.db.migrate.migration_status", lambda _db: next(states))
    applied: list[object] = []
    monkeypatch.setattr("octop.infra.db.migrate.run_migrations", lambda value: applied.append(value))
    result = CliRunner().invoke(database_migrate, ["--apply", "--json"])
    assert result.exit_code == 0, result.output
    assert applied == [db]
    events = [json.loads(line) for line in (
        tmp_path / "database-migrations.jsonl"
    ).read_text(encoding="utf-8").splitlines()]
    assert [event["event"] for event in events] == ["started", "succeeded"]
    assert events[-1]["after_version"] == 6
    assert "password" not in json.dumps(events).lower()
    assert db.closed


def test_database_migrate_apply_logs_failure_without_exception_details(
    monkeypatch: Any, tmp_path: Path
) -> None:
    db = _FakeDatabase()
    monkeypatch.setattr("octop.cli.commands.database_migrate._open_runtime_database",
                        lambda: (db, tmp_path))
    monkeypatch.setattr("octop.infra.db.migrate.migration_status", lambda _db: {
        "dialect": "sqlite", "current_version": 1, "latest_version": 2,
        "pending_versions": [2], "pending_count": 1, "up_to_date": False,
    })
    monkeypatch.setattr("octop.infra.db.migrate.run_migrations",
                        lambda _db: (_ for _ in ()).throw(RuntimeError("sensitive connection detail")))
    result = CliRunner().invoke(database_migrate, ["--apply"])
    assert result.exit_code != 0
    assert "sensitive connection detail" not in result.output
    assert "Database migration command failed (RuntimeError)" in result.output
    log = (tmp_path / "database-migrations.jsonl").read_text(encoding="utf-8")
    assert '"event": "failed"' in log
    assert "sensitive connection detail" not in log
    assert '"error_type": "RuntimeError"' in log
    assert db.closed


def test_migration_status_is_read_only_for_an_uninitialized_database(tmp_path: Path) -> None:
    from octop.infra.db.migrate import migration_status
    from octop.infra.db.pool import SqlitePool

    db = SqlitePool(tmp_path / "empty.sqlite")
    try:
        status = migration_status(db)
        assert status["dialect"] == "sqlite"
        assert status["current_version"] == 0
        assert status["latest_version"] >= 0
        assert status["pending_count"] == len(status["pending_versions"])
        with db.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '_schema_version'"
            ).fetchone()
        assert row is None
    finally:
        db.close()


def test_migration_status_detects_database_newer_than_application(
    monkeypatch: Any,
) -> None:
    from octop.infra.db import migrate

    monkeypatch.setattr(migrate, "_current_version", lambda _db: 12)
    monkeypatch.setattr(migrate, "_discover", lambda _dialect: [(10, Path("010.sql"))])
    status = migrate.migration_status(_FakeDatabase())  # type: ignore[arg-type]
    assert status["code_behind_database"] is True
    assert status["up_to_date"] is False
    assert status["pending_versions"] == []


def test_database_migrate_refuses_when_database_is_newer_than_application(
    monkeypatch: Any, tmp_path: Path
) -> None:
    db = _FakeDatabase()
    monkeypatch.setattr(
        "octop.cli.commands.database_migrate._open_runtime_database",
        lambda: (db, tmp_path),
    )
    monkeypatch.setattr(
        "octop.infra.db.migrate.migration_status",
        lambda _db: {
            "dialect": "sqlite",
            "current_version": 12,
            "latest_version": 10,
            "pending_versions": [],
            "pending_count": 0,
            "code_behind_database": True,
            "up_to_date": False,
        },
    )
    applied: list[object] = []
    monkeypatch.setattr(
        "octop.infra.db.migrate.run_migrations",
        lambda value: applied.append(value),
    )
    result = CliRunner().invoke(database_migrate, ["--apply"])
    assert result.exit_code != 0
    assert "Database migration command failed (RuntimeError)" in result.output
    assert applied == []
    assert db.closed


def test_migration_log_is_owner_only_on_posix(tmp_path: Path) -> None:
    import os

    if os.name != "posix":
        return

    from octop.cli.commands.database_migrate import _append_migration_log

    _append_migration_log(tmp_path, {"event": "started"})
    path = tmp_path / "database-migrations.jsonl"
    assert path.stat().st_mode & 0o777 == 0o600
    _append_migration_log(tmp_path, {"event": "succeeded"})
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2


def test_migration_log_rejects_symlink_targets_on_posix(tmp_path: Path) -> None:
    import os

    if os.name != "posix":
        return

    from octop.cli.commands.database_migrate import _append_migration_log

    target = tmp_path / "unrelated"
    target.write_text("do not alter", encoding="utf-8")
    (tmp_path / "database-migrations.jsonl").symlink_to(target)
    with pytest.raises(OSError):
        _append_migration_log(tmp_path, {"event": "started"})
    assert target.read_text(encoding="utf-8") == "do not alter"

def test_database_migrate_redacts_database_close_errors(
    monkeypatch: Any, tmp_path: Path
) -> None:
    class _CloseFailureDatabase(_FakeDatabase):
        def close(self) -> None:
            raise RuntimeError("password=super-secret")

    db = _CloseFailureDatabase()
    monkeypatch.setattr(
        "octop.cli.commands.database_migrate._open_runtime_database",
        lambda: (db, tmp_path),
    )
    monkeypatch.setattr(
        "octop.infra.db.migrate.migration_status",
        lambda _db: {
            "dialect": "sqlite",
            "current_version": 2,
            "latest_version": 2,
            "pending_versions": [],
            "pending_count": 0,
            "up_to_date": True,
        },
    )
    result = CliRunner().invoke(database_migrate, [])
    assert result.exit_code != 0
    assert "could not close its connection (RuntimeError)" in result.output
    assert "super-secret" not in result.output


def test_migration_log_fails_closed_when_posix_no_follow_is_unavailable(
    monkeypatch: Any, tmp_path: Path
) -> None:
    import errno
    import os

    if os.name != "posix":
        pytest.skip("POSIX no-follow behavior is platform-specific")

    from octop.cli.commands.database_migrate import _append_migration_log

    monkeypatch.setattr(os, "O_NOFOLLOW", None)
    with pytest.raises(OSError) as error:
        _append_migration_log(tmp_path, {"event": "started"})

    assert error.value.errno == errno.ENOTSUP
    assert not (tmp_path / "database-migrations.jsonl").exists()


def test_migration_log_rejects_symlinked_log_directory_on_posix(tmp_path: Path) -> None:
    import os

    if os.name != "posix":
        pytest.skip("POSIX directory no-follow behavior is platform-specific")

    from octop.cli.commands.database_migrate import _append_migration_log

    target_dir = tmp_path / "real-logs"
    target_dir.mkdir()
    log_dir = tmp_path / "logs"
    log_dir.symlink_to(target_dir, target_is_directory=True)

    with pytest.raises(OSError):
        _append_migration_log(log_dir, {"event": "started"})

    assert not (target_dir / "database-migrations.jsonl").exists()


def test_migration_log_rejects_hard_link_targets_on_posix(tmp_path: Path) -> None:
    import errno
    import os

    if os.name != "posix":
        pytest.skip("POSIX hard-link behavior is platform-specific")

    from octop.cli.commands.database_migrate import _append_migration_log

    target = tmp_path / "unrelated"
    target.write_text("do not alter", encoding="utf-8")
    (tmp_path / "database-migrations.jsonl").hardlink_to(target)

    with pytest.raises(OSError) as error:
        _append_migration_log(tmp_path, {"event": "started"})

    assert error.value.errno == errno.EMLINK
    assert target.read_text(encoding="utf-8") == "do not alter"


def test_migration_log_rejects_files_owned_by_another_user_on_posix(
    monkeypatch: Any, tmp_path: Path
) -> None:
    import os

    if os.name != "posix":
        pytest.skip("POSIX ownership behavior is platform-specific")

    from octop.cli.commands.database_migrate import _append_migration_log

    monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
    with pytest.raises(OSError, match="owned by the current user"):
        _append_migration_log(tmp_path, {"event": "started"})


def test_database_migrate_require_up_to_date_accepts_matching_schema(
    monkeypatch: Any, tmp_path: Path
) -> None:
    db = _FakeDatabase()
    monkeypatch.setattr(
        "octop.cli.commands.database_migrate._open_runtime_database",
        lambda: (db, tmp_path),
    )
    monkeypatch.setattr(
        "octop.infra.db.migrate.migration_status",
        lambda _db: {
            "dialect": "postgresql",
            "current_version": 20,
            "latest_version": 20,
            "pending_versions": [],
            "pending_count": 0,
            "up_to_date": True,
        },
    )
    result = CliRunner().invoke(database_migrate, ["--require-up-to-date", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["up_to_date"] is True
    assert not (tmp_path / "database-migrations.jsonl").exists()
    assert db.closed


@pytest.mark.parametrize(
    "status",
    [
        {
            "dialect": "postgresql",
            "current_version": 19,
            "latest_version": 20,
            "pending_versions": [20],
            "pending_count": 1,
            "up_to_date": False,
        },
        {
            "dialect": "postgresql",
            "current_version": 21,
            "latest_version": 20,
            "pending_versions": [],
            "pending_count": 0,
            "code_behind_database": True,
            "up_to_date": False,
        },
    ],
)
def test_database_migrate_require_up_to_date_rejects_incompatible_schema(
    monkeypatch: Any, tmp_path: Path, status: dict[str, Any]
) -> None:
    db = _FakeDatabase()
    monkeypatch.setattr(
        "octop.cli.commands.database_migrate._open_runtime_database",
        lambda: (db, tmp_path),
    )
    monkeypatch.setattr(
        "octop.infra.db.migrate.migration_status", lambda _db: status
    )
    result = CliRunner().invoke(database_migrate, ["--require-up-to-date"])
    assert result.exit_code != 0
    assert "Database schema is not up to date" in result.output
    assert "pending" not in (tmp_path / "database-migrations.jsonl").read_text(
        encoding="utf-8"
    ) if (tmp_path / "database-migrations.jsonl").exists() else True
    assert db.closed


def test_database_migrate_require_up_to_date_cannot_apply(
    monkeypatch: Any, tmp_path: Path
) -> None:
    db = _FakeDatabase()
    monkeypatch.setattr(
        "octop.cli.commands.database_migrate._open_runtime_database",
        lambda: (db, tmp_path),
    )
    result = CliRunner().invoke(
        database_migrate, ["--require-up-to-date", "--apply"]
    )
    assert result.exit_code != 0
    assert "cannot be combined with --apply" in result.output
    assert db.closed
