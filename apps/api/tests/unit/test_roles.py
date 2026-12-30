"""What each role may do.

Two roles is not least privilege, it is a switch. The distinction an
organisation actually needs is between changing what runs, running it, and
changing who has access -- and the last of those is the one that must not come
free with either of the others.

The routes already ask for permissions rather than roles, so adding a role is
a question of what it holds. That is exactly why it is worth asserting here:
a mistake in this map is invisible everywhere else.
"""

from __future__ import annotations

import importlib
import itertools
import pkgutil
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from plimsoll_api import routers
from plimsoll_api.main import create_app
from plimsoll_api.security.permissions import (
    ROLE_PERMISSIONS,
    Permission,
    permissions_for,
)
from plimsoll_api.security.roles import (
    CLOSED,
    OPEN,
    PROJECT_ROLE_PERMISSIONS,
    held_in_project,
)


def test_only_an_administrator_may_administer() -> None:
    """The crown jewel: issuing credentials, reading the trail, changing who
    is in the organisation. Nothing else grants it, and no combination of the
    other permissions adds up to it."""
    holders = [
        role for role in ROLE_PERMISSIONS if Permission.ADMIN_SYSTEM in permissions_for(role)
    ]
    assert holders == ["ORG_ADMIN"]


def test_every_role_can_read() -> None:
    """A role that cannot see anything cannot do anything usefully either. A guest
    holds nothing here, and what they may do is in their projects."""
    assert permissions_for("GUEST") == frozenset()
    for role in ROLE_PERMISSIONS.keys() - {"GUEST"}:
        held = permissions_for(role)
        assert Permission.PROJECT_READ in held, role
        assert Permission.TEST_READ in held, role


def test_a_tester_may_run_but_not_change_what_runs() -> None:
    """The CI shape. A pipeline that can edit a threshold can make a failing
    run pass, which is the one thing a gate must not be able to do."""
    held = permissions_for("TESTER")
    assert Permission.TEST_EXECUTE in held
    assert Permission.TEST_WRITE not in held
    assert Permission.SCRIPT_WRITE not in held
    assert Permission.ADMIN_SYSTEM not in held


def test_an_engineer_may_change_what_runs_but_not_who_may_sign_in() -> None:
    held = permissions_for("PERFORMANCE_ENGINEER")
    assert Permission.TEST_WRITE in held
    assert Permission.SCRIPT_WRITE in held
    assert Permission.TEST_EXECUTE in held
    assert Permission.ADMIN_SYSTEM not in held


def test_a_viewer_changes_nothing() -> None:
    held = permissions_for("VIEWER")
    assert not any(
        permission in held
        for permission in (
            Permission.PROJECT_WRITE,
            Permission.SCRIPT_WRITE,
            Permission.TEST_WRITE,
            Permission.TEST_EXECUTE,
            Permission.ADMIN_SYSTEM,
        )
    )


def test_the_roles_are_ordered_by_what_they_hold() -> None:
    """Each role holds everything the one below it does.

    Not a formality: a role that grants something a nominally stronger one
    lacks makes "promote" and "demote" meaningless, and the last-administrator
    guard is built on there being an order.
    """
    ladder = ["VIEWER", "TESTER", "PERFORMANCE_ENGINEER", "ORG_ADMIN"]
    for lower, higher in itertools.pairwise(ladder):
        assert permissions_for(lower) < permissions_for(higher), f"{lower} vs {higher}"


def test_an_unrecognised_role_holds_nothing() -> None:
    """A widened enum, a typo, or a role from a newer version fails closed."""
    assert permissions_for("SUPER_ADMIN") == frozenset()
    assert permissions_for("") == frozenset()


@pytest.mark.parametrize("role", list(ROLE_PERMISSIONS))
def test_every_role_in_the_map_is_offered_by_the_contract(role: str) -> None:
    """A role the API cannot assign is a role nobody has."""
    import typing

    from plimsoll_contracts.users import OrgRole

    assert role in typing.get_args(OrgRole)


