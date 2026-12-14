# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/agent_call.py: one question to a use case's agent runtime, read from its stream."""

import http.client
import io
import json
import urllib.error

import pytest

from sap_kit import agent_call

ARN = "arn:aws:bedrock-agentcore:us-west-2:111111111111:runtime/x-AbCd"
SESSION = "hello-sap-ask-0123456789abcdef0123456789abcdef"


def test_the_invocation_names_the_runtime_the_session_and_the_question():
    r = agent_call.invocation(ARN, "us-west-2", "tok", "Hi?", session=SESSION)
    assert r.full_url == (
        "https://bedrock-agentcore.us-west-2.amazonaws.com/runtimes/"
        "arn%3Aaws%3Abedrock-agentcore%3Aus-west-2%3A111111111111%3Aruntime%2Fx-AbCd"
        "/invocations?qualifier=DEFAULT"
    )
    assert r.get_method() == "POST"
    assert r.get_header("Authorization") == "Bearer tok"
    assert r.get_header("Accept") == "text/event-stream"
    assert r.get_header("X-amzn-bedrock-agentcore-runtime-session-id") == SESSION
    body = json.loads(r.data)
    assert body["threadId"] == SESSION
    assert [m["content"] for m in body["messages"]] == ["Hi?"]
    assert "forwardedProps" not in body


def test_without_a_bearer_or_with_a_channel():
    r = agent_call.invocation(
        ARN, "us-west-2", None, "Hi?", session=SESSION, channel="/runs/c"
    )
    assert r.get_header("Authorization") is None
    assert json.loads(r.data)["forwardedProps"] == {"run": {"channel": "/runs/c"}}


def test_events_reads_data_lines_only():
    lines = [
        b": ping\n",
        b'data: {"type": "RUN_STARTED"}\n',
        b"\n",
        b"data: not json\n",
        b"data: [1]\n",
        b'data:{"type":"RUN_FINISHED"}\n',
    ]
    assert [e["type"] for e in agent_call.events(lines)] == [
        "RUN_STARTED",
        "RUN_FINISHED",
    ]


def test_read_collects_the_answer_and_the_tools():
    seen = []
    answer = agent_call.read(
        [
            {"type": "TOOL_CALL_START", "toolCallName": "sap-s4___find_sap_services"},
            {"type": "TEXT_MESSAGE_CONTENT", "delta": "Two "},
            {"type": "TEXT_MESSAGE_CONTENT", "delta": "services."},
            {"type": "RUN_FINISHED"},
        ],
        out=seen.append,
    )
    assert answer == agent_call.Answer(
        "Two services.", ["sap-s4___find_sap_services"], True, None
    )
    assert seen == ["Two ", "services."]


def test_read_keeps_the_run_error():
    answer = agent_call.read(
        [{"type": "RUN_ERROR", "message": "stopped (correlation id: x)"}]
    )
    assert (answer.finished, answer.error) == (False, "stopped (correlation id: x)")


def test_ask_turns_an_http_error_into_agent_error(monkeypatch):
    def refuse(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 403, "Forbidden", {}, io.BytesIO(b"no")
        )

    monkeypatch.setattr(agent_call.urllib.request, "urlopen", refuse)
    with pytest.raises(agent_call.AgentError) as e:
        agent_call.ask(ARN, "us-west-2", None, "Hi?", session=SESSION)
    assert e.value.status == 403


def test_read_without_run_finished_is_unfinished_without_error():
    answer = agent_call.read([{"type": "TEXT_MESSAGE_CONTENT", "delta": "partial"}])
    assert (answer.text, answer.finished, answer.error) == ("partial", False, None)


def test_a_tool_call_without_a_name_is_marked_unknown():
    answer = agent_call.read([{"type": "TOOL_CALL_START"}])
    assert answer.tools == ["?"]


def test_ask_reports_an_unreachable_runtime_as_status_zero(monkeypatch):
    def refuse(request, timeout):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(agent_call.urllib.request, "urlopen", refuse)
    with pytest.raises(agent_call.AgentError) as e:
        agent_call.ask(ARN, "us-west-2", None, "Hi?", session=SESSION)
    assert e.value.status == 0
    assert "URLError" in str(e.value)


def test_ask_reads_the_stream(monkeypatch):
    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    stream = b'data: {"type":"TEXT_MESSAGE_CONTENT","delta":"OK"}\n\ndata: {"type":"RUN_FINISHED"}\n\n'
    monkeypatch.setattr(
        agent_call.urllib.request, "urlopen", lambda r, timeout: Response(stream)
    )
    answer = agent_call.ask(ARN, "us-west-2", "tok", "Hi?", session=SESSION)
    assert (answer.text, answer.finished) == ("OK", True)


def test_a_broken_stream_is_status_zero_without_an_http_prefix(monkeypatch):
    def broken(request, timeout):
        raise http.client.IncompleteRead(b"x")

    monkeypatch.setattr(agent_call.urllib.request, "urlopen", broken)
    with pytest.raises(agent_call.AgentError) as e:
        agent_call.ask(ARN, "us-west-2", None, "Hi?", session=SESSION)
    assert e.value.status == 0
    assert not str(e.value).startswith("HTTP")


def test_an_http_error_message_names_its_status():
    assert str(agent_call.AgentError(403, "no")) == "HTTP 403: no"
    assert str(agent_call.AgentError(0, "gone")) == "gone"


def test_an_unreadable_error_body_falls_back_to_the_reason(monkeypatch):
    class Body:
        def read(self):
            raise http.client.IncompleteRead(b"")

    def refuse(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 502, "Bad Gateway", {}, Body())

    monkeypatch.setattr(agent_call.urllib.request, "urlopen", refuse)
    with pytest.raises(agent_call.AgentError) as e:
        agent_call.ask(ARN, "us-west-2", None, "Hi?", session=SESSION)
    assert (e.value.status, str(e.value)) == (502, "HTTP 502: Bad Gateway")
