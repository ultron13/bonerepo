# Operations

Running Plimsoll, and getting it back when something goes wrong.

## Backup

```bash
make backup                 # into backups/<timestamp>
make backup DEST=/mnt/nfs/plimsoll-2026-08-20
```

Three parts, because any one of them alone is useless:

| Part | Why |
| --- | --- |
| `roles.sql` | The cluster roles. The database dump grants to `plimsoll_app`, `plimsoll_owner`, and `plimsoll_auth` 298 times and creates none of them — a restore onto a fresh cluster fails on every grant without this. |
| `plimsoll.dump` | Schema, data, and row-level-security policies. Custom format, so a restore can be parallel and selective. |
| `objects/` | Plan bundles and run artifacts. Not in Postgres, and a run whose JTL is gone cannot be re-analysed. |

**Redis is deliberately absent.** It carries work in flight, and the reconciler
rebuilds its view from the database on the next tick. Restoring a stale queue
would replay decisions the database has already moved past.

**Room for it.** A backup is as large as every file that is kept, and up to the size of the
database. It asks first, and writes nothing when that is not free. Nothing here removes old
ones: do it yourself, and keep some on another machine. Files older than
`PLIMSOLL_ARTIFACT_RETENTION_DAYS` are cleared from the store, and a shorter time makes both
smaller.

## Restore

```bash
./scripts/restore.sh backups/20260820T190000Z --into plimsoll
```

Roles first, because every grant in the dump names one. The database next.
Objects last: an artifact nothing references is harmless, while a run that
references a missing artifact is not.

The script refuses a database that already holds runs unless `FORCE=1` is set.
A restore aimed at the wrong environment is the expensive mistake here, and it
is always made in a hurry.

**Room for it.** It looks first, and changes nothing when there is too little: for the
database, as much again for its journal (up to a gigabyte), and the files that are not in the
store yet. What is there now and gets replaced counts as free. The size of the database is in
the backup since 0.1.18; for an older one it is estimated from the dump. `SKIP_ROOM=1` goes on
all the same. Files that are there already stay, so a second try is shorter.

**A whole backup.** It looks at that first as well, and changes nothing when something is
missing: the `MANIFEST`, which a backup writes last, a part of the dump, or files. The dump is
read to its end, which takes a while for a large one. A backup of 0.1.18 or before does not say
how many files it has, so only the rest is looked at. `SKIP_WHOLE=1` restores what there is.

### Files that an earlier restore left out

Up to 0.1.8 a restore brought the database back and no files. The backup has them. This puts
them into the storage and changes nothing else. A file never changes once it is written, so
one that is there already stays as it is.

```bash
tar -C backups/20260820T190000Z/objects -cf - . | \
  docker compose -f infrastructure/docker/docker-compose.yml exec -T api sh -c \
  'rm -rf /tmp/files && mkdir /tmp/files && tar -C /tmp/files -xf - &&
   python -m plimsoll_api.objects import /tmp/files; rm -rf /tmp/files'
```

It says how many it copied. On an install made with `server.sh`, use
`infrastructure/single-server/server.sh compose` in place of the `docker compose -f ...` part.

## Proving the backup works

```bash
make restore-drill
```

An untested backup is not a backup. The drill takes one, restores it into a
scratch database, and compares the two on the things whose loss would matter:

```
  ok       test_runs    357
  ok       metrics      23224
  ok       audit        2916
  ok       policies     36
  ok       isolation    refuses an unscoped read
```

That last line is the one to watch. A restored database that came back without
its row-level-security policies would read perfectly clean and leak across
organisations. The drill sets the runtime role and confirms an unscoped read
still returns nothing.

Run it on a schedule, not after an incident.

## What a restore does not bring back

- **Runs that were in flight.** A restored run in `RUNNING` has no containers
  behind it. The reconciler marks its generators lost once their heartbeats age
  out, and the run fails as capacity loss rather than reporting a result it
  never measured.
- **Generator containers.** They are disposable by design and are recreated per
  run. Any that survive the incident are adopted or reaped by the worker.
