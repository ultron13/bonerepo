# Findings and the report

## A finding

Give each an honest status:

- **Reproduced**: you made it happen, and you give the command or test and its output.
- **Traced**: you followed the whole path in the code, but did not run it.
- **Suspected**: something is missing from the chain. These go in a separate list with what would settle them, and never count towards the verdict.

| Severity | Means |
| --- | --- |
| Critical | A wrong verdict, load to an unauthorised target, one customer reaching another's data, or lost data, in ordinary use or by an ordinary user |
| High | The same but needing unusual conditions, or a run or platform that does not recover by itself |
| Medium | A real fault with a workaround or limited reach |
| Low | Minor; worth fixing when nearby |

Do not raise a severity to be noticed. If an area is sound, say so and say how you know.

Write each finding like this:

```
### PL-001  <what goes wrong, in one sentence>
Severity / Status / Effort (S under a day, M up to a week, L more)
Where:     path:line, at the audited commit
What happens:  the trigger, and what the user or operator sees
Evidence:  the relevant code, or the command and its output
Cause:     why it is possible
Fix:       the smallest change that removes the cause
Test:      the test that fails today and would pass after the fix
```

One cause is one finding, however many places it shows up in; list the places.

A finding from an earlier audit keeps its number. New ones carry on from the highest.

## The report

One file, REPORT.md, in the audit folder, that somebody can act on without having watched the work. It names the commit, the version and the date.

1. **Verdict**, on one page. Answer separately for: a trial by one team; production for one company; many customers on one installation. For each: ready, ready with conditions, or not ready, and the findings that decide it.
2. **Fix before go-live**: a short ordered list with effort, and what depends on what.
3. **Findings**, most severe first. After an earlier audit, first a table of its findings: fixed and tested again, still there, or back.
4. **Suspected**, with what would settle each.
5. **By area**: for each of the seven, what is sound, what is weak, and how you know.
6. **Known gaps** from the project's own documents, and which of them block go-live.
7. **After go-live**: at most ten improvements, each tied to a finding or a measured limit.
8. **Coverage**: what you ran, what you only read, what you did not look at, and why.
