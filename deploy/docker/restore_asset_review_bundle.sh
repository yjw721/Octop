#!/usr/bin/env bash
# Restore a coordinated PostgreSQL + report-document backup batch.
set -euo pipefail
umask 077

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${OCTOP_COMPOSE_ENV_FILE:-$REPO_ROOT/.env}"
PROJECT_NAME="${OCTOP_COMPOSE_PROJECT:-asset-review}"
PG_USER="${OCTOP_PG_USER:-}"
PG_DB="${OCTOP_PG_DB:-}"
BATCH_DIR_INPUT="${1:-}"

if [ -z "$BATCH_DIR_INPUT" ]; then
    echo "Usage: OCTOP_RESTORE_ALLOW_DESTRUCTIVE=YES OCTOP_RESTORE_CONFIRM_DB=<database> OCTOP_RESTORE_CONFIRM_BATCH_ID=<batch-id> $0 <batch-directory>" >&2
    exit 2
fi
[ -f "$ENV_FILE" ] || { echo "Compose env file not found." >&2; exit 1; }
command -v docker >/dev/null 2>&1 || { echo "Docker CLI is required." >&2; exit 1; }
command -v sha256sum >/dev/null 2>&1 || { echo "sha256sum is required." >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "Python 3 is required." >&2; exit 1; }
command -v tar >/dev/null 2>&1 || { echo "Host tar is required." >&2; exit 1; }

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
DOCUMENTS_SERVICE="${OCTOP_DOCUMENTS_SERVICE:-$(read_env_setting OCTOP_DOCUMENTS_SERVICE)}"
DOCUMENTS_TARGET="${OCTOP_DOCUMENTS_MOUNT_TARGET:-$(read_env_setting OCTOP_DOCUMENTS_MOUNT_TARGET)}"
WRITER_SERVICES_CONFIG="${OCTOP_RESTORE_WRITER_SERVICES:-${OCTOP_BACKUP_WRITER_SERVICES:-$(read_env_setting OCTOP_BACKUP_WRITER_SERVICES)}}"
PG_USER="${PG_USER:-octop}"
PG_DB="${PG_DB:-octop}"
DOCUMENTS_SERVICE="${DOCUMENTS_SERVICE:-octop}"
DOCUMENTS_TARGET="${DOCUMENTS_TARGET:-/data/asset-review-documents}"
if [ -z "$WRITER_SERVICES_CONFIG" ]; then
    WRITER_SERVICES_CONFIG="octop asset-review-workflow-worker asset-review-notification-worker"
fi

BATCH_ID="$(basename "$BATCH_DIR_INPUT")"
case "$BATCH_ID" in
    ""|.*|*[!A-Za-z0-9._-]*) echo "Invalid backup batch ID." >&2; exit 2 ;;
esac
BATCH_DIR="$(cd "$(dirname "$BATCH_DIR_INPUT")" && pwd)/$BATCH_ID"
[ ! -L "$BATCH_DIR" ] && [ -d "$BATCH_DIR" ] || {
    echo "Backup batch must be a real directory." >&2
    exit 1
}
if [ "${OCTOP_RESTORE_ALLOW_DESTRUCTIVE:-}" != YES ] ||
   [ "${OCTOP_RESTORE_CONFIRM_DB:-}" != "$PG_DB" ] ||
   [ "${OCTOP_RESTORE_CONFIRM_BATCH_ID:-}" != "$BATCH_ID" ]; then
    echo "This operation replaces database '$PG_DB' and the configured report-document volume." >&2
    echo "Stop Web and all Workers, take an independent backup, then set all three confirmations:" >&2
    echo "  OCTOP_RESTORE_ALLOW_DESTRUCTIVE=YES" >&2
    echo "  OCTOP_RESTORE_CONFIRM_DB=$PG_DB" >&2
    echo "  OCTOP_RESTORE_CONFIRM_BATCH_ID=$BATCH_ID" >&2
    exit 2
fi

