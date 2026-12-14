# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Run one app turn on the agent runtime: what `POST /runs` hands off.

Invoked asynchronously, with no retries, with `{run_id, session_id, channel, prompt,
person, subject, props?, user_token?}`. It calls the runtime as the use case's delegating
client, else its reader client, the one client the runtime's authorizer admits
(`runtime_session.caller_token`), and names the person in the delegated-identity header,
which the agent believes only from that client (`sap_kit/agent/identity.py`). A person's
token reaches the runtime only when the run routes forward it (`user_token`), on its own
header, which the agent verifies as that person's; it is never logged. With
FORWARD_USER_TOKEN a new turn without the named person's unexpired token runs nothing, as a
resume without its decider's does.

The body is an AG-UI `RunAgentInput`; `forwardedProps.run` carries the channel and the
subject, which the agent publishes on and reads. The stream is drained and dropped: the
agent publishes its own copy on the channel. Two things the agent cannot do for itself:

- a run past this function's budget, or silent past the idle timeout, is stopped, since
  closing the socket does not stop the runtime;
- a stream that ends without RUN_FINISHED or RUN_ERROR gets a RUN_ERROR on the channel,
  numbered after every event the agent streamed, so the web app stops waiting.

A run about a subject releases its claim when it ends, however it ends.

A new turn's run grant is the use case's, through two hooks (`sap_kit/webapp_runs.py`,
Hooks): `grant(run, caller)` mints it in the use case's own table and returns its secret
(None for no grant), and `revoke(run, secret)` drops it when the run ends, however it ends.
`run` is `{run_id, session_id, channel, person, subject, props}`; `caller` is the Gateway
caller key of the forwarded person's token (`run_grant.caller_key`), else "". A grant that
cannot be minted starts no run, so a run never goes without the grant its checks need.

A resume after an approval (`{run_id, approved_proposal_id, user_token?}`, from
`approvals_api.py`) is built from the stored proposal, never from the message: the invoker
consumes the approval, logs it (`[APPROVALS] consumed`, by the approver), and runs the
proposal's thread again with the AG-UI `resume` the store builds, which answers the interrupt
the agent paused on with the decided option. The resumed run acts as the person whose
decision completed it, named in the delegated-identity header; `forwardedProps.run.owner`
names the thread's starter, whose Memory holds the interrupt. With FORWARD_USER_TOKEN the
event must carry that person's unexpired token, which rides on its header as a start's does;
without it nothing runs and the approval stays unspent, never falling back to the agent's own
client. For an option with a write it
first mints the run's grant for that option's digest and target, hands the agent the secret
on RUNTIME_GRANT_HEADER, and revokes the grant when the run ends; an option without a write
resumes with no grant. The grant names WRITER_CLIENT_ID, or the approver's caller key when
their token is forwarded.

