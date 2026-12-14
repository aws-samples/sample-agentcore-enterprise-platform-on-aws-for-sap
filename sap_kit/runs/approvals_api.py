# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The approvals routes of a use case's app API (`sap_kit/approvals.py`, approvals_routes):

    GET    /proposals/{id}          the proposal as stored: its options, status, approvals, ticket
    POST   /proposals/{id}/approve  {option_id, digest}
    POST   /proposals/{id}/deny
    GET    /stop                    the emergency stop (`emergency_stop.py`, an SSM parameter)
    POST   /stop                    {reason} pull it and revoke every run grant
    DELETE /stop                    {reason} clear it; only a member of ADMINS_GROUP may

Each runs `webapp_api.admitted` first (this app's client, a member of `<name>-users`).
A use case with its own authorizer and responses admits the caller itself and serves the
same routes with `answer`, which returns the status and body; the approver's groups come from
the claims GROUP_CLAIMS names (`webapp_api.member_groups`).
Approve and deny also need a member of APPROVERS_GROUP when it is set
(`approvals_routes(approvers_group=)`; unset, every admitted person may). Reading,
approving or denying a proposal about a subject needs the hook module's `may_follow` to let
the person follow it, when the module has `place` and `may_follow` (403; 503 when they
fail); without them its `on_view`, `on_approve` and `on_deny` decide alone.
A proposal is decided by APPROVALS_REQUIRED approvers (a positive integer, default 1; any
other value refuses with 503), or by more when the hook module's `approvals_required(proposal)`
returns a larger whole number (it never lowers the count; one that raises or returns anything
else refuses with 503), choosing the same option, or denied by one; an approval short
of that answers 202 with the count so far. A ticketing adapter, when a use case has one,
writes `ticket_ref` and decides through the same store functions with its own client, once the
Proposals table's policy admits its role (`sap_kit/approvals.py`). Each recorded approval and
denial is logged as one `[APPROVALS]` line (`approval_store.log_decision`).

An approval is refused while the stop stands, for an option whose write is outside
APPROVALS_ALLOWED, for a proposal that names no person who started its run (in every mode;
the invoker will not consume one either), by the person who started the run (unless
SELF_APPROVAL), by an approver
who approved already, and when the use case's hook module (RUN_HOOKS) has an
`on_approve(proposal, approver)` that returns a reason or raises. `approver` is `{sub,
groups, option_id}`: the groups of the claims GROUP_CLAIMS names (`webapp_api.member_groups`),
and the option this approver chose. Each is checked on every approver
before the approval is recorded. The same module's `on_deny(proposal, decider)` and
`on_view(proposal, viewer)` (`{sub, groups}`) refuse a denial (409) and a read (403) the same
way. The last approval, or a denial, starts the invoker with the
proposal's id alone: the invoker reads everything else from the store, and the run resumes as
the person who decided it. With FORWARD_USER_TOKEN, a decision also hands the invoker that
person's bearer, which the API's authorizer verified, as `user_token`, and one without a bearer
is refused (401) before anything is recorded. The bearer is never logged or answered.
"""

from __future__ import annotations

import json
import os
import time
import uuid

import approval_store as store
import emergency_stop
import proposal
from webapp_api import (
    admitted,
    claims,
    forwarded_bearer,
    hooks,
    member_groups,
    refused,
    response,
)

NAME = os.environ["USE_CASE"]


def _table(env: str):
    import boto3

    return boto3.resource("dynamodb").Table(os.environ[env])


def _invoke(payload: dict) -> None:
    import boto3

    boto3.client("lambda").invoke(
        FunctionName=os.environ["INVOKER_FUNCTION_NAME"],
        InvocationType="Event",
        Payload=json.dumps(payload).encode(),
    )


def _flag(env: str) -> bool:
    return os.environ.get(env) == "true"


def _body(event: dict) -> dict:
    try:
        body = json.loads(event.get("body") or "{}")
    except ValueError:
        raise store.Refused(400, "the body is not JSON") from None
    if not isinstance(body, dict):
        raise store.Refused(400, "the body is not a JSON object")
    return body


def _required(item: dict) -> int:
    """How many approvers `item` needs: APPROVALS_REQUIRED, or more when the hook module's
    `approvals_required(proposal)` asks for more; it never lowers the count."""
    value = os.environ.get("APPROVALS_REQUIRED") or "1"
    if not value.isdigit() or int(value) < 1:
        raise store.Refused(503, "the approvals' required count is not configured")
    floor = int(value)
    try:
        module = hooks()
        count = getattr(module, "approvals_required", None) if module else None
        asked = count(dict(item)) if count else floor
    except Exception as error:  # noqa: BLE001 - a hook that fails refuses
        print(f"[APPROVALS] approvals_required failed: {type(error).__name__}")
        raise store.Refused(
            503, "the approvals' required count is not known now"
        ) from None
    if type(asked) is not int or asked < 1:
        raise store.Refused(503, "the approvals' required count is not known now")
    return max(floor, asked)


def _may_approve(item: dict, option_id, token: dict) -> None:
    write = store.chosen_write(item, option_id)
    reason = write and proposal.outside(
        write, json.loads(os.environ.get("APPROVALS_ALLOWED") or "{}")
    )
    if reason:
        raise store.Refused(409, reason)
    # The agent's put sets `person`; one put over without it would let the starter approve.
    if not item.get("person"):
        raise store.Refused(409, "the proposal names no person who started its run")
    if (
        not _flag("SELF_APPROVAL")
        and token.get("sub")
        and token.get("sub") == item.get("person")
    ):
        raise store.Refused(
            409, "you started this run; someone else approves its own proposal"
        )
    _hook("on_approve", item, token, 409, option_id=option_id)


def _hook(name: str, item: dict, token: dict, status: int, **extra) -> None:
    """Refuse with `status` when the hook module's `name(proposal, person)` returns a reason,
    and with 503 when it raises; a module without it decides nothing. `person` is `{sub,
    groups}` and `extra`."""
    try:
        module = hooks()
        check = getattr(module, name, None) if module else None
        person = {
            "sub": token.get("sub", ""),
            "groups": sorted(member_groups(token)),
            **extra,
        }
        verdict = check(dict(item), person) if check else None
    except Exception as error:  # noqa: BLE001 - a hook that fails refuses
        print(f"[APPROVALS] {name} failed: {type(error).__name__}")
        raise store.Refused(503, "the decision could not be checked now") from None
    if verdict:
        raise store.Refused(status, str(verdict))


def _require_stop_parameter() -> None:
    """Approvals exist only with a stop, so a missing parameter is a misconfiguration."""
    if not os.environ.get(emergency_stop.PARAMETER_ENV):
        raise store.Refused(503, "the emergency stop is not configured")


def _may_decide(token: dict) -> None:
    """With APPROVERS_GROUP, only its members decide. Without it every admitted person may:
    `handler` has admitted only the users group, and `answer`'s caller admits its own."""
    group = os.environ.get("APPROVERS_GROUP")
    if group and group not in member_groups(token):
        raise store.Refused(403, f"only a member of {group} decides a proposal")


def _may_follow(item: dict, token: dict) -> None:
    """A proposal about a subject is read, approved or denied only by someone the use case's
    `may_follow` lets follow that subject, as `POST /runs` asks of whoever runs it, when the hook module
    has the pair that check needs, `place` and `may_follow`. A module without them leaves who
    may approve to its own `on_approve`."""
    subject = item.get("subject")
    if not subject:
        return
    try:
        module = hooks()
        if not all(callable(getattr(module, f, None)) for f in ("place", "may_follow")):
            return
        prefix = module.place(dict(subject))["prefix"]
        joined = " ".join(sorted(member_groups(token)))
        follows = module.may_follow(
            {**token, "cognito:groups": joined}, prefix, subject["id"]
        )
    except Exception as error:  # noqa: BLE001 - a hook that fails refuses
        print(f"[APPROVALS] may_follow failed: {type(error).__name__}")
        raise store.Refused(503, "the approval could not be checked now") from None
    if follows is not True:
        raise store.Refused(403, "you may not follow this proposal's subject")


def _approve(
    proposals, proposal_id, body: dict, token: dict, bearer: str | None
) -> tuple[int, dict]:
    if not token.get("sub"):
        raise store.Refused(403, "the token names no person")
    _may_decide(token)
    _require_stop_parameter()
    state = emergency_stop.standing()
    if state is not None:
        raise store.Refused(409, emergency_stop.refusal(state))
    item = store.get(proposals, proposal_id)
    option_id = body.get("option_id")
    _may_approve(item, option_id, token)
    _may_follow(item, token)
    by, now = f"console:{token.get('sub', '')}", int(time.time())
    required = _required(item)
    done = store.approved(
        proposals,
        proposal_id,
        option_id,
        body.get("digest"),
        by,
        now=now,
        required=required,
        # The starter self-approval was refused against, so a put-over in between lands nothing.
        person=item.get("person"),
    )
    if not done["complete"]:
        store.log_decision(
            "approved",
            proposal_id,
            option_id=option_id,
            by=by,
            approvals=f"{len(done['approved_by'])} of {required}",
        )
        return (
            202,
            {
                "proposal_id": proposal_id,
                "status": "open",
                "approvals": len(done["approved_by"]),
                "required": required,
            },
        )
    run_id = str(uuid.uuid4())
    store.log_decision(
        "approved",
        proposal_id,
        option_id=option_id,
        by=by,
        approvals=f"{len(done['approved_by'])} of {required}",
        run_id=run_id,
    )
    try:
        _invoke(
            {
                "run_id": run_id,
                "approved_proposal_id": proposal_id,
                **({"user_token": bearer} if bearer else {}),
            }
        )
    except Exception as error:  # noqa: BLE001 - logged by class
        print(f"[APPROVALS] could not resume for {proposal_id}: {type(error).__name__}")
        return (
            502,
            {
                "error": "Approved, but the agent could not resume; ask it to propose again"
            },
        )
    return (202, {"proposal_id": proposal_id, "status": "approved", "run_id": run_id})


def _deny(proposals, proposal_id, token: dict, bearer: str | None) -> tuple[int, dict]:
    """Deny, then resume the paused run with its interrupt cancelled, so the agent says the
    write was refused. The denial stands when the resume cannot start: the thread's next turn
    cancels the interrupt (`run_invoker.py`)."""
    if not token.get("sub"):
        raise store.Refused(403, "the token names no person")
    _may_decide(token)
    item = store.get(proposals, proposal_id)
    _may_follow(item, token)
    _hook("on_deny", item, token, 409)
    by, now = f"console:{token.get('sub', '')}", int(time.time())
    store.denied(proposals, proposal_id, by, now=now)
    run_id = str(uuid.uuid4())
    store.log_decision("denied", proposal_id, by=by, run_id=run_id)
    try:
        _invoke(
            {
                "run_id": run_id,
                "denied_proposal_id": proposal_id,
                **({"user_token": bearer} if bearer else {}),
            }
        )
    except Exception as error:  # noqa: BLE001 - logged by class; the denial stands
        print(f"[APPROVALS] could not resume for {proposal_id}: {type(error).__name__}")
        return 200, {"proposal_id": proposal_id, "status": "denied"}
    return (200, {"proposal_id": proposal_id, "status": "denied", "run_id": run_id})


def _stop(method: str, body: dict, token: dict) -> tuple[int, dict]:
    _require_stop_parameter()
    if method == "GET":
        state = emergency_stop.read() or {"stands": False}
        return 200, emergency_stop.public(state)
    reason = body.get("reason")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise store.Refused(400, "say why, in 1 to 500 characters")
    if not token.get("sub"):
        raise store.Refused(403, "the token names no person")
    by, now = f"console:{token['sub']}", int(time.time())
    # Anyone may pull it, which only stops runs; clearing it lets them start again.
    admins = os.environ.get("ADMINS_GROUP")
    if method == "DELETE" and (not admins or admins not in member_groups(token)):
        raise store.Refused(403, f"only a member of {admins or 'the admins'} clears it")
    if method == "POST":
        emergency_stop.write(emergency_stop.pulled(by=by, reason=reason, now=now))
        revoked = store.revoke_grants(_table("GRANTS_TABLE"))
        return 200, {"stands": True, "revoked": revoked}
    state = emergency_stop.read()
    if state is not None and state.get("unreadable"):
        state = None  # the placeholder is not a stored value; never write it back
    emergency_stop.write(emergency_stop.cleared(state, by=by, reason=reason, now=now))
    return 200, {"stands": False}


def answer(
    resource,
    method,
    proposal_id,
    body: dict,
    token: dict,
    bearer: str | None = None,
) -> tuple[int, dict]:
    """The status and body for one route, for the caller to send: `handler` here, or a use
    case's own handler behind its own authorizer. The caller has admitted `token` (a person's
    verified claims), parsed `body` and read `bearer` with `forwarded_bearer` ("" for none,
    which a decision refuses with 401; None when the run is not resumed as its decider). A
    refusal or a failed store is an answer, never a raise."""
    try:
        proposals = _table("PROPOSALS_TABLE")
        if resource == "/stop" and method in ("GET", "POST", "DELETE"):
            return _stop(method, body if method != "GET" else {}, token)
        if resource == "/proposals/{proposal_id}" and method == "GET":
            item = store.get(proposals, proposal_id)
            _may_follow(item, token)
            _hook("on_view", item, token, 403)
            return 200, store.view(proposals, item, required=_required(item))
        if method == "POST" and resource in (
            "/proposals/{proposal_id}/approve",
            "/proposals/{proposal_id}/deny",
        ):
            # The run resumes as the person who decides, so it carries their bearer.
            if bearer == "":
                raise store.Refused(401, "the request carries no bearer to forward")
            if resource.endswith("/approve"):
                return _approve(proposals, proposal_id, body, token, bearer)
            return _deny(proposals, proposal_id, token, bearer)
        return 404, {"error": "no such route"}
    except store.Refused as refusal:
        return refusal.status, {"error": refusal.error}
    except Exception as error:  # noqa: BLE001 - logged by class, never echoed
        print(f"[APPROVALS] the route failed: {type(error).__name__}")
        return 503, {"error": "the approvals store cannot be read now"}


def handler(event, _context):
    token = claims(event)
    if not admitted(token):
        return refused()
    method = event.get("httpMethod")
    try:
        body = _body(event) if method != "GET" else {}
    except store.Refused as refusal:
        return response(refusal.status, {"error": refusal.error})
    return response(
        *answer(
            event.get("resource"),
            method,
            (event.get("pathParameters") or {}).get("proposal_id"),
            body,
            token,
            forwarded_bearer(event),
        )
    )
