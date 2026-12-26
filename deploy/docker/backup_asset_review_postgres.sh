#!/usr/bin/env bash
# Create a PostgreSQL custom-format backup from the offline Asset Review stack.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${OCTOP_COMPOSE_ENV_FILE:-$REPO_ROOT/.env}"
OUTPUT_DIR="${OCTOP_BACKUP_DIR:-$REPO_ROOT/dist/backups}"
PROJECT_NAME="${OCTOP_COMPOSE_PROJECT:-asset-review}"
PG_USER="${OCTOP_PG_USER:-}"
PG_DB="${OCTOP_PG_DB:-}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_NAME="${OCTOP_BACKUP_NAME:-}"

for command_name in docker sha256sum python3; do
    command -v "$command_name" >/dev/null 2>&1 || {
        echo "Required command not found: $command_name" >&2
        exit 1
    }
done
[ -f "$ENV_FILE" ] || { echo "Compose env file not found: $ENV_FILE" >&2; exit 1; }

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
PG_USER="${PG_USER:-octop}"
PG_DB="${PG_DB:-octop}"
BACKUP_NAME="${BACKUP_NAME:-asset-review-${PG_DB}-${TIMESTAMP}.dump}"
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

# Share the same same-host lock with coordinated backups and restore.
LOCK_ROOT="${TMPDIR:-/tmp}"
LOCK_KEY="$(printf %s "$PROJECT_NAME-$PG_DB" | sha256sum)"
LOCK_KEY="${LOCK_KEY:0:24}"
LOCK_DIR="$LOCK_ROOT/octop-restore-$LOCK_KEY.lock"
mkdir "$LOCK_DIR" 2>/dev/null || {
    echo "A database backup or restore may already be running (lock: $LOCK_DIR)." >&2
    exit 1
}

# Use unpredictable, owner-only temporary files in the destination directory.
# Hard-link publication is atomic and fails rather than replacing an existing name.
TMP_PATH=""
CHECKSUM_TMP_PATH=""
cleanup() {
    if [ -n "$TMP_PATH" ]; then rm -f "$TMP_PATH"; fi
    if [ -n "$CHECKSUM_TMP_PATH" ]; then rm -f "$CHECKSUM_TMP_PATH"; fi
    rmdir "$LOCK_DIR" 2>/dev/null || true
}
trap cleanup EXIT
TMP_PATH="$(mktemp "$OUTPUT_DIR/.$BACKUP_NAME.tmp.XXXXXXXX")"
chmod 600 "$TMP_PATH"

compose exec -T postgres pg_dump --format=custom --no-owner --no-acl \
    --username="$PG_USER" --dbname="$PG_DB" > "$TMP_PATH"
[ -s "$TMP_PATH" ] || { echo "Database dump is empty." >&2; exit 1; }
# Validate the custom-format archive before publishing it.
compose exec -T postgres pg_restore --list < "$TMP_PATH" >/dev/null
ln "$TMP_PATH" "$BACKUP_PATH" || {
    echo "Refusing to overwrite existing backup: $BACKUP_PATH" >&2
    exit 1
}
rm "$TMP_PATH"
TMP_PATH=""

CHECKSUM_TMP_PATH="$(mktemp "$OUTPUT_DIR/.$BACKUP_NAME.sha256.tmp.XXXXXXXX")"
chmod 600 "$CHECKSUM_TMP_PATH"
(cd "$OUTPUT_DIR" && sha256sum "$BACKUP_NAME") > "$CHECKSUM_TMP_PATH"
ln "$CHECKSUM_TMP_PATH" "$BACKUP_PATH.sha256" || {
    echo "Refusing to overwrite existing checksum: $BACKUP_PATH.sha256" >&2
    exit 1
}
rm "$CHECKSUM_TMP_PATH"
CHECKSUM_TMP_PATH=""

echo "Backup created: $BACKUP_PATH"
echo "Checksum: $BACKUP_PATH.sha256"
