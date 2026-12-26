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
