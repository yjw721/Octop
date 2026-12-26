#!/usr/bin/env bash
# Build a self-contained, checksummed Docker image bundle for offline delivery.
#
# Usage:
#   OCTOP_IMAGE_REF=octop:asset-review \
#   OCTOP_POSTGRES_IMAGE_REF=pgvector/pgvector:pg16 \
#   bash deploy/docker/export_asset_review_offline.sh
#
# Both images must already exist in the local Docker image store. This script
# never pulls images and never embeds deployment credentials in the archive.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

APP_IMAGE_REF="${OCTOP_IMAGE_REF:-octop:asset-review}"
POSTGRES_IMAGE_REF="${OCTOP_POSTGRES_IMAGE_REF:-pgvector/pgvector:pg16}"
OUTPUT_DIR="${OCTOP_OFFLINE_OUTPUT_DIR:-$REPO_ROOT/dist/offline}"
PACKAGE_NAME="${OCTOP_OFFLINE_PACKAGE_NAME:-asset-review-offline-$(date -u +%Y%m%dT%H%M%SZ)}"

case "$PACKAGE_NAME" in
    ""|.*|*[!A-Za-z0-9._-]*)
        echo "Invalid package name: $PACKAGE_NAME" >&2
        exit 2
        ;;
esac

if ! command -v docker >/dev/null 2>&1; then
    echo "Docker CLI is required to export offline images." >&2
    exit 1
fi
if ! command -v sha256sum >/dev/null 2>&1; then
    echo "sha256sum is required to create the integrity manifest." >&2
    exit 1
fi
if ! command -v tar >/dev/null 2>&1; then
    echo "tar is required to assemble the offline archive." >&2
    exit 1
fi

for image_ref in "$APP_IMAGE_REF" "$POSTGRES_IMAGE_REF"; do
    if ! docker image inspect "$image_ref" >/dev/null 2>&1; then
        echo "Required image is not present locally: $image_ref" >&2
        echo "Build or import it first; this export script intentionally does not pull." >&2
        exit 1
    fi
done

APP_IMAGE_INFO="$(docker image inspect --format '{{.Os}}/{{.Architecture}} {{.Id}} {{.Created}}' "$APP_IMAGE_REF")"
POSTGRES_IMAGE_INFO="$(docker image inspect --format '{{.Os}}/{{.Architecture}} {{.Id}} {{.Created}}' "$POSTGRES_IMAGE_REF")"
APP_PLATFORM="${APP_IMAGE_INFO%% *}"
POSTGRES_PLATFORM="${POSTGRES_IMAGE_INFO%% *}"
if [ "$APP_PLATFORM" != "$POSTGRES_PLATFORM" ]; then
    echo "Image platform mismatch: application=$APP_PLATFORM database=$POSTGRES_PLATFORM" >&2
    echo "Build or import both images for the same target architecture." >&2
    exit 1
