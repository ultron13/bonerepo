#!/usr/bin/env bash
#
# Everything needed to bring this deployment back somewhere else.
#
# Three parts, because losing any one of them makes the other two useless:
#
#   roles.sql   The cluster roles. A database dump grants to them 298 times
#               and creates none of them, so a restore onto a fresh cluster
#               fails on every grant without this.
#   plimsoll.dump  Schema, data, and row-level-security policies. Custom
#               format, so a restore can be parallel and selective.
#   objects/    Plan bundles and run artifacts. Not in Postgres, and a run
#               whose JTL is gone cannot be re-analysed.
#
# Deliberately not backed up: Redis. It carries work in flight, and the
# reconciler rebuilds its view from the database on the next tick -- restoring
# a stale queue would replay decisions the database has already moved past.
set -euo pipefail

COMPOSE="${COMPOSE:-docker compose -f infrastructure/docker/docker-compose.yml}"
DESTINATION="${1:-backups/$(date -u +%Y%m%dT%H%M%SZ)}"
BUCKET="${PLIMSOLL_S3_BUCKET:-plimsoll-artifacts}"

STREAM="$(cat "$(dirname "${BASH_SOURCE[0]}")/stream-objects.py")"

# It holds password hashes and customer artifacts.
umask 077
mkdir -p "$DESTINATION/objects"

# A disk that fills up here stops the database, if it is the same one. The dump is
# compressed and comes out smaller than the database, which leaves some room.
files="$($COMPOSE exec -T api python -c "$STREAM" size </dev/null | tr -d '[:space:]')"
database="$($COMPOSE exec -T postgres psql -U postgres -tAc \
  "SELECT pg_database_size('plimsoll')" </dev/null | tr -d '[:space:]')"
needed=$(((files + database) / 1048576 + 1))
free=$(($(df -Pk "$DESTINATION" | awk 'NR == 2 { print $4 }') / 1024))
if [ "$free" -lt "$needed" ]; then
  # Only if this made them: rmdir leaves what has something in it.
  rmdir "$DESTINATION/objects" "$DESTINATION" 2>/dev/null || true
  echo "Nothing was backed up: it can take $needed MB, and $DESTINATION has $free MB free." >&2
  echo "Remove backups that you no longer need, or name a directory on another disk." >&2
  exit 1
fi

echo "Backing up to $DESTINATION"

# Roles first in the archive as well as in the restore: the order is the order
# they have to be applied in, and an archive that reads like the procedure is
# one less thing to get wrong under pressure.
$COMPOSE exec -T postgres pg_dumpall -U postgres --roles-only \
  | grep -E 'plimsoll_(owner|app|auth)' > "$DESTINATION/roles.sql"

$COMPOSE exec -T postgres pg_dump -U postgres -d plimsoll -Fc > "$DESTINATION/plimsoll.dump"

# The object store, read by the application, because that is the one program
# here that is certain to speak to whatever store is behind it. Straight to where it
# belongs: a copy in the container first took the same space twice more.
$COMPOSE exec -T api python -c "$STREAM" </dev/null | tar -C "$DESTINATION/objects" -xf -

# What a copy of this has to have as well. Written last, so what has one was finished.
count="$(find "$DESTINATION/objects" -type f | wc -l | tr -d '[:space:]')"
cat > "$DESTINATION/MANIFEST" <<MANIFEST
taken_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)
roles=roles.sql
database=plimsoll.dump
objects=objects/
bucket=$BUCKET
database_bytes=$database
dump_bytes=$(wc -c < "$DESTINATION/plimsoll.dump" | tr -d '[:space:]')
files=$count
note=Redis is deliberately absent; the reconciler rebuilds from the database.
MANIFEST

echo "Not included, and useless without it: PLIMSOLL_CREDENTIAL_KEY. Keep it separately."
printf 'Done. %s\n' "$(du -sh "$DESTINATION" | cut -f1)"
