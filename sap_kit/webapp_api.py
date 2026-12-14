# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The request side of a starter app's API (`sap_kit.webapp.starter_console`).

Standard library only, so a use case links this file into its API's folder with a
relative symlink and the asset carries a copy; a fix here reaches every app.

The pool's authorizer has already checked the id token, but every user of the shared
pool has one. `admitted` is the check every route runs first: the token was issued to
this app's own client (`aud`), for a member of the use case's users group. The
values come from the environment `starter_console` sets.

`hooks()` loads the use case's run hooks for `sap_kit/runs/`, which links this file too.
"""

from __future__ import annotations

import importlib
import json
import os


def claims(event: dict) -> dict:
    """The token's claims as the API's authorizer passed them: under `claims` from a
    Cognito authorizer, else the context a Lambda (TOKEN) authorizer returned, such as a
    use case's Entra authorizer under direct identity. Only API Gateway sets either."""
    authorizer = (event.get("requestContext") or {}).get("authorizer") or {}
    found = authorizer.get("claims") or authorizer
    return found if isinstance(found, dict) else {}


def groups(value) -> set[str]:
    # AppSync passes a list claim as a list; API Gateway as "[a b]" or "a,b", depending
    # on the token, and a Lambda authorizer's context as a JSON array. Any other type
    # names no group.
    if isinstance(value, str) and value.startswith("["):
        try:
            decoded = json.loads(value)
        except ValueError:
            decoded = None
        if isinstance(decoded, list):
            value = decoded
    if isinstance(value, (list, tuple, set, frozenset)):
        return {s for g in value if (s := str(g))}
    if not isinstance(value, str):
        return set()
    return set(value.strip("[]").replace(",", " ").split())


def member_groups(token_claims: dict) -> set[str]:
    """The person's groups, from the claims `GROUP_CLAIMS` names (comma-separated;
    `cognito:groups` when unset, `roles` for an Entra token)."""
    names = [n for n in os.environ.get("GROUP_CLAIMS", "").split(",") if n]
    return set().union(
        *(groups(token_claims.get(n)) for n in names or ["cognito:groups"])
    )


def forwarded_bearer(event: dict) -> str | None:
    """The bearer the API's authorizer verified, when FORWARD_USER_TOKEN asks for it ("" if
    the request carries none), else None. A caller refuses "" and never logs the value."""
    if os.environ.get("FORWARD_USER_TOKEN") != "true":
        return None
    raw = next(
        (
            str(v)
            for k, v in (event.get("headers") or {}).items()
            if k.lower() == "authorization"
        ),
        "",
    )
    return (raw[7:] if raw.lower().startswith("bearer ") else raw).strip()


def admitted(token_claims: dict) -> bool:
    # An id token names its client in `aud`, a Cognito access token in `client_id`, an
    # Entra access token in `azp` (its `aud` is the platform's app, which every client
    # shares). Under direct identity CONSOLE_CLIENT_CLAIM is `azp`, the one claim that
    # names the web app the token was issued to: any app's token may have this app's in `aud`.
    client = os.environ["CONSOLE_CLIENT_ID"]
    if not client or not os.environ["USERS_GROUP"]:
        return False  # a misconfigured check admits no one
    named = os.environ.get("CONSOLE_CLIENT_CLAIM")
    keys = (named,) if named else ("aud", "client_id", "azp")
    own_client = client in (token_claims.get(k) for k in keys)
    return own_client and os.environ["USERS_GROUP"] in member_groups(token_claims)


def response(status: int, body: object) -> dict:
    """A JSON response the web app's origin may read."""
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": os.environ["CONSOLE_URL"],
            "Vary": "Origin",
        },
        "body": json.dumps(body),
    }


def refused() -> dict:
    return response(403, {"error": f"not a member of {os.environ['USERS_GROUP']}"})


def hooks():
    """The use case's run hooks: the module `RUN_HOOKS` names, from one of the function's
    layers, or None when it names none (`sap_kit/webapp_runs.py`, Hooks).

    A name that will not import raises, so a check that needs a hook refuses rather than
    opens.
    """
    name = os.environ.get("RUN_HOOKS", "")
    return importlib.import_module(name) if name else None
