#!/usr/bin/env bash
# Destructively restore a PostgreSQL custom-format backup into the offline stack.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${OCTOP_COMPOSE_ENV_FILE:-$REPO_ROOT/.env}"
PROJECT_NAME="${OCTOP_COMPOSE_PROJECT:-asset-review}"
PG_USER="${OCTOP_PG_USER:-octop}"
PG_DB="${OCTOP_PG_DB:-octop}"
BACKUP_PATH="${1:-}"

[ -n "$BACKUP_PATH" ] || {
    echo "Usage: OCTOP_RESTORE_ALLOW_DESTRUCTIVE=YES OCTOP_RESTORE_CONFIRM_DB=<database> $0 <backup.dump>" >&2
    exit 2
}
[ -f "$BACKUP_PATH" ] || { echo "Backup file not found: $BACKUP_PATH" >&2; exit 1; }
[ -f "$BACKUP_PATH.sha256" ] || { echo "Backup checksum file not found: $BACKUP_PATH.sha256" >&2; exit 1; }
[ -f "$ENV_FILE" ] || { echo "Compose env file not found: $ENV_FILE" >&2; exit 1; }
command -v docker >/dev/null 2>&1 || { echo "Docker CLI is required." >&2; exit 1; }
command -v sha256sum >/dev/null 2>&1 || { echo "sha256sum is required." >&2; exit 1; }

if [ "${OCTOP_RESTORE_ALLOW_DESTRUCTIVE:-}" != "YES" ] ||
   [ "${OCTOP_RESTORE_CONFIRM_DB:-}" != "$PG_DB" ]; then
    echo "Restore replaces database '$PG_DB' and destroys its current contents." >&2
    echo "Stop Web and all Worker services, take a fresh backup, then explicitly set:" >&2
    echo "  OCTOP_RESTORE_ALLOW_DESTRUCTIVE=YES" >&2
    echo "  OCTOP_RESTORE_CONFIRM_DB=$PG_DB" >&2
    exit 2
fi

BACKUP_DIR="$(cd "$(dirname "$BACKUP_PATH")" && pwd)"
BACKUP_NAME="$(basename "$BACKUP_PATH")"
(cd "$BACKUP_DIR" && sha256sum -c "$BACKUP_NAME.sha256")

compose() {
    docker compose --project-name "$PROJECT_NAME" --env-file "$ENV_FILE" \
        -f "$REPO_ROOT/deploy/docker/docker-compose.yml" \
        -f "$REPO_ROOT/deploy/docker/docker-compose.asset-review-workers.yml" \
        -f "$REPO_ROOT/deploy/docker/docker-compose.asset-review-offline.yml" "$@"
}

# Preflight the archive while the existing database is still untouched.
compose exec -T postgres pg_restore --list < "$BACKUP_PATH" >/dev/null
echo "Archive integrity and PostgreSQL format checks passed."
echo "Recreating database '$PG_DB'..."
compose exec -T postgres dropdb --if-exists --force --username="$PG_USER" "$PG_DB"
compose exec -T postgres createdb --username="$PG_USER" --owner="$PG_USER" "$PG_DB"
compose exec -T postgres pg_restore --exit-on-error --no-owner --no-acl \
    --username="$PG_USER" --dbname="$PG_DB" < "$BACKUP_PATH"
echo "Restore completed. Verify application migrations, document storage and business workflows before restarting traffic."