fi
case "$APP_PLATFORM" in
    linux/*) ;;
    *)
        echo "Unsupported offline image platform: $APP_PLATFORM (expected linux/*)." >&2
        exit 1
        ;;
esac

mkdir -p "$OUTPUT_DIR"
OUTPUT_DIR="$(cd "$OUTPUT_DIR" && pwd)"
ARCHIVE_PATH="$OUTPUT_DIR/$PACKAGE_NAME.tar.gz"
if [ -e "$ARCHIVE_PATH" ] || [ -e "$ARCHIVE_PATH.sha256" ]; then
    echo "Refusing to overwrite existing archive: $ARCHIVE_PATH" >&2
    exit 1
fi

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/octop-offline.XXXXXX")"
PACKAGE_DIR="$TMP_ROOT/$PACKAGE_NAME"
cleanup() {
    rm -rf "$TMP_ROOT"
}
trap cleanup EXIT

mkdir -p "$PACKAGE_DIR/images" "$PACKAGE_DIR/deploy/docker/postgres" "$PACKAGE_DIR/docs"
echo "Exporting application and database images..."
docker save -o "$PACKAGE_DIR/images/asset-review-images.tar" "$APP_IMAGE_REF" "$POSTGRES_IMAGE_REF"

cp deploy/docker/docker-compose.yml "$PACKAGE_DIR/deploy/docker/docker-compose.yml"
cp deploy/docker/docker-compose.asset-review-workers.yml "$PACKAGE_DIR/deploy/docker/docker-compose.asset-review-workers.yml"
cp deploy/docker/docker-compose.asset-review-offline.yml "$PACKAGE_DIR/deploy/docker/docker-compose.asset-review-offline.yml"
cp deploy/docker/postgres/init-vector.sql "$PACKAGE_DIR/deploy/docker/postgres/init-vector.sql"
cp deploy/docker/backup_asset_review_postgres.sh "$PACKAGE_DIR/deploy/docker/backup_asset_review_postgres.sh"
cp deploy/docker/backup_asset_review_bundle.sh "$PACKAGE_DIR/deploy/docker/backup_asset_review_bundle.sh"
cp deploy/docker/restore_asset_review_postgres.sh "$PACKAGE_DIR/deploy/docker/restore_asset_review_postgres.sh"
cp deploy/docker/restore_asset_review_bundle.sh "$PACKAGE_DIR/deploy/docker/restore_asset_review_bundle.sh"
cp deploy/docker/restore_asset_review_bundle.py "$PACKAGE_DIR/deploy/docker/restore_asset_review_bundle.py"
cp deploy/docker/restore_audit.py "$PACKAGE_DIR/deploy/docker/restore_audit.py"
cp docs/asset-review-worker-deployment.md "$PACKAGE_DIR/docs/asset-review-worker-deployment.md"
cp deploy/docker/asset-review-offline.env.example "$PACKAGE_DIR/.env.example"

# Match Compose image references to the exact local tags included in docker save.
sed -i.bak "s|^OCTOP_IMAGE_REF=.*|OCTOP_IMAGE_REF=$APP_IMAGE_REF|" "$PACKAGE_DIR/.env.example"
sed -i.bak "s|^OCTOP_POSTGRES_IMAGE_REF=.*|OCTOP_POSTGRES_IMAGE_REF=$POSTGRES_IMAGE_REF|" "$PACKAGE_DIR/.env.example"
rm -f "$PACKAGE_DIR/.env.example.bak"

cat > "$PACKAGE_DIR/INSTALL.md" <<'INSTALL_EOF'
# Asset Review offline installation

## 1. Verify the transferred archive and package

Before extraction, run from the directory containing the archive and its sidecar:

```bash
ARCHIVE="$(find . -maxdepth 1 -type f -name 'asset-review-offline-*.tar.gz' -print -quit)"
test -n "$ARCHIVE"
sha256sum -c "${ARCHIVE}.sha256"
tar -xzf "$ARCHIVE"
PACKAGE_DIR="${ARCHIVE%.tar.gz}"
cd "$PACKAGE_DIR"
```

Then verify the extracted package and load its images:

```bash
sha256sum -c SHA256SUMS
docker load -i images/asset-review-images.tar
```

## 2. Configure deployment

```bash
cp .env.example .env
```

Edit .env before starting:
- Generate OCTOP_PG_PASSWORD with a command such as `openssl rand -hex 32` and keep it private.
- Confirm the application and PostgreSQL image references match the imported tags.
- Set the web port and persistent host data path as required.
- Inject model/provider secrets through the organization's approved secret mechanism.
- Restrict .env permissions (for example, chmod 600 .env).

Do not commit or distribute a populated .env file.

## 3. Validate and start the platform

First validate the merged Compose configuration:

```bash
docker compose --project-name asset-review --env-file .env \
  -f deploy/docker/docker-compose.yml \
  -f deploy/docker/docker-compose.asset-review-workers.yml \
  -f deploy/docker/docker-compose.asset-review-offline.yml \
  config -q
```

Then run from this package directory:

```bash
docker compose --project-name asset-review --env-file .env \
  -f deploy/docker/docker-compose.yml \
  -f deploy/docker/docker-compose.asset-review-workers.yml \
  -f deploy/docker/docker-compose.asset-review-offline.yml \
  up -d
```

The default stack starts Web/API, PostgreSQL and the report workflow worker. Keep the project name `asset-review` unchanged across upgrades so named volumes remain attached to the same deployment. The default host data directory is `/opt/asset-review/data/octop`; set `OCTOP_DATA` to another stable absolute path if required.
Notification delivery remains disabled until a production Provider adapter is
registered and configured.

## 4. Verify runtime

```bash
docker compose --project-name asset-review --env-file .env \
  -f deploy/docker/docker-compose.yml \
  -f deploy/docker/docker-compose.asset-review-workers.yml \
  -f deploy/docker/docker-compose.asset-review-offline.yml \
  ps
```

Review container logs and application health before accepting business traffic.
For a coordinated PostgreSQL + report-document snapshot, stop all Web/Worker
writers and run `deploy/docker/backup_asset_review_bundle.sh`. For a restore,
keep all writers stopped and use the batch restore operator described in the
deployment guide. It requires explicit database and batch-ID confirmations,
validates all checksums and safely extracts regular files only.

## Important deployment constraints

- Use a Docker Engine and Compose plugin version compatible with Compose merge
  tag !reset (the worker overlay removes inherited HTTP ports).
- The archive is platform-specific: use images built for the target server
  architecture. Check IMAGE-MANIFEST.txt before transfer.
- This package contains images and deployment assets, not production secrets,
  customer data, model weights, or a notification Provider implementation.
- The PostgreSQL vector extension is initialized for a new database volume.
  Existing database volumes are not modified by initdb scripts.
- Perform database backup and a tested restore before applying application
  upgrades or migrations.
- The database-only and coordinated restore operators require Python 3 on the host and write their protected
  audit trail to `$OCTOP_RESTORE_AUDIT_LOG` or the configured OCTOP home log
  directory; provision and retain that log according to local policy.
INSTALL_EOF

cat > "$PACKAGE_DIR/IMAGE-MANIFEST.txt" <<MANIFEST_EOF
Asset Review offline image manifest
Generated UTC: $(date -u +%Y-%m-%dT%H:%M:%SZ)
Application image: $APP_IMAGE_REF
Application image inspect: $APP_IMAGE_INFO
PostgreSQL image: $POSTGRES_IMAGE_REF
PostgreSQL image inspect: $POSTGRES_IMAGE_INFO
Repository: yjw721/Octop
Branch: asset-review/v1.0.3
Source revision: $(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo unavailable)
MANIFEST_EOF

(
    cd "$PACKAGE_DIR"
    find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
)

echo "Creating archive..."
tar -czf "$ARCHIVE_PATH" -C "$TMP_ROOT" "$PACKAGE_NAME"
gzip -t "$ARCHIVE_PATH"
tar -tzf "$ARCHIVE_PATH" >/dev/null
(cd "$OUTPUT_DIR" && sha256sum "$(basename "$ARCHIVE_PATH")" > "$(basename "$ARCHIVE_PATH").sha256")

echo "Offline package created:"
echo "  $ARCHIVE_PATH"
echo "  $ARCHIVE_PATH.sha256"
echo "Package contents:"
tar -tzf "$ARCHIVE_PATH" | sed -n '1,40p'