A denial (`{run_id, denied_proposal_id}`) resumes the thread the same way with the
interrupt cancelled: no consume, no grant, and the stop does not hold it back, since it
writes nothing. A new turn on a use case with approvals (PROPOSALS_TABLE set) first closes its
session's open proposal as superseded (`approval_store.supersede_open`): the agent cancels the
interrupt that proposal waits on before it takes the turn.
"""

from __future__ import annotations

import functools
import os
import time

import approval_store as store
import emergency_stop
import run_events
import run_grant
import runtime_session
from webapp_api import hooks

#: Longer than the run's own budget, so a run never outlives its grant; the TTL is the backstop.
GRANT_TTL_SECONDS = 1200
NOT_APPROVED = {"type": "RUN_ERROR", "code": "NOT_APPROVED"}
NOT_FINISHED = {
    "type": "RUN_ERROR",
    "code": "RUN_NOT_FINISHED",
    "message": "The agent stopped before it finished. Ask again.",
}
# The deadline is checked before a read that can block for the whole idle timeout, so the
# margin must exceed it, or the run is killed mid-read with nothing told.
_DEADLINE_MARGIN_SECONDS = runtime_session.IDLE_TIMEOUT_SECONDS + 15
_MIN_RUN_BUDGET_SECONDS = 30
#: The function's timeout (sap_kit/webapp_runs.py INVOKER_TIMEOUT_SECONDS).
_FUNCTION_TIMEOUT_SECONDS = 900
# Used only without an invocation context, as in a test.
_FALLBACK_RUN_BUDGET_SECONDS = _FUNCTION_TIMEOUT_SECONDS - _DEADLINE_MARGIN_SECONDS


def _tables():
    import boto3

    dynamodb = boto3.resource("dynamodb")
    return (
        dynamodb.Table(os.environ["PROPOSALS_TABLE"]),
        dynamodb.Table(os.environ["GRANTS_TABLE"]),
    )


def _decider(item: dict, cancel: bool) -> str:
    """The person whose decision resumes the run: the denier, or the approver whose approval
    completed it. A decision that names no person (`console:<sub>`) resumes nothing."""
    ref = item.get("denied_by") if cancel else (item.get("approved_by") or [""])[-1]
    person = ref.removeprefix("console:") if isinstance(ref, str) else ""
    if not person or person == ref:
        raise store.Refused(409, "the decision names no person to resume as")
    return person


def _decider_token(token, person: str) -> str:
    """`token` when it is `person`'s and unexpired, read unverified: the API's authorizer
    verified it, and the agent verifies it again (`sap_kit/agent/identity.py`). Refuses
    anything else, so a resume never falls back to the agent's own client."""
    try:
        claims = run_grant.bearer_claims({"authorization": f"Bearer {token}"})
    except Exception:  # noqa: BLE001 - malformed is refused below, the value never logged
        claims = {}
    if not isinstance(claims, dict):
        claims = {}
    expiry = claims.get("exp")
    if (
        not token
        or claims.get("sub") != person
        or not isinstance(expiry, int | float)
        or expiry <= time.time()
    ):
        raise store.Refused(401, "the run carries no token of the person it acts as")
    return token


def _resumed(event: dict) -> tuple[dict | None, str | None]:
    """The run after a decision and the secret of its grant: (run, secret) for an approved
    option with a write, (run, None) for one without or for a denial, (None, None) once the
    web app has been told why nothing will run."""
    run_id = event.get("run_id", "")
    cancel = bool(event.get("denied_proposal_id"))
    try:
        proposals, grants = _tables()
        item = store.get(
            proposals,
            event.get("denied_proposal_id" if cancel else "approved_proposal_id"),
        )
    except Exception as error:  # noqa: BLE001 - logged by class; nothing to resume
        print(f"[RUN] run {run_id}: no proposal to resume: {type(error).__name__}")
        return None, None
    now = int(time.time())
    try:
        if item.get("decision") != ("denied" if cancel else "approved"):
            raise store.Refused(
                409, f"the proposal is not {'denied' if cancel else 'approved'}"
            )
        # The run acts as the person who decided; the thread stays its starter's (`owner`).
        person = _decider(item, cancel)
        forwarding = os.environ.get("FORWARD_USER_TOKEN") == "true"
        token = _decider_token(event.get("user_token"), person) if forwarding else None
        resumed = {
            **store.resume_event(item, run_id),
            "person": person,
            "owner": item.get("person") or "",
            **({"user_token": token} if token else {}),
        }
        if cancel:
            _supersede_others(proposals, item)
            return resumed, None
        # The stop is read before the approval is spent, so a stop leaves it unconsumed.
        if not os.environ.get(emergency_stop.PARAMETER_ENV):
            raise store.Refused(503, "the emergency stop is not configured")
        state = emergency_stop.standing()
        if state is not None:
            raise store.Refused(409, emergency_stop.refusal(state))
        digest = store.digest_of(item, item.get("option_id"))
        target = item.get("target")
        writes = digest is not None
        if writes and (not isinstance(target, str) or not target):
            raise store.Refused(409, "the approved proposal names no SAP system")
        # Read before the approval is spent, so a missing setting leaves it unconsumed. A
        # forwarded token reaches the Gateway as the approver, so the grant names them.
        writer = (
            (_caller(token) if forwarding else os.environ["WRITER_CLIENT_ID"])
            if writes
            else ""
        )
        store.consume(proposals, item["proposal_id"], run_id=run_id, now=now)
        store.log_decision(
            "consumed",
            item["proposal_id"],
            option_id=item.get("option_id"),
            by=f"console:{person}",
            run_id=run_id,
        )
        _supersede_others(proposals, item)
        if not writes:
            return resumed, None
        secret = run_grant.mint(
            grants,
            run_id=run_id,
            client_id=writer,
            expires_at=now + GRANT_TTL_SECONDS,
            digest=digest,
            target=target,
        )
        return resumed, secret
    except Exception as error:  # noqa: BLE001 - the web app hears the reason
        reason = (
            error.error
            if isinstance(error, store.Refused)
            else "the approval could not be checked"
        )
        print(f"[RUN] run {run_id} not resumed: {type(error).__name__}")
        message = (
            f"The agent could not be told of the denial: {reason}."
            if cancel
            else f"The approved write did not run: {reason}."
        )
        _tell_console(
            item.get("channel") or "",
            run_id,
            seq_start=1,
            event={**NOT_APPROVED, "message": message},
        )
        return None, None


