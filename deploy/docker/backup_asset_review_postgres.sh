#!/usr/bin/env bash
# Create a PostgreSQL custom-format backup from the offline Asset Review stack.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${OCTOP_COMPOSE_ENV_FILE:-$REPO_ROOT/.env}"
OUTPUT_DIR="${OCTOP_BACKUP_DIR:-$REPO_ROOT/dist/backups}"
PROJECT_NAME="${OCTOP_COMPOSE_PROJECT:-asset-review}"
PG_USER="${OCTOP_PG_USER:-octop}"
PG_DB="${OCTOP_PG_DB:-octop}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_NAME="${OCTOP_BACKUP_NAME:-asset-review-${PG_DB}-${TIMESTAMP}.dump}"

for command_name in docker sha256sum; do
    command -v "$command_name" >/dev/null 2>&1 || {
        echo "Required command not found: $command_name" >&2
        exit 1
    }
done
[ -f "$ENV_FILE" ] || { echo "Compose env file not found: $ENV_FILE" >&2; exit 1; }
case "$BACKUP_NAME" in
    ""|.*|*[!A-Za-z0-9._-]*) echo "Invalid backup filename: $BACKUP_NAME" >&2; exit 2 ;;
esac
mkdir -p "$OUTPUT_DIR"
OUTPUT_DIR="$(cd "$OUTPUT_DIR" && pwd)"
BACKUP_PATH="$OUTPUT_DIR/$BACKUP_NAME"
[ ! -e "$BACKUP_PATH" ] && [ ! -e "$BACKUP_PATH.sha256" ] || {
    echo "Refusing to overwrite existing backup: $BACKUP_PATH" >&2
    exit 1
}

compose() {
    docker compose --project-name "$PROJECT_NAME" --env-file "$ENV_FILE" \
        -f "$REPO_ROOT/deploy/docker/docker-compose.yml" \
        -f "$REPO_ROOT/deploy/docker/docker-compose.asset-review-workers.yml" \
        -f "$REPO_ROOT/deploy/docker/docker-compose.asset-review-offline.yml" "$@"
}

TMP_PATH="$BACKUP_PATH.tmp"
cleanup() { rm -f "$TMP_PATH"; }
trap cleanup EXIT

compose exec -T postgres pg_dump --format=custom --no-owner --no-acl \
    --username="$PG_USER" --dbname="$PG_DB" > "$TMP_PATH"
[ -s "$TMP_PATH" ] || { echo "Database dump is empty." >&2; exit 1; }
# Validate the custom-format archive before publishing it.
compose exec -T postgres pg_restore --list < "$TMP_PATH" >/dev/null
mv "$TMP_PATH" "$BACKUP_PATH"
(cd "$OUTPUT_DIR" && sha256sum "$BACKUP_NAME" > "$BACKUP_NAME.sha256")
trap - EXIT

echo "Backup created: $BACKUP_PATH"
echo "Checksum: $BACKUP_PATH.sha256"
