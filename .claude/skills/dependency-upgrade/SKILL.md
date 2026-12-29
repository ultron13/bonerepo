---
name: dependency-upgrade
description: "Upgrade or audit Python, npm, Docker image or GitHub Actions dependencies in Plimsoll, or respond to a vulnerability alert."
---

# Upgrading dependencies

1. Look at what is reported: `uv run --with pip-audit pip-audit --skip-editable`, and `npm audit` in `apps/web`.
2. Read the advisory. Is the vulnerable code reachable here?
3. Upgrade one thing at a time: `uv lock --upgrade-package NAME`, or `npm install NAME@VERSION`. Commit the lockfile.
4. For a major version, read the changelog from the version in use to the new one.
5. Run the unit suite, types and lint, then integration for anything touching the database, Redis, storage, HTTP or authentication.

- Do not add a dependency for what a few lines do. Check its licence (this project is Apache-2.0), its maintenance, and who publishes it.
- Never use `npm audit fix --force` without reading what it changes.
- Do not silence a finding without a comment giving the reason and a date to look again.
- Some versions are written twice, and Dependabot changes one: the Playwright image in the `Makefile`, and PostgreSQL, Valkey and SeaweedFS in `infrastructure/kubernetes/test/backing.yaml`. `packages/contracts/python/tests/test_versions.py` fails until both agree.
- A failed job hides what comes after it. Run those steps before calling an upgrade good or bad.
- Postgres and JMeter are data-format or behaviour upgrades. Restore a backup onto the new version first.
- Ask whether the version before can open what the new one saves. Valkey 9.1 cannot open 9.2's. `make server-test` goes from the last release to your change and back; if the way back needs more, change it and `docs/install.md` together.
- A new major version of what styles the pages changes them where no class changed. Take every page before and after, wide and as a phone, with the same recorded answers and a stopped clock, so that nothing else can differ. Compare the computed styles too, and explain each difference.
- TypeScript stays below what `typescript-eslint` reads: `npm view typescript-eslint peerDependencies`. Dependabot does not offer its major versions.
- Dependabot opens one pull request a week for each kind, a week after a release. Read it as you would a stranger's: what changed, and does CI run the thing that changed? It does not see JMeter's own jars (`images/generator/`), the pinned `uv`, Gitleaks and zizmor; look at those each month.
- `eslint` and `@eslint/js` move to a new major version together; Dependabot opens one for each. `@types/node` has the major version of the Node in `infrastructure/docker/web.Dockerfile`, and moves with it.
- When you try an update, print the installed version from the environment that runs the tests. A branch that was never merged passes every test.
