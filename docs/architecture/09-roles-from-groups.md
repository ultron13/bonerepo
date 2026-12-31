# 9. Roles from groups

> **Accepted and built.** [ADR-0015](../adr/0015-roles-from-groups.md) has the decision. It
> came with 0.1.12.

## What it is for

- *As an administrator, I give the group `payments-team` a role once, and whoever joins that
  team is in the project when they sign in.*
- *As a team lead, I do the same for my own project, without asking an administrator.*
- *As a security officer, I know how long somebody who left a group can still get in.*
- *As anybody, I see why I have a role, so that I know whom to ask.*

## Who has which role

```mermaid
flowchart LR
    IDP["Groups in the<br/>identity token"] -->|"at each sign-in, those<br/>with a role here"| UG[("Groups of a person")]
    ADMIN["An administrator"] --> GR[("Role of a group")]
    HAND["Added by hand"] --> PM[("Members of a project")]
    UG --> R["The highest role"]
    GR --> R
    PM --> R
```

| Somebody | Has in the project |
| --- | --- |
| is in one group with a role | that role |
| is in two groups, viewer and engineer | engineer |
| is engineer by hand, and their group is viewer | engineer |
| leaves the group, and was added by hand as well | what was given by hand |
| leaves the only group that let them in | nothing: 404 if the project is closed |

What a role permits, open and closed projects, guests, and that an organisation's
administrators see everything stay as in [Access to a project](08-project-access.md).

**In the organisation** a group can be given administrator, engineer, tester, viewer or
guest. `adminGroup` becomes the first of these. As now, administrators come only from their
group when one is set, and the last active one is never lowered.

Up to 0.1.11 each sign-in made everybody who is no administrator a viewer, whatever role they
were given here. Now a role that was given by hand stays until somebody changes it.

**Somebody in no group with a role in the organisation** is a viewer, as now. An
administrator can make that *guest*, and then nobody sees an open project just because they
can sign in. It is only for whom nobody chose a role: whoever was made a viewer by hand stays
one. We did not know which of the two somebody was, so it is kept now. At an upgrade, a viewer
who has no password counts as one who only signed in.

## What is stored

| Table | Holds |
| --- | --- |
| `group_roles` | The organisation, the project or none, the group as the provider writes it, a name for people, the role |
| `user_groups` | A person, a group, when a sign-in last confirmed it, and at which provider |
| `users.org_role_by_hand` | Whether somebody chose this person's role in the organisation |

- Both are kept apart by organisation in the database, like every table.
- The rule on `projects` lets in whoever has a group with a role there. It is the same rule
  that members go through, so a route cannot forget it. What somebody may *do* is read from one
  view of members and groups together, `project_roles`, and for the organisation from another,
  `people`. A test fails for a query that reads a role anywhere else.
- Only groups that have a role here are kept. When the last role of a group is taken away, who
  was in it is deleted.
- A group that is given a role for the first time counts from each person's next sign-in. Of
  the others we know already who is in them.

## What identity providers really send

