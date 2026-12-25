---
name: improvement-loop
description: "Run a continuous improvement loop on Plimsoll: review, pick the most important problem, fix it, prove it, commit, repeat. Use when asked to harden, improve, review comprehensively, or prepare for go-live."
---

# Improving in a loop

Each pass does one thing completely.

1. **Look.** Read `docs/roadmap.md`, open issues, the last CI run, and the code itself. Run the product; do not only read it.
2. **Rank**, as in `docs/team.md`, asking each role's question. Wrong results and security first, then runs that never end or lose data, then a broken first experience, then missing features, then polish.
3. **Prove it is real.** Reproduce with a failing test or a command. Reviewers, human or not, are sometimes wrong.
4. **Fix the cause**, in the layer that owns it, following that area's skill.
5. **Verify** with the narrowest test, then the whole suite.
6. **Commit** with a message saying what was wrong and what is true now.
7. **Update** docs and skills in the same commit if they are now out of date.

Stop when what remains needs the owner: money, legal terms, a hosting choice, an outside penetration test, a change to an ADR. List those plainly.

Work on a branch. Merge when CI is green, not when it is expected to be. Report what was verified, what was not, and what is still wrong. A permission that is refused is an answer: leave that part, carry on with the rest, and ask.
