# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Start and stop an app's agent run.

    POST /runs       {session_id, prompt, subject?}  hand the run to the invoker; refused
                     while the emergency stop stands or cannot be read (409)
    POST /runs/stop  {session_id} or {subject}       end the run's runtime session

Each route runs `webapp_api.admitted` first: the id token was issued to this app's
client, for a member of `<name>-users`.

A run with no subject is a conversation on `/runs/<session_id>`, the UUID the browser
minted. It claims nothing, so two tabs never share one. Its runtime session is
`<name>-<session_id>`, so its Memory session starts with the use case's name.

A run about a subject (`{kind, id, label?}`; the kit never reads `kind`) needs the use
case's hooks (`sap_kit/webapp_runs.py`, Hooks): `place` names the subject's channel prefix
and runtime session, `may_follow` decides who may run or stop it (who may follow it), and
`claim` holds the subject for one run at a time, 409 while another holds it. Without them
a subject run is refused. Hooks get the token's claims with `cognito:groups` as one
space-separated string of the groups `GROUP_CLAIMS` names (`roles` under direct identity).

The invocation is asynchronous, because a run outlives an API Gateway request by minutes;
the browser watches the run's channel.

A use case's `start(claims, body, subject)` hook, when it has one, decides the run's props:
a JSON object (at most 4 KB) such as the run's intent, which rides to the agent
(`forwardedProps.run.props`) and to the invoker's `grant` hook. It runs after `may_follow`
and before `claim`. An error it raises with a `status` of 400 to 499 answers that status in
its words, PermissionError 403, ValueError 400; any other is a 500. When `RUN_HOOKS` names
hooks that will not import, every start is a 503.

With FORWARD_USER_TOKEN (direct identity, `sap_kit/webapp_runs.py`), the bearer the API's
authorizer verified rides with the run as `user_token`, so the agent reaches the Gateway as
this person. It is never logged, never answered, and never handed to a hook.
"""

from __future__ import annotations

import json
import os
import uuid

import emergency_stop
import runtime_session
from run_events import channel_for
from run_subscribe import SEGMENT, SESSION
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
#: Checked before the hand-off: an asynchronous invoke carries at most 256 KB, and a
#: chat turn needs far less.
MAX_PROMPT_BYTES = 32_000
_KIND_MAX = 50
_LABEL_MAX = 200
_SUBJECT_HOOKS = ("place", "may_follow", "claim", "release")
#: The `start` hook's props ride in the asynchronous invoke and on the grant.
MAX_PROPS_BYTES = 4096


class _Refusal(Exception):
    def __init__(self, status: int, error: str, **extra):
        super().__init__(error)
        self.answer = response(status, {"error": error, **extra})


def _invoke(payload: dict) -> None:
    import boto3

    boto3.client("lambda").invoke(
        FunctionName=os.environ["INVOKER_FUNCTION_NAME"],
        InvocationType="Event",
        Payload=json.dumps(payload).encode(),
    )


def _stop_session(session_id: str) -> bool:
    try:
        arn = runtime_session.agent_arn()
    except Exception as error:  # noqa: BLE001 - no runtime yet, so nothing runs
        print(f"[RUN] no runtime to stop: {type(error).__name__}")
        return False
    return runtime_session.stop(
        session_id,
        runtime_arn=arn,
        region=os.environ.get("AWS_REGION", "us-east-1"),
        token=runtime_session.caller_token,
    )


def _body(event: dict) -> dict:
    try:
        body = json.loads(event.get("body") or "{}")
    except ValueError:
        raise _Refusal(400, "the body is not JSON") from None
    if not isinstance(body, dict):
        raise _Refusal(400, "the body is not a JSON object")
    return body


def _session_id(body: dict) -> str:
    value = body.get("session_id")
    if not isinstance(value, str) or not SESSION.fullmatch(value):
        raise _Refusal(400, "session_id must be the UUID the web app minted")
    return value


def _subject(body: dict) -> dict | None:
    subject = body.get("subject")
    if subject is None:
        return None
    label = subject.get("label", "") if isinstance(subject, dict) else None
    if not (
        isinstance(subject, dict)
        and isinstance(subject.get("kind"), str)
        and 0 < len(subject["kind"]) <= _KIND_MAX
        and isinstance(subject.get("id"), str)
        and SEGMENT.fullmatch(subject["id"])
        and isinstance(label, str)
        and len(label) <= _LABEL_MAX
    ):
        raise _Refusal(
            400,
            "subject must be {kind, id, label?}: an id of letters, digits and dashes, "
            "at most 50",
        )
    return {k: subject[k] for k in ("kind", "id", "label") if k in subject}


def _hook_claims(token: dict) -> dict:
    joined = " ".join(sorted(member_groups(token)))
    return {**token, "cognito:groups": joined}


def _subject_hooks():
    try:
        module = hooks()
    except Exception as error:  # noqa: BLE001 - a hook that will not import refuses
        print(f"[RUN] the run hooks will not load: {type(error).__name__}")
        raise _Refusal(503, f"{NAME} cannot take a run about a subject now") from None
    if module is None or not all(
        callable(getattr(module, f, None)) for f in _SUBJECT_HOOKS
    ):
        raise _Refusal(400, f"{NAME} takes no runs about a subject")
    return module


def _place(module, subject: dict, token: dict) -> dict:
    """The subject's channel prefix and runtime session, once the person may follow it."""
    try:
        where = module.place(subject)
    except ValueError as error:
        raise _Refusal(400, str(error)) from None
    prefix, session = where.get("prefix", ""), where.get("session_id", "")
    if not (
        isinstance(prefix, str)
        and SEGMENT.fullmatch(prefix)
        and isinstance(session, str)
        and 33 <= len(session) <= 100
    ):
        raise RuntimeError("place() named no usable channel prefix or runtime session")
    if module.may_follow(_hook_claims(token), prefix, subject["id"]) is not True:
        raise _Refusal(403, f"You may not run {NAME}'s agent on this {subject['kind']}")
    return {"prefix": prefix, "session_id": session}


