#!/usr/bin/env bash
#
# Install the chart in a throwaway cluster and run a load test through it.
#
# Needs docker, kind, helm, kubectl, and uv. The cluster is its own, is named
# plimsoll-chart, and is deleted at the end; set KEEP=1 to look around it. It
# never touches the cluster kubectl is pointed at.
set -euo pipefail
cd "$(dirname "$0")/../../.."

HERE=infrastructure/kubernetes/test
CHART=infrastructure/kubernetes/plimsoll
CLUSTER=plimsoll-chart
TAG=chart-test
REGISTRY=ghcr.io/ultron13

WORK="$(mktemp -d)"
export KUBECONFIG="$WORK/kubeconfig"
forward=""
created=""
finish() {
  status=$?
  if [ "$status" -ne 0 ] && [ -n "$created" ]; then
    kubectl get pods -A -o wide || true
    kubectl -n plimsoll describe pods | grep -A15 '^Events:' || true
    kubectl -n plimsoll logs -l app.kubernetes.io/name=plimsoll --prefix --tail=80 || true
    kubectl -n plimsoll-generators logs -l plimsoll.component=generator --prefix --tail=60 || true
  fi
  [ -z "$forward" ] || kill "$forward" 2>/dev/null || true
  if [ -n "$created" ]; then
    if [ "${KEEP:-}" = "1" ]; then
      echo "Kept. export KUBECONFIG=$KUBECONFIG, then: kind delete cluster --name $CLUSTER"
      return
    fi
    kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true
  fi
  rm -rf "$WORK"
}
trap finish EXIT

echo "== Render"
helm lint "$CHART"
helm template plim "$CHART" -n plimsoll --set ingress.enabled=true \
  --set ingress.host=plimsoll.example.com > "$WORK/ingress.yaml"
grep -q 'path: /ws' "$WORK/ingress.yaml"
# The other clouds' settings, which this cluster cannot run.
helm template plim "$CHART" --set storage.kind=azure --set storage.azureAccountUrl=https://a.test \
  --set 'serviceAccounts.podLabels.azure\.workload\.identity/use=true' \
  --set 'serviceAccounts.annotations.azure\.workload\.identity/client-id=abc' > "$WORK/azure.yaml"
[ "$(grep -c 'azure.workload.identity/use: true' "$WORK/azure.yaml")" = 2 ]
[ "$(grep -c 'azure.workload.identity/client-id: abc' "$WORK/azure.yaml")" = 2 ]
! grep -q PLIMSOLL_S3_ENDPOINT "$WORK/azure.yaml"
helm template plim "$CHART" --set storage.kind=gcs | grep -A1 'PLIMSOLL_STORAGE$' | grep -q gcs
if helm template plim "$CHART" --set storage.kind=azure > /dev/null 2>&1; then
  echo "An Azure install without an account was accepted" >&2; exit 1
fi

# The store is open on its own port, and one that nobody named is asked for.
store() {
  helm template plim "$CHART" -s templates/generator-quota.yaml \
    --set 'generators.objectStoreEgress[0].cidr=198.51.100.7/32' "$@"
}
store --set 'generators.objectStoreEgress[0].ports[0]=9000' > "$WORK/store.yaml"
grep -A3 '198.51.100.7/32' "$WORK/store.yaml" | grep -q 'port: 9000 }'
store --set storage.kind=gcs > "$WORK/store.yaml"
grep -A3 '198.51.100.7/32' "$WORK/store.yaml" | grep -q 'port: 443 }'
if store > /dev/null 2>&1; then
  echo "An object store without a port was accepted" >&2; exit 1
fi

helm template plim "$CHART" --set metrics.podMonitor.enabled=true \
  --set metrics.prometheusRule.enabled=true > "$WORK/metrics.yaml"
grep -q 'kind: PodMonitor' "$WORK/metrics.yaml"
grep -q 'alert: PlimsollResultsLost' "$WORK/metrics.yaml"

echo "== Images"
build() { docker build -q -f "infrastructure/docker/$1.Dockerfile" -t "$2:$TAG" . >/dev/null; }
build api "$REGISTRY/plimsoll-api"
build web "$REGISTRY/plimsoll-web"
build generator "$REGISTRY/plimsoll-generator"
build script-fixture plimsoll-script-fixture
build demo-target plimsoll-demo-target

echo "== Cluster"
kind create cluster --name "$CLUSTER" --wait 120s
created=1
kind load docker-image --name "$CLUSTER" "$REGISTRY/plimsoll-api:$TAG" \
  "$REGISTRY/plimsoll-web:$TAG" "$REGISTRY/plimsoll-generator:$TAG" \
  "plimsoll-script-fixture:$TAG" "plimsoll-demo-target:$TAG"

