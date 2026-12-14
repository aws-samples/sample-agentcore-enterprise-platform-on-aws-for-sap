# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Who may subscribe to which run channel: the `runs` namespace's onSubscribe handler.

AppSync calls this on every subscribe, after Cognito has checked the id token and that it
was issued to the web app's client (the API's `app_id_client_regex`). The pool is shared,
so that proves only that someone signed in through this app. Admitted:

- a member of `<name>-users` (`webapp_api.admitted`, the web app API's own floor) on
  `/runs/<session_id>`, a conversation keyed by a UUID the browser minted, which is
  unguessable and is the channel's whole protection;
- the same member on `/runs/<prefix>/<subject_id>`, or `/runs/<prefix>/*` for every run
  under the prefix, when the use case's `may_follow` hook answers True
  (`sap_kit/webapp_runs.py`, Hooks).

Everything else is refused, `/runs/*` included. A hook that will not import, or that
raises, refuses: it never opens the channel.

In direct mode the person's token is an Entra one: `admitted` finds the web app's client in
`azp`, and the groups in the claims `GROUP_CLAIMS` names (`roles`).
"""

from __future__ import annotations

import os
import re

from webapp_api import admitted, groups, hooks, member_groups

NAMESPACE = "runs"
#: `crypto.randomUUID()`, the only session key the web app mints.
SESSION = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
#: AppSync's channel segment: letters, digits and dashes, at most 50.
SEGMENT = re.compile(r"[A-Za-z0-9-]{1,50}")
REFUSED = {"error": "Unauthorized"}


def _claims(identity: dict) -> dict:
    # AppSync lifts `cognito:groups` onto `identity.groups`; hooks read the claim. Where
    # GROUP_CLAIMS names the groups' claims (`roles` for Entra), they are those instead.
    # A groups value of any other type names no group.
    claims = identity.get("claims") or {}
    if os.environ.get("GROUP_CLAIMS"):
        named = sorted(member_groups(claims))
    else:
        raw = identity.get("groups")
        named = list(raw) if isinstance(raw, (list, tuple)) else sorted(groups(raw))
    joined = " ".join(s for s in map(str, named) if s)
    return {**claims, "cognito:groups": joined}


def verdict(event: dict) -> dict | None:
    """None to admit the subscription, else the error AppSync refuses it with."""
    claims = _claims(event.get("identity") or {})
    if not admitted(claims):
        return REFUSED
    path = ((event.get("info") or {}).get("channel") or {}).get("path") or ""
    # The path as AppSync gives it: `//runs/x` and `/runs/x/` are not the channel a hook
    # would be asked about.
    if not path.startswith("/") or path.endswith("/"):
        return REFUSED
    segments = path[1:].split("/")
    if segments[0] != NAMESPACE:
        return REFUSED
    if len(segments) == 2 and SESSION.fullmatch(segments[1]):
        return None
    if (
        len(segments) == 3
        and SEGMENT.fullmatch(segments[1])
        and (segments[2] == "*" or SEGMENT.fullmatch(segments[2]))
    ):
        try:
            follow = getattr(hooks(), "may_follow", None)
            if follow is not None and follow(claims, segments[1], segments[2]) is True:
                return None
        except Exception as error:  # noqa: BLE001 - a hook that fails refuses
            print(f"[RUN-EVENTS] may_follow failed: {type(error).__name__}")
    return REFUSED


def handler(event, _context):
    refusal = verdict(event)
    if refusal:
        path = ((event.get("info") or {}).get("channel") or {}).get("path")
        sub = (event.get("identity") or {}).get("sub")
        print(f"[RUN-EVENTS] subscribe refused: {path} for {sub}")
    return refusal
