from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
AUDIT_SCRIPT = REPO_ROOT / "deploy" / "docker" / "restore_audit.py"


def _run_audit(log_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["OCTOP_RESTORE_AUDIT_LOG"] = str(log_path)
    return subprocess.run(
        [sys.executable, str(AUDIT_SCRIPT), *args],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )


@pytest.mark.skipif(os.name != "posix", reason="restore audit requires POSIX file APIs")
def test_restore_audit_writes_correlated_start_and_finish_events(
    tmp_path: Path,
) -> None:
    log_path = tmp_path / "logs" / "restore.jsonl"
    digest = "a" * 64
    started = _run_audit(log_path, "start", "--backup-sha256", digest)
    assert started.returncode == 0, started.stderr
    operation_id = started.stdout.strip()

    finished = _run_audit(
        log_path,
        "finish",
        "--operation-id",
        operation_id,
        "--backup-sha256",
        digest,
        "--outcome",
        "failed",
        "--stage",
        "restore_archive",
        "--exit-code",
        "1",
        "--duration-seconds",
        "37",
    )
    assert finished.returncode == 0, finished.stderr

    events = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
    ]
    assert [event["event"] for event in events] == [
        "restore_started",
        "restore_finished",
    ]
    assert {event["operation_id"] for event in events} == {operation_id}
    assert all(event["backup_sha256"] == digest for event in events)
    assert events[1]["outcome"] == "failed"
    assert events[1]["stage"] == "restore_archive"
    assert events[1]["duration_seconds"] == 37
    assert "database" not in json.dumps(events).lower()
    assert log_path.stat().st_mode & 0o777 == 0o600
    assert log_path.parent.stat().st_mode & 0o777 == 0o700


@pytest.mark.skipif(os.name != "posix", reason="restore audit requires POSIX file APIs")
def test_restore_audit_rejects_symlinked_log_file(tmp_path: Path) -> None:
    target = tmp_path / "target.jsonl"
    target.write_text("", encoding="utf-8")
    log_path = tmp_path / "restore.jsonl"
    log_path.symlink_to(target)
    result = _run_audit(log_path, "start", "--backup-sha256", "b" * 64)
    assert result.returncode != 0
    assert target.read_text(encoding="utf-8") == ""


@pytest.mark.skipif(os.name != "posix", reason="restore audit requires POSIX file APIs")
def test_restore_audit_rejects_hard_linked_log_file(tmp_path: Path) -> None:
    target = tmp_path / "target.jsonl"
    target.write_text("", encoding="utf-8")
    log_path = tmp_path / "restore.jsonl"
    os.link(target, log_path)
    result = _run_audit(log_path, "start", "--backup-sha256", "c" * 64)
    assert result.returncode != 0
    assert target.read_text(encoding="utf-8") == ""


@pytest.mark.parametrize("digest", ["", "A" * 64, "g" * 64, "a" * 63])
def test_restore_audit_rejects_invalid_backup_digest(
    tmp_path: Path, digest: str
) -> None:
    result = _run_audit(
        tmp_path / "restore.jsonl", "start", "--backup-sha256", digest
    )
    assert result.returncode != 0


def test_restore_audit_rejects_invalid_stage(tmp_path: Path) -> None:
    result = _run_audit(
        tmp_path / "restore.jsonl",
        "finish",
        "--operation-id",
        "d" * 32,
        "--backup-sha256",
        "e" * 64,
        "--outcome",
        "succeeded",
        "--stage",
        "../unsafe",
        "--exit-code",
        "0",
        "--duration-seconds",
        "1",
    )
    assert result.returncode != 0


def test_restore_script_requires_start_audit_before_database_mutation() -> None:
    script = (
        REPO_ROOT / "deploy" / "docker" / "restore_asset_review_postgres.sh"
    ).read_text(
        encoding="utf-8"
    )
    assert 'OCTOP_RESTORE_AUDIT_LOG' not in script
    assert 'RESTORE_AUDIT_SCRIPT="$REPO_ROOT/deploy/docker/restore_audit.py"' in script
    assert (
        'RESTORE_AUDIT_OPERATION_ID="$(python3 "$RESTORE_AUDIT_SCRIPT" start'
        in script
    )
    assert 'refusing destructive database recovery' in script.lower()
    assert script.index('python3 "$RESTORE_AUDIT_SCRIPT" start') < script.index(
        "dropdb --if-exists"
    )
    assert 'trap finish_restore EXIT' in script
    assert "trap 'exit 130' INT" in script
    assert "trap 'exit 143' TERM" in script
    assert 'python3 "$RESTORE_AUDIT_SCRIPT" finish' in script
    assert 'RESTORE_STAGE="schema_compatibility"' in script
    assert 'RESTORE_STAGE="completed"' in script
    assert 'command -v python3' in script


def test_offline_export_copies_restore_audit_helper() -> None:
    script = (
        REPO_ROOT / "deploy" / "docker" / "export_asset_review_offline.sh"
    ).read_text(
        encoding="utf-8"
    )
    assert (
        "cp deploy/docker/restore_audit.py "
        '"$PACKAGE_DIR/deploy/docker/restore_audit.py"'
        in script
    )
