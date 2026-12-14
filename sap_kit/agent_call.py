# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""One question to a use case's agent, over HTTPS, as a client its runtime admits.

The runtime (`sap_kit.agent_stack.sap_agent`) takes an AG-UI `RunAgentInput` and streams
AG-UI events back as server-sent events. `ask` sends one user message in the given session
and reads the stream line by line: the answer's text, the tools the agent called, and the
run's error if it stopped. A use case's `ops.py ask` and its `verify.py` both use it.
Standard library only, so it runs wherever `verify.py` does.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field


class AgentError(Exception):
    """The call failed. `status` is the runtime's HTTP status, or 0 when the runtime was
    not reached (connection, DNS or TLS failure, or a timeout or reset while reading)."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail if status == 0 else f"HTTP {status}: {detail}")
        self.status = status


@dataclass
class Answer:
    text: str = ""
    tools: list[str] = field(default_factory=list)
    finished: bool = False
    error: str | None = None


def invocation(
    arn: str,
    region: str,
    bearer: str | None,
    question: str,
    *,
    session: str,
    channel: str | None = None,
) -> urllib.request.Request:
    """The POST for one run. `session` (33 characters or more) is also the AG-UI thread,
    which keys the agent's Memory session; `channel` names an app's run channel."""
    run = str(uuid.uuid4())
    body = {
        "threadId": session,
        "runId": run,
        "state": None,
        "messages": [{"id": f"input-{run}", "role": "user", "content": question}],
        "tools": [],
        "context": [],
        **({"forwardedProps": {"run": {"channel": channel}}} if channel else {}),
    }
    return urllib.request.Request(
        f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/"
        f"{urllib.parse.quote(arn, safe='')}/invocations?qualifier=DEFAULT",
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": session,
            **({"Authorization": f"Bearer {bearer}"} if bearer else {}),
        },
    )


def events(lines: Iterable[bytes]) -> Iterator[dict]:
    """The JSON object on each SSE `data:` line; anything else is skipped."""
    for raw in lines:
        line = raw.decode("utf-8", "replace").strip()
        if not line.startswith("data:"):
            continue
        try:
            event = json.loads(line[5:])
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def read(stream: Iterable[dict], out: Callable[[str], None] | None = None) -> Answer:
    """Summarise a run's events; `out` receives each piece of text as it arrives."""
    answer = Answer()
    for event in stream:
        kind = event.get("type")
        if kind == "TEXT_MESSAGE_CONTENT":
            delta = str(event.get("delta") or "")
            answer.text += delta
            if out:
                out(delta)
        elif kind == "TOOL_CALL_START":
            answer.tools.append(str(event.get("toolCallName") or "?"))
        elif kind == "RUN_FINISHED":
            answer.finished = True
        elif kind == "RUN_ERROR":
            answer.error = str(event.get("message") or "the run stopped")
    return answer


def ask(
    arn: str,
    region: str,
    bearer: str | None,
    question: str,
    *,
    session: str,
    channel: str | None = None,
    timeout: int = 120,
    out: Callable[[str], None] | None = None,
) -> Answer:
    """Ask once and read the whole run. Raises AgentError on an HTTP error status, or
    with status 0 when the runtime cannot be reached or the stream fails."""
    request = invocation(
        arn, region, bearer, question, session=session, channel=channel
    )
    try:
        # nosemgrep: dynamic-urllib-use-detected
        with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
            return read(events(response), out)
    except urllib.error.HTTPError as e:
        try:
            detail = e.read()[:200].decode("utf-8", "replace")
        except (OSError, http.client.HTTPException):
            detail = str(e.reason)
        raise AgentError(e.code, detail) from None
    except (OSError, http.client.HTTPException) as e:
        raise AgentError(0, f"{type(e).__name__}: {e}") from None
