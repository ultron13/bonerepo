---
name: api-change
description: "Add or change a control-plane endpoint, service, repository, DTO or setting in apps/api. Use for any FastAPI, SQLAlchemy or Pydantic work, new permissions, pagination, idempotency keys, or an environment variable."
---

# Changing the API

Layers, each with one job:

| Layer | Where | Does |
| --- | --- | --- |
| Contract | `packages/contracts/python/plimsoll_contracts/` | Pydantic request and response models |
| Router | `apps/api/plimsoll_api/routers/` | HTTP only: permission, parse, map row to DTO |
| Service | `services/` | Rules, audit entries |
| Repository | `repositories/` | Every query |

## Steps

1. Write the contract. snake_case in Python, camelCase alias on the wire.
2. Guard the route with `dependencies=[Depends(requires(Permission.X, of="test_id"))]`: `of` is the part of the address that says in which project. Without `of` it asks for the organisation, which is right only for what belongs to none. `apps/api/tests/unit/test_roles.py` walks every route and fails for one that forgets. New permissions go in `security/roles.py`, and a test in `test_write_authorisation.py` proves a lower role is refused.
3. Use `TenantSession`, or `session_for(principal)` where a transaction must be short. Both scope it to the caller's organisation and to the projects they can see. `session_for_org(org, EVERYTHING)` in a request shows somebody what is not theirs: only for the worker, for sign-in, and for what an administrator alone may ask. Never read `organization_id` from a request.
4. Return a DTO, never an ORM row.
5. Lists use `page_of` / `position_from` with `limit + 1`. A client must follow the cursor, not assume the first page is everything.
6. Anything that changes state writes an audit entry in the same transaction.
7. Regenerate the web's types: `make contracts` (CI fails if `generated.ts` is stale).

## Traps

- **A number for the whole organisation** is counted inside `whole_organization(session)`. A closed project's runs are hidden from the person who asks and still use up the ceiling.
- A secret is opened for a project: `credentials.variables(session, project_id)`, `repo.usable(session, id, project_id)`. Never look one up by its id alone; `apps/api/tests/integration/test_project_secrets.py` asks from the wrong project.
- `project_members` knows only its organisation, because `projects` asks it. Whatever reads or writes it asks `projects.require` first.
- `principal.for_projects` is a key that is for some projects. What makes something outside a project has to refuse it.
- `apps/api/tests/integration/test_project_reach.py` asks every route that names a project, test, run, schedule or repository. A list under a project begins with `projects.require`, so a hidden one is 404 and not empty.
- Another organisation's row answers 404, not 403: 403 confirms that it exists. `test_cross_tenant_api.py` is where to add the case.
- Commit before publishing to Redis. A worker that reads the message first finds no row (`test_commit_ordering.py`).
- Starting a run honours `Idempotency-Key` (`services/idempotency.py`). An operation that costs money or traffic when repeated needs the same.
- A URL that somebody configures is fetched through a checked address, never by its name: `resolved_targets` and `address_url` in `security/webhooks.py`. So is every URL that its answer names, and no redirect is followed. The operator, not an administrator, permits a private one.
- A new setting goes in `config.py`, `.env.example`, and the compose file. The environment defaults to production, which refuses weak or published secrets, so a new sample secret is added to `PUBLISHED_VALUES`.
- Errors come from `errors.py` with a stable code. Never put a stack trace, a URL with credentials, or raw subprocess output in one.
- Reports (`reporting/report.py`) work nothing out: they print what the run kept. A number that is on the run's page and in the report is read from the same place. The template escapes everything, and the PDF may fetch nothing; leave both so.