def _user_token(event: dict) -> str | None:
    """The bearer the authorizer verified, when the run forwards it; a 401 without one."""
    token = forwarded_bearer(event)
    if token == "":
        raise _Refusal(401, "the request carries no bearer to forward")
    return token


def _hook_refusal(error: Exception) -> _Refusal | None:
    """The answer a hook's deliberate refusal names, in its own words: a `status` of 400
    to 499, PermissionError 403, ValueError 400. None for any other failure, a 500."""
    status = getattr(error, "status", None)
    if isinstance(status, int) and not isinstance(status, bool) and 400 <= status < 500:
        return _Refusal(status, str(error))
    if isinstance(error, PermissionError):
        return _Refusal(403, str(error))
    if isinstance(error, ValueError):
        return _Refusal(400, str(error))
    return None


def _props(body: dict, token: dict, subject: dict | None) -> dict:
    """The run's props from the use case's `start` hook, {} without one. Only the hook
    decides them: nothing in the body is taken as a prop."""
    try:
        module = hooks()
    except Exception as error:  # noqa: BLE001 - hooks that will not import refuse
        print(f"[RUN] the run hooks will not load: {type(error).__name__}")
        raise _Refusal(503, f"{NAME} cannot take a run now") from None
    start = getattr(module, "start", None)
    if start is None:
        return {}
    try:
        props = start(_hook_claims(token), body, subject)
    except Exception as error:
        refusal = _hook_refusal(error)
        if refusal is None:
            raise
        raise refusal from None
    if not isinstance(props, dict) or len(json.dumps(props).encode()) > MAX_PROPS_BYTES:
        raise RuntimeError("start() returned no JSON object of at most 4 KB")
    return props


def _refuse_while_stopped() -> None:
    if not os.environ.get(emergency_stop.PARAMETER_ENV):
        return
    state = emergency_stop.standing()
    if state is not None:
        raise _Refusal(409, emergency_stop.refusal(state))


def _start(body: dict, token: dict, user_token: str | None = None) -> dict:
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise _Refusal(400, "prompt is required")
    if len(prompt.encode()) > MAX_PROMPT_BYTES:
        raise _Refusal(400, "prompt is too large")
    session_id = _session_id(body)
    subject = _subject(body)
    _refuse_while_stopped()
    run_id = str(uuid.uuid4())
    module = where = None
    if subject is not None:
        module = _subject_hooks()
        where = _place(module, subject, token)
    props = _props(body, token, subject)
    if where is None:
        channel, runtime = channel_for(session_id), f"{NAME}-{session_id}"
    else:
        channel = channel_for(subject["id"], prefix=where["prefix"])
        runtime = where["session_id"]
        held = module.claim(subject, run_id)
        if held:
            raise _Refusal(409, "already_running", run_id=held)
    try:
        _invoke(
            {
                "run_id": run_id,
                "session_id": runtime,
                "channel": channel,
                "prompt": prompt.strip(),
                "person": token.get("sub", ""),
                "subject": subject,
                **({"props": props} if props else {}),
                # Beside the run, never in its prompt: the invoker sends it as a header.
                **({"user_token": user_token} if user_token else {}),
            }
        )
    except Exception as error:  # noqa: BLE001 - logged by class, never echoed
        print(f"[RUN] could not hand off run {run_id}: {type(error).__name__}")
        if module is not None:
            try:
                module.release(subject, run_id)
            except Exception as failure:  # noqa: BLE001 - logged by class
                print(f"[RUN] release failed: {type(failure).__name__}")
        return response(502, {"error": "Could not start the run"})
    return response(
        202, {"run_id": run_id, "session_id": session_id, "channel": channel}
    )


def _stop(body: dict, token: dict) -> dict:
    subject = _subject(body)
    module = None
    if subject is None:
        runtime = f"{NAME}-{_session_id(body)}"
    else:
        module = _subject_hooks()
        runtime = _place(module, subject, token)["session_id"]
    # The invoker releases with its own run id when the stopped stream ends, so a stop
    # cannot free a later run's claim.
    # `stopped: false` means the run may still be going.
    stopped = _stop_session(runtime)
    return response(202, {"stopped": stopped})


def handler(event, _context):
    token = claims(event)
    if not admitted(token):
        return refused()
    try:
        body = _body(event)
        if event.get("resource") == "/runs/stop":
            return _stop(body, token)
        return _start(body, token, _user_token(event))
    except _Refusal as refusal:
        return refusal.answer
    except Exception as error:  # noqa: BLE001 - logged by class, never echoed
        print(f"[RUN] the route failed: {type(error).__name__}")
        return response(500, {"error": "the use case's run hooks failed"})
