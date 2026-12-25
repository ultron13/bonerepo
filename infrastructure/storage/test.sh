#!/usr/bin/env bash
#
# Run load tests with their files kept in Azure, then in Google Cloud, and check
# that everything that touches a file still works. Needs `make dev` first, and puts
# the stack back as it was.
#
#   test.sh [azure|gcs]    one, or both
set -euo pipefail
cd "$(dirname "$0")/../.."
STACK=(docker compose -f infrastructure/docker/docker-compose.yml)

back() {
  "${STACK[@]}" up -d --remove-orphans api worker >/dev/null 2>&1 || true
}
trap back EXIT

for store in ${1:-azure gcs}; do
  echo "== $store"
  with=("${STACK[@]}" -f "infrastructure/storage/$store.yml")
  "${with[@]}" up -d store
  if [ "$store" = azure ]; then
    export PLIMSOLL_AZURE_ACCOUNT_URL=http://azurite.localhost:10000/devstoreaccount1
    # Published by Microsoft, for this and nothing else.
    PLIMSOLL_AZURE_ACCOUNT_KEY="$(sed -n 's/.*ACCOUNT_KEY: //p' infrastructure/storage/azure.yml)"
    export PLIMSOLL_AZURE_ACCOUNT_KEY
  else
    export PLIMSOLL_GCS_ENDPOINT=http://gcs.localhost:4443
    # Plimsoll never makes a bucket at Google: where it is kept is yours to decide.
    curl -fsS --retry 20 --retry-delay 1 --retry-all-errors -o /dev/null \
      "$PLIMSOLL_GCS_ENDPOINT/storage/v1/b?project=trial" \
      -H 'content-type: application/json' -d '{"name":"plimsoll-artifacts"}'
  fi
  "${with[@]}" up -d api worker
  for _ in $(seq 60); do curl -fsS -o /dev/null http://localhost:8000/readyz 2>/dev/null && break; sleep 1; done
  curl -fsS -o /dev/null http://localhost:8000/readyz

  PLIMSOLL_STORAGE="$store" uv run pytest -v -m integration \
    apps/api/tests/integration/test_storage.py \
    apps/api/tests/integration/test_artifacts_api.py \
    apps/api/tests/integration/test_secrets_stay_secret.py \
    apps/api/tests/integration/test_slice3_demonstration.py::test_a_test_runs_and_leaves_a_jtl_full_of_samples
  # As a backup does it.
  "${with[@]}" exec -T api sh -c \
    'python -m plimsoll_api.objects export /tmp/copy && find /tmp/copy -name results.jtl | grep -q .'
  "${with[@]}" rm -sf store
done