def test_what_somebody_may_do_in_a_project() -> None:
    """An open one adds the two roles up. In a closed one the project's counts alone."""
    engineer, viewer = permissions_for("PERFORMANCE_ENGINEER"), permissions_for("VIEWER")
    for access, organisation, there, expected in (
        (OPEN, viewer, None, viewer),
        (OPEN, viewer, "PERFORMANCE_ENGINEER", engineer),
        # Not lowered: to give somebody less, close the project.
        (OPEN, engineer, "VIEWER", engineer),
        (OPEN, permissions_for("GUEST"), "TESTER", permissions_for("TESTER")),
        (OPEN, permissions_for("GUEST"), None, frozenset()),
        (CLOSED, engineer, None, frozenset()),
        (CLOSED, engineer, "VIEWER", viewer),
        (CLOSED, engineer, "a role from a newer version", frozenset()),
        ("something newer", engineer, None, frozenset()),
    ):
        assert held_in_project(organisation, access, there) == expected, (access, there)


def test_no_role_in_a_project_reaches_past_it() -> None:
    for role, held in PROJECT_ROLE_PERMISSIONS.items():
        assert Permission.ADMIN_SYSTEM not in held, role
        assert (Permission.PROJECT_ADMIN in held) == (role == "PROJECT_ADMIN")


def _guards(dependant: Any) -> list[tuple[Permission, str | None]]:
    mine = getattr(dependant.call, "asks", None)
    return ([mine] if mine else []) + [
        found for below in dependant.dependencies for found in _guards(below)
    ]


def _routes() -> Iterator[Any]:
    """From the modules: how an application keeps a router it includes changes between
    releases of FastAPI."""
    for module in pkgutil.iter_modules(routers.__path__):
        yield from importlib.import_module(f"{routers.__name__}.{module.name}").router.routes


# What is found through its project, and not on its own.
IN_A_PROJECT = {"project_id", "test_id", "run_id", "schedule_id", "repo_id", "version_id"}


def _names(path: str) -> list[str]:
    return re.findall(r"{(\w+)}", path)


def test_every_route_asks_in_the_project_that_it_names() -> None:
    """One that asks for the organisation only refuses a guest who may, and lets an
    engineer change a project where they are a viewer."""
    seen = set()
    for route in _routes():
        named = IN_A_PROJECT & set(_names(route.path))
        if not named or not getattr(route, "methods", None):
            # A socket reads, and reading is what the database decides.
            continue
        seen.add(route.path)
        [(permission, of)] = _guards(route.dependant)
        # What is the organisation's own is not any project role's to do.
        if permission is not Permission.ADMIN_SYSTEM:
            assert {of} == named, (route.path, route.methods)
    # And that these are all, the published document says.
    published = {it for it in create_app().openapi()["paths"] if IN_A_PROJECT & set(_names(it))}
    assert seen == published and len(seen) > 20


def test_a_role_is_asked_of_the_views_that_know_the_groups() -> None:
    """`project_members` and `users` hold what was given by hand. A query that reads a role
    there answers without the groups, and nobody would notice."""
    api = Path(routers.__file__).parents[1]
    worker = api.parents[1] / "worker" / "plimsoll_worker"
    files = [
        path
        for root in (api, worker)
        for path in root.rglob("*.py")
        if "migrations" not in path.parts
    ]
    assert len(files) > 100
    for path in files:
        code = re.sub(r'"\s*(?:# noqa.*)?\s*f?"', "", path.read_text())
        for found in re.finditer(r"(?<!DELETE )(?:FROM|JOIN) project_members", code):
            raise AssertionError((path, code[found.start() - 80 : found.end()]))
        for found in re.finditer(r"SELECT [^;]{0,200}org_role[^;]{0,60}FROM users\b", code):
            raise AssertionError((path, found[0]))