def _supersede_others(proposals, item: dict) -> None:
    """Close the other open proposals of a resumed proposal's session: the agent cancels
    every interrupt the resume does not answer. A failure is logged; those proposals can
    never resume either way."""
    try:
        store.supersede_open(
            proposals,
            item["subject_key"],
            item["session_id"],
            now=int(time.time()),
            keep=item["proposal_id"],
        )
    except Exception as error:  # noqa: BLE001 - logged by class
        print(f"[RUN] other proposals kept open: {type(error).__name__}")


def _supersede_open(event: dict) -> None:
    """Close this session's open proposal before a new turn; a failure is logged and the
    turn goes on, since the agent cancels the proposal's interrupt either way."""
    if not os.environ.get("PROPOSALS_TABLE"):
        return
    try:
        key = store.subject_key(event.get("subject"), event["session_id"])
        closed = store.supersede_open(
            _tables()[0], key, event["session_id"], now=int(time.time())
        )
    except Exception as error:  # noqa: BLE001 - logged by class; nothing can resume it
        print(
            f"[RUN] run {event.get('run_id', '')}: open proposal kept: {type(error).__name__}"
        )
        return
    if closed:
        print(f"[RUN] run {event.get('run_id', '')} supersedes {', '.join(closed)}")


def _revoke(run_id: str, secret: str) -> None:
    try:
        run_grant.revoke(_tables()[1], run_id, secret)
    except Exception as error:  # noqa: BLE001 - the TTL is the backstop
        if store._condition_failed(error):
            return  # already gone: its one write spent it, or the stop revoked it
        print(f"[RUN] grant of run {run_id} not revoked: {type(error).__name__}")


def _run_deadline(context) -> float:
    """A monotonic deadline for the whole run, from the Lambda's own remaining time."""
    remaining_ms = None
    if context is not None and hasattr(context, "get_remaining_time_in_millis"):
        try:
            remaining_ms = context.get_remaining_time_in_millis()
        except Exception:  # nosec B110 - a missing budget falls back below  # noqa: BLE001
            remaining_ms = None
    if not remaining_ms:
        return time.monotonic() + _FALLBACK_RUN_BUDGET_SECONDS
    budget = max(
        remaining_ms / 1000.0 - _DEADLINE_MARGIN_SECONDS, _MIN_RUN_BUDGET_SECONDS
    )
    return time.monotonic() + budget


def _invoke(
    event: dict, *, deadline: float, grant: str | None = None
) -> runtime_session.Outcome:
    body = {
        "threadId": event["session_id"],
        "runId": event["run_id"],
        # RunAgentInput requires the key; nothing reads it back.
        "state": None,
        # A resume carries no turn: it answers the interrupt the thread paused on.
        "messages": []
        if event.get("resume")
        else [
            {
                "id": f"input-{event['run_id']}",
                "role": "user",
                "content": event["prompt"],
            }
        ],
        "tools": [],
        "context": [],
        "forwardedProps": {
            "run": {
                "channel": event.get("channel") or "",
                "subject": event.get("subject"),
                **({"props": event["props"]} if event.get("props") else {}),
                **({"owner": event["owner"]} if event.get("owner") else {}),
            }
        },
        **({"resume": event["resume"]} if event.get("resume") else {}),
    }
    return runtime_session.invoke(
        body,
        session_id=event["session_id"],
        deadline=deadline,
        person=event.get("person") or "",
        grant=grant,
        user_token=event.get("user_token") or None,
    )