LOCK_ROOT="${TMPDIR:-/tmp}"
LOCK_KEY="$(printf %s "$PROJECT_NAME-$PG_DB" | sha256sum)"
LOCK_KEY="${LOCK_KEY:0:24}"
LOCK_DIR="$LOCK_ROOT/octop-restore-$LOCK_KEY.lock"
mkdir "$LOCK_DIR" 2>/dev/null || {
    echo "A coordinated backup or restore may already be running." >&2
    exit 1
}
WORK_DIR=""
SAFETY_DIR=""
RESTORE_AUDIT_OPERATION_ID=""
RESTORE_AUDIT_STARTED_AT=""
RESTORE_AUDIT_ACTIVE=false
RESTORE_STAGE="preflight"
RESTORE_AUDIT_SCRIPT="$REPO_ROOT/deploy/docker/restore_audit.py"
MANIFEST_SHA256=""
SAFETY_MANIFEST_SHA256=""

finish_restore() {
    local restore_exit_code=$?
    local outcome=failed
    local finished_at duration_seconds
    trap - EXIT
    if [ "$restore_exit_code" -eq 0 ]; then outcome=succeeded; fi
    if [ "$RESTORE_AUDIT_ACTIVE" = true ]; then
        finished_at="$(date +%s)" || finished_at="$RESTORE_AUDIT_STARTED_AT"
        duration_seconds=$((finished_at - RESTORE_AUDIT_STARTED_AT))
        if ! python3 "$RESTORE_AUDIT_SCRIPT" finish \
            --operation-id "$RESTORE_AUDIT_OPERATION_ID" \
            --backup-sha256 "$MANIFEST_SHA256" \\
            --safety-sha256 "$SAFETY_MANIFEST_SHA256" \
            --outcome "$outcome" --stage "$RESTORE_STAGE" \
            --exit-code "$restore_exit_code" --duration-seconds "$duration_seconds"; then
            echo "CRITICAL: restore audit finalization failed; keep all writers stopped." >&2
            if [ "$restore_exit_code" -eq 0 ]; then restore_exit_code=1; fi
        fi
    fi
    [ -z "$WORK_DIR" ] || rm -rf "$WORK_DIR" || true
    rmdir "$LOCK_DIR" 2>/dev/null || true
    if [ -n "$SAFETY_DIR" ]; then
        echo "Pre-restore safety snapshot retained at: $SAFETY_DIR" >&2
    fi
    if [ "$restore_exit_code" -ne 0 ]; then
        echo "Restore did not complete. Keep Web and all Worker services stopped." >&2
        echo "Database and document-volume recovery are not an atomic transaction." >&2
    fi
    exit "$restore_exit_code"
}
trap finish_restore EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

compose() {
    docker compose --project-name "$PROJECT_NAME" --env-file "$ENV_FILE" \
        -f "$REPO_ROOT/deploy/docker/docker-compose.yml" \
        -f "$REPO_ROOT/deploy/docker/docker-compose.asset-review-workers.yml" \
        -f "$REPO_ROOT/deploy/docker/docker-compose.asset-review-offline.yml" "$@"
}

# Fail closed unless every configured application writer exists and is stopped.
read -r -a WRITER_SERVICES <<< "$WRITER_SERVICES_CONFIG"
[ "${#WRITER_SERVICES[@]}" -gt 0 ] || {
    echo "At least one restore writer service must be configured." >&2
    exit 1
}
COMPOSE_SERVICES="$(compose config --services)"
for writer_service in "${WRITER_SERVICES[@]}"; do
    found=false
    for configured_service in $COMPOSE_SERVICES; do
        [ "$configured_service" != "$writer_service" ] || found=true
    done
    [ "$found" = true ] || { echo "Unknown configured writer service." >&2; exit 1; }
done
RUNNING_SERVICES="$(compose ps --services --filter status=running)"
for writer_service in "${WRITER_SERVICES[@]}"; do
    for running_service in $RUNNING_SERVICES; do
        [ "$running_service" != "$writer_service" ] || {
            echo "Refusing restore while writer '$writer_service' is running." >&2
            exit 1
        }
    done
