---
name: plan-work
description: "Plan Plimsoll work as the product manager: write or rank user stories, set acceptance criteria, update the roadmap, compare with other products, or decide what to build next and what not to."
---

# Planning

`docs/scope.md` is what is wanted and where we are, `docs/roadmap.md` is the order, `docs/team.md` is who asks what. Read both, then the code: the roadmap has been behind the code before, and research reports have been wrong about both.

- **A story names a person and a reason.** "As a release manager, I send one file to people without accounts, so that they can sign."
- **Acceptance criteria are tests.** A number, a refusal, a race with exactly one winner. If it cannot fail, it is not one.
- **Rank** by the order at the end of `docs/team.md`. Wrong results come before every feature built on them.
- **Tick an item only when it is on `main` and tested**, there and in `docs/scope.md`, with the version it shipped in. Move what turned out bigger.
- **A new wish list is held against `docs/scope.md`**, not started over: what is built, what is missing, and what we do another way on purpose. Names, languages and services in it are suggestions; the decision records stand until a new one replaces them.
- **Say what we will not build**, and why, in the roadmap.
- **Claims are measured or marked.** No user count, uptime or "better than" without a test somebody else can run.
- **Naming.** Another product may be compared in prose, by function. Its names never enter code, identifiers, the interface or the docs.
- **The repository is public.** An unfixed way round a control goes to the owner privately, not into the roadmap or an issue. See `SECURITY.md`.

No dates. An order, and what would change it.
