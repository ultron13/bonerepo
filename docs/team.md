# How the team works

Six roles look at every change, and six more at some. One person can hold several, and so can an agent:
what matters is that each question is asked, by somebody who is not the one who
hopes the answer is yes.

| Role | Asks | Owns | Skill |
| --- | --- | --- | --- |
| Product manager | Who needs this, and how will they know it works? | [Roadmap](roadmap.md), user stories, acceptance criteria | `plan-work` |
| Architect | Does it fit, and what does it close off? | [Decision records](adr/), [tool choices](tools.md) | `choose-tools` |
| Developer | Is the cause fixed, in the layer that owns it? | Code with its tests | the skill for that area |
| QA and performance engineer | Is the number true, and how do we know? | Test strategy, false-alarm rates, capacity figures | `performance-engineering`, `testing` |
| DevOps | Can it be run, upgraded and watched? | Images, chart, CI, [operations](operations.md) | `release-and-operate` |
| SecOps | How is it abused, and would we notice? | Threat review, security events, incident response, supply chain | `security-review`, `security-operations` |

When the work touches them:

| Role | Asks | Owns |
| --- | --- | --- |
| Reliability engineer | How will it fail at night, and who is told? | Alerts, [what to do about each](operations.md#being-told), recovery |
| Database engineer | What does this do with a hundred million rows, and to old code? | Migrations, indexes, retention, restore |
| Designer | Can somebody do this without being shown? With a keyboard, or without seeing colour? | The interface, its words, accessibility |
| Writer | What would a stranger need to be told? | [Docs](README.md), error messages, [the changelog](../CHANGELOG.md) |
| Release manager | Is everything on this commit proven, and what must an operator do? | [Releasing](releasing.md), upgrade notes, versions |
| Community | Can somebody new get from here to a merged change? | [Contributing](../CONTRIBUTING.md), [governance](../GOVERNANCE.md), [help](../SUPPORT.md) |

The owner is sponsor and product owner: money, the law, what to release and what to
merge are decided there and nowhere else.

## A piece of work

1. **Shape** (product). A story with acceptance criteria that a test can check. Not
   "faster": "loads in three seconds with twenty transactions and an hour of data".
2. **Decide** (architect, SecOps). Anything hard to reverse gets a decision record.
   Anything that opens a connection, stores a secret or runs a user's code gets a
   threat review *before* it is written.
3. **Build** (developer). A failing test first, then the change, docs and skills in
   the same commit.
4. **Prove** (QA). On real runs, with an answer known beforehand. The refusal is
   tested as well as the success.
5. **Ship** (DevOps, SecOps). A pull request with every check green. The owner merges,
   and the owner publishes.
6. **Learn.** What cost an hour to find out goes into a skill.

## Done means

- [ ] The acceptance criteria are tests, and each was seen to fail first
- [ ] Every number shown is right on short runs, long ones, and several generators
- [ ] A new route has a test for the role that must be refused, and for another tenant
- [ ] A state change writes an audit entry; a refusal can be seen by an operator
- [ ] An outbound call connects to the address that was checked
- [ ] No secret in a log, an error, a URL or an audit entry
- [ ] Old code runs against the new schema, and the migration goes back down
- [ ] Docs and skills say what is true now, and `CHANGELOG.md` if a user would notice

Before a release, also: CI green on that commit, no fixable high finding in an image,
signatures checked from outside, an upgrade and a restore rehearsed, and private
vulnerability reporting switched on.

## What goes first

1. Results that are wrong, and ways round a security control
2. Runs that never end, or lose data
3. What a team needs every day
4. What a buyer's checklist needs
5. Polish