done

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/octop-bundle-restore.XXXXXXXX")"
chmod 700 "$WORK_DIR"
EXTRACT_DIR="$WORK_DIR/documents"
VERIFIED_JSON="$WORK_DIR/verified.json"
RESTORE_STAGE=manifest_and_payload_validation
python3 "$REPO_ROOT/deploy/docker/restore_asset_review_bundle.py" verify \
    --batch-dir "$BATCH_DIR" --expected-batch-id "$BATCH_ID" \
    --extract-dir "$EXTRACT_DIR" > "$VERIFIED_JSON"
MANIFEST_SHA256="$(python3 - "$VERIFIED_JSON" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as stream:
    print(json.load(stream)["manifest_sha256"])
PY
)"
DATABASE_PATH="$BATCH_DIR/database.dump"
DOCUMENTS_ALIAS="$(python3 - "$VERIFIED_JSON" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as stream:
    print(json.load(stream)["documents_volume_alias"])
PY
)"
DOCUMENTS_TARGET_FROM_BACKUP="$(python3 - "$VERIFIED_JSON" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as stream:
    print(json.load(stream)["documents_mount_target"])
PY
)"
[ "$DOCUMENTS_TARGET_FROM_BACKUP" = "$DOCUMENTS_TARGET" ] || {
    echo "Backup document mount target does not match the current deployment configuration." >&2
    exit 1
}

# Resolve the current named volume from Compose labels; never guess a volume name.
COMPOSE_CONFIG="$WORK_DIR/compose-config.json"
compose config --format json > "$COMPOSE_CONFIG"
MOUNT_JSON="$WORK_DIR/document-mount.json"
python3 - "$COMPOSE_CONFIG" "$DOCUMENTS_SERVICE" "$DOCUMENTS_TARGET" "$DOCUMENTS_ALIAS" > "$MOUNT_JSON" <<'PY'
import json, sys
config_path, service_name, target, expected_alias = sys.argv[1:]
with open(config_path, encoding="utf-8") as stream:
    config = json.load(stream)
service = config.get("services", {}).get(service_name)
if not isinstance(service, dict):
    raise SystemExit("Configured document service is missing from Compose")
matches = [item for item in service.get("volumes", []) if item.get("target") == target]
if len(matches) != 1:
    raise SystemExit("Expected exactly one configured document volume mount")
mount = matches[0]
if mount.get("type") != "volume" or mount.get("source") != expected_alias:
    raise SystemExit("Backup volume alias does not match the current named-volume configuration")
if mount.get("read_only"):
    raise SystemExit("Configured document volume mount is read-only")
print(json.dumps({"alias": mount["source"]}))
PY
VOLUME_NAMES="$(docker volume ls \
    --filter "label=com.docker.compose.project=$PROJECT_NAME" \
    --filter "label=com.docker.compose.volume=$DOCUMENTS_ALIAS" \
    --format '{{.Name}}')"
VOLUME_COUNT="$(printf '%s\n' "$VOLUME_NAMES" | awk 'NF { count++ } END { print count+0 }')"
[ "$VOLUME_COUNT" -eq 1 ] || {
    echo "Expected exactly one current Compose document volume." >&2
    exit 1
}
DOCUMENTS_VOLUME="$VOLUME_NAMES"

APP_IMAGE_REF="$(python3 - "$COMPOSE_CONFIG" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as stream:
    print(json.load(stream)["services"]["octop"]["image"])
PY
)"
POSTGRES_IMAGE_REF="$(python3 - "$COMPOSE_CONFIG" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as stream:
    print(json.load(stream)["services"]["postgres"]["image"])
PY
)"
docker run --rm --network none --entrypoint tar "$POSTGRES_IMAGE_REF" --version >/dev/null
RESTORE_STAGE=postgres_archive_preflight
compose exec -T postgres pg_restore --list < "$DATABASE_PATH" >/dev/null

# Capture a separate, retained pre-restore snapshot before any destructive write.
SAFETY_ROOT="${OCTOP_RESTORE_SAFETY_DIR:-$REPO_ROOT/restore-safety}"
mkdir -p "$SAFETY_ROOT"
chmod 700 "$SAFETY_ROOT"
SAFETY_DIR="$(mktemp -d "$SAFETY_ROOT/pre-restore-$BATCH_ID.XXXXXXXX")"
chmod 700 "$SAFETY_DIR"
RESTORE_STAGE=pre_restore_safety_snapshot
compose exec -T postgres pg_dump --format=custom --no-owner --no-acl \
    --username="$PG_USER" --dbname="$PG_DB" > "$SAFETY_DIR/database.dump"
