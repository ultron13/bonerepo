---
name: release-audit
description: "Independently audit the whole of Plimsoll and say whether it is ready: results, target policy, tenancy, recovery, scale, operations and usability. Use before a release or go-live, or when asked for a full audit, code review or production-readiness review. It reports and fixes nothing; to fix, use improvement-loop."
---

# Auditing a release

One question: **can a company rely on this in production, and if not, what stops it?** A wrong result, and load sent where it was not authorised, matter more than everything else. Ten findings that are real are worth more than a hundred that might be.

Whoever built it should not be the one to audit it. Start in a fresh session, or give the work to an agent that did not write the code.

## Rules

- **Change nothing in the product**, and commit, push and open nothing. Work in a separate clone at the commit being audited, and record that commit. Breaking code there to see a test fail is fine; put it back.
- **The repository is public.** Everything written goes in a folder named audit *beside* the clone, never inside it, and never in an issue or a pull request. A vulnerability goes the way `SECURITY.md` says.
- **Run it, do not only read it.** `make dev`, then test that stack. `make dev-down` deletes its volumes: only on a stack you started. If one is already running, ask.
- **Load goes to the demo target and nowhere else.** No cloud accounts and no production systems.
- **Never print a real secret.** Give its place and its kind.
- **Invent nothing**: no line numbers, results, CVEs or capacity figures. "Not checked" is a good answer.

Do not stop to ask between areas. Stop for what could destroy data, cost money, or reach outside this machine.

## Steps

1. **Read the claims**: `CLAUDE.md`, `docs/architecture/`, `docs/adr/`, `docs/scope.md`, `docs/roadmap.md`, `docs/enterprise-readiness.md`. They are to be tested, not believed. Code that disagrees with a document is a finding.
2. **Set aside what is known and what is decided.** A gap the documents admit to is listed once, and is a finding only if it is worse than they say. A decision record is challenged only with evidence that it breaks a promise, never because another design is more usual.
3. **Compare with the last audit**, if there is a report. Test again each finding it called fixed. List what changed since its commit, and begin there. Areas 1 to 4 are still done whole: a small change can break an old guarantee.
4. **Go through [the areas](areas.md) in order.** After each, save the findings and the coverage before starting the next. If they exist for this commit already, carry on from them. Short of time, cut from the bottom and say so.
5. **Try to disprove each finding** before writing it down: a check in another layer, a constraint, a test, a decision record. Have another agent try to refute every Critical and High, if you can.
6. **Write [the report](report.md).** Open every line it cites, and check that the verdict follows from the findings.
7. **Answer** with the verdict, the Critical and High findings in a line each, what is new or fixed since last time, and what was not checked.

A kind of fault that turns up twice belongs in the list at the end of the areas. Propose it; adding it is a change of its own.
