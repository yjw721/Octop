#!/usr/bin/env bash
# Create one coordinated PostgreSQL + Asset Review document-volume backup batch.
set -euo pipefail
umask 077

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${OCTOP_COMPOSE_ENV_FILE:-$REPO_ROOT/.env}"
OUTPUT_DIR="${OCTOP_BACKUP_DIR:-$REPO_ROOT/dist/backups}"
PROJECT_NAME="${OCTOP_COMPOSE_PROJECT:-asset-review}"
PG_USER="${OCTOP_PG_USER:-}"
PG_DB="${OCTOP_PG_DB:-}"
DOCUMENTS_SERVICE="${OCTOP_DOCUMENTS_SERVICE:-}"
DOCUMENTS_TARGET="${OCTOP_DOCUMENTS_MOUNT_TARGET:-}"
WRITER_SERVICES_CONFIG="${OCTOP_BACKUP_WRITER_SERVICES:-}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BATCH_ID=""

for command_name in docker sha256sum python3 tar; do
    command -v "$command_name" >/dev/null 2>&1 || {
        echo "Required command not found: $command_name" >&2
        exit 1
    }
done
[ -f "$ENV_FILE" ] || { echo "Compose env file not found: $ENV_FILE" >&2; exit 1; }
if [ -n "${OCTOP_BACKUP_BATCH_ID:-}" ]; then
    BATCH_ID="$OCTOP_BACKUP_BATCH_ID"
else
    BATCH_ID="asset-review-$TIMESTAMP-$(python3 -c 'import secrets; print(secrets.token_hex(6))')"
fi

# Read only the operator-owned, non-secret backup settings from the Compose
# env file. Never source the file as shell code.
read_env_setting() {
    python3 - "$ENV_FILE" "$1" <<'PY'
import sys

path, wanted = sys.argv[1:]
with open(path, encoding="utf-8") as stream:
    for raw_line in stream:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, value = line.partition("=")
        if not separator or key.strip() != wanted:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        print(value)
        break
PY
}
PG_USER="${PG_USER:-$(read_env_setting OCTOP_PG_USER)}"
PG_DB="${PG_DB:-$(read_env_setting OCTOP_PG_DB)}"
DOCUMENTS_SERVICE="${DOCUMENTS_SERVICE:-$(read_env_setting OCTOP_DOCUMENTS_SERVICE)}"
DOCUMENTS_TARGET="${DOCUMENTS_TARGET:-$(read_env_setting OCTOP_DOCUMENTS_MOUNT_TARGET)}"
WRITER_SERVICES_CONFIG="${WRITER_SERVICES_CONFIG:-$(read_env_setting OCTOP_BACKUP_WRITER_SERVICES)}"
PG_USER="${PG_USER:-octop}"
PG_DB="${PG_DB:-octop}"
DOCUMENTS_SERVICE="${DOCUMENTS_SERVICE:-octop}"
DOCUMENTS_TARGET="${DOCUMENTS_TARGET:-/data/asset-review-documents}"
if [ -z "$WRITER_SERVICES_CONFIG" ]; then
    WRITER_SERVICES_CONFIG="octop asset-review-workflow-worker"
    WRITER_SERVICES_CONFIG="$WRITER_SERVICES_CONFIG asset-review-notification-worker"
fi
case "$BATCH_ID" in
    ""|.*|*[!A-Za-z0-9._-]*) echo "Invalid backup batch ID." >&2; exit 2 ;;
