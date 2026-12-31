"""The first organisation, who runs it, and somewhere to run its load.

Given to the API's own container on standard input: the token that may do this is there
already, and so never on a command line or in a proxy's log.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import urllib.error
import urllib.request
from typing import Any


def call(token: str, path: str, body: dict[str, Any]) -> tuple[int, Any]:
    request = urllib.request.Request(
        f"http://127.0.0.1:8000/api/v1/{path}",
        json.dumps(body).encode(),
        {"content-type": "application/json", "authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:  # noqa: S310
            return answer.status, json.load(answer)
    except urllib.error.HTTPError as refused:
        return refused.code, json.load(refused)


def main() -> int:
    asked = os.environ
    status, made = call(
        asked["PLIMSOLL_INSTANCE_TOKEN"],
        "organizations",
        {
            "name": asked["ORGANISATION"],
            "slug": "main",
            "adminEmail": asked["ADMIN_EMAIL"],
            "adminName": "Administrator",
        },
    )
    if status == 409:
        print("The first organisation is there already. Nothing was changed in it.")
        return 0
    if status != 201:
        print(json.dumps(made, indent=2), file=sys.stderr)
        return 1
    given, chosen = made["adminTemporaryPassword"], secrets.token_urlsafe(24)
    # The one it was given opens nothing until it is replaced, and there is a pool to make.
    # Whoever runs this is told the one that is good, whatever goes wrong.
    status, session = 0, "the API did not answer"
    try:
        status, session = call(
            "",
            "auth/login",
            {"email": asked["ADMIN_EMAIL"], "password": given, "newPassword": chosen},
        )
    finally:
        password = chosen if status == 200 else given
        print(f"  Sign in as    {asked['ADMIN_EMAIL']}\n  Password      {password}", flush=True)
    if status == 200:
        pool = {
            "name": "This server",
            "runtime": "docker",
            "config": {
                "image": asked["GENERATOR_IMAGE"],
                "cpuLimit": float(asked["GENERATOR_CPUS"]),
                "memoryLimit": "2g",
            },
            "maxGenerators": int(asked["GENERATORS"]),
            "maxVusPerGenerator": 250,
        }
        status, session = call(session["accessToken"], "generator-pools", pool)
    if status not in (200, 201):
        print(f"No generator pool was made: {json.dumps(session)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