echo "== What the chart expects to find"
# Made here and gone with the cluster. Hex, so they need no escaping in a URL.
secret() { openssl rand -hex 24; }
ADMIN="$(secret)" OWNER="$(secret)" APP="$(secret)" S3="$(secret)" INSTANCE_TOKEN="$(secret)"
export INSTANCE_TOKEN
kubectl create namespace backing
kubectl create namespace plimsoll
kubectl -n backing create secret generic backing --from-literal=admin="$ADMIN" \
  --from-literal=s3.json="{\"identities\":[{\"name\":\"plimsoll\",\"credentials\":[{\"accessKey\":\"plimsoll\",\"secretKey\":\"$S3\"}],\"actions\":[\"Admin\",\"Read\",\"Write\",\"List\",\"Tagging\"]}]}"
kubectl apply -f "$HERE/backing.yaml"
kubectl -n backing wait --for=condition=Ready pod --all --timeout=240s

# As an administrator who is no superuser, which is all a managed service gives.
kubectl -n backing exec -i postgres -- psql -U postgres -v ON_ERROR_STOP=1 \
  -c "CREATE ROLE cloudadmin LOGIN CREATEROLE CREATEDB" \
  -c "ALTER DATABASE plimsoll OWNER TO cloudadmin"
kubectl -n backing exec -i postgres -- env OWNER_PASSWORD="$OWNER" APP_PASSWORD="$APP" \
  psql -U cloudadmin -d plimsoll -v ON_ERROR_STOP=1 -f - < infrastructure/postgres/roles.sql

kubectl -n plimsoll create secret generic plimsoll \
  --from-literal=databaseUrl="postgresql+asyncpg://plimsoll_app:$APP@postgres.backing.svc/plimsoll" \
  --from-literal=migrationDatabaseUrl="postgresql+asyncpg://plimsoll_owner:$OWNER@postgres.backing.svc/plimsoll" \
  --from-literal=redisUrl='redis://redis.backing.svc:6379/0' \
  --from-literal=jwtSecret="$(openssl rand -base64 48 | tr -d '\n')" \
  --from-literal=credentialKey="$(openssl rand -base64 32 | tr '+/' '-_')" \
  --from-literal=instanceToken="$INSTANCE_TOKEN" \
  --from-literal=s3Endpoint='http://objectstore.backing.svc:8333' \
  --from-literal=s3AccessKey=plimsoll --from-literal=s3SecretKey="$S3"

echo "== Install"
address() { kubectl -n backing get pod "$1" -o jsonpath='{.status.podIP}'; }
DEMO_ADDRESS="$(address demo-target)" FIXTURE_ADDRESS="$(address script-fixture)"
export DEMO_ADDRESS FIXTURE_ADDRESS GENERATOR_IMAGE="$REGISTRY/plimsoll-generator:$TAG"
helm install plim "$CHART" -n plimsoll --set image.tag="$TAG" \
  --set config.gitAllowedHosts=script-fixture.backing.svc \
  --set "generators.objectStoreEgress[0].cidr=$(address objectstore)/32" \
  --set "generators.objectStoreEgress[0].ports[0]=8333" \
  --set "generators.egress[0].cidr=$DEMO_ADDRESS/32" \
  --wait --timeout 6m
# The demo plan names its target "demo-target", so both namespaces that look
# the name up have to be able to.
for namespace in plimsoll plimsoll-generators; do
  kubectl -n "$namespace" create service externalname demo-target \
    --external-name demo-target.backing.svc.cluster.local
done

echo "== What a generator can reach"
kubectl apply -f "$HERE/isolation.yaml"
for _ in $(seq 60); do
  phase="$(kubectl -n plimsoll-generators get pod isolation -o jsonpath='{.status.phase}')"
  case "$phase" in Succeeded | Failed) break ;; esac
  sleep 2
done
kubectl -n plimsoll-generators logs isolation
[ "$phase" = Succeeded ]
kubectl -n plimsoll-generators delete pod isolation --wait=false

echo "== Permissions and pods"
PLIMSOLL_ENVIRONMENT=development uv run pytest apps/worker/tests/integration/test_kubernetes_cluster.py -q

echo "== A load test, end to end"
kubectl -n plimsoll port-forward service/plim-api 18000:80 >/dev/null &
forward=$!
for _ in $(seq 30); do curl -fsS -o /dev/null http://localhost:18000/readyz 2>/dev/null && break; sleep 1; done
uv run python "$HERE/journey.py" http://localhost:18000

echo "The chart installs, isolates its generators, and completes a run."