esac
[ -n "$DOCUMENTS_SERVICE" ] && [ -n "$DOCUMENTS_TARGET" ] || {
    echo "Document service and mount target must be configured." >&2
    exit 2
}
mkdir -p "$OUTPUT_DIR"
OUTPUT_DIR="$(cd "$OUTPUT_DIR" && pwd)"
BATCH_DIR="$OUTPUT_DIR/$BATCH_ID"
[ ! -e "$BATCH_DIR" ] && [ ! -L "$BATCH_DIR" ] || {
    echo "Refusing to overwrite existing backup batch: $BATCH_DIR" >&2
    exit 1
}
STAGE_DIR=""
BATCH_DIR_CREATED=false
COMPLETE=false
LOCK_ROOT="${TMPDIR:-/tmp}"
LOCK_KEY="$(printf %s "$PROJECT_NAME-$PG_DB" | sha256sum)"
LOCK_KEY="${LOCK_KEY:0:24}"
LOCK_DIR="$LOCK_ROOT/octop-restore-$LOCK_KEY.lock"
mkdir "$LOCK_DIR" 2>/dev/null || {
    echo "A database backup or restore may already be running (lock: $LOCK_DIR)." >&2
    exit 1
}
cleanup() {
    if [ -n "$STAGE_DIR" ]; then rm -rf "$STAGE_DIR"; fi
    if [ "$BATCH_DIR_CREATED" = true ] && [ "$COMPLETE" != true ]; then
        rm -rf "$BATCH_DIR"
    fi
    rmdir "$LOCK_DIR" 2>/dev/null || true
}
trap cleanup EXIT
STAGE_DIR="$(mktemp -d "$OUTPUT_DIR/.$BATCH_ID.staging.XXXXXXXX")"
chmod 700 "$STAGE_DIR"

compose() {
    docker compose --project-name "$PROJECT_NAME" --env-file "$ENV_FILE" \
        -f "$REPO_ROOT/deploy/docker/docker-compose.yml" \
        -f "$REPO_ROOT/deploy/docker/docker-compose.asset-review-workers.yml" \
        -f "$REPO_ROOT/deploy/docker/docker-compose.asset-review-offline.yml" "$@"
}

# Refuse to snapshot a moving database/filesystem pair. This is a point-in-time
# preflight; the operator must keep the deployment in maintenance mode.
COMPOSE_CONFIG="$STAGE_DIR/compose-config.json"
compose config --format json > "$COMPOSE_CONFIG"
COMPOSE_SERVICES="$(compose config --services)"
read -r -a WRITER_SERVICES <<< "$WRITER_SERVICES_CONFIG"
[ "${#WRITER_SERVICES[@]}" -gt 0 ] || {
    echo "OCTOP_BACKUP_WRITER_SERVICES must name at least one writer service." >&2
    exit 1
}
for writer_service in "${WRITER_SERVICES[@]}"; do
    service_configured=false
    for configured_service in $COMPOSE_SERVICES; do
        if [ "$configured_service" = "$writer_service" ]; then
            service_configured=true
            break
        fi
    done
    [ "$service_configured" = true ] || {
        echo "Configured backup writer service '$writer_service' is absent from Compose." >&2
        exit 1
    }
done
RUNNING_SERVICES="$(compose ps --services --filter status=running)"
for writer_service in "${WRITER_SERVICES[@]}"; do
    for running_service in $RUNNING_SERVICES; do
        if [ "$running_service" = "$writer_service" ]; then
            echo "Refusing coordinated backup while writer '$writer_service' is running." >&2
            echo "Stop all configured Web/Worker services and retry during" >&2
            echo "a maintenance window." >&2
            exit 1
        fi
    done
done

# Resolve the document mount from the effective Compose model, never from a
# guessed volume name. Only named Docker volumes are supported by this bundle.
MOUNT_JSON="$STAGE_DIR/document-mount.json"
python3 - "$COMPOSE_CONFIG" "$DOCUMENTS_SERVICE" "$DOCUMENTS_TARGET" > "$MOUNT_JSON" <<'PY'
import json
import sys

config_path, service_name, target = sys.argv[1:]
with open(config_path, encoding="utf-8") as stream:
    config = json.load(stream)
service = config.get("services", {}).get(service_name)
if not isinstance(service, dict):
    raise SystemExit(f"Document storage service is not configured: {service_name}")
matches = [
    mount for mount in service.get("volumes", [])
    if mount.get("target") == target
]
if len(matches) != 1:
    raise SystemExit(
        f"Expected exactly one document mount at {target!r} on {service_name!r}; "
        f"found {len(matches)}"
    )
