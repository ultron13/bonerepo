---
name: security-review
description: "Review or change anything security-sensitive in Plimsoll: target policy, authentication, sessions, tokens, SSO, stored secrets, webhooks, outbound requests, tenancy, or headers. Use before merging changes in these areas."
---

# Security review

This product sends large amounts of traffic at addresses its users type in, and stores their secrets. Assume a hostile tenant and a hostile test plan.

## Target policy (ADR-0007)

- One implementation, `plimsoll_contracts/targets.py`, used by preflight and again by the agent.
- It rejects. It never merely warns, an empty allowlist permits nothing, and there is no switch that permits everything.
- A host that cannot be worked out before the run is a refusal.
- Loopback, link-local and metadata addresses are blocked whatever the allowlist says.
- A project has less than its organisation and never more. `services/limits.py` works out the one list everything after it reads; do not read `target_policies.allowlist` for a run anywhere else. Raising a limit takes `ADMIN_SYSTEM`, never `PROJECT_WRITE`.
- `elements.py` lists what a plan may be made of. New to it is refused. Add one only after reading where it connects: its host goes to the policy, or it is `CONTAINED`.
- **The network is the boundary** (ADR-0010): `limit_egress` on both runtimes, before START. The checks above are there to say no early. Never let a run start without it, and never open a range to every run.
- What makes the rules is ours and not the pool's image, and nothing in a generator may hold `NET_ADMIN`.

## Libraries that connect by themselves

Apprise sends to Slack, Teams and mail, and would send to any address it is given. `ChannelInput` holds each kind to its own hosts, and `notifying/send.py` to its own plugin, with redirects off. Another kind needs both. Anything whose address a tenant can choose freely goes the way of webhooks instead: resolve, check, connect to that address.

## Checklist

- [ ] Permission checked on the server, and a test for the role that must be refused
- [ ] Tenant isolation holds with the application filter removed (row-level security does the work)
- [ ] An outbound request resolves the name once, checks the address, and connects to *that* address
- [ ] Secrets are write-only over the API, encrypted with their context, and absent from logs, errors, URLs and audit detail
- [ ] Subprocess arguments are a list; user values cannot begin with `-`; size and time are bounded
- [ ] A flow that leaves the browser and comes back (single sign-on) ends only in the browser that began it: a cookie for each flow, compared with the state before the state is used up
- [ ] What stays open longer than a token asks again who somebody is: `routers/live.py`
- [ ] A refusal does not say what is in another organisation
- [ ] Tokens stay out of URLs. The live socket takes its token as the first message
- [ ] The browser keeps the access token in memory only; the refresh token is an HttpOnly cookie
- [ ] Limits exist for anything a stranger can call
- [ ] The insecure choice needs a setting, and is off by default

Never loosen a check to make a test pass. If a control is wrong, change it in its own commit that says why.
