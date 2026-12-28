# ADR-0014 — Who may see a project, and what they may do there

**Status:** Proposed · **Date:** 2026-12-28

## Context

Whoever belongs to an organisation sees all of its projects, and has one role for all of
them. That suits one team. It does not suit two that must not read each other's results,
or a contractor who is here for one project.

A table for members of a project has been there since the first version. Nothing reads it.

Hiding a project's page is easy, and is not access control. About fifty routes, a socket, exports
and a worker reach the same rows, and one that forgets to ask shows everything.

## Decision

**The database decides which projects somebody can see**, as it already does for
organisations. **The API decides what they may do there**, from one role for that project.

- A project is **open** to its organisation, as every project is today, or **for members
  only**. An upgrade closes nothing.
- A member has one of four roles in a project: project administrator, performance
  engineer, tester, viewer.
- In an open project, somebody may do what their role in the organisation *or* in the
  project permits. In a project for members only, the role in the project counts and
  nothing else does. An organisation's administrators are the exception: they reach all.
- A new role in the organisation, **guest**, holds nothing there. A guest sees only the
  projects they are a member of.
- What somebody cannot see answers **404**, as another organisation's does. What they can
  see and may not do answers 403.
- **Secrets and API keys can belong to one project.** Without that a closed project is not
  closed: any plan in the organisation can ask for any stored variable by name.

[Access to a project](../architecture/08-project-access.md) has the details, what was
measured, and the order of the work.

## Consequences

- Each query of a person costs about 4 ms more with a thousand projects. The worker's do not.
- Everything that counts for the whole organisation, such as its ceiling on users, has to
  say that it counts for everybody. It is not visible from the outside when it does not.
- Whoever administers an organisation can read every project in it. A team that must be
  safe from its own administrators needs an organisation of its own.

## Rejected

- **A check in each route.** It is right on the day it is written. The next route has none.
- **Roles that can only be lowered in a project.** To lower somebody, close the project and
  give them less. Two rules that pull in opposite directions are not understood by anybody.
- **Closing every project on upgrade.** Everybody would be locked out of their work by an
  update.
- **Roles made by the customer.** Four that everybody knows come first. The map from a role
  to what it permits stays in one place, so this is not closed off.
- **A tree of departments.** Groups from single sign-on do that, in a system that already
  knows who works where.
