# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The agent's runtime as the web app's functions reach it: its ARN, the reader's bearer,
its URLs, a stop, and `invoke`, one run on it.

The runtime's authorizer admits the reader client alone (`sap_kit/agent_stack.py`), or the
use case's delegating client in its place, so `POST /runs/stop` and the invoker both call it
with `caller_token()`: the delegating client's token when `DELEGATING_CLIENT_ID` is set
(`sap_kit/webapp_runs.py`, Delegating), else the reader's. The delegating client's secret is
held by these two functions alone, unlike the reader's, so no other holder can name a person. StopRuntimeSession
enforces the method the authorizer uses, so it takes the bearer too, not SigV4.

`invoke` is the invoke core: the request, the stream drained line by line and dropped, and
the stop a timed-out run needs. The invoker uses it, and a use case's own invoker (a queue
consumer, say) may link this one file and call it with a body of its own.

`stop` is best effort: a failure is logged by its class and reported as False, never
raised, because each caller still has its own release to make. The class and never the
message: urllib's ValueError for a bad header inlines the header's value, here a bearer.
"""

from __future__ import annotations

import base64
import codecs
import http.client
import json
import logging
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import NamedTuple

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10
DELEGATED_IDENTITY_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-User-Identity"
#: run_grant.RUNTIME_GRANT_HEADER, copied: this file ships alone.
GRANT_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Run-Grant"
#: A person's own token, which the agent verifies (`sap_kit/agent/identity.py`,
#: forwarded_user_token) and reaches the Gateway with.
USER_TOKEN_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-User-Token"
#: Silence longer than this is a dead stream. A healthy run's longest quiet stretch is one
#: tool call, which the agent's Gateway client gives 120 s (sap_kit/agent/gateway.py).
IDLE_TIMEOUT_SECONDS = 180
_READ_CHUNK_BYTES = 65536
# A terminal event is a type, a code and a short message. A longer line is some other
# event (a tool result can be megabytes), so it is counted and dropped unparsed.
_MAX_TERMINAL_LINE_CHARS = 16384
_MAX_CODE_CHARS = 100
_reader = None
_delegating: tuple[str, float] | None = None


class Outcome(NamedTuple):
    """How a run ended: `terminal` is RUN_FINISHED, RUN_ERROR, none (the stream ended
    without either) or timeout; `events` counts its `data:` events; `code` is the
    RUN_ERROR's code, when it named a short one."""

    terminal: str
    events: int
    code: str = ""


def agent_arn() -> str:
    """The agent runtime's ARN, read per call: the agent's stack deploys after this one."""
    import boto3

    name = os.environ["RUNTIME_ARN_PARAMETER"]
    return boto3.client("ssm").get_parameter(Name=name)["Parameter"]["Value"]


def reader_token() -> str:
    """The reader client's bearer, cached until a minute before it expires."""
    global _reader
    if _reader is None:
        from mcp_gateway_proxy import ReaderToken

        _reader = ReaderToken(
            os.environ["PROJECT_NAME"],
            os.environ["ENVIRONMENT"],
            os.environ["USE_CASE"],
            None,
        )
    return _reader()


