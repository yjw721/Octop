from __future__ import annotations

import pytest

from octop.infra.db.migrate import _migration_lock_timeout_seconds


def test_migration_lock_timeout_uses_configurable_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OCTOP_DATABASE_MIGRATION_LOCK_TIMEOUT_SECONDS", raising=False)
    assert _migration_lock_timeout_seconds() == 300


@pytest.mark.parametrize("value", ["1", "30.5", "86400"])
def test_migration_lock_timeout_accepts_values_in_range(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("OCTOP_DATABASE_MIGRATION_LOCK_TIMEOUT_SECONDS", value)
    assert _migration_lock_timeout_seconds() == float(value)


@pytest.mark.parametrize("value", ["0", "-1", "86401", "invalid", ""])
def test_migration_lock_timeout_rejects_invalid_values(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("OCTOP_DATABASE_MIGRATION_LOCK_TIMEOUT_SECONDS", value)
    with pytest.raises(ValueError):
        _migration_lock_timeout_seconds()
