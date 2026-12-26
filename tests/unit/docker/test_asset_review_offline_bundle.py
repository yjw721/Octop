from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCKER_DIR = REPO_ROOT / "deploy" / "docker"


def test_offline_export_script_has_valid_bash_syntax() -> None:
    script = DOCKER_DIR / "export_asset_review_offline.sh"
    result = subprocess.run(
        ["bash", "-n", str(script)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_offline_export_script_saves_both_images_and_checksums() -> None:
    script = (DOCKER_DIR / "export_asset_review_offline.sh").read_text(encoding="utf-8")
    assert 'docker save -o "$PACKAGE_DIR/images/asset-review-images.tar"' in script
    assert '"$APP_IMAGE_REF" "$POSTGRES_IMAGE_REF"' in script
    assert "sha256sum" in script
    assert "IMAGE-MANIFEST.txt" in script
    assert "Image platform mismatch" in script
    assert 'linux/*)' in script
    assert '"$ARCHIVE_PATH.sha256"' in script
    assert 'gzip -t "$ARCHIVE_PATH"' in script
    assert "docker pull" not in script


def test_offline_compose_defines_shared_postgres_for_all_asset_review_processes() -> None:
    compose = (DOCKER_DIR / "docker-compose.asset-review-offline.yml").read_text(
        encoding="utf-8"
    )
    for service in (
        "  postgres:",
        "  octop:",
        "  asset-review-workflow-worker:",
        "  asset-review-notification-worker:",
    ):
        assert service in compose
    assert "OCTOP_DATABASE_HOST: postgres" in compose
    assert "asset-review-postgres-data:/var/lib/postgresql/data" in compose
    assert "OCTOP_PG_PASSWORD:?" in compose


def test_offline_environment_template_contains_no_real_credentials() -> None:
    env_template = (DOCKER_DIR / "asset-review-offline.env.example").read_text(
        encoding="utf-8"
    )
    assert "REPLACE_WITH_A_LONG_RANDOM_PASSWORD" in env_template
    assert "OCTOP_IMAGE_REF=" in env_template
    assert "OCTOP_POSTGRES_IMAGE_REF=" in env_template
    assert "OCTOP_DATABASE_URL=" in env_template
    assert "approved secret" in env_template
    assert "OPENAI_API_KEY=" not in env_template
    assert "OCTOP_DOCUMENTS_SERVICE=" in env_template
    assert "OCTOP_DOCUMENTS_MOUNT_TARGET=" in env_template
    assert "OCTOP_BACKUP_WRITER_SERVICES=" in env_template
    assert "OCTOP_RESTORE_WRITER_SERVICES=" in env_template
    assert "OCTOP_RESTORE_SAFETY_DIR=" in env_template
    assert "OCTOP_RESTORE_MAX_DOCUMENT_FILES=" in env_template
    assert "OCTOP_RESTORE_MAX_DOCUMENT_BYTES=" in env_template


def test_offline_compose_overlays_resolve_when_compose_is_available(tmp_path: Path) -> None:
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("Docker CLI is not installed")
    version = subprocess.run(
        [docker, "compose", "version"], check=False, capture_output=True, text=True
    )
    if version.returncode != 0:
        pytest.skip("Docker Compose plugin is not installed")

    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            (
                "OCTOP_IMAGE_REF=octop:test",
                "OCTOP_POSTGRES_IMAGE_REF=pgvector/pgvector:pg16",
                "OCTOP_PG_USER=octop",
                "OCTOP_PG_PASSWORD=0123456789abcdef0123456789abcdef",
                "OCTOP_PG_DB=octop",
                "OCTOP_DATABASE_URL=",
                "OCTOP_PORT=8088",
                "OCTOP_DATA=../../data/octop",
            )
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            docker,
            "compose",
            "--env-file",
            str(env_file),
            "-f",
            "deploy/docker/docker-compose.yml",
            "-f",
            "deploy/docker/docker-compose.asset-review-workers.yml",
            "-f",
            "deploy/docker/docker-compose.asset-review-offline.yml",
            "config",
            "-q",
        ],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "script_name",
    [
        "backup_asset_review_postgres.sh",
        "restore_asset_review_postgres.sh",
        "backup_asset_review_bundle.sh",
        "restore_asset_review_bundle.sh",
    ],
)
def test_postgres_maintenance_scripts_have_valid_bash_syntax(script_name: str) -> None:
    script = DOCKER_DIR / script_name
    result = subprocess.run(
        ["bash", "-n", str(script)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_postgres_backup_script_validates_dump_before_publishing() -> None:
    script = (DOCKER_DIR / "backup_asset_review_postgres.sh").read_text(encoding="utf-8")
    assert "pg_dump --format=custom" in script
    assert "pg_restore --list" in script
    assert 'mktemp "$OUTPUT_DIR/.$BACKUP_NAME.tmp.XXXXXXXX"' in script
    assert 'chmod 600 "$TMP_PATH"' in script
    assert 'ln "$TMP_PATH" "$BACKUP_PATH"' in script
    assert '(cd "$OUTPUT_DIR" && sha256sum "$BACKUP_NAME")' in script
    assert 'ln "$CHECKSUM_TMP_PATH" "$BACKUP_PATH.sha256"' in script
    assert "Refusing to overwrite existing backup" in script
    assert "read_env_setting OCTOP_PG_DB" in script
    assert 'LOCK_DIR="$LOCK_ROOT/octop-restore-$LOCK_KEY.lock"' in script
    assert 'mkdir "$LOCK_DIR"' in script


def test_postgres_restore_requires_explicit_confirmation_and_checks_archive_first() -> None:
    script = (DOCKER_DIR / "restore_asset_review_postgres.sh").read_text(encoding="utf-8")
    assert 'OCTOP_RESTORE_ALLOW_DESTRUCTIVE:-' in script
    assert 'OCTOP_RESTORE_CONFIRM_DB:-' in script
    assert "read_env_setting OCTOP_PG_DB" in script
    assert 'CHECKSUM_PATH="$BACKUP_PATH.sha256"' in script
    assert 'EXPECTED_NAME="${CHECKSUM_LINE:66}"' in script
    assert '[ "$EXPECTED_NAME" = "$BACKUP_NAME" ]' in script
    assert 'ACTUAL_DIGEST="$(sha256sum "$BACKUP_PATH")"' in script
    assert 'LOCK_DIR="$LOCK_ROOT/octop-restore-${LOCK_KEY}.lock"' in script
    assert 'mkdir "$LOCK_DIR"' in script
    assert 'OCTOP_RESTORE_WRITER_SERVICES:-octop asset-review-workflow-worker asset-review-notification-worker' in script
    assert 'COMPOSE_SERVICES="$(compose config --services)"' in script
    assert 'must name at least one application writer service' in script
    assert 'compose ps --services --filter status=running' in script
    assert 'Refusing restore while application service' in script
    assert script.index('compose ps --services --filter status=running') < script.index("pg_restore --list")
    assert "pg_restore --list" in script
    assert script.index("pg_restore --list") < script.index("dropdb --if-exists")
    assert "dropdb --if-exists --force" in script
    assert "pg_restore --exit-on-error" in script
    assert "database-migrate --require-up-to-date --json" in script
    assert "Keep Web and all Worker services stopped" in script
    assert script.index("pg_restore --exit-on-error") < script.index(
        "database-migrate --require-up-to-date --json"
    )


def test_offline_export_includes_database_backup_and_restore_utilities() -> None:
    script = (DOCKER_DIR / "export_asset_review_offline.sh").read_text(encoding="utf-8")
    assert 'backup_asset_review_postgres.sh "$PACKAGE_DIR/deploy/docker/backup_asset_review_postgres.sh"' in script
    assert 'restore_asset_review_postgres.sh "$PACKAGE_DIR/deploy/docker/restore_asset_review_postgres.sh"' in script
    assert 'backup_asset_review_bundle.sh "$PACKAGE_DIR/deploy/docker/backup_asset_review_bundle.sh"' in script



def test_coordinated_backup_requires_stopped_writers_and_resolves_document_volume() -> None:
    script = (DOCKER_DIR / "backup_asset_review_bundle.sh").read_text(encoding="utf-8")
    assert "OCTOP_BACKUP_WRITER_SERVICES" in script
    assert "read_env_setting() {" in script
    assert "Never source the file as shell code" in script
    assert "read_env_setting OCTOP_PG_USER" in script
    assert "read_env_setting OCTOP_PG_DB" in script
    assert "read_env_setting OCTOP_DOCUMENTS_MOUNT_TARGET" in script
    assert 'compose ps --services --filter status=running' in script
    assert 'Refusing coordinated backup while writer' in script
    assert 'compose config --format json' in script
    assert 'OCTOP_DOCUMENTS_MOUNT_TARGET' in script
    assert 'Expected exactly one document mount' in script
    assert 'mount.get("type") != "volume"' in script
    assert 'docker volume ls' in script
    assert 'docker run --rm --network none' in script
    assert 'tar -czf - -C /source .' in script


def test_coordinated_backup_manifest_binds_database_and_documents_to_one_batch() -> None:
    script = (DOCKER_DIR / "backup_asset_review_bundle.sh").read_text(encoding="utf-8")
    for field in (
        '"manifest_version": 1',
        '"batch_id": batch_id',
        '"database":',
        '"documents":',
        '"schema_current_version"',
        '"schema_latest_version"',
        '"application_image"',
        '"postgres_image"',
        '"sha256"',
        '"size_bytes"',
    ):
        assert field in script
    assert "database-migrate --json" in script
    assert 'if status["dialect"] != "postgresql" or not status["up_to_date"]:' in script
    assert 'ln "$MANIFEST_PATH" "$BATCH_DIR/manifest.json"' in script
    assert 'ln "$STAGE_DIR/manifest.json.sha256" "$BATCH_DIR/manifest.json.sha256"' in script
    assert script.index('ln "$MANIFEST_PATH" "$BATCH_DIR/manifest.json"') < script.index(
        'ln "$STAGE_DIR/manifest.json.sha256" "$BATCH_DIR/manifest.json.sha256"'
    )
    assert 'Refusing to overwrite existing backup batch' in script


def test_offline_export_includes_coordinated_backup_operator() -> None:
    script = (DOCKER_DIR / "export_asset_review_offline.sh").read_text(encoding="utf-8")
    assert (
        'cp deploy/docker/backup_asset_review_bundle.sh '
        '"$PACKAGE_DIR/deploy/docker/backup_asset_review_bundle.sh"'
    ) in script


def test_coordinated_backup_serializes_with_restore_and_refuses_existing_batch() -> None:
    script = (DOCKER_DIR / "backup_asset_review_bundle.sh").read_text(encoding="utf-8")
    restore = (DOCKER_DIR / "restore_asset_review_postgres.sh").read_text(encoding="utf-8")
    lock_expression = 'LOCK_DIR="$LOCK_ROOT/octop-restore-$LOCK_KEY.lock"'
    assert lock_expression in script
    assert 'LOCK_DIR="$LOCK_ROOT/octop-restore-${LOCK_KEY}.lock"' in restore
    assert 'mkdir "$LOCK_DIR"' in script
    assert '[ ! -e "$BATCH_DIR" ] && [ ! -L "$BATCH_DIR" ]' in script
    assert 'umask 077' in script



def test_offline_export_includes_coordinated_restore_operator_and_verifier() -> None:
    script = (DOCKER_DIR / "export_asset_review_offline.sh").read_text(encoding="utf-8")
    assert (
        'cp deploy/docker/restore_asset_review_bundle.sh '
        '"$PACKAGE_DIR/deploy/docker/restore_asset_review_bundle.sh"'
    ) in script
    assert (
        'cp deploy/docker/restore_asset_review_bundle.py '
        '"$PACKAGE_DIR/deploy/docker/restore_asset_review_bundle.py"'
    ) in script


def test_coordinated_restore_requires_batch_and_database_confirmations() -> None:
    script = (DOCKER_DIR / "restore_asset_review_bundle.sh").read_text(encoding="utf-8")
    assert 'OCTOP_RESTORE_CONFIRM_BATCH_ID' in script
    assert 'OCTOP_RESTORE_CONFIRM_DB' in script
    assert 'OCTOP_RESTORE_ALLOW_DESTRUCTIVE' in script
    assert 'restore_asset_review_bundle.py" verify' in script
    assert 'OCTOP_RESTORE_MAX_DOCUMENT_FILES' not in script
    assert 'database-before.dump' in script
    assert 'documents-before.tar.gz' in script
    assert 'manifest_sha256' in script
    assert 'database-migrate --require-up-to-date --json' in script
    assert 'not an atomic transaction' in script



def test_coordinated_restore_preflights_archive_before_safety_snapshot_and_mutation() -> None:
    script = (DOCKER_DIR / "restore_asset_review_bundle.sh").read_text(encoding="utf-8")
    assert 'compose exec -T postgres pg_restore --list < "$DATABASE_PATH"' in script
    assert script.index('pg_restore --list < "$DATABASE_PATH"') < script.index(
        'pg_dump --format=custom --no-owner --no-acl'
    )
    assert script.index('pg_restore --list < "$DATABASE_PATH"') < script.index(
        'dropdb --if-exists --force'
    )


def test_coordinated_restore_inherits_exported_backup_writer_configuration() -> None:
    script = (DOCKER_DIR / "restore_asset_review_bundle.sh").read_text(encoding="utf-8")
    assert "OCTOP_RESTORE_WRITER_SERVICES:-${OCTOP_BACKUP_WRITER_SERVICES:-$(read_env_setting OCTOP_BACKUP_WRITER_SERVICES)}" in script


def test_coordinated_restore_seals_and_revalidates_reusable_safety_bundle_before_drop() -> None:
    script = (DOCKER_DIR / "restore_asset_review_bundle.sh").read_text(encoding="utf-8")
    assert 'database.dump"' in script
    assert 'documents.tar.gz"' in script
    assert "seal-snapshot" in script
    assert '--expected-batch-id "$(basename "$SAFETY_DIR")"' in script
    safety_verify_index = script.index(
        '--expected-batch-id "$(basename "$SAFETY_DIR")"', script.index("seal-snapshot")
    )
    assert script.index("seal-snapshot") < safety_verify_index
    assert safety_verify_index < script.index('dropdb --if-exists --force')
    assert "database-before.dump" not in script
    assert "documents-before.tar.gz" not in script


def test_coordinated_restore_audit_records_both_bundle_digests() -> None:
    script = (DOCKER_DIR / "restore_asset_review_bundle.sh").read_text(encoding="utf-8")
    assert 'SAFETY_MANIFEST_SHA256=' in script
    assert '--safety-sha256 "$SAFETY_MANIFEST_SHA256"' in script
    assert (
        'start --backup-sha256 "$MANIFEST_SHA256" '
        '--safety-sha256 "$SAFETY_MANIFEST_SHA256"'
    ) in script
    assert '--safety-sha256 "$SAFETY_MANIFEST_SHA256"' in script[
        script.index('finish \\') : script.index('fi\n    [ -z "$WORK_DIR" ]')
    ]
