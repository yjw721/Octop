#!/usr/bin/env bash
# Destructively restore a PostgreSQL custom-format backup into the offline stack.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${OCTOP_COMPOSE_ENV_FILE:-$REPO_ROOT/.env}"
PROJECT_NAME="${OCTOP_COMPOSE_PROJECT:-asset-review}"
PG_USER="${OCTOP_PG_USER:-}"
PG_DB="${OCTOP_PG_DB:-}"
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
command -v python3 >/dev/null 2>&1 || { echo "Python 3 is required for protected restore auditing." >&2; exit 1; }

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
case "$BACKUP_NAME" in
    ""|.*|*[!A-Za-z0-9._-]*) echo "Invalid backup filename: $BACKUP_NAME" >&2; exit 2 ;;
esac
BACKUP_PATH="$BACKUP_DIR/$BACKUP_NAME"
CHECKSUM_PATH="$BACKUP_PATH.sha256"

# Reject links and non-regular inputs before reading either recovery artifact.
for input_path in "$BACKUP_PATH" "$CHECKSUM_PATH"; do
    [ ! -L "$input_path" ] || { echo "Refusing symlinked recovery input: $input_path" >&2; exit 1; }
    [ -f "$input_path" ] || { echo "Recovery input is not a regular file: $input_path" >&2; exit 1; }
done

# Parse the sidecar strictly and hash the exact requested backup path.
CHECKSUM_LINE="$(cat "$CHECKSUM_PATH")"
EXPECTED_DIGEST="${CHECKSUM_LINE:0:64}"
EXPECTED_NAME="${CHECKSUM_LINE:66}"
case "$EXPECTED_DIGEST" in
    *[!A-Fa-f0-9]*|"") echo "Invalid SHA-256 digest in checksum sidecar." >&2; exit 1 ;;
esac
[ "${#EXPECTED_DIGEST}" -eq 64 ] || { echo "Invalid SHA-256 digest length." >&2; exit 1; }
[ "${CHECKSUM_LINE:64:2}" = "  " ] || { echo "Invalid checksum sidecar format." >&2; exit 1; }
[ "$EXPECTED_NAME" = "$BACKUP_NAME" ] || { echo "Checksum sidecar does not name the requested backup." >&2; exit 1; }
ACTUAL_DIGEST="$(sha256sum "$BACKUP_PATH")"
ACTUAL_DIGEST="${ACTUAL_DIGEST:0:64}"
[ "$ACTUAL_DIGEST" = "$EXPECTED_DIGEST" ] || { echo "Backup SHA-256 verification failed." >&2; exit 1; }

# Serialize restore attempts for the same Compose project/database on this host.
LOCK_ROOT="${TMPDIR:-/tmp}"
LOCK_KEY="$(printf %s "$PROJECT_NAME-$PG_DB" | sha256sum)"
LOCK_KEY="${LOCK_KEY:0:24}"
LOCK_DIR="$LOCK_ROOT/octop-restore-${LOCK_KEY}.lock"
mkdir "$LOCK_DIR" 2>/dev/null || { echo "Another restore may already be running (lock: $LOCK_DIR)." >&2; exit 1; }
RESTORE_AUDIT_SCRIPT="$REPO_ROOT/deploy/docker/restore_audit.py"
RESTORE_AUDIT_OPERATION_ID=""
RESTORE_AUDIT_STARTED_AT=""
RESTORE_AUDIT_ACTIVE=false
RESTORE_STAGE="preflight"

