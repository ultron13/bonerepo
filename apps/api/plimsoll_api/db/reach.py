"""For whom a session is, which decides the projects it can see.

The rule is in the database: the policy `reach` on `projects`, which every table that
belongs to a project asks. This is only how a session says who is asking.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class Reach:
    setting: str


# Every project of the organisation: its administrators, and the worker, which does what
# somebody was already allowed to ask for.
EVERYTHING = Reach("all")
# No project. For what happens before anybody is known.
NOTHING = Reach("none")


def guest(user_id: uuid.UUID) -> Reach:
    """Those they are a member of, open or not."""
    return Reach(f"guest:{user_id}")


def key(api_key_id: uuid.UUID) -> Reach:
    """The projects that the key was made for."""
    return Reach(f"key:{api_key_id}")


def person(user_id: uuid.UUID) -> Reach:
    """Open projects, and those they are a member of."""
    return Reach(f"org:{user_id}")