mount = matches[0]
if mount.get("type") != "volume" or not mount.get("source"):
    raise SystemExit("Coordinated backup requires a named Docker volume for document storage")
print(json.dumps({
    "volume_alias": mount["source"],
    "target": mount["target"],
    "read_only": bool(mount.get("read_only", False)),
}, sort_keys=True))
PY
mapfile -t MOUNT_VALUES < <(python3 - "$MOUNT_JSON" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    mount = json.load(stream)
print(mount["volume_alias"])
print(str(mount["read_only"]).lower())
PY
)
VOLUME_ALIAS="${MOUNT_VALUES[0]}"
MOUNT_READ_ONLY="${MOUNT_VALUES[1]}"
[ "$MOUNT_READ_ONLY" != true ] || {
    echo "Document storage mount is read-only; refusing to treat it as" >&2
    echo "the active document store." >&2
    exit 1
}
VOLUME_NAMES="$(docker volume ls \
    --filter "label=com.docker.compose.project=$PROJECT_NAME" \
    --filter "label=com.docker.compose.volume=$VOLUME_ALIAS" \
    --format '{{.Name}}')"
VOLUME_COUNT="$(printf '%s\n' "$VOLUME_NAMES" | awk 'NF { count++ } END { print count+0 }')"
[ "$VOLUME_COUNT" -eq 1 ] || {
    echo "Expected one Compose volume for alias '$VOLUME_ALIAS'; found $VOLUME_COUNT." >&2
    exit 1
}
DOCUMENTS_VOLUME="$VOLUME_NAMES"

# Obtain the actual image references from the resolved Compose configuration.
APP_IMAGE_REF="$(python3 - "$COMPOSE_CONFIG" <<'PY'
import json, sys
print(json.load(open(sys.argv[1], encoding="utf-8"))["services"]["octop"]["image"])
PY
)"
POSTGRES_IMAGE_REF="$(python3 - "$COMPOSE_CONFIG" <<'PY'
import json, sys
print(json.load(open(sys.argv[1], encoding="utf-8"))["services"]["postgres"]["image"])
PY
)"
APP_IMAGE_ID="$(docker image inspect --format '{{.Id}}' "$APP_IMAGE_REF")"
POSTGRES_IMAGE_ID="$(docker image inspect --format '{{.Id}}' "$POSTGRES_IMAGE_REF")"
docker run --rm --network none --entrypoint tar "$POSTGRES_IMAGE_REF" --version >/dev/null

# Capture the exact schema watermark from the same deployed application image.
SCHEMA_STATUS_PATH="$STAGE_DIR/schema-status.json"
compose run --rm --no-deps --entrypoint octop octop database-migrate --json > "$SCHEMA_STATUS_PATH"
python3 - "$SCHEMA_STATUS_PATH" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as stream:
    status = json.load(stream)
required = ("dialect", "current_version", "latest_version", "up_to_date")
if any(key not in status for key in required):
    raise SystemExit("Database schema status is missing required version fields")
if status["dialect"] != "postgresql" or not status["up_to_date"]:
    raise SystemExit("Coordinated backup requires an up-to-date PostgreSQL schema")
PY

DATABASE_FILE="database.dump"
DOCUMENTS_FILE="documents.tar.gz"
DATABASE_PATH="$STAGE_DIR/$DATABASE_FILE"
DOCUMENTS_PATH="$STAGE_DIR/$DOCUMENTS_FILE"
echo "Creating PostgreSQL backup component..."
compose exec -T postgres pg_dump --format=custom --no-owner --no-acl \
    --username="$PG_USER" --dbname="$PG_DB" > "$DATABASE_PATH"
[ -s "$DATABASE_PATH" ] || { echo "Database dump is empty." >&2; exit 1; }
compose exec -T postgres pg_restore --list < "$DATABASE_PATH" >/dev/null
chmod 600 "$DATABASE_PATH"