[ -s "$SAFETY_DIR/database.dump" ] || { echo "Pre-restore database snapshot is empty." >&2; exit 1; }
compose exec -T postgres pg_restore --list < "$SAFETY_DIR/database.dump" >/dev/null
chmod 600 "$SAFETY_DIR/database.dump"
docker run --rm --network none \
    --volume "$DOCUMENTS_VOLUME:/source:ro" \
    --entrypoint tar "$POSTGRES_IMAGE_REF" \
    -czf - -C /source . > "$SAFETY_DIR/documents.tar.gz"
[ -s "$SAFETY_DIR/documents.tar.gz" ] || { echo "Pre-restore document snapshot is empty." >&2; exit 1; }
tar -tzf "$SAFETY_DIR/documents.tar.gz" >/dev/null
chmod 600 "$SAFETY_DIR/documents.tar.gz"
compose run --rm --no-deps --entrypoint octop octop database-migrate --json > "$WORK_DIR/pre-restore-schema-status.json"
RESTORE_STAGE=seal_pre_restore_safety_bundle
SAFETY_SEAL_RESULT="$(python3 "$REPO_ROOT/deploy/docker/restore_asset_review_bundle.py" seal-snapshot \
    --batch-dir "$SAFETY_DIR" \
    --schema-status-file "$WORK_DIR/pre-restore-schema-status.json" \
    --documents-volume-alias "$DOCUMENTS_ALIAS" \
    --documents-mount-target "$DOCUMENTS_TARGET")"
SAFETY_MANIFEST_SHA256="$(printf '%s' "$SAFETY_SEAL_RESULT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["manifest_sha256"])')"
python3 "$REPO_ROOT/deploy/docker/restore_asset_review_bundle.py" verify \
    --batch-dir "$SAFETY_DIR" \
    --expected-batch-id "$(basename "$SAFETY_DIR")" \
    --extract-dir "$WORK_DIR/pre-restore-documents-verify" >/dev/null

# A durable start event is mandatory before replacing either recovery component.
RESTORE_AUDIT_STARTED_AT="$(date +%s)"
RESTORE_AUDIT_OPERATION_ID="$(python3 "$RESTORE_AUDIT_SCRIPT" start --backup-sha256 "$MANIFEST_SHA256" --safety-sha256 "$SAFETY_MANIFEST_SHA256")"
RESTORE_AUDIT_ACTIVE=true

echo "Restoring PostgreSQL database..."
RESTORE_STAGE=drop_database
compose exec -T postgres dropdb --if-exists --force --username="$PG_USER" "$PG_DB"
RESTORE_STAGE=create_database
compose exec -T postgres createdb --username="$PG_USER" --owner="$PG_USER" "$PG_DB"
RESTORE_STAGE=restore_database_archive
compose exec -T postgres pg_restore --exit-on-error --no-owner --no-acl \
    --username="$PG_USER" --dbname="$PG_DB" < "$DATABASE_PATH"

echo "Replacing report-document volume contents..."
RESTORE_STAGE=replace_document_volume
tar -cpf - -C "$EXTRACT_DIR" . | docker run --rm -i --network none \
    --volume "$DOCUMENTS_VOLUME:/target" \
    --entrypoint sh "$POSTGRES_IMAGE_REF" -c \
    'set -eu; find /target -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +; tar -xpf - -C /target'

echo "Checking restored database schema..."
RESTORE_STAGE=schema_compatibility
compose run --rm --no-deps --entrypoint octop octop database-migrate --require-up-to-date --json
RESTORE_STAGE=documents_volume_verification
docker run --rm --network none --volume "$DOCUMENTS_VOLUME:/target:ro" \
    --entrypoint sh "$POSTGRES_IMAGE_REF" -c 'test -d /target && test -r /target'
RESTORE_STAGE=completed
echo "Coordinated restore completed. Keep writers stopped until business-level report/document checks pass."
echo "Pre-restore safety snapshot: $SAFETY_DIR"
