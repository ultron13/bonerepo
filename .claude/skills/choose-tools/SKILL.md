---
name: choose-tools
description: "Decide as Plimsoll's architect: adopt, replace or refuse an open-source tool, library, engine or JMeter plugin, check a licence, or write an architecture decision record (ADR)."
---

# Choosing a tool

`docs/tools.md` holds the choices, `docs/adr/` the reasons for those that are hard to undo.

## Ask, in this order

1. **Do we need it?** PostgreSQL, Redis and the worker already do schedules, queues and locks.
2. **Licence.** Apache, MIT and BSD go anywhere. AGPL (k6, Grafana, Renovate) only as an unmodified separate program, never linked, never in a default image. Source-available licences (SSPL, BUSL) are not open source: refuse.
3. **Alive?** Last release, who maintains it, open security reports. Read its own pages today; memory is out of date.
4. **Where does it run?** Nothing may be downloaded while a test runs, and an offline install must work.
5. **Can the target policy see it?** A JMeter sampler ships only once `jmx.py` can read its host.
6. **Results.** Only raw samples or mergeable histograms. A tool that prints percentiles cannot be merged (ADR-0004).
7. **Who operates it?** A new service for every user is a high price. An example for those who have it is cheap.

## Then

- Pin it: a version, and a checksum or hash. See `images/generator/` for how JMeter's libraries are locked.
- Put it in `docs/tools.md` with its licence, and say whether you checked it or remember it.
- Write an ADR when it is hard to reverse: context, decision, consequences, what was rejected and why. Numbers are never reused. **Proposed** until the owner agrees; only then Accepted.
- Try the risky part first, in a day, before promising the rest.
