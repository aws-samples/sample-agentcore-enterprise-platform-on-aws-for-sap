# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The request side of a starter console's API (`sap_kit.console.starter_console`).

Standard library only, so a use case links this file into its API's folder with a
relative symlink and the asset carries a copy; a fix here reaches every console.

The pool's authorizer has already checked the id token, but every user of the shared
pool has one. `admitted` is the check every route runs first: the token was issued to
this console's own client (`aud`), for a member of the use case's users group. The
values come from the environment `starter_console` sets.
"""

from __future__ import annotations

import json
import os


def claims(event: dict) -> dict:
    """The id token's claims, as the Cognito authorizer passed them."""
    return ((event.get("requestContext") or {}).get("authorizer") or {}).get(
        "claims"
    ) or {}


def groups(value: str) -> set[str]:
    # API Gateway passes a list claim as "[a b]" or "a,b", depending on the token.
    return set((value or "").strip("[]").replace(",", " ").split())


def admitted(token_claims: dict) -> bool:
    own_client = token_claims.get("aud") == os.environ["CONSOLE_CLIENT_ID"]
    member = os.environ["USERS_GROUP"] in groups(token_claims.get("cognito:groups", ""))
    return own_client and member


def response(status: int, body: object) -> dict:
    """A JSON response the console's origin may read."""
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