- **Redis streams.** See above.
- **Metric windows past their retention.** They are restored, and the worker
  clears them within the hour. To look at old windows in an old backup, lengthen
  `metrics_retention()` (below) before starting a worker. Verdicts and merged
  summaries are kept whatever their age.

## Leaving TimescaleDB

Versions up to 0.1.2 needed it. Nothing does now, and the next migration copies
the metrics into an ordinary table. It locks that table while it does, so take a
backup, let runs finish, and have free space for a second copy of it.

1. Upgrade as usual, on the server you have. It must still have TimescaleDB:
   the migration has to read the old table.
2. As an administrator, in Plimsoll's database: `DROP EXTENSION timescaledb;` and
   `ALTER ROLE plimsoll_auth NOBYPASSRLS;`. Both are refused or harmless if done
   too early: the first says what still depends on it.
3. Back up. That backup restores onto any PostgreSQL of the same version or
   later. One taken before step 2 needs a server with TimescaleDB.

**The development stack** now uses the stock image and a new volume, so
`make dev` starts empty. The old data is untouched, in the volume whose name ends
in `_pgdata`. `make dev-down` does not remove it; `docker volume rm` does.

## Creating an organisation

Bringing a tenant into being cannot be authorised from inside a tenant,
because there is nobody in it yet. It takes an operator's credential — the
same shape as running a migration or rotating a key — rather than one the
product issues.

```bash
curl -X POST https://plimsoll.example.com/api/v1/organizations \
  -H "authorization: Bearer $PLIMSOLL_INSTANCE_TOKEN" \
  -H 'content-type: application/json' \
  -d '{"name": "Acme", "slug": "acme",
       "adminEmail": "ada@acme.example.com", "adminName": "Ada Boss"}'
```