def _caller(user_token: str | None) -> str:
    """The Gateway caller key of a forwarded person's token, read unverified: the API's
    authorizer verified it, and a wrong key only fails closed at the run checks."""
    if not user_token:
        return ""
    claims = run_grant.bearer_claims({"authorization": f"Bearer {user_token}"})
    return run_grant.caller_key(claims)


def _drop(revoke, run: dict, secret: str) -> None:
    try:
        revoke(run, secret)
    except Exception as error:  # noqa: BLE001 - the grant's own expiry is the backstop
        print(f"[RUN] grant of run {run['run_id']} not revoked: {type(error).__name__}")


def _hooked_grant(event: dict):
    """(secret, drop) for a new turn's grant from the use case's hooks, (None, None)
    without a `grant` hook. Raises when one cannot be minted."""
    module = hooks()
    mint = getattr(module, "grant", None)
    if mint is None:
        return None, None
    revoke = getattr(module, "revoke", None)
    if not callable(revoke):
        raise TypeError("a grant hook needs a revoke hook")
    run = {
        "run_id": event["run_id"],
        "session_id": event["session_id"],
        "channel": event.get("channel") or "",
        "person": event.get("person") or "",
        "subject": event.get("subject"),
        "props": event.get("props") or {},
    }
    secret = mint(run, _caller(event.get("user_token")))
    if secret is None:
        return None, None
    if not isinstance(secret, str) or not secret:
        raise TypeError("grant() returned no secret")
    return secret, functools.partial(_drop, revoke, run, secret)


def _release(subject: dict, run_id: str) -> None:
    try:
        module = hooks()
        if module is not None:
            module.release(subject, run_id)
    except Exception as error:  # noqa: BLE001 - the hook's own staleness frees it later
        print(f"[RUN] could not release run {run_id}: {type(error).__name__}")


def _tell_console(
    channel: str, run_id: str, *, seq_start: int, event: dict = NOT_FINISHED
) -> None:
    publisher = run_events.publisher(channel, run_id, seq_start=seq_start)
    if publisher is not None:
        publisher.publish(event)
        publisher.close(wait=True)


def handler(event, context):
    run_id = event.get("run_id", "")
    terminal, events = "none", 0
    grant = drop = None
    resumed = bool(event.get("approved_proposal_id") or event.get("denied_proposal_id"))
    if resumed:
        event, grant = _resumed(event)
        if event is None:
            return {}
        if grant is not None:
            drop = functools.partial(_revoke, run_id, grant)
    else:
        if os.environ.get("FORWARD_USER_TOKEN") == "true":
            # As a resume does: no run as a person without that person's own token.
            try:
                _decider_token(event.get("user_token"), event.get("person") or "")
            except store.Refused as refused:
                print(f"[RUN] run {run_id} not started: {refused.error}")
                _tell_console(
                    event.get("channel") or "",
                    run_id,
                    seq_start=1,
                    event={**NOT_FINISHED, "code": "NO_USER_TOKEN"},
                )
                return {}
        _supersede_open(event)
    try:
        if not resumed:
            grant, drop = _hooked_grant(event)
        terminal, events, _ = _invoke(
            event, deadline=_run_deadline(context), grant=grant
        )
        print(f"[RUN] run {run_id} ended: {terminal}")
    except Exception as error:  # noqa: BLE001 - logged by class; the web app hears below
        code = getattr(error, "code", "")
        print(f"[RUN] run {run_id} failed: {type(error).__name__} {code}".rstrip())
    finally:
        if drop is not None:
            drop()
        if event.get("subject"):
            _release(event["subject"], run_id)
    if terminal not in ("RUN_FINISHED", "RUN_ERROR"):
        _tell_console(event.get("channel") or "", run_id, seq_start=events + 1)
    return {}