| Provider | What to know |
| --- | --- |
| Microsoft Entra ID | Sends the ids of groups, not their names. Leaves the list out for [more than 200 groups](https://learn.microsoft.com/en-us/entra/identity/hybrid/connect/how-to-connect-fed-group-claims). Choose *Groups assigned to the application* |
| Okta | A filter decides which are sent. With [more than 100](https://support.okta.com/help/s/article/error-the-groups-claim-matched-too-many-groups-and-must-be-configured-to-match-fewer-groups?language=en_US) the sign-in can fail at Okta |
| Keycloak | Sends names or whole paths, such as `/payments/team`, by a setting |
| Google | Sends [no groups at all](https://dexidp.io/docs/connectors/google/). Something between, such as Keycloak or Dex, has to add them |

So a group is compared exactly as it was sent, and can have a name beside its id. Whoever
sets this up is shown the groups of **their own** last sign-in, to copy from. They are kept for
an hour and shown to nobody else.

### What was wrong

Tried against the code of 0.1.10 with tokens of these shapes. It is mended:

| The provider sends | In 0.1.10 | Now |
| --- | --- | --- |
| A list of groups | Read | |
| One group, as a word and not a list | No groups | One group |
| A mark that the list was too long | No groups. **An administrator becomes a viewer** | What was known stays |
| No `email_verified`, as Entra ID does | **Nobody can sign in** | Its own mark, `xms_edov`, is taken for it |

`xms_edov` is taken from Microsoft's own addresses only. At another provider the same word may
be what somebody typed in their profile.

## How long somebody keeps a role

| What happens | Counts after |
| --- | --- |
| A role in a project is taken from a group here | at once |
| A role in the organisation is taken from a group here | 15 minutes at most, like every change to one: it is in the access token |
| Somebody is deactivated here | at once for what is new; 15 minutes at most for a page they have open |
| Somebody leaves a group at the provider | their next sign-in: 12 hours at most, or what was chosen |
| Somebody never signs in again | 30 days, for the schedules that run as them |

- The 12 hours begin when the first group is given a role. An organisation without any keeps
  its fourteen days. One that has an administrators' group has a group with a role, so for it
  they begin with the upgrade.
- When a session ends is worked out each time it is carried on, from when it began. A change to
  how long counts for sessions that are open, and nobody has to be signed out for it.
- An access token does not outlive its session: twelve hours, and not twelve and a quarter.
- They count for everybody whom the provider knows, however their session began. Whoever was
  invited with a password before cannot sign in with it any more, once they came through the
  provider: a password confirms no group. The one exception is an administrator whose role was
  given by hand, and it stays theirs: as soon as a group gives administration, a sign-in through
  the provider ends that. Whoever never came through it is not known there and keeps their
  password, which is the account to have for the day the provider is broken. Up to 0.1.13 everybody's password still worked.
- When a session ends, the page says so and stays. *Sign in again* leads through the provider and
  back to the same page. In a new tab, what was typed and not saved is kept as well. Where
  somebody was stays in their browser, and is not told to the provider.
- A schedule that stops says why, and somebody who may can turn it on in their own name.
- An API key belongs to the organisation and to nobody's groups. It lasts until it is revoked
  or expires, as now. *API keys* says who made each, and *People* which
  ones somebody leaves behind who is deactivated.

## What would go wrong, if it were forgotten

Each of these is a test before it is code.

| Where | What would go wrong | What is done |
| --- | --- | --- |
| The list was left out | Everybody loses their projects because one setting changed at the provider | What was known stays, up to its 30 days |
| A group is renamed at the provider | Its people lose the project, and nobody knows why | A group shows how many signed in from it, and is marked when there was nobody for 30 days |
| Two organisations have a group of the same name | One lets in the other's people | A group belongs to its organisation, held by the database |
| Another provider is configured | A group of the same name there means something else | Who was in which group is forgotten, and the roles are shown for somebody to confirm |
| Nobody signs in for 30 days, because the provider broke | No administrator is left to mend it | While there is no other, the one who was confirmed last stays |
| An administrator takes the role from their own group | They lock themselves out | If nobody else is left, they keep it by hand |
| A role is taken away while somebody signs in | Who is in the group stays behind, and counts when it is next given one | The two wait for each other |
| Single sign-on is turned off | Roles stay that nobody can confirm | They end like the others, and turning it off says who loses what |
| Closing a project | The warning does not count people who come in by a group | It counts them, and names the groups |
| A project administrator who is a guest | Learns who else works here | They see how many came by a group, and the names only of those who are in the project |
| Removing somebody who came by a group | It seems to work, and they are back | It is not offered. The page says which group it is |
| The last administrator | A change at the provider locks everybody out | Never lowered, as before |
| A role too many | A project administrator gives one that reaches past the project | Only the four roles of a project can be given there |

**Everything is in the audit log**: a role given to a group and taken away, by whom; and at a
sign-in, which roles somebody gained and lost. Not which groups they are in.

## The pages

- **Project, "Who can see it"**: below the people, the groups with their role, and how many
  signed in from each. A person who came by a group says so, and has no *Remove*.
- **Single sign-on**: the groups with a role in the organisation, what everybody else gets, how
  long a sign-in lasts, and the groups of one's own last sign-in. These are on a
  project's page as well.
- **People**: where a role comes from, and when it was last confirmed. *Not chosen* takes back a
  role that was given by hand. Without it, one tap would outrank the groups for ever.

Before single sign-on is turned off, its page says who has no password and so could no longer
sign in, whose role would end, and whether an administrator with a password is left.

## What was tried

The rule on PostgreSQL 16 with 1,000 projects, half of them closed, 200,000 runs, 200 people,
1,500 roles of 300 groups, and each person in 20 groups:

| Asked | Today | With groups |
| --- | --- | --- |
| The 51 newest runs, as an administrator | 0.2 ms | 0.4 ms |
| The same, as a viewer | 0.8 ms | 1.5 ms |
| The same, as a guest | 2.3 ms | 1.7 ms |
| The same, as a guest who sees nothing | 30 ms | 30 ms |
| The newest runs of one project, as a viewer | 0.9 ms | 1.7 ms |

Medians of ten, on one machine and one shape of data. The guest is faster with groups because
they see more: 106 projects and not 6. It answers whether the rule can be built this way. It
is no promise.

Measured again as it was built, with 20 groups that have a role in the organisation as well:

| Asked | 0.1.11 | With groups |
| --- | --- | --- |
| The 51 newest runs, as an administrator | under 0.1 ms | under 0.1 ms |
| The same, as a viewer | 1.5 ms | 2.7 ms |
| The same, as a guest | 4.0 ms | 2.5 ms |
| The same, as a guest who sees nothing | 39 ms | 41 ms |
| The newest runs of one project, as a viewer | 1.6 ms | 2.4 ms |
| What somebody may do in one project | under 0.1 ms | 0.9 ms |
| Everybody in the organisation, with their roles | 0.1 ms | 5.3 ms |

Not tried: a real Entra ID, Okta or Google. They are tried against stand-ins
(`apps/api/tests/providers.py`) that behave as their documentation says.

## Upgrading

- `adminGroup` is carried over. Nobody gains or loses anything. Tried with 200 people and 1,000
  projects: each of them sees the same ones before, after, and when it is taken back.
- An administrator who is one by hand and by the group has it from the group alone after their
  next sign-in, so that it ends with the group.
- The migration only adds. A server of the version before goes on beside it. In a closed
  project it lets somebody from a group see and not act, for as long as the upgrade lasts.
  0.1.11 passes its own tests on this schema.
- **Going back** takes away what groups gave, and opens nothing. Whoever came in by a group
  is not in the project until they are added by hand. An administrator stays one, until the
  version before asks the group at their next sign-in.

## The order of the work

Each is a pull request of its own.

1. **Mend what was wrong.** Built. The three faults above. It can be released by itself.
2. **Groups in the database.** Built. The two tables, the rule, the views, what a sign-in
   keeps, and the routes that give a group a role.
3. **The pages**, and closing a project with its groups. Built.
4. **How long a sign-in lasts**, and the way back to where somebody was. Built.

The second to the fourth are in one release. A role that is lost only after fourteen days
would promise what it does not keep.

## Done means

- [x] Somebody in a group signs in for the first time and opens the closed project
- [x] They leave the group, sign in again, and get 404 for every route that names something
  of it, by the test that walks all routes
- [x] A role is taken from a group, and the next request of somebody in it gets 404
- [x] A token that leaves the list out changes nobody's role, and an administrator can see
  that it happened
- [x] A token in the shape that Entra ID sends signs somebody in, and one whose address is not
  verified does not
- [x] Nobody of one organisation comes in by the group of another
- [x] After the hours that were chosen, a session has to go through the provider
- [x] 31 days after the last sign-in, a schedule stops and says why
- [x] A database of 0.1.11 upgraded: everybody reaches exactly what they reached before
- [x] The newest runs take under 50 ms, for anybody, with the data above

## Not in this

SCIM, SAML without something in between, groups made here, roles made by the customer, and
groups of groups: a provider that has them sends the result.

## Decided

By the owner, on 2026-12-29:

- **Whoever left a group can get in for 12 hours at most**, and an administrator can change
  that. It was 14 days.
- **A project's administrators give groups a role in it**, as they decide its members.
- **Somebody in no group with a role is a viewer**, as now, with a switch to guest. Beginning
  with guest would take open projects from people on the day of an upgrade.
- **A role in the organisation that was given by hand lasts** until somebody changes it.
  Administrators still come from their group alone, when one is set.
