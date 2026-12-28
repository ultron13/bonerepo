"""What each role may do.

The names are the ones the data model already documents. This says nothing of how a
principal is found, so whatever finds one can ask it.
"""

from __future__ import annotations

from enum import StrEnum

from plimsoll_api.security.tokens import AccessClaims


class Permission(StrEnum):
    PROJECT_READ = "project.read"
    PROJECT_WRITE = "project.write"
    # Who is in a project, and whether anybody else can see it.
    PROJECT_ADMIN = "project.admin"
    SCRIPT_READ = "script.read"
    SCRIPT_WRITE = "script.write"
    TEST_READ = "test.read"
    TEST_WRITE = "test.write"
    TEST_EXECUTE = "test.execute"
    ADMIN_SYSTEM = "admin.system"


READ_PERMISSIONS = frozenset(
    {Permission.PROJECT_READ, Permission.SCRIPT_READ, Permission.TEST_READ}
)

# The line that matters is `admin.system`: issuing credentials, reading the
# trail, and changing who is in the organisation. Nothing below ORG_ADMIN
# holds it, and no combination of the others adds up to it.
#
# The rest separates changing what runs from running it. A pipeline that can
# edit a threshold can make a failing run pass, which is the one thing a gate
# must not be able to do -- so TESTER executes and writes nothing.
#
# `SUPER_ADMIN` and `SERVICE_ACCOUNT` are in the data model and deliberately
# absent here. The first is an instance-wide role and this map is
# organisation-wide; the second is what an API key already is, and its scopes
# are read instead of a role.
ROLE_PERMISSIONS: dict[str, frozenset[Permission]] = {
    "ORG_ADMIN": frozenset(Permission),
    "PERFORMANCE_ENGINEER": READ_PERMISSIONS
    | frozenset(
        {
            Permission.PROJECT_WRITE,
            Permission.SCRIPT_WRITE,
            Permission.TEST_WRITE,
            Permission.TEST_EXECUTE,
        }
    ),
    "TESTER": READ_PERMISSIONS | frozenset({Permission.TEST_EXECUTE}),
    "VIEWER": READ_PERMISSIONS,
    # Nothing in the organisation. What they may do is in the projects they are in.
    "GUEST": frozenset(),
}
GUEST = "GUEST"

# The same three as in the organisation, and one that decides who else is there. None
# holds `admin.system`: targets, ceilings, secrets and keys limit a project or reach
# further than it.
PROJECT_ROLE_PERMISSIONS: dict[str, frozenset[Permission]] = {
    "PROJECT_ADMIN": ROLE_PERMISSIONS["PERFORMANCE_ENGINEER"] | {Permission.PROJECT_ADMIN},
    **{name: ROLE_PERMISSIONS[name] for name in ("PERFORMANCE_ENGINEER", "TESTER", "VIEWER")},
}
OPEN, CLOSED = "ORGANIZATION", "MEMBERS"


def permissions_for(role: str) -> frozenset[Permission]:
    """An unrecognised role holds nothing, so a widened enum fails closed."""
    return ROLE_PERMISSIONS.get(role, frozenset())


def held_in_project(
    in_organization: frozenset[Permission], access: str, project_role: str | None
) -> frozenset[Permission]:
    """What a person may do in one project. An open one adds what they may do anywhere;
    a closed one goes by their role there and nothing else."""
    there = PROJECT_ROLE_PERMISSIONS.get(project_role or "", frozenset())
    return there | in_organization if access == OPEN else there


def held_everywhere(principal: AccessClaims) -> bool:
    """Whether no project changes what they may do. An administrator holds everything. A
    key holds its scopes in each project it reaches. Which those are is another question."""
    return principal.scopes is not None or principal.role == "ORG_ADMIN"


def held_by(principal: AccessClaims) -> frozenset[Permission]:
    """What this principal may do.

    A key's scopes replace its role rather than adding to it. Reading both
    would make a scoped key as powerful as the person who created it, which is
    the whole thing scopes exist to prevent.
    """
    if principal.scopes is not None:
        return frozenset(
            permission for permission in Permission if permission.value in principal.scopes
        )
    return permissions_for(principal.role)