The response carries a temporary password for that first administrator, once.
They choose [their own](#passwords) when they first sign in, and can then invite everybody else
and configure single sign-on.

**The route refuses unless `PLIMSOLL_INSTANCE_TOKEN` is set**, and refuses
even a correct-looking value when it is not. A default would be a way into
every deployment that never set one.

Deliberately not a role. A `SUPER_ADMIN` able to reach across organisations
would need a path around row-level security, and row-level security is the
tenant boundary. This token can create an empty organisation and its first
administrator; it cannot read anybody's data, because row-level security does
not care what created a row.

The slug is what somebody types to reach their identity provider, so it must
survive a URL: lower-case letters, digits and hyphens.

## What is kept, and for how long

Nothing here grew without a bound until it was made to, and the three answers
are deliberately different.

**Metrics** are cleared by the worker, hourly, once they are ninety days old.
Set `PLIMSOLL_METRICS_RETENTION` before the first migration to begin with
something else: `30 days`, or `never`. Afterwards, change it as the schema's
owner:

```sql
CREATE OR REPLACE FUNCTION metrics_retention() RETURNS interval
  LANGUAGE sql IMMUTABLE SET search_path = pg_catalog
  AS $$ SELECT '30 days'::interval $$;   -- NULL::interval keeps them for ever
```

An hour-long test at five
hundred virtual users writes a row per transaction per generator per window,
so this is the table that fills a disk. What ages out is the per-window
detail; the runs, their SLA verdicts and their merged summaries are ordinary
rows and are kept — those are the results, and what goes is the working.

They are not compressed. The extension that would do it refuses a table with
row-level security, which is the tenant boundary, and most managed services do
not offer it anyway ([ADR-0008](adr/0008-any-postgresql-will-do.md)).

**Sign-in sessions** are cleared by the worker, hourly. A refresh family is
written on every sign-in and its history grows once per rotation; neither is
read after the family is dead. A revoked family is kept a week, because
revocation is the theft signal and somebody investigating one wants it still
there.

**Audit logs are never deleted**, deliberately. They are a compliance record,
and an organisation that needed seven years and got ninety days finds out at
exactly the wrong moment. They are small — a few hundred megabytes a year at
enterprise volumes — and the webhook export above exists so the durable copy
can live in a system built for keeping things. If a retention rule is required,
it is a decision to make explicitly rather than a default to inherit.

## Sending events to a SIEM

An organisation subscribes to what happens here. `audit.*` is the whole trail,
which is what a SIEM wants.

```bash
curl -X POST https://plimsoll.example.com/api/v1/webhooks \
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"url": "https://siem.example.com/plimsoll", "events": ["audit.*"]}'
```

The response carries a secret, once. Every delivery is signed with it:

```
x-plimsoll-signature: sha256=<hmac>
x-plimsoll-timestamp: <unix seconds>
```

The signature covers `"<timestamp>." + body`, so a receiver checking it is also
checking the age. Reject anything older than a few minutes; a signature that
does not cover the timestamp lets a captured delivery replay for as long as the
secret lives. `plimsoll_api.security.webhooks.verify` is the procedure, and is
what the tests use.

**A URL must be https and must resolve to a public address.** A webhook URL is
supplied by a tenant and fetched by the control plane, which is the shape of
every server-side request forgery there has ever been — the metadata endpoint
that hands out cloud credentials is one HTTP request away from anything that
can be made to fetch a URL. The host is resolved, every address it answers with
is checked, and the delivery connects to a checked address rather than
resolving the name a second time. A name that answers publicly when it is
checked and privately when it is used is the whole attack.

`PLIMSOLL_WEBHOOK_ALLOW_PRIVATE_ADDRESSES` permits private addresses, because
an on-premises SIEM is a real deployment. It belongs on a single-tenant
install: on a shared one it lets any organisation point a webhook at anything
the control plane can reach. Loopback and link-local stay refused either way.

**A receiver that is away misses nothing.** An event is written with the change it is
about, and is kept until the receiver answers 2xx. They go in order: the first that does
not arrive holds the rest, and is tried again after five seconds, and at least every five
minutes. A 400, 413, 415 or 422 is the receiver saying that it read this event and does
not want it, so it is dropped and the next one goes. Any other answer keeps it.

An event may arrive twice, when the answer to the first was lost. `x-plimsoll-delivery`
is the same both times, and so is `id` in the body.

**After three days away, or a 410, the subscription is suspended** and what waited is let
go. So is one whose address now points inside the network. `GET /api/v1/webhooks` says
how many events wait, since when it fails and why.
`POST /api/v1/webhooks/{id}/resume` starts it again; what happened in between is in the
audit log.

### What is refused

A refusal is an event too, so an attack can be seen while it happens.

| Event | When | What to do |
| --- | --- | --- |
| `audit.auth.sign_in_refused` | A wrong password for an account that exists | One is a typing mistake. Many, from one address: block it |
| `audit.auth.sign_in_throttled` | The throttle closed on that account. Once in fifteen minutes | Ask whose account it is. Block the address |
| `audit.auth.session_replayed` | A session that was already used was presented again | It is ended. [Give them a new password](#passwords), and read what the account did |
| `audit.auth.sso_refused` | The identity provider's answer did not hold | Usually a setting. Many: look at the provider's own log |
| `audit.auth.sso_groups_left_out` | Somebody is in more groups than the provider sends, and it sent none. Their role stayed as it was | [Tell the provider which groups to send](#single-sign-on). Until then, leaving the administrators' group changes nothing for them |
| `audit.auth.sso_another_person` | Somebody came with the address of a person who is known, and is another account at your provider | Look under *People*, and ask who it is |
| `audit.auth.sso_known_anew` | Somebody came with another id than before, after the client ID was changed, and was known by their address | Right after such a change, nothing. Look whether it was somebody who has the address of a person who left |
| `audit.auth.sso_roles_changed` | A sign-in gave somebody a role or took one, because their groups changed. It says which | Nothing, if you expected it |
| `audit.organization.group_added`, `group_changed` | A group was given a role in the whole organisation | With `ORG_ADMIN`, ask who did it: everybody in that group administers |
| `audit.run.target_refused` | A run was aimed where it may not go | Ask who started it |
| `audit.caller.throttled` | A person or a key went over its rate. Once a minute | A loop in a script, or a key that leaked |
| `audit.webhook.suspended` | A receiver was given up on | Mend it, and resume it |

`actorId` is the person who acted and `apiKeyId` the key. Both are empty for a refused
sign-in, because nobody knows who that was: `entity` is the account it was tried on, and
`address` where it came from. An address is only as true as your proxy: see
`PLIMSOLL_TRUST_PROXY_HEADERS`. It is left out when the person's address has an account in
more than one organisation here and the sign-in named none: each is told that its account was
tried, and not where somebody else's person is. The API's own log has it, for whoever runs the
deployment. The audit log has the same as the event, and
`GET /api/v1/audit-logs?apiKeyId=` is all that one key did.

A wrong password for an account that does not exist, and an API key that is none, belong
to no organisation. They are counted, in `plimsoll_auth_failures_total`, and in nobody's
trail.

## Passwords

Whoever signs in through an identity provider has their password there. This is for everybody
else.

- **The first one** is made by Plimsoll, shown once to whoever invites somebody, and opens nothing
  by itself: at the first sign-in its owner chooses their own. A script that signs in with a
  temporary password gets `403` and `PASSWORD_CHANGE_REQUIRED`, and sends `newPassword` with it.
- **To change it:** *Your password*, on the first page. Every other session of theirs ends.
- **When it is forgotten,** an administrator presses *New password* beside them under *People*.
  The old one stops working at once, and they are signed out. What they have open ends within
  fifteen minutes. Do the same when somebody else knows it.
- **When nobody can sign in** who administers the organisation, it is done on the server:

```bash
./infrastructure/single-server/server.sh new-password you@example.com        # one server
kubectl -n plimsoll exec deploy/plimsoll-api -- \
  python -m plimsoll_api.new_password --email you@example.com                # Kubernetes
```

  With `--administrator` they become an active administrator as well, with a password that works
  beside the identity provider. That is the way in when the provider is gone.

A password has at least twelve characters, and no rules about signs. Both ways are in the audit
log, as `auth.password_changed` and `user.password_replaced`; one from the server has
`"from": "server"` and nobody's name. Ask who did it when you did not expect one.

**Somebody who works for two organisations** on one installation has an account in each, with a
password of its own, and may have the same address in both. The password decides which one opens.
If it is the same in two, the page asks which, and tells nobody of it who does not know the
password. The command above then needs `--organisation` as well, with its short name.

Accounts from before this version keep their passwords, also those they were given.

## Single sign-on

An organisation configures one identity provider. Anyone with `admin.system`
can, and it is written to the audit trail either way.

```bash
curl -X PUT https://plimsoll.example.com/api/v1/identity-provider \
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{
        "issuer": "https://login.example.com",
        "clientId": "plimsoll",
        "clientSecret": "...",
        "groupsClaim": "groups",
        "adminGroup": "plimsoll-admins",
        "allowedDomains": ["example.com"]
      }'
```

The response carries `startUrl` — the link to publish internally. Register
`https://<your-api>/api/v1/auth/oidc/callback` as the redirect URI at the
provider; it must match to the character.

Only an issuer is configured, because every endpoint below it can move and the
provider is the only thing that knows where they are now. Reachability is
checked before the configuration is stored, so a provider that cannot be
reached fails for the administrator setting it up rather than for the first
person trying to sign in.

**`allowedDomains` has no default and cannot be empty.** A provider that has
not said which domains it speaks for should not be able to create an account
for any address at all. An address outside the list gets no account, however
valid its token.

**An unverified email address gets no account either.** That is the route
somebody who can register at the provider would use to choose a colleague's
address and inherit their account.

**Group membership is authoritative in both directions.** Somebody added to
`adminGroup` becomes an administrator on their next sign-in; somebody removed
from it stops being one. Honouring it only in the granting direction would mean
the group controls promotion and nothing controls demotion. The last active
administrator is still protected — otherwise a group edit at the provider could
leave an organisation with nobody able to fix the configuration that caused it.

**A provider that leaves the groups out has not said that there are none**, and nobody's role
changes on it. Entra ID does that for somebody in more than 200 groups. Tell it which to send,
as below. Until then, take administration from such a person under *People*.

**A role that you give under *People* stays** until somebody changes it. The one exception is
an administrator, who comes from the group alone when one is set. *Not chosen* takes your
choice back, and then their groups decide.

**Any other group can have a role too:**

- in the whole organisation, under *Single sign-on*, *Roles in the organisation*. There you also
  choose what somebody is without a role: a viewer, or a guest, who sees no open project until
  somebody lets them in;
- in one project, on its page under *Who can see it*. The project's administrators do that.

Write the group exactly as your provider sends it. If you signed in through the provider in the
last hour, your own groups are there to pick from. For an id, give a name to show beside it.

A group counts from each person's next sign-in, and the page says how many came by it. The
highest role that somebody has counts, and 30 days after their last sign-in one from a group
ends. **Whoever left a group keeps the role until they sign in again.** *Deactivate* acts at
once.

**After 12 hours the provider is asked again** who somebody is, as soon as any group has a role,
the administrators' group too. Under *Single sign-on* you can choose from 1 hour to 14 days. It
counts for sessions that are open as well. At most
providers it is one click, and leads back to the page where somebody was. Without a group that
has a role it is 14 days.

**Whoever has signed in through the provider no longer comes in with a password**, if they were
invited with one before. The page sends them to the provider, which says whether they still may
and which groups they are in. While the provider is away they cannot sign in.

**Keep one administrator who does not need the provider**, for the day it breaks: invite an
address under *People* that never signs in through it, and keep its password safe. They can turn
single sign-on off, and passwords work again for whoever had one. Without such an account there is
[the server's way in](#passwords). An administrator whose role was chosen under *People* keeps
their password too when they come through the provider, but only while no group gives
administration: with one, coming through the provider ends what was chosen by hand.

For a script, `/api/v1/organization-groups` and `/api/v1/projects/{id}/groups` do the same.

**An address that somebody new has.** Somebody is known by your provider's own id for them. If
an address comes with another id, nobody gets in, and *People* asks an administrator:

- *Still …*: the account was made anew at your provider. They get their account here back.
- *Somebody new*: the account here is deactivated and lets go of the address. Whoever has it now
  gets one of their own at their next sign-in, with nothing of the one before.

Ask the person before you answer: the first gives them everything that the account may do.

**Before you change the client ID.** Entra ID gives everybody another id for each application, so
with a new `clientId` everybody is known by their address once more, until they have signed in.
In that time somebody new with an old address comes into the account of whoever had it, and
nobody is asked. So *deactivate* whoever has left first, under *People*. Afterwards the audit log
has `auth.sso_known_anew` for each person who came with another id than before. Another issuer
does the same, and leaves no such line.

**Before you turn single sign-on off**, the page says who has no password and could no longer
sign in. Make sure that an administrator with a password is left.

**Microsoft Entra ID** needs three settings in its app registration, under *Token
configuration*. Nobody can sign in without the first two:

- the optional claims `email` and `xms_edov`, for the ID token. The second says that the
  domain of the address was proven by your tenant. Entra ID never sends `email_verified`;
- the groups claim, with *Groups assigned to the application*. It sends the ids of groups, so
  `adminGroup` is an id as well.

The issuer is `https://login.microsoftonline.com/<tenant id>/v2.0`, with the id of your tenant
and not `common`.

**Okta**: use the address of your organisation, `https://<you>.okta.com`, as the issuer. In the
application's sign-on settings add a groups claim named `groups` with a filter, for the ID
token. Okta says only at its `/userinfo` whether an address is verified, and Plimsoll asks
there.

**Google** works with the issuer `https://accounts.google.com`. Only accounts of a Google
Workspace organisation and `@gmail.com` get in: anybody can make a private Google account with
the address they have at work, and keep it when they leave. Google sends no groups, so do not
set `adminGroup`. Give roles by hand under *People*.

These three are tried against stand-ins that behave as the providers' documentation says, and
not yet with real accounts. If yours behaves otherwise, please open an issue.

Accounts created this way have no password. `password_hash` is NULL, and
authentication refuses that, so there is no local credential to guess rather
than an unknown one.

Deactivating a user through `/api/v1/users/{id}/deactivate` also stops them
signing in through the provider. Offboarding that a second sign-in route walks
around is not offboarding. A live view they have open closes within seconds. Anything
else they had open ends with their access token, fifteen minutes later at most.

**The API keys they made go on working**, because a build pipeline may depend on one, and they
may have a copy. *People* lists them under whoever is deactivated, and *API keys* says who made
each. Revoke the ones that no pipeline needs. Replace the others: create a new key, store it in
the pipeline, revoke the old one. Begin with a key that administers the organisation, which can
invite people and make more keys. A key that was made with a key counts as made by the same
person.

A sign-in has to end in the browser it began in, within ten minutes. If everybody is told
that it "was not started in this browser", the link they start from has another host than
the redirect URI above, or a proxy drops cookies on the way back.

The issuer must be `https://`. `PLIMSOLL_OIDC_ALLOW_INSECURE_ISSUER` relaxes
that and exists for the development fixture, which is a container on a private
network with no certificate. Anything on the path to a plain-HTTP provider can
rewrite its discovery document, and with it the keys every identity token is
checked against. The same holds for every address in that document.

**A provider on a private network has to be named** in `PLIMSOLL_OIDC_ALLOWED_HOSTS`, or
`config.oidcAllowedHosts` in the chart: its host, and any other host its discovery document
names. The issuer is an administrator's to choose and the API connects to it from inside
your network, so by default it may only be public. A host on the list may also be behind
your outgoing proxy; every other one is connected to directly.

## Rotating the credential key

`PLIMSOLL_CREDENTIAL_KEY` encrypts the credentials table. A key that cannot be
rotated is a key that cannot be leaked safely, and until recently changing it
made every stored credential permanently unreadable.

**Deploy first.** A version that understands per-key references has to be
running before anything is re-encrypted. Rotating underneath an older build
leaves rows it refuses to open — verified the hard way while building this.

Then:

1. Put the new key in `PLIMSOLL_CREDENTIAL_KEY` and move the outgoing one into
   `PLIMSOLL_CREDENTIAL_KEYS_RETIRED`. Restart. Everything still opens: a
   retired key still decrypts what it wrote.
2. Re-encrypt:

   ```bash
   PLIMSOLL_ROTATION_DATABASE_URL=postgresql+asyncpg://plimsoll_owner:...@host/plimsoll \
     uv run python scripts/rotate-credential-key.py
   ```

3. Remove the retired key and restart. Nothing references it any more.

Between steps one and three the deployment holds both keys, which is the point:
a rotation that requires an outage is a rotation that does not happen.

The script needs an operator connection rather than the application's.
Row-level security is forced on every tenant table — it applies to the table
owner too, and only a superuser is outside it — so a job that touches every
organisation's rows uses the same class of credential `pg_dump` does. Nothing
reachable from the application can read across organisations, maintenance
included.

## Health and metrics

| Endpoint | Purpose |
| --- | --- |
| `GET /healthz` (API) | Liveness |
| `GET /readyz` (API) | Readiness — Postgres, Redis, object store |
| `GET /metrics` (API, :8000) | Requests by route and outcome, latency |
| `GET /healthz` (worker, :9100) | Liveness — unhealthy when reconciliation stalls |
| `GET /metrics` (worker, :9100) | Ticks, decisions, failures, windows written |

### Being told

[`alerts.yaml`](../infrastructure/kubernetes/plimsoll/files/alerts.yaml) has the
alerts worth having. With the Prometheus Operator, turn on
`metrics.podMonitor.enabled` and `metrics.prometheusRule.enabled` in the chart.
Without it, give Prometheus the file under `rule_files`, and point it at port 8000 of
the API and port 9100 of the worker. For Grafana, import
[`plimsoll-health.json`](../examples/grafana/plimsoll-health.json).

| Alert | What to do |
| --- | --- |
| `PlimsollNoWorker` | Nothing starts, stops or judges a run. Start one. Generators end their load by themselves, on time |
| `PlimsollWorkerStalled` | Restart it. It reads its state from the database, and half-made runs are adopted by whoever comes next |
| `PlimsollResultsLost` | The worker's log names the run and the reason. That run says it is incomplete: `summary.missingSamples` holds how many, and `plimsoll` exits 4. Its `results.jtl` files are whole |
| `PlimsollResultsBehind` | Look at the database first, then add a worker |
| `PlimsollWorkerFailing` | The stage says where. The log has the error |
| `PlimsollRunsIncomplete` | Look for generators that were evicted or killed for memory: `kubectl -n plimsoll-generators get events` |
| `PlimsollApiErrors` | `/readyz` says which dependency is away |
| `PlimsollApiSlow` | Usually the database. The dashboard says since when |
| `PlimsollSignInsRefused` | The throttle is already slowing it. `auth.sign_in_refused` in the audit log has the address. Block it at the proxy |
| `PlimsollSessionReplayed` | That session is over already. Ask whose it was, [give them a new password](#passwords), and read what they did in the audit log |
| `PlimsollReceiverAway` | The worker's log says why. What waits for it is kept for three days |
| `PlimsollReceiverSuspended` | `GET /api/v1/webhooks` says why. Mend the receiver, then resume it |

**Versions up to 0.1.3 lose measurements when two workers run**, which is what the
Helm chart starts by default, and do not say so. The worker's log says
`metric message(s) could not be written`. Until you upgrade, run one:
`--set worker.replicas=1`. Results already recorded cannot be repaired from the
database, but every generator's `results.jtl` is complete.

## When a Git host has new SSH keys

Repositories over ssh stop with "The Git host showed another SSH key than the one it is
known by". That is meant: it is also what somebody in between looks like. Read the new
fingerprint where the Git host publishes it, and only then forget the old one, under Targets
and secrets or with `DELETE /api/v1/credentials/{id}/host-keys`. The next use remembers what
the host shows, and the page then has the fingerprint to compare. `audit.credential.host_keys_forgotten`
says who did it.

## Settings that matter in production

The environment is production unless `PLIMSOLL_ENVIRONMENT=development` says
otherwise, and in production the API and the worker refuse to start with a short
signing secret, a malformed key, or any sample value from this repository.

| Setting | Why |
| --- | --- |
| `PLIMSOLL_MIGRATION_DATABASE_URL` | For the migration job only. Its role can switch row-level security off |
| `PLIMSOLL_GIT_ALLOWED_HOSTS` | Git servers on private addresses or plain http. Every other repository must be public https or ssh |
| `PLIMSOLL_OIDC_ALLOWED_HOSTS` | Identity providers for single sign-on on private addresses. Every other one must be public |
| `PLIMSOLL_TRUST_PROXY_HEADERS` | `true` only behind a proxy that sets `X-Forwarded-For`; otherwise callers choose their own address. The API believes whoever reaches port 8000, so let nothing but the proxy and what you trust reach it: generators have port 8001 |
| `PLIMSOLL_SSO_STARTS_PER_MINUTE` | Single sign-ons that may be begun from one address each minute. 120. Raise it for an office of thousands behind one address |
| `PLIMSOLL_RUNS_PER_MINUTE` | Runs an organisation may start each minute. 30 |
| `PLIMSOLL_REQUESTS_PER_MINUTE` | Requests one caller may make each minute. 1200 |
| `PLIMSOLL_GUARD_IMAGE` | Docker only. The image of the containers that keep generators to their targets. The worker's own, unless it cannot tell which that is |

## Telling people

An administrator adds Slack, Teams or email under **Notifications**, for one project or
all. Plimsoll sends a first message at once, and refuses the channel if it does not
arrive. When a run ends, each is told which limits broke, by how much, and where to
look: for problems only, or for every run. A cancelled run is not news.

A message that does not arrive is tried five times in half an hour, and the page says
why the last one failed. A channel hears of a run once, or in rare cases twice, if a
worker dies at that moment.

Slack and Teams need no setting here. Email needs a mail server: `PLIMSOLL_SMTP_HOST`,
`_PORT`, `_USER`, `_PASSWORD`, `_FROM` and `_SECURITY` (`starttls`, `ssl` or `none`), or
`mail` in the chart. On an installation that several organisations share, set
`PLIMSOLL_NOTIFICATION_EMAIL_DOMAINS` as well. `PLIMSOLL_PUBLIC_WEB_URL` is what the link
in each message begins with.

The API and the worker both connect out: to `hooks.slack.com`, to Microsoft's
`*.logic.azure.com` or `*.api.powerplatform.com`, and to the mail server.

**Results in GitHub** need no setting either. The worker connects to `api.github.com`, or to
your own GitHub server, which must be in `PLIMSOLL_GIT_ALLOWED_HOSTS` if its address is
private. The project's page says why a result did not arrive: most often a token that ran out.

## Where runs may connect

Each run reaches what its organisation permits and nothing else, and does not start
if that cannot be arranged ([ADR-0010](adr/0010-the-network-decides-where-a-run-connects.md)).

| The run says | Do this |
| --- | --- |
| A schedule "did not start" | Its page says why, and so does every channel that is told of the project's runs. See [schedules](#schedules) |
| "outside the targets this project may use" | The organisation permits it and this project does not have it. An administrator changes that on the project's page |
| "may have … at once", "may run one for …" | A ceiling of the project or the organisation. Wait for the other runs to end, or have an administrator raise it |
| "No target is within what this cluster lets generators reach" | Widen `generators.egress` in the chart. For a Service in the cluster, also permit its pods' network as a target |
| "The worker may not create network policies" | Upgrade the chart together with the images |
| "The run's network limits could not be applied" (Docker) | The host's kernel needs iptables support. The rest of the message is iptables' own |
| Connections refused at once, to a host you permitted by a suffix | Permit it by its exact name |

On Kubernetes, look at one with
`kubectl -n plimsoll-generators get networkpolicy plimsoll-run-<run id> -o yaml`. On
Docker, `docker ps --filter label=plimsoll.guards` lists the containers that hold the
rules. Do not remove one: the rules stay, and stop following a target that moves.

## When something stops

- **A worker dies.** Another picks its runs up when the lease lapses. With only
  one worker, that happens when it returns.
- **Redis does not answer a worker for a moment.** The worker goes on and asks again. When it
  still has no answer after 30 seconds, it stops working on its runs, because another worker may
  have them by then, and goes on when Redis is back. `plimsoll_worker_failures_total{stage="lease"}`
  counts how often no answer came.
- **The API restarts.** Generators keep going, reconnect, and send what was not
  acknowledged. Repeats are recognised and counted once.
- **The control plane is away for more than a minute.** Generators stop their own
  load, because nobody could tell them to.
- **The disk of a generator's machine fills up.** The generator stops while there are still 64 MB,
  and the run fails and says so. Results that do not fit are lost, and JMeter does not say it.
- **Docker or the cluster does not answer the worker.** A run that cannot get its generators
  fails after ten minutes and says so. One that was under way still gets its verdict. Its
  generators are told to end through the API; the worker tries to remove them for an hour. The
  same happens with a pool for Kubernetes on an installation that has only Docker.
- **The limits on where a run may connect are refused.** The run is not started. It fails after
  five minutes, and the worker's log has the answer that it got.

## Schedules

The worker starts them. There is nothing to set up, and no extra service.

- **Once for each of its times**, however many workers there are and whenever one is
  restarted: the database refuses a second run for the same schedule and moment.
- **The clocks change.** Nine in the morning in Berlin is that all year. A time that is
  skipped in spring runs an hour later by the clock; one that comes twice in autumn runs
  once.
- **It cannot start**: it is tried again each minute for fifteen minutes, because
  generators may be busy or Git away. Then it waits for its next time, the page of the
  test says why, and the channels that are told of the project's runs are told.
- **No worker was running**: a run up to fifteen minutes late is started. A later one is
  not. A test meant for the night should not begin in the morning.
- **The one before has not ended**: it is not started beside it.
- **Whose it is**: whoever made it, or last turned it on, with what they may do on the
  day, in that project. When they leave or lose it, it turns itself off and says so. An API key cannot make one.
- **Deleting a test** ends its schedules.
