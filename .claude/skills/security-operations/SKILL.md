---
name: security-operations
description: "Work as Plimsoll's SecOps: security events, alerts, audit trail and SIEM feed, incident response, a leaked key, a vulnerability report, dependency or workflow scanning, or the supply chain of a release."
---

# Seeing it, and answering

`security-review` is about not letting it happen. This is about noticing and answering.

## Events

- A refusal is an event as much as a change: a failed sign-in, a throttled caller, a refused target, a replayed refresh token.
- Log it, count it, and audit it when it has an organisation. Write the audit row in its own transaction if the request is about to be rolled back.
- Never put an email, address, token or run id in a metric label. Say who by id, and for a key by the key's id.
- `services/security_events.py` is where a refusal is recorded, after the answer and apart from it: a sign-in must take as long for an account that exists as for one that does not. What belongs to no organisation is only counted.
- What can be repeated at will makes one event for a stretch of time and a count for each, or whoever is refused fills the database.
- Whoever comes from a provider is found by issuer and `sub` in `user_identities`. An address finds only somebody whom the provider has not named yet: an address is given to somebody new, an id is not.
- For whom the identity provider is the only way in is decided in one place, `PROVIDER_ONLY` in `apps/api/plimsoll_api/repositories/users.py`. A new way to sign in or to go on asks it as well.
- How long a session lasts is decided in `apps/api/plimsoll_api/services/refresh.py` when it is carried on, and an access token never outlives it. A new way to sign in says there whether somebody else vouched for the person, and until when that is good.
- `plimsoll_auth_failures_total{reason}` counts who did not get in, `plimsoll_refused_total{reason}` what somebody signed in did not get.
- An event for a receiver is a row (`services/outgoing.py`), written in the transaction it is about. Never publish one to Redis. The worker sends them in order and forgets one only when the receiver has it.
- An event nobody can receive is not detection. A new one gets a line in `docs/operations.md` saying what to do about it.

## Incidents

1. **Stop load first**, if any is going where it should not: cancel the runs, then block the generators' way out.
2. **Leaked key:** revoke it, read what it did in `GET /api/v1/audit-logs`, cancel its runs, issue a narrower one that expires, find the leak. For somebody's password, it is *New password* under *People*: that ends their sessions too. Somebody who left counts as one: deactivating them does not revoke the keys they made, and *People* lists those.
3. **Unauthorised target:** keep the run's snapshot, commit and logs, tell the owner of that system, add the case to the policy's tests.
4. **Vulnerable dependency:** is it reachable? Patch, release, publish an advisory. An exception has an owner and an end date.
5. **A release that is not ours, or signing misused:** disable the workflow, revoke tokens, name the bad digests, publish a new version. Never overwrite one.
6. Never delete evidence. Afterwards, a test that would have caught it.

## Supply chain

- Actions by commit hash, images and jars by checksum. Workflow tokens read only, except the job that publishes. `docs/releasing.md` has the rest.
- `make secrets-test` and `make workflows-test` are what CI runs. A published sample value goes in `.gitleaks.toml` by its value, never by its file, and into `PUBLISHED_VALUES`. A real one is revoked first and removed second.
- One scanner for one job; `docs/tools.md` says which.
- A report from outside arrives through GitHub's private reporting. Check that it is switched on.
- **This repository is public.** An unfixed hole is told to the owner privately. It does not go in an issue, a pull request, a commit message or a skill until the fix is out.
- Scan and attack only the local stack.
