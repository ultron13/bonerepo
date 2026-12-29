# 8. Access to a project

> **Accepted, and being built.** [ADR-0014](../adr/0014-project-roles.md) has the decision.
> The first three of [four steps](#the-order-of-the-work) are built: the rule in the
> database, secrets and API keys for a project, and members with their roles. Groups from
> single sign-on are left.

## What it is for

- *As a team lead, I decide who can see my project, so that results are not read before we
  are ready to show them.*
- *As a contractor, I see the one project I work on, and do not learn what the others are
  called.*
- *As an engineer, I run tests in my own project and only read in my neighbour's.*
- *As an administrator, nothing changes for anybody on the day I upgrade.*

## Who may do what

| In a project | Viewer | Tester | Performance engineer | Project administrator |
| --- | --- | --- | --- | --- |
| See tests, runs, reports and files | yes | yes | yes | yes |
| Start and stop a run, check a plan | | yes | yes | yes |
| Change tests, limits on results, schedules, repositories | | | yes | yes |
| Add and remove members, open or close the project | | | | yes |

**Not a project administrator's**, because it limits them or reaches further than the
project: its targets, its ceilings on users and duration, generator pools, secrets, API
keys, webhooks, and where results are sent. Those stay with the organisation's
administrators.

What somebody may do in a project:

```mermaid
flowchart TB
    A{"Administrator of<br/>the organisation?"} -->|yes| ALL["Everything"]
    A -->|no| O{"Is the project open?"}
    O -->|"yes, and not a guest"| MOST["What the role in the organisation permits,<br/>and what the role in the project permits"]
    O -->|"no, or a guest"| M{"A member?"}
    M -->|yes| ROLE["What the role in the project permits"]
    M -->|no| N["404: no such project"]
```

- **Whoever makes a project** administers it. One that was there before the upgrade has no
  administrator of its own until the organisation's name one.
- **Somebody is added by their address**, and has to be in the organisation already. The list
  of everybody stays with its administrators.
- **A guest** sees the projects they are in and is told nothing of the others: not what the
  shared secrets are called, and in what closing does, no names of people, keys or channels.
- **The last project administrator can leave.** The organisation's administrators can always
  name another.
- **Closing a project** shows first who will lose sight of it, and what goes on sending its
  results elsewhere: webhooks, messages, exports and GitHub.
- **Everything is in the audit log**: who was added, by whom, with which role, and what it
  was before.

## How it is enforced

Every request opens its transaction for an organisation. It now also says for whom:

| `app.reach` | Whose | Sees |
| --- | --- | --- |
| `all` | The organisation's administrators, and the worker | Every project of the organisation |
| `org:<user>` | Somebody with a role in the organisation | Open projects, and their own |
| `guest:<user>` | A guest | Their own |
| `key:<key>` | An API key that is for some projects | Those |
| *not set* | Old code during an upgrade, or a mistake | Open projects only |
| Anything else | Before anybody is known | None |

The last line is why a mistake is not a leak: code that says nothing never sees a closed
project. In Python the argument has no default, so the type checker finds who says nothing.

**One rule, on `projects`.** Every other table asks whether it can see the project. A run,
its report, a file and the live view all begin with a row that is there or is not.

What somebody may *do* is asked in the API. A route names what it needs and which part of
its address says where: `requires(Permission.TEST_WRITE, of="test_id")`. A test walks every
route, and fails for one that names a test, a run, a schedule, a repository or a project and
does not say so. A list is for whoever is signed in (`WHAT_THEY_SEE`), and holds what they
can see. Something that is not of one project and that members need, such as the generator
pools, asks for a role in any (`ANY_PROJECT`).

It costs one more question to the database for each request of a person. With 1,200 projects,
reading a test took 15 ms for a viewer and 7 ms for an administrator, whose role is the same
everywhere and is not asked for.

### What was tried

On PostgreSQL 16, with 1,000 projects, half of them closed, 200,000 runs and 200 people:

| Asked | Before | With the rule |
| --- | --- | --- |
| The 51 newest runs, as an administrator | 0.1 ms | 0.2 ms |
| The same, as somebody with a role in the organisation | 0.1 ms | 3.9 ms |
| The same, as a guest with 5 projects | | 6.3 ms |
| The same, as a guest with none: the worst there is | | 41 ms |
| The 200 errors of one run, by a list of the runs that can be seen | 0.5 ms | 177 ms |
| The same, with the project in each row | 0.5 ms | 4.9 ms |

It is one machine and one shape of data. It says which way to build it, and is no promise.
What it taught:

1. **The table of members needs its own `organization_id`.** Today it asks `projects`, and
   `projects` would ask it. PostgreSQL refuses that as endless recursion, and with it
   every query.
2. **A table that knows only its run gets a `project_id`**, filled in by the migration.
   Raw measurements do not: there are too many. They are read only for a run that was
   found first, and a test holds that.
3. **A closed project cannot be made by the person who makes it**: the new row is not yet
   theirs to see, and the database refuses it. It is made with the reach of the
   organisation, after asking whether they may, in one transaction with their membership.

## What would leak, if it were forgotten

Each of these is a test before it is code.

| Where | What would go wrong | What is done |
| --- | --- | --- |
| The organisation's ceiling on users, and the places in a pool | A run in a closed project is not counted, so the last place is given twice | Counted with the reach of the organisation |
| A repeated request with an `Idempotency-Key` | The answer kept for somebody else is given out | Whether they can see the test is asked first |
| The live view | Somebody who was removed goes on watching | Asked again with the status, every two seconds |
| Links to files | A link outlives the membership | At most five minutes, as now. Said in the docs |
| Comparing two runs | The other run is in a closed project | Both have to be visible, or 404 |
| Stop every run | Somebody stops what they cannot see, or thinks that everything stopped | It stops what they may stop, and says that it was not everything |
| A schedule | It goes on for somebody who left | It is asked each time, as now, for that project |
| A refusal | "The pool is full" names somebody else's run | Numbers only |
| The key of a project | Making a second `SHOP` says that one exists | Accepted: keys are unique in the organisation, and are in the names of results in GitHub |

**Secrets.** A stored variable can be used by every plan in the organisation, and a Git
credential by every repository on its host. Both have an optional project. One without a
project is shared, as all were before. One with a project is found only from there, by name
and by id, and before a shared one of the same name. What it is encrypted with names the
project as well, so a row that is moved does not open. With step 3, the page for closing a project lists the shared
secrets that its plans use.

**API keys** can be made for some projects. One without a list reaches everything, as before,
and the page says so. A key for a project cannot list, start or stop anything outside it. It
cannot hold `admin.system`, with which it could make itself a wider one, and cannot make a
project, which it would not see.

**Single sign-on.** Each sign-in makes somebody an administrator or a viewer, by one group.
A guest stays a guest: a viewer sees every open project, and not being in a group says
nothing of that. With step 4, a group can be given a role in a project. As for administrators today,
the group is right in both directions: whoever leaves it loses the role at the next
sign-in. A role that a person gave by hand is left alone.

## Upgrading

- Every project stays open. Nobody gains or loses anything.
- An organisation chooses whether new projects are open or for members only. It begins
  with open.
- The migration only adds. Old code goes on working beside the new schema, and sees what
  it saw, for as long as no project has been closed.
- Going back to an older version **opens every closed project**. The way back therefore
  stops while one is closed, and says which. It stops in the same way for a secret or an API
  key that is for a project, which the version before would give to all, and while there is
  a guest, whom it does not know.
- **During the upgrade** a server of 0.1.6 beside the new ones refuses a key that is for some
  projects, and does not find their secrets. It cannot tell, and would let them into
  everything. Make the first of them when the upgrade is over, and the first guest too: the
  page of people of 0.1.6 fails when there is one. Tried with both versions on one database.

Somebody's role *in the organisation* is in their access token, so a change to it takes up
to 15 minutes, as now. Membership of a project is read each time, and counts at once.

## The order of the work

Each is a pull request of its own. **All of them are in one release**: a project that can be
closed while its secrets are shared would promise what it does not keep.

1. **Reach.** Built. The rule in the database, and every session says for whom it is. Every
   project is open, so nothing looks different.
2. **Secrets and keys for a project.** Built. What was stored before is for every project,
   and stays so.
3. **Members.** Built. The four roles, guests, closing a project, and the pages for it.
4. **Groups from single sign-on.** This one can come a release later. It has
   [a design of its own](09-roles-from-groups.md), which is proposed.

## Done means

- [x] For **every** route that names a test, a run, a schedule, a repository or a project,
  somebody without access gets 404, and a member with too little a role gets 403
- [x] No list, count, search or error names anything of a project that cannot be seen
- [x] Two people who ask for the last place in a pool, one from a closed project: one gets it
- [x] Somebody who is removed gets 404 at the next request, and the live view closes within
  five seconds
- [x] A plan cannot use another project's secret, by name or by id
- [x] A session that does not say for whom it is sees no closed project
- [x] A database of 0.1.6 upgraded: every user reaches exactly what they reached before
- [x] The newest runs take under 50 ms with 1,000 projects and 200,000 runs, for anybody

## Not in this

Ceilings on user-hours in a month, approval before a run, signing off a result, and an
audit log that a project administrator can read. Each builds on this, and is its own item in
the [roadmap](../roadmap.md).

## Decided

By the owner, on 2026-12-28:

- **On upgrade every project stays open.** Closing them would lock people out of their work.
- **New projects begin open**, with a switch for the organisation.
- **The organisation's administrators see every project, always.** They could add
  themselves in any case.
- **Secrets for a project come in the same release** as closing one, and not later.
