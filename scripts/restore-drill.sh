#!/usr/bin/env bash
#
# Prove the backup can be restored, without touching the live database.
#
# An untested backup is not a backup. This takes one, restores it into a
# scratch database, and compares the two on the things whose loss would matter:
# the rows and the row-level-security policies. A restored
# database that came back without its policies would read clean and leak across
# organisations.
#
# The SECURITY DEFINER functions are here because login and the clearing of
# expired rows go through them: a restore missing them reads clean and cannot
# authenticate anybody. The policies that let their owner through are counted
# apart for the same reason.
set -euo pipefail

COMPOSE="${COMPOSE:-docker compose -f infrastructure/docker/docker-compose.yml}"
WORKSPACE="$(mktemp -d)"
SCRATCH="restore_drill_$(date -u +%s)"
trap 'rm -rf "$WORKSPACE"; $COMPOSE exec -T postgres psql -U postgres -c "DROP DATABASE IF EXISTS \"$SCRATCH\";" >/dev/null 2>&1 || true' EXIT

query() {
  $COMPOSE exec -T postgres psql -U postgres -d "$1" -tAc "$2" </dev/null 2>/dev/null || echo "ERROR"
}

checks=(
  "test_runs:SELECT count(*) FROM test_runs"
  # Recent ones: the worker may clear old rows while the backup is being read.
  "metrics:SELECT count(*) FROM performance_metrics WHERE time > now() - interval '30 days'"
  "audit:SELECT count(*) FROM audit_logs"
  "policies:SELECT count(*) FROM pg_policies"
  "exceptions:SELECT count(*) FROM pg_policies WHERE roles = '{plimsoll_auth}'"
  "retention:SELECT coalesce(extract(epoch FROM metrics_retention()), 0)::bigint"
  "authfns:SELECT count(*) FROM pg_proc WHERE proname LIKE 'auth\\_%' OR proname LIKE 'maintenance\\_%'"
  "owners:SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner = 'plimsoll_owner'"
  "definers:SELECT count(*) FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner WHERE p.prosecdef AND r.rolname = 'plimsoll_auth'"
)

# A live database does not hold still for a drill: a run in progress is writing
# while the dump is read. So it is counted on both sides of the backup, and the
# copy has to hold at least what was there before and no more than what is there
# after. On a quiet system the two are equal and so must the copy be.
before=()
for check in "${checks[@]}"; do before+=("$(query plimsoll "${check#*:}")"); done

./scripts/backup.sh "$WORKSPACE/backup" >/dev/null
./scripts/restore.sh "$WORKSPACE/backup" --into "$SCRATCH" >/dev/null

is_count() { [[ "$1" =~ ^[0-9]+$ ]]; }

failures=0
for index in "${!checks[@]}"; do
  name="${checks[$index]%%:*}"
  sql="${checks[$index]#*:}"
  low="${before[$index]}"
  copy="$(query "$SCRATCH" "$sql")"
  high="$(query plimsoll "$sql")"
  if is_count "$low" && is_count "$copy" && is_count "$high" \
    && [ "$copy" -ge "$low" ] && [ "$copy" -le "$high" ]; then
    printf '  ok       %-12s %s\n' "$name" "$copy"
  else
    printf '  MISMATCH %-12s before=%s restored=%s after=%s\n' "$name" "$low" "$copy" "$high"
    failures=$((failures + 1))
  fi
done

# The check that matters most: a restored database still refuses an unscoped
# read. One that answered would have lost its isolation without saying so.
# tail -1: SET ROLE prints its own acknowledgement before the answer.
leaked="$(query "$SCRATCH" "SET ROLE plimsoll_app; SELECT count(*) FROM test_runs" | tail -1)"
if [ "$leaked" = "0" ]; then
  printf '  ok       %-12s refuses an unscoped read\n' "isolation"
else
  printf '  MISMATCH %-12s an unscoped read returned %s rows\n' "isolation" "$leaked"
  failures=$((failures + 1))
fi

# What belongs to one project stops the way back, and is meant to. This is a copy, and the
# question is another one: whether the owner can still change it.
query "$SCRATCH" "UPDATE projects SET access = 'ORGANIZATION'" >/dev/null
query "$SCRATCH" "UPDATE credentials SET name = id::text, project_id = NULL WHERE project_id IS NOT NULL" >/dev/null
query "$SCRATCH" "UPDATE api_keys SET project_ids = NULL" >/dev/null
query "$SCRATCH" "UPDATE users SET org_role = 'VIEWER' WHERE org_role = 'GUEST'" >/dev/null

# A copy that cannot be migrated is a dead end with last week's data in it.
if $COMPOSE exec -T \
  -e PLIMSOLL_MIGRATION_DATABASE_URL="postgresql+asyncpg://plimsoll_owner:plimsoll_owner_dev@postgres:5432/$SCRATCH" \
  api sh -c "alembic -c apps/api/alembic.ini downgrade -1 && alembic -c apps/api/alembic.ini upgrade head" >/dev/null 2>&1
then
  printf '  ok       %-12s the owner can still change the schema\n' "migrations"
else
  printf '  MISMATCH %-12s the owner cannot change the schema\n' "migrations"
  failures=$((failures + 1))
fi

# The version before knows of no closed project, and would show each to everybody.
# Its refusal is an exit code as well, so the words are kept before they are looked at:
# with pipefail, a pipe into grep would call the right answer a failure.
query "$SCRATCH" "UPDATE projects SET access = 'MEMBERS' WHERE id = (SELECT min(id::text)::uuid FROM projects)" >/dev/null
refusal="$($COMPOSE exec -T \
  -e PLIMSOLL_MIGRATION_DATABASE_URL="postgresql+asyncpg://plimsoll_owner:plimsoll_owner_dev@postgres:5432/$SCRATCH" \
  api sh -c "alembic -c apps/api/alembic.ini downgrade 0026_run_verdicts" 2>&1 </dev/null || true)"
still_closed="$(query "$SCRATCH" "SELECT count(*) FROM projects WHERE access = 'MEMBERS'")"
if [[ "$refusal" == *"Going back would open these projects"* ]] && [ "$still_closed" = "1" ]; then
  printf '  ok       %-12s a closed project is not opened by going back\n' "closed"
else
  printf '  MISMATCH %-12s going back opens a closed project\n' "closed"
  printf '%s\n' "$refusal" | tail -5
  failures=$((failures + 1))
fi

[ "$failures" -eq 0 ] || { echo "Restore drill failed with $failures mismatch(es)." >&2; exit 1; }
echo "Restore drill passed."
