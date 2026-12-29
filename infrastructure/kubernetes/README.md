# Deploying Plimsoll on Kubernetes

> [!NOTE]
> `make chart-test` installs this chart in a throwaway cluster, checks what a
> generator can and cannot reach, and completes a load test across two generator
> pods. CI does so on every change. It has not carried real traffic, been
> upgraded in place, or been tried on a managed cluster.

ADR-0003 chose Kubernetes-native generators. Docker is the development
runtime; this is the production one. The generator image is identical in both.

## What this chart does not do

It does not run Postgres, Redis, or the object store. A database as a chart
dependency is as disposable as the application in front of it, and the one
thing here that must not be disposable is the database. Point the chart at
what you already operate.

It creates no secrets. A password in `values.yaml` ends up in Git, in
`helm get values`, and in every CI log that renders the chart.

## Installing

First the database: PostgreSQL 15 or later, empty, owned by an administrator who
may create roles. It needs no extension and no superuser, so a managed service
will do.

```bash
OWNER_PASSWORD=... APP_PASSWORD=... \
  psql "$ADMIN_URL" -v ON_ERROR_STOP=1 -f infrastructure/postgres/roles.sql
```

`plimsoll_auth`, the role that may look past one organisation, cannot sign in. It
owns the few functions that find who is signing in and clear out expired rows.

Then the secret and the chart:

```bash
kubectl create namespace plimsoll

kubectl -n plimsoll create secret generic plimsoll \
  --from-literal=databaseUrl='postgresql+asyncpg://plimsoll_app:...@host/plimsoll' \
  --from-literal=migrationDatabaseUrl='postgresql+asyncpg://plimsoll_owner:...@host/plimsoll' \
  --from-literal=redisUrl='redis://host:6379/0' \
  --from-literal=jwtSecret="$(openssl rand -base64 48)" \
  --from-literal=credentialKey="$(openssl rand -base64 32 | tr '+/' '-_')" \
  --from-literal=instanceToken="$(openssl rand -hex 24)" \
  --from-literal=s3Endpoint='https://s3.example.com' \
  --from-literal=s3AccessKey='...' --from-literal=s3SecretKey='...'

helm install plim infrastructure/kubernetes/plimsoll \
  --namespace plimsoll --values my-values.yaml
```

```yaml
# my-values.yaml
ingress:
  enabled: true
  className: your-controller
  host: plimsoll.example.com
generators:
  objectStoreEgress:
    - cidr: 198.51.100.7/32 # the object store, as generators see it
      ports: [443]
  egress:
    - cidr: 203.0.113.0/24 # the systems under test
```

Without `objectStoreEgress` a generator cannot fetch its plan, and every run
fails. Addresses and ports are matched after a service address is translated, so for a
store inside the cluster give its pods' range and port, not its service's.

`instanceToken` creates organisations. Use it once, for the first, then remove it
from the secret. A generator pool on this cluster has `runtime: kubernetes` and
`image: ghcr.io/ultron13/plimsoll-generator:<tag>`.

The images are public, for linux/amd64, and signed:
[releasing](../../docs/releasing.md#checking-an-image) says how to check one. The
chart installs the version in `image.tag`. To use a registry of your own, set
`image.registry`.

Migrations run as a `pre-install,pre-upgrade` hook, so they complete before the
new pods start and a failed migration fails the release. Running them from an
init container would instead run them once per replica, concurrently, against
one database.

## Whichever cloud

Nothing in the chart belongs to one provider. It needs a Kubernetes that enforces
NetworkPolicy, PostgreSQL 15 or later, something that speaks Redis's protocol, and
somewhere to keep files: Amazon S3 or anything like it, Azure Blob Storage, or
Google Cloud Storage. [Storage](../../docs/storage.md) says what each needs, and how
to use the pod's own identity in place of a key.

The secret above is for a store that speaks S3. Leave out its three `s3` entries
when the pod's identity is used, or for Azure and Google.

## Two namespaces

Generators are created in `plimsoll-generators`, not alongside the control
plane. That separation does three things a single namespace cannot:

- A `ResourceQuota` caps load generation without capping the API. Without it, a
  test asking for more generators than the cluster has takes the cluster with
  it -- the control plane killed by the thing it controls.
- A generator cannot reach a control-plane service account.
- A `NetworkPolicy` denies generator egress by default. `generators.egress` is the
  most any generator may ever reach. Each run gets the part of it that its
  organisation permits, in a policy the worker makes before the run starts and
  removes after it ([ADR-0010](../../docs/adr/0010-the-network-decides-where-a-run-connects.md)).
  For a target that is a Service in the same cluster, permit its pods' network too.

The worker's own permissions are a `Role`, not a `ClusterRole`: create, delete
and list pods and their network policies in the generator namespace, and nothing
else. It cannot read
secrets in any namespace, cannot create pods beside the control plane, and
cannot touch nodes. `apps/worker/tests/integration/test_kubernetes_cluster.py`
asserts each of those against a live cluster.

## Why generators are bare pods

Not a Job, not a Deployment. Both exist to make work survive the loss of a
node, and invariant 6 says a generator must not: a Job retries under
`backoffLimit`, a Deployment reschedules, and either would restart a generator
mid-run. A restarted generator rejoins with an empty histogram and a fresh
ramp-up, so the run it rejoins reports numbers describing neither the old load
nor the new. Losing capacity is a result the system can report. Quietly
changing the experiment is not.

The pod name is derived from the run and the ordinal rather than generated, so
a worker that died between creating a pod and recording it collides on the
retry instead of silently doubling the load.

## Two workers

Each run is held by one worker at a time, through a lease in Redis that lapses if
the worker dies. A second worker shares the runs and picks up the first one's. A
rolling update is therefore safe.

## Verifying a cluster before trusting it

```bash
helm template plim infrastructure/kubernetes/plimsoll --namespace plimsoll \
  | kubectl apply --dry-run=server -f -
```

The runtime's own tests run against whatever cluster `kubectl` is pointed at,
and skip when there is none:

```bash
uv run pytest apps/worker/tests/integration/test_kubernetes_cluster.py
```

NetworkPolicy is enforced by the cluster's network plugin, and one that ignores
it accepts the object and enforces nothing. `test/isolation.yaml` stands where a
generator stands and says what it can reach.
