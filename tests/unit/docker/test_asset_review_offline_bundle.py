from __future__ import annotations

import subprocess
from pathlib import Path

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
    assert "OPENAI_API_KEY=" in env_template
