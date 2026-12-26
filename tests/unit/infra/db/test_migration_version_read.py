from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator

import pytest

from octop.infra.db.migrate import _current_version, _is_missing_schema_version_table
from octop.infra.db.pool import SqlitePool


class _FailingConnection:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def execute(self, _sql: str) -> Any:
        raise self.error


class _FailingDatabase:
    dialect = "sqlite"

    def __init__(self, error: Exception) -> None:
        self.error = error

    @contextmanager
    def connect(self) -> Iterator[_FailingConnection]:
        yield _FailingConnection(self.error)


def test_current_version_returns_zero_only_when_version_table_is_missing(tmp_path: Any) -> None:
    db = SqlitePool(tmp_path / "uninitialized.sqlite")
    try:
        assert _current_version(db) == 0
    finally:
        db.close()


def test_current_version_propagates_sqlite_connection_errors() -> None:
    error = sqlite3.OperationalError("disk I/O error")
    with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
        _current_version(_FailingDatabase(error))  # type: ignore[arg-type]


def test_missing_version_table_detection_is_dialect_specific() -> None:
    class UndefinedTableError(Exception):
        sqlstate = "42P01"

    assert _is_missing_schema_version_table(UndefinedTableError(), "postgresql")
    assert not _is_missing_schema_version_table(
        sqlite3.OperationalError("disk I/O error"), "sqlite"
    )


def test_current_version_rejects_negative_schema_watermark() -> None:
    class _NegativeConnection:
        def execute(self, _sql: str) -> Any:
            return self

        def fetchone(self) -> tuple[int]:
            return (-1,)

    class _NegativeDatabase:
        dialect = "sqlite"

        @contextmanager
        def connect(self) -> Iterator[_NegativeConnection]:
            yield _NegativeConnection()

    with pytest.raises(RuntimeError, match="negative database schema version"):
        _current_version(_NegativeDatabase())  # type: ignore[arg-type]


def test_run_migrations_refuses_database_newer_than_application(
    monkeypatch: Any, tmp_path: Any
) -> None:
    from octop.infra.db import migrate

    monkeypatch.setattr(migrate, "migration_status", lambda _db: {
        "dialect": "sqlite",
        "current_version": 12,
        "latest_version": 10,
        "pending_versions": [],
        "pending_count": 0,
        "code_behind_database": True,
        "up_to_date": False,
    })
    called: list[object] = []
    monkeypatch.setattr(migrate, "_run_migrations_unlocked", lambda db: called.append(db))

    class _Database:
        dialect = "sqlite"
        path = tmp_path / "database.sqlite"

    with pytest.raises(RuntimeError, match="newer than this OCTOP build"):
        migrate.run_migrations(_Database())  # type: ignore[arg-type]
    assert called == []


def test_sqlite_migration_lock_creates_owner_only_lock_file(tmp_path: Any) -> None:
    import os

    from octop.infra.db.migrate import _sqlite_migration_file_lock

    class _Database:
        path = tmp_path / "tenant.sqlite"

    with _sqlite_migration_file_lock(_Database()):  # type: ignore[arg-type]
        lock_path = tmp_path / "tenant.sqlite.migration.lock"
        assert lock_path.exists()
        assert lock_path.read_bytes() == b"0"
        if os.name == "posix":
            assert lock_path.stat().st_mode & 0o777 == 0o600


def test_sqlite_migration_lock_rejects_symlink_targets_on_posix(tmp_path: Any) -> None:
    import os

    if os.name != "posix":
        pytest.skip("POSIX O_NOFOLLOW semantics are required")

    from octop.infra.db.migrate import _sqlite_migration_file_lock

    target = tmp_path / "unrelated"
    target.write_bytes(b"do not alter")
    lock_path = tmp_path / "tenant.sqlite.migration.lock"
    lock_path.symlink_to(target)

    class _Database:
        path = tmp_path / "tenant.sqlite"

    with pytest.raises(OSError):
        with _sqlite_migration_file_lock(_Database()):  # type: ignore[arg-type]
            pytest.fail("symlink lock target must not be followed")
    assert target.read_bytes() == b"do not alter"