echo "Creating document-volume backup component..."
docker run --rm --network none \
    --volume "$DOCUMENTS_VOLUME:/source:ro" \
    --entrypoint tar "$POSTGRES_IMAGE_REF" \
    -czf - -C /source . > "$DOCUMENTS_PATH"
[ -s "$DOCUMENTS_PATH" ] || { echo "Document-volume archive is empty." >&2; exit 1; }
tar -tzf "$DOCUMENTS_PATH" >/dev/null
chmod 600 "$DOCUMENTS_PATH"

DATABASE_SHA256="$(sha256sum "$DATABASE_PATH" | awk '{print $1}')"
DOCUMENTS_SHA256="$(sha256sum "$DOCUMENTS_PATH" | awk '{print $1}')"
DATABASE_SIZE="$(wc -c < "$DATABASE_PATH" | tr -d ' ')"
DOCUMENTS_SIZE="$(wc -c < "$DOCUMENTS_PATH" | tr -d ' ')"
MANIFEST_PATH="$STAGE_DIR/manifest.json"
python3 - "$MANIFEST_PATH" "$BATCH_ID" "$DATABASE_FILE" "$DATABASE_SHA256" "$DATABASE_SIZE" \
    "$DOCUMENTS_FILE" "$DOCUMENTS_SHA256" "$DOCUMENTS_SIZE" "$VOLUME_ALIAS" \
    "$DOCUMENTS_TARGET" "$APP_IMAGE_REF" "$APP_IMAGE_ID" "$POSTGRES_IMAGE_REF" \
    "$POSTGRES_IMAGE_ID" "$SCHEMA_STATUS_PATH" <<'PY'
import datetime as dt
import json
import sys

(
    output, batch_id, database_file, database_sha256, database_size,
    documents_file, documents_sha256, documents_size, volume_alias,
    documents_target, app_image_ref, app_image_id, postgres_image_ref,
    postgres_image_id, schema_path,
) = sys.argv[1:]
with open(schema_path, encoding="utf-8") as stream:
    schema = json.load(stream)
manifest = {
    "manifest_version": 1,
    "batch_id": batch_id,
    "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    "database": {
        "file": database_file,
        "sha256": database_sha256,
        "size_bytes": int(database_size),
        "dialect": schema["dialect"],
        "schema_current_version": schema["current_version"],
        "schema_latest_version": schema["latest_version"],
    },
    "documents": {
        "file": documents_file,
        "sha256": documents_sha256,
        "size_bytes": int(documents_size),
        "volume_alias": volume_alias,
        "mount_target": documents_target,
    },
    "application_image": {"reference": app_image_ref, "image_id": app_image_id},
    "postgres_image": {"reference": postgres_image_ref, "image_id": postgres_image_id},
}
with open(output, "x", encoding="utf-8") as stream:
    json.dump(manifest, stream, ensure_ascii=False, sort_keys=True, indent=2)
    stream.write("\n")
PY
chmod 600 "$MANIFEST_PATH"
MANIFEST_SHA256="$(sha256sum "$MANIFEST_PATH" | awk '{print $1}')"
printf '%s  manifest.json\n' "$MANIFEST_SHA256" > "$STAGE_DIR/manifest.json.sha256"
chmod 600 "$STAGE_DIR/manifest.json.sha256"

# Publish into an exclusively-created batch directory. The manifest checksum
# is the final completion marker; consumers must ignore batches without it.
mkdir "$BATCH_DIR" || {
    echo "Refusing to overwrite existing backup batch: $BATCH_DIR" >&2
    exit 1
}
BATCH_DIR_CREATED=true
for artifact in "$DATABASE_FILE" "$DOCUMENTS_FILE"; do
    ln "$STAGE_DIR/$artifact" "$BATCH_DIR/$artifact"
done
ln "$MANIFEST_PATH" "$BATCH_DIR/manifest.json"
ln "$STAGE_DIR/manifest.json.sha256" "$BATCH_DIR/manifest.json.sha256"
COMPLETE=true
echo "Coordinated backup batch created: $BATCH_DIR"
echo "Completion marker: $BATCH_DIR/manifest.json.sha256"
