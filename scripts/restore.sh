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
#
# It looks for room before it changes anything: the database that is there goes first, and a
# disk that fills up half way leaves neither. SKIP_ROOM=1 if you know better. It ends with 3
# when it has changed nothing.
#
# And it looks whether the backup is whole, for the same reason: one that was interrupted, or a
# copy that broke off, is otherwise found out when the database that worked is gone.
# SKIP_WHOLE=1 takes what there is.
set -euo pipefail

COMPOSE="${COMPOSE:-docker compose -f infrastructure/docker/docker-compose.yml}"
SOURCE="${1:?usage: restore.sh <backup-directory> [--into <database>]}"
DATABASE="${3:-plimsoll}"

[ -f "$SOURCE/plimsoll.dump" ] || { echo "No plimsoll.dump in $SOURCE" >&2; exit 3; }
OBJECTS="$(cat "$(dirname "${BASH_SOURCE[0]}")/restore-objects.py")"

existing=$($COMPOSE exec -T postgres psql -U postgres -d "$DATABASE" -tAc \
  "SELECT count(*) FROM test_runs" 2>/dev/null || echo 0)
if [ "${existing:-0}" -gt 0 ] && [ "${FORCE:-}" != "1" ]; then
  echo "$DATABASE already holds $existing runs. Set FORCE=1 to overwrite." >&2
  exit 3
fi

said() { # by the backup of itself. Nothing, when it is older than that.
  sed -n "s/^$1=\([0-9][0-9]*\)$/\1/p" "$SOURCE/MANIFEST" 2>/dev/null || true
}
not_whole() {
  echo "Nothing was changed: this backup is not whole. $1" >&2
  echo "Use another, or set SKIP_WHOLE=1 to restore what there is." >&2
  exit 3
}
if [ "${SKIP_WHOLE:-}" != "1" ]; then
  [ -f "$SOURCE/MANIFEST" ] || not_whole "It has no MANIFEST, which is written when all the rest is there."
  bytes="$(wc -c < "$SOURCE/plimsoll.dump" | tr -d '[:space:]')" wanted="$(said dump_bytes)"
  [ "$bytes" = "${wanted:-$bytes}" ] || not_whole "Its plimsoll.dump has $bytes of $wanted bytes."
  found="$(find "$SOURCE/objects" -type f 2>/dev/null | wc -l | tr -d '[:space:]')" wanted="$(said files)"
  [ "$found" = "${wanted:-$found}" ] || not_whole "It has $found of its $wanted files."
  # Read to its end, and written nowhere.
  $COMPOSE exec -T postgres pg_restore -f /dev/null < "$SOURCE/plimsoll.dump" \
    || not_whole "Its plimsoll.dump cannot be read to the end."
fi

# Only when restoring for real. A drill restores into a scratch database, and
# must not write yesterday's artifacts over today's.
files=""
if [ -d "$SOURCE/objects" ] && [ "$DATABASE" = "plimsoll" ]; then files=1; fi

disk_of() { # the disk, its size and what is free on it, in kilobytes
  $COMPOSE exec -T "$1" df -Pk "$2" </dev/null 2>/dev/null | awk 'NR == 2 { print $1 "/" $2, $4 }'
}
no_room() {
  echo "Nothing was changed: $1 needs about $(($2 / 1024)) MB, and there are $(($3 / 1024)) MB free." >&2
  echo "Make room, or set SKIP_ROOM=1 to go on all the same." >&2
  exit 3
}

read -r database_disk database_free <<< "$(disk_of postgres /var/lib/postgresql/data)" || true
if [ "${SKIP_ROOM:-}" != "1" ] && [ -n "${database_free:-}" ]; then
  size="$(said database_bytes)"
  # Backups up to 0.1.17 do not say. The dump is compressed, to a quarter or so.
  [ -n "$size" ] || size=$(($(wc -c < "$SOURCE/plimsoll.dump") * 4))
  # Its journal comes on top while it is filled, up to a gigabyte.
  size=$((size / 1024)) journal=1048576
  [ "$size" -gt "$journal" ] || journal=$size
  # What is there now is dropped first.
  gone="$($COMPOSE exec -T postgres psql -U postgres -tAc \
    "SELECT pg_database_size(oid) FROM pg_database WHERE datname = '$DATABASE'" </dev/null 2>/dev/null | tr -d '[:space:]' || true)"
  database_needs=$((size + journal - ${gone:-0} / 1024))
  [ "$database_needs" -gt 0 ] || database_needs=0

  files_need=0 files_disk="" files_free=""
  if [ -n "$files" ]; then
    # A store that is somewhere else has no disk here to ask about.
    read -r files_disk files_free <<< "$(disk_of objectstore /data)" || true
  fi
  if [ -n "${files_free:-}" ]; then
    sizes="$(cd "$SOURCE/objects" && { find . -type f -exec stat -c '%s %n' {} + 2>/dev/null \
      || find . -type f -exec stat -f '%z %N' {} +; })"
    # Those that are there already need none. An application that does not answer, because
    # its database is what is broken, is no reason not to restore: count them all.
    files_need="$(printf '%s\n' "$sizes" | sed '/^$/d' \
      | $COMPOSE exec -T api python -c "$OBJECTS" missing 2>/dev/null | tr -d '[:space:]' || true)"
    [[ "$files_need" =~ ^[0-9]+$ ]] \
      || files_need="$(printf '%s\n' "$sizes" | awk '{ sum += $1 } END { printf "%.0f", sum }')"
    files_need=$((files_need / 1024))
  fi

  if [ "$files_disk" = "$database_disk" ]; then
    together=$((database_needs + files_need))
    [ "$database_free" -ge "$together" ] || no_room "this" "$together" "$database_free"
  else
    [ "$database_free" -ge "$database_needs" ] \
      || no_room "the database" "$database_needs" "$database_free"
    [ "${files_free:-0}" -ge "$files_need" ] \
      || no_room "the store of files" "$files_need" "$files_free"
  fi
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

if [ -n "$files" ]; then
  # Read by the application and sent straight on: a copy in its container first took the same
  # space once more.
  brought="$(tar -C "$SOURCE/objects" -cf - . | $COMPOSE exec -T api python -c "$OBJECTS")"
  expected="$(find "$SOURCE/objects" -type f | wc -l)"
  if [ "${brought%% *}" != "$((expected))" ]; then
    echo "The backup has $((expected)) files and the store was given ${brought:-none}." >&2; exit 1
  fi
  echo "Files: $brought"
fi

echo "Restored. Verify before pointing traffic at it:"
echo "  $COMPOSE exec -T postgres psql -U postgres -d $DATABASE -c 'SELECT count(*) FROM test_runs;'"
