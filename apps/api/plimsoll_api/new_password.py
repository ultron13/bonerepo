"""A temporary password for somebody, from the server itself.

For when nobody is left who could do it on the People page: the only administrator forgot
theirs, or everybody signed in through an identity provider that is gone. Whoever can run
this can read the database as well, so it asks for nothing else.

    python -m plimsoll_api.new_password --email you@example.com
    python -m plimsoll_api.new_password --email you@example.com --administrator
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from plimsoll_api.db.reach import EVERYTHING, NOTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import users as repo
from plimsoll_api.repositories import users_admin
from plimsoll_api.services import audit, passwords


async def new_password(email: str, *, administrator: bool) -> str:
    async with session_for_org(None, NOTHING) as session:
        found = await repo.lookup_for_login(session, email)
    if found is None:
        raise SystemExit(f"Nobody here has the address {email}.")
    async with session_for_org(found.organization_id, EVERYTHING) as session:
        if administrator:
            await users_admin.one_at_a_time(session)
            await users_admin.set_status(session, found.id, "ACTIVE")
            # By hand, so that no provider and no group can take it away again.
            await users_admin.set_role(session, found.id, "ORG_ADMIN")
        try:
            _, password = await passwords.replace(session, found.id, beside_provider=administrator)
        except PlimsollError as refused:
            raise SystemExit(
                f"{refused.message}\nIf nobody can sign in who administers the organisation, add "
                "--administrator: they become one, with a password that works without the provider."
            ) from refused
        await audit.record_unattributed(
            session,
            org_id=found.organization_id,
            action="user.password_replaced",
            entity_type="user",
            entity_id=found.id,
            metadata={"from": "server", "administrator": administrator},
        )
    return password


def main() -> int:
    parser = argparse.ArgumentParser(prog="plimsoll_api.new_password")
    parser.add_argument("--email", required=True)
    parser.add_argument(
        "--administrator",
        action="store_true",
        help="also make them an active administrator, for an organisation that has none left",
    )
    asked = parser.parse_args()
    password = asyncio.run(new_password(asked.email, administrator=asked.administrator))
    print(f"  Sign in as    {asked.email}\n  Password      {password}")
    print("It is shown this once, and is replaced at the first sign-in.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
