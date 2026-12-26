from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
AUDIT = REPO_ROOT / "deploy" / "docker" / "restore_audit.py"
SOURCE_DIGEST = "a" * 64
SAFETY_DIGEST = "b" * 64


def _audit_env(tmp_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["OCTOP_RESTORE_AUDIT_LOG"] = str(tmp_path / "audit" / "restores.jsonl")
    return env


def test_restore_audit_correlates_source_and_safety_bundle_digests(tmp_path: Path) -> None:
    env = _audit_env(tmp_path)
    started = subprocess.run(
        [
            sys.executable,
            str(AUDIT),
            "start",
            "--backup-sha256",
            SOURCE_DIGEST,
            "--safety-sha256",
            SAFETY_DIGEST,
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert started.returncode == 0, started.stderr
    operation_id = started.stdout.strip()

    finished = subprocess.run(
        [
            sys.executable,
            str(AUDIT),
            "finish",
            "--operation-id",
            operation_id,
            "--backup-sha256",
            SOURCE_DIGEST,
            "--safety-sha256",
            SAFETY_DIGEST,
            "--outcome",
            "succeeded",
            "--stage",
            "completed",
            "--exit-code",
            "0",
            "--duration-seconds",
            "12",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert finished.returncode == 0, finished.stderr

    audit_path = Path(env["OCTOP_RESTORE_AUDIT_LOG"])
    events = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
    assert len(events) == 2
    assert {event["operation_id"] for event in events} == {operation_id}
    assert all(event["backup_sha256"] == SOURCE_DIGEST for event in events)
    assert all(event["safety_snapshot_sha256"] == SAFETY_DIGEST for event in events)


def test_restore_audit_keeps_database_only_calls_compatible(tmp_path: Path) -> None:
    env = _audit_env(tmp_path)
    started = subprocess.run(
        [sys.executable, str(AUDIT), "start", "--backup-sha256", SOURCE_DIGEST],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert started.returncode == 0, started.stderr
    event = json.loads(
        Path(env["OCTOP_RESTORE_AUDIT_LOG"]).read_text(encoding="utf-8").splitlines()[0]
    )
    assert event["backup_sha256"] == SOURCE_DIGEST
    assert "safety_snapshot_sha256" not in event


def test_restore_audit_rejects_invalid_safety_snapshot_digest(tmp_path: Path) -> None:
    env = _audit_env(tmp_path)
    result = subprocess.run(
        [
            sys.executable,
            str(AUDIT),
            "start",
            "--backup-sha256",
            SOURCE_DIGEST,
            "--safety-sha256",
            "not-a-digest",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode != 0
    assert "safety snapshot SHA-256" in result.stderr
    assert not Path(env["OCTOP_RESTORE_AUDIT_LOG"]).exists()


def test_restore_audit_helper_compiles_as_python() -> None:
    compile(AUDIT.read_text(encoding="utf-8"), str(AUDIT), "exec")