def delegating_token() -> str:
    """The delegating client's client_credentials bearer, cached until a minute before it
    expires. DELEGATING_CLIENT_ID, DELEGATING_SECRET_ARN, DELEGATING_SCOPE and
    DELEGATING_TOKEN_URL (https only) must all be set."""
    global _delegating
    if _delegating and time.monotonic() < _delegating[1]:
        return _delegating[0]
    endpoint = os.environ["DELEGATING_TOKEN_URL"]
    if not endpoint.startswith("https://"):
        raise ValueError("the delegating token endpoint must be https")
    import boto3

    client_id = os.environ["DELEGATING_CLIENT_ID"]
    scope = os.environ["DELEGATING_SCOPE"]
    secret = boto3.client("secretsmanager").get_secret_value(
        SecretId=os.environ["DELEGATING_SECRET_ARN"]
    )["SecretString"]
    # Form-encoded before Basic, as RFC 6749 2.3.1 asks: an Entra secret can carry `~`.
    pair = f"{urllib.parse.quote_plus(client_id)}:{urllib.parse.quote_plus(secret)}"
    request = urllib.request.Request(
        endpoint,
        data=urllib.parse.urlencode(
            {"grant_type": "client_credentials", "scope": scope}
        ).encode(),
        headers={
            "Authorization": f"Basic {base64.b64encode(pair.encode()).decode()}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    with urllib.request.urlopen(  # nosec B310 - https asserted above  # nosemgrep: dynamic-urllib-use-detected
        request, timeout=TIMEOUT_SECONDS
    ) as response:
        body = json.loads(response.read())
    _delegating = (
        body["access_token"],
        time.monotonic() + int(body["expires_in"]) - 60,
    )
    return _delegating[0]


def caller_token() -> str:
    """The bearer the runtime admits from the run functions: the delegating client's when
    one is configured, else the reader's."""
    if os.environ.get("DELEGATING_CLIENT_ID"):
        return delegating_token()
    return reader_token()


def url(arn: str, region: str, action: str) -> str:
    """The runtime's `action` (`invocations`, `stopruntimesession`) on its DEFAULT endpoint."""
    escaped = urllib.parse.quote(arn, safe="")
    return (
        f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/{escaped}"
        f"/{action}?qualifier=DEFAULT"
    )


def stop(
    session_id: str,
    *,
    runtime_arn: str,
    region: str,
    token: Callable[[], str],
    timeout: float = TIMEOUT_SECONDS,
) -> bool:
    """Whether the runtime agreed to stop `session_id`."""
    try:
        request = urllib.request.Request(
            url(runtime_arn, region, "stopruntimesession"),
            data=b"{}",
            headers={
                "Authorization": f"Bearer {token()}",
                "Content-Type": "application/json",
                "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": session_id,
            },
            method="POST",
        )
        with urllib.request.urlopen(  # nosec B310 - the runtime's own URL  # nosemgrep: dynamic-urllib-use-detected
            request, timeout=timeout
        ) as response:
            response.read()
        return True
    except Exception as error:  # noqa: BLE001 - logged by class, never echoed
        logger.warning(
            f"[RUN] stop session {session_id} failed: {type(error).__name__}"
        )
        return False


def _note(line: str, seen: dict[str, str]) -> int:
    """1 for an SSE `data:` line, recording a terminal event's type (and a RUN_ERROR's
    code); else 0. By the event's `type`, never by a substring: model output can hold
    "RUN_ERROR"."""
    if not line.startswith("data:"):
        return 0
    try:
        event = json.loads(line[5:])
    except ValueError:
        return 1
    if isinstance(event, dict) and event.get("type") in ("RUN_ERROR", "RUN_FINISHED"):
        code = event.get("code")
        short = isinstance(code, str) and len(code) <= _MAX_CODE_CHARS
        seen.setdefault(event["type"], code if short else "")
    return 1


def _outcome(seen: dict[str, str], events: int) -> Outcome:
    # A failure outranks a completion: a stream reporting both is not a success.
    if "RUN_ERROR" in seen:
        return Outcome("RUN_ERROR", events, seen["RUN_ERROR"])
    return Outcome("RUN_FINISHED" if "RUN_FINISHED" in seen else "none", events)


def drain(resp, *, deadline: float) -> Outcome:
    """The stream's outcome, read line by line as it arrives and never buffered."""
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    seen: dict[str, str] = {}
    events = 0
    pending = ""
    # Inside a line already dropped as too long: its rest is dropped too.
    overlong = False
    while True:
        if time.monotonic() > deadline:
            return Outcome("timeout", events)
        # read1, not read: read(amt) blocks until that many bytes arrive, so the deadline
        # above would run once.
        try:
            chunk = resp.read1(_READ_CHUNK_BYTES)
        except TimeoutError:
            return Outcome("timeout", events)
        except (OSError, http.client.HTTPException):
            return _outcome(seen, events)
        if not chunk:
            break
        *lines, pending = (pending + decoder.decode(chunk)).split("\n")
        for line in lines:
            if overlong:
                overlong = False
                continue
            events += _note(line.rstrip("\r"), seen)
        if len(pending) > _MAX_TERMINAL_LINE_CHARS:
            events += pending.startswith("data:")
            pending, overlong = "", True
    if not overlong:
        events += _note((pending + decoder.decode(b"", final=True)).rstrip("\r"), seen)
    return _outcome(seen, events)


def _is_timeout(error: Exception) -> bool:
    if isinstance(error, urllib.error.URLError):
        error = error.reason
    return isinstance(error, (TimeoutError, socket.timeout))


def invoke(
    body: dict,
    *,
    session_id: str,
    deadline: float,
    person: str = "",
    grant: str | None = None,
    user_token: str | None = None,
    token: Callable[[], str] | None = None,
    runtime_arn: str | None = None,
    region: str | None = None,
) -> Outcome:
    """Run `body`, an AG-UI RunAgentInput, on the runtime's session `session_id`.

    `person` goes in the delegated-identity header, which the agent believes only from a
    client allowed to delegate (`sap_kit/agent/identity.py`); `grant` is the run grant's
    secret, on GRANT_HEADER; `user_token` that person's own token, on USER_TOKEN_HEADER. A run past `deadline` (monotonic), or one that times out
    before the runtime answers, has its session stopped, since closing the socket does not
    stop the runtime. A transport failure raises, after that stop.
    """
    region = region or os.environ.get("AWS_REGION", "us-east-1")
    arn = runtime_arn or agent_arn()
    token = token or caller_token
    headers = {
        "Authorization": f"Bearer {token()}",
        "Accept": "text/event-stream",
        "Content-Type": "application/json",
        "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": session_id,
    }
    if person:
        headers[DELEGATED_IDENTITY_HEADER] = person
    if grant:
        headers[GRANT_HEADER] = grant
    if user_token:
        headers[USER_TOKEN_HEADER] = user_token
    request = urllib.request.Request(
        url(arn, region, "invocations"),
        data=json.dumps(body).encode(),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(  # nosec B310 - the runtime's own URL  # nosemgrep: dynamic-urllib-use-detected
            request, timeout=IDLE_TIMEOUT_SECONDS
        ) as resp:
            outcome = drain(resp, deadline=deadline)
    except Exception as error:
        if _is_timeout(error):
            # No headers within the idle timeout: the runtime may still be running.
            stop(session_id, runtime_arn=arn, region=region, token=token)
        raise
    # Only a timeout stops the session: a stream that ended early or was cut means the
    # agent has already ended or is gone.
    if outcome.terminal == "timeout":
        stop(session_id, runtime_arn=arn, region=region, token=token)
    return outcome
