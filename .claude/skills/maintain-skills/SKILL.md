---
name: maintain-skills
description: "Keep the skills in .claude/skills current. Use after changing architecture, commands, invariants or conventions, when a skill turns out to be wrong, or when the same lesson has been learned twice."
---

# Keeping skills current

A skill that is wrong is worse than none, because it is believed.

**Update one** in the same commit when a change moves a file it names, alters a command, adds or removes a rule, or teaches something that cost an hour to learn.

**Add one** when a kind of work recurs and has rules that the code does not make obvious. Do not add one for a single task, or to repeat what `docs/` or the code already says. Link instead.

## Shape

- `.claude/skills/<name>/SKILL.md`, with `name` (the same as the directory) and `description` in the front matter.
- The description decides whether it is ever read. Say what it covers and *when to use it*, in the words someone would use to ask.
- Keep it under about a page: what must stay true, the steps, the traps. Give the reason for a rule.

## Check

`packages/contracts/python/tests/test_skills.py` fails if a skill is malformed or names a repository path that no longer exists. Run it, then reread the skill as someone who has never seen this repository.

## Diagrams

The ones in `docs/architecture/` and `README.md` are read before the code, so they are
kept like skills. Change one in the same commit as a new service, loop, table, run state
or connection. Draw an arrow only for a connection you have found in the code, in the
direction it is opened, and render it before pushing: Mermaid that does not parse is an
error box on GitHub.
