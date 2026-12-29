#!/usr/bin/env bash
#
# Bring a deployment back from a backup taken by scripts/backup.sh.
#
# Roles before the database, because every grant in the dump names one. The
# database before the objects, because an artifact nothing references is
# harmless while a run that references a missing artifact is not.
#
# Refuses to overwrite a database that already has runs in it unless told to.
# A restore run against the wrong environment is the expensive mistake here,
# and it is always made in a hurry.
set -euo pipefail

COMPOSE="${COMPOSE:-docker compose -f infrastructure/docker/docker-compose.yml}"
SOURCE="${1:?usage: restore.sh <backup-directory> [--into <database>]}"
DATABASE="${3:-plimsoll}"

[ -f "$SOURCE/plimsoll.dump" ] || { echo "No plimsoll.dump in $SOURCE" >&2; exit 1; }

existing=$($COMPOSE exec -T postgres psql -U postgres -d "$DATABASE" -tAc \
  "SELECT count(*) FROM test_runs" 2>/dev/null || echo 0)
if [ "${existing:-0}" -gt 0 ] && [ "${FORCE:-}" != "1" ]; then
  echo "$DATABASE already holds $existing runs. Set FORCE=1 to overwrite." >&2
  exit 1
fi

echo "Restoring $SOURCE into $DATABASE"

# Idempotent: a role that already exists is the state this wanted.
if [ -s "$SOURCE/roles.sql" ]; then
  $COMPOSE exec -T postgres psql -U postgres -v ON_ERROR_STOP=0 < "$SOURCE/roles.sql" >/dev/null 2>&1 || true
fi

$COMPOSE exec -T postgres psql -U postgres -c "DROP DATABASE IF EXISTS \"$DATABASE\" WITH (FORCE);" >/dev/null
$COMPOSE exec -T postgres psql -U postgres -c "CREATE DATABASE \"$DATABASE\" OWNER plimsoll_owner;" >/dev/null
# A backup from 0.1.x still has TimescaleDB in it, which asks to be told: its own
# triggers and background jobs must stand aside while its catalogue is filled in.
# It needs a server that has the extension; docs/operations.md says how to leave.
timescale=""
if $COMPOSE exec -T postgres pg_restore -l < "$SOURCE/plimsoll.dump" | grep "EXTENSION - timescaledb" >/dev/null; then
  timescale=1
  $COMPOSE exec -T postgres psql -U postgres -d "$DATABASE" -v ON_ERROR_STOP=1 \
    -c "CREATE EXTENSION IF NOT EXISTS timescaledb;" -c "SELECT timescaledb_pre_restore();" >/dev/null
fi
# Owners are restored as they were. Everything owned by a superuser would look
# right and then refuse the next migration -- and the lookups that run as their
# owner would run as one who can do anything.
$COMPOSE exec -T postgres pg_restore -U postgres -d "$DATABASE" < "$SOURCE/plimsoll.dump"
if [ -n "$timescale" ]; then
  $COMPOSE exec -T postgres psql -U postgres -d "$DATABASE" -v ON_ERROR_STOP=1 \
    -c "SELECT timescaledb_post_restore();" >/dev/null
fi

# Only when restoring for real. A drill restores into a scratch database, and
# must not write yesterday's artifacts over today's.
if [ -d "$SOURCE/objects" ] && [ "$DATABASE" = "plimsoll" ]; then
  # Unpacked by the application's own user. `docker cp` keeps the modes, and a backup is
  # for its owner only: the application then found a directory it could not read, called it
  # empty, and every file was left out without a word.
  tar -C "$SOURCE/objects" -cf - . | $COMPOSE exec -T api sh -c \
    "rm -rf /tmp/restore-objects && mkdir /tmp/restore-objects && tar -C /tmp/restore-objects -xf -"
  brought="$($COMPOSE exec -T api python -m plimsoll_api.objects import /tmp/restore-objects </dev/null)"
  $COMPOSE exec -T api rm -rf /tmp/restore-objects </dev/null
  expected="$(find "$SOURCE/objects" -type f | wc -l)"
  if [ "${brought%% *}" != "$((expected))" ]; then
    echo "The backup has $((expected)) files and the store was given ${brought:-none}." >&2; exit 1
  fi
  echo "Files: $brought"
fi

echo "Restored. Verify before pointing traffic at it:"
echo "  $COMPOSE exec -T postgres psql -U postgres -d $DATABASE -c 'SELECT count(*) FROM test_runs;'"