finish_restore() {
    local restore_exit_code=$?
    local outcome="failed"
    local finished_at
    local duration_seconds
    trap - EXIT
    if [ "$restore_exit_code" -eq 0 ]; then
        outcome="succeeded"
    fi
    if [ "$RESTORE_AUDIT_ACTIVE" = true ]; then
        finished_at="$(date +%s)" || finished_at="$RESTORE_AUDIT_STARTED_AT"
        duration_seconds=$((finished_at - RESTORE_AUDIT_STARTED_AT))
        if ! python3 "$RESTORE_AUDIT_SCRIPT" finish \
            --operation-id "$RESTORE_AUDIT_OPERATION_ID" \
            --backup-sha256 "$ACTUAL_DIGEST" \
            --outcome "$outcome" \
            --stage "$RESTORE_STAGE" \
            --exit-code "$restore_exit_code" \
            --duration-seconds "$duration_seconds"; then
            echo "CRITICAL: restore audit finalization failed; inspect the protected audit log before restarting services." >&2
            if [ "$restore_exit_code" -eq 0 ]; then
                restore_exit_code=1
            fi
        fi
    fi
    rmdir "$LOCK_DIR" 2>/dev/null || true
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

# Refuse destructive recovery while any configured application writer is running.
# Service names are deployment configuration; keep defaults aligned with the Compose overlays.
read -r -a RESTORE_WRITER_SERVICES <<< "${OCTOP_RESTORE_WRITER_SERVICES:-octop asset-review-workflow-worker asset-review-notification-worker}"
[ "${#RESTORE_WRITER_SERVICES[@]}" -gt 0 ] || {
    echo "OCTOP_RESTORE_WRITER_SERVICES must name at least one application writer service." >&2
    exit 1
}
COMPOSE_SERVICES="$(compose config --services)"
for writer_service in "${RESTORE_WRITER_SERVICES[@]}"; do
    service_configured=false
    for configured_service in $COMPOSE_SERVICES; do
        if [ "$configured_service" = "$writer_service" ]; then
            service_configured=true
            break
        fi
    done
    [ "$service_configured" = true ] || {
        echo "Configured restore writer service '$writer_service' is not present in the Compose project." >&2
        exit 1
    }
done
RUNNING_SERVICES="$(compose ps --services --filter status=running)"
for writer_service in "${RESTORE_WRITER_SERVICES[@]}"; do
    for running_service in $RUNNING_SERVICES; do
        if [ "$running_service" = "$writer_service" ]; then
            echo "Refusing restore while application service '$writer_service' is running." >&2
            echo "Stop all configured Web/Worker services and retry during a maintenance window." >&2
            exit 1
        fi
    done
done

# Start the audit only after all non-destructive preflight checks have passed.
# If the start event cannot be durably appended, do not touch the target database.
RESTORE_AUDIT_STARTED_AT="$(date +%s)"
RESTORE_AUDIT_OPERATION_ID="$(python3 "$RESTORE_AUDIT_SCRIPT" start --backup-sha256 "$ACTUAL_DIGEST")" || {
    echo "Restore audit could not be started; refusing destructive database recovery." >&2
    exit 1
}
RESTORE_AUDIT_ACTIVE=true

# Preflight the archive while the existing database is still untouched.
RESTORE_STAGE="archive_preflight"
compose exec -T postgres pg_restore --list < "$BACKUP_PATH" >/dev/null
echo "Archive integrity and PostgreSQL format checks passed."
echo "Recreating database '$PG_DB'..."
RESTORE_STAGE="drop_database"
compose exec -T postgres dropdb --if-exists --force --username="$PG_USER" "$PG_DB"
RESTORE_STAGE="create_database"
compose exec -T postgres createdb --username="$PG_USER" --owner="$PG_USER" "$PG_DB"
RESTORE_STAGE="restore_archive"
compose exec -T postgres pg_restore --exit-on-error --no-owner --no-acl \
    --username="$PG_USER" --dbname="$PG_DB" < "$BACKUP_PATH"
echo "Database restore completed; checking schema compatibility with the deployed OCTOP image..."
RESTORE_STAGE="schema_compatibility"
if ! compose run --rm --no-deps --entrypoint octop octop database-migrate --require-up-to-date --json; then
    echo "Database contents were restored, but schema compatibility verification failed." >&2
    echo "Keep Web and all Worker services stopped; resolve the application/schema version mismatch before reopening traffic." >&2
    exit 1
fi
RESTORE_STAGE="completed"
echo "Database restore and read-only schema compatibility check completed."
echo "Verify document storage and representative business workflows before restarting traffic."
