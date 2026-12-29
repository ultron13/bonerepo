# ADR-0015 — Roles from the groups of single sign-on

**Status:** Proposed · **Date:** 2026-12-29

## Context

A company says in one place who works on what: the groups of its identity provider. Plimsoll
reads one of them, for administrators. Everybody else is added to each project by hand, and
has to be removed by hand when they leave.

Whoever is removed from a group keeps what it gave them until they next sign in. That can be
fourteen days.

## Decision

**A group is given a role, in one project or in the whole organisation.** Whoever signs in
and is in the group has that role.

- **The groups are kept, and not what follows from them.** At each sign-in we store which of
  the groups *that have a role here* somebody is in. Their role is worked out when it is asked
  for. A role that is taken from a group is gone at once, for everybody.
- **The highest role counts**, of those from groups and one that was given by hand. Leaving a
  group takes away what the group gave, and nothing that a person gave.
- **The administrators of a project decide its groups**, as they decide its members. Roles in
  the organisation stay with the organisation's administrators.
- **The provider is asked again after 12 hours**, once a group has a role. An administrator
  can choose between one hour and fourteen days.
- **A role from a group ends 30 days after the last sign-in** that confirmed it, so that a
  schedule does not go on for somebody who left.
- **An answer that leaves the groups out is not an answer that there are none.** What was known
  stays, nothing new is given, and an administrator is told.

[Roles from groups](../architecture/09-roles-from-groups.md) has the details, what was tried,
and the order of the work.

## Consequences

- Somebody who signs in for the first time has their projects without anybody adding them.
- People sign in once a day where they did so every two weeks. At most providers that is one
  click, because they are signed in there.
- Leaving a group is not immediate. For that there is *Deactivate*, which is.
- The database rule for who sees a project reads two more tables. It costs less than a
  millisecond more in what was measured.

## Rejected

- **Making members of a project at sign-in.** It needs no new rule in the database. But a
  change to what a group may do waits until each person signs in again, and a member made by a
  group must be told from one made by hand in any case.
- **Asking the provider for the groups in the background.** It needs a permission there to read
  everybody's groups, and is different for each provider.
- **Storing every group somebody is in.** Nobody needs that here, and it says a lot about them.
- **The provider telling us of each change (SCIM).** It is the only way to act within a minute.
  It is a second interface to build and to guard, and few small installs have a provider that
  can. It can come later, and would fill in the same table.
- **A group that takes something away.** Two rules that pull in opposite directions are not
  understood by anybody.
