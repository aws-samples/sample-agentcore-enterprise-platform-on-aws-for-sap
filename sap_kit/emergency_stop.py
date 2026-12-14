# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Whether an emergency stop stands, as every path that starts or finishes a run asks it.

`POST /stop` (`sap_kit/runs/approvals_api.py`) writes one SSM parameter, named by
EMERGENCY_STOP_PARAMETER, and only `DELETE /stop` ends it. Any of the web app's users may pull it; only a
member of the use case's admins group clears it. While it stands nothing new starts: `POST
/runs`, an approval, the invoker's resume and the approvals check all refuse, naming the stop.

Read uncached, so a stop holds from the next call. One that cannot be read or parsed stands,
so a broken read never lets a run start through a stop someone pulled. A missing parameter
stands where the deploy creates it (`approvals_routes`, which sets
EMERGENCY_STOP_MISSING_STANDS and the check's `stop_missing_stands`), so there a deletion
never reads as no stop; elsewhere, where the parameter appears only when someone pulls it, a
missing one is no stop. An unset EMERGENCY_STOP_PARAMETER is no stop: the use case has none.

Linked into `sap_kit/runs/` (flat) and into a use case's check package, so it imports nothing
from `sap_kit`.
"""

from __future__ import annotations

import json
import os

PARAMETER_ENV = "EMERGENCY_STOP_PARAMETER"
#: "true" where the deploy creates the parameter, so a missing one stands.
MISSING_STANDS_ENV = "EMERGENCY_STOP_MISSING_STANDS"
#: What a person reads back: who pulled it, when, why, and the clear once there is one;
#: `unreadable` when the parameter could not be read, so no one pulled what stands.
PUBLIC_KEYS = (
    "stands",
    "unreadable",
    "stopped_at",
    "stopped_by",
    "reason",
    "cleared_at",
    "cleared_by",
    "clear_reason",
)
UNREADABLE = {
    "stands": True,
    "reason": "the emergency stop could not be read",
    "unreadable": True,
}
MISSING = {**UNREADABLE, "reason": "the emergency stop's parameter is missing"}

#: A test sets this to a fake; otherwise `_client()` builds the boto3 client once.
_ssm = None


def _client():
    global _ssm
    if _ssm is None:
        import boto3

        _ssm = boto3.client("ssm")
    return _ssm


def read(client=None, name=None, *, missing_stands=None) -> dict | None:
    """The stop's state, None when no parameter is named, or when it is missing and
    `missing_stands` (default: MISSING_STANDS_ENV) is false."""
    name = name or os.environ.get(PARAMETER_ENV, "")
    if not name:
        return None
    try:
        raw = (client or _client()).get_parameter(Name=name)["Parameter"]["Value"]
    except Exception as error:  # noqa: BLE001 - classified below
        code = getattr(error, "response", {}).get("Error", {}).get("Code")
        if code != "ParameterNotFound":
            return dict(UNREADABLE)
        if missing_stands is None:
            missing_stands = os.environ.get(MISSING_STANDS_ENV) == "true"
        return dict(MISSING) if missing_stands else None
    try:
        state = json.loads(raw)
    except ValueError:
        return dict(UNREADABLE)
    return state if isinstance(state, dict) else dict(UNREADABLE)


def standing(client=None, name=None, *, missing_stands=None) -> dict | None:
    """The stop when it stands, else None. Only an explicit `stands: false` clears."""
    state = read(client, name, missing_stands=missing_stands)
    return state if state is not None and state.get("stands") is not False else None


def public(state: dict) -> dict:
    return {k: state[k] for k in PUBLIC_KEYS if k in state}


def refusal(state: dict) -> str:
    """The sentence every refusal carries."""
    who = ", ".join(str(state[k]) for k in ("stopped_by", "stopped_at") if state.get(k))
    because = str(state.get("reason") or "no reason recorded")
    return (
        f"An emergency stop stands: {because}"
        + (f" ({who})" if who else "")
        + ". Nothing starts until someone clears it."
    )


def refusal_body(state: dict) -> dict:
    """The `409` body of an HTTP route: the sentence and the stop."""
    return {"error": refusal(state), "emergency_stop": public(state)}


def pulled(*, by: str, reason: str, now: int) -> dict:
    return {"stands": True, "stopped_at": now, "stopped_by": by, "reason": reason}


def cleared(state: dict | None, *, by: str, reason: str, now: int) -> dict:
    return {
        **(state or {}),
        "stands": False,
        "cleared_at": now,
        "cleared_by": by,
        "clear_reason": reason,
    }


def write(state: dict, client=None, name=None) -> None:
    (client or _client()).put_parameter(
        Name=name or os.environ[PARAMETER_ENV],
        Value=json.dumps(state),
        Type="String",
        Overwrite=True,
    )
