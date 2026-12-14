# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/runs/run_invoker.py: one app turn on the agent runtime."""

from __future__ import annotations

import json
import urllib.error
from unittest import mock

import pytest

SESSION = "probe-0b6f3c1e-2a4d-4e8f-9c71-5d2e8a9b0c13"
CHANNEL = "/runs/0b6f3c1e-2a4d-4e8f-9c71-5d2e8a9b0c13"
ARN = "arn:aws:bedrock-agentcore:us-east-1:111111111111:runtime/p_dev_probe-abc"
SUBJECT = {"kind": "case", "id": "ap-k7m2"}
STARTED = b'data: {"type":"RUN_STARTED"}\n\n'
FINISHED = [STARTED, b'data: {"type":"RUN_FINISHED"}\n\n']


class Stream:
    status = 200

    def __init__(self, chunks):
        self.chunks = list(chunks)

    def read1(self, size=-1):
        chunk = self.chunks.pop(0) if self.chunks else b""
        if isinstance(chunk, Exception):
            raise chunk
        return chunk

    def read(self):
        return b""

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


@pytest.fixture
def invoker(runs, monkeypatch):
    for key, value in {
        "USE_CASE": "probe",
        "PROJECT_NAME": "p",
        "ENVIRONMENT": "dev",
        "RUNTIME_ARN_PARAMETER": "/p/dev/runtimes/probe/arn",
        "AWS_REGION": "us-east-1",
    }.items():
        monkeypatch.setenv(key, value)
    for key in (
        "RUN_HOOKS",
        "RUN_EVENTS_HTTP_DOMAIN",
        "DELEGATING_CLIENT_ID",
        "FORWARD_USER_TOKEN",
    ):
        monkeypatch.delenv(key, raising=False)
    mod = runs("run_invoker")
    monkeypatch.setattr(mod.runtime_session, "reader_token", lambda: "tok")
    monkeypatch.setattr(mod.runtime_session, "agent_arn", lambda: ARN)
    mod.published = []

    class Publisher:
        def __init__(self, channel, run_id, seq_start):
            self.record = {
                "channel": channel,
                "run_id": run_id,
                "seq_start": seq_start,
                "events": [],
                "waited": None,
            }
            mod.published.append(self.record)

        def publish(self, event):
            self.record["events"].append(event)

        def close(self, wait=False):
            self.record["waited"] = wait

    monkeypatch.setattr(
        mod.run_events,
        "publisher",
        lambda channel, run_id, seq_start=1: Publisher(channel, run_id, seq_start),
    )
    return mod


def _transport(mod, monkeypatch, chunks=FINISHED):
    sent = []

    def urlopen(request, timeout=None):
        sent.append(
            {
                "url": request.full_url,
                "headers": {k.lower(): v for k, v in request.header_items()},
                "body": json.loads(request.data.decode()) if request.data else None,
                "timeout": timeout,
            }
        )
        return Stream(chunks)

    monkeypatch.setattr(mod.runtime_session.urllib.request, "urlopen", urlopen)
    return sent


def _event(**extra):
    return {
        "run_id": "run-1",
        "session_id": SESSION,
        "channel": CHANNEL,
        "prompt": "Which systems?",
        "person": "person-1",
        "subject": None,
        **extra,
    }


def test_the_run_reaches_the_runtime_as_the_reader_naming_the_person(
    invoker, monkeypatch
):
    sent = _transport(invoker, monkeypatch)
    assert invoker.handler(_event(), None) == {}
    (call,) = sent
    assert call["url"] == invoker.runtime_session.url(ARN, "us-east-1", "invocations")
    assert call["headers"]["authorization"] == "Bearer tok"
    assert call["headers"]["accept"] == "text/event-stream"
    assert call["headers"]["x-amzn-bedrock-agentcore-runtime-session-id"] == SESSION
    identity = "x-amzn-bedrock-agentcore-runtime-custom-user-identity"
    assert call["headers"][identity] == "person-1"
    assert call["timeout"] == invoker.runtime_session.IDLE_TIMEOUT_SECONDS
    assert call["body"] == {
        "threadId": SESSION,
        "runId": "run-1",
        "state": None,
        "messages": [
            {"id": "input-run-1", "role": "user", "content": "Which systems?"}
        ],
        "tools": [],
        "context": [],
        "forwardedProps": {"run": {"channel": CHANNEL, "subject": None}},
    }
    # It finished, so the agent's own copy is all the channel carries.
    assert invoker.published == []


def test_a_run_with_no_person_names_none(invoker, monkeypatch):
    sent = _transport(invoker, monkeypatch)
    invoker.handler(_event(person=""), None)
    assert (
        "x-amzn-bedrock-agentcore-runtime-custom-user-identity"
        not in sent[0]["headers"]
    )


@pytest.mark.parametrize(
    "chunks,terminal",
    [
        (FINISHED, "RUN_FINISHED"),
        ([b'data: {"type":"RUN_ERROR","message":"x"}\n\n'], "RUN_ERROR"),
        (
            [b'data: {"type":"RUN_FINISHED"}\n\n', b'data: {"type":"RUN_ERROR"}\n\n'],
            "RUN_ERROR",
        ),
        ([b": keepalive\n\n"], "none"),
        # An event split across two reads is still read whole.
        ([b'data: {"type":"RUN_FIN', b'ISHED"}\n\n'], "RUN_FINISHED"),
        # The last event needs no trailing newline.
        ([b'data: {"type":"RUN_FINISHED"}'], "RUN_FINISHED"),
        # Model output naming an event is not that event.
        (
            [
                b'data: {"type":"TEXT_MESSAGE_CONTENT","delta":"\\"RUN_ERROR\\""}\n\n',
                b'data: {"type":"RUN_FINISHED"}\n\n',
            ],
            "RUN_FINISHED",
        ),
    ],
)
def test_terminal_classification(invoker, chunks, terminal):
    assert (
        invoker.runtime_session.drain(Stream(chunks), deadline=float("inf"))[0]
        == terminal
    )


def test_every_data_event_is_counted(invoker):
    chunks = [
        STARTED,
        b": comment\n\n",
        b"data: not json\n\n",
        b'data: {"type":"TEXT_MESSAGE_CONTENT","delta":"hi"}\n\n',
    ]
    assert invoker.runtime_session.drain(Stream(chunks), deadline=float("inf"))[:2] == (
        "none",
        3,
    )


def test_a_line_too_long_to_be_terminal_is_counted_dropped_and_the_next_read(invoker):
    big = invoker.runtime_session._MAX_TERMINAL_LINE_CHARS
    chunks = [
        b'data: {"type":"TOOL_CALL_RESULT","content":"' + b"x" * big,
        b'"RUN_ERROR"' + b"y" * big,
        b'"}\n\ndata: {"type":"RUN_FINISHED"}\n\n',
    ]
    assert invoker.runtime_session.drain(Stream(chunks), deadline=float("inf"))[:2] == (
        "RUN_FINISHED",
        2,
    )


def test_a_stream_cut_short_keeps_its_count(invoker):
    chunks = [STARTED, ConnectionResetError("reset")]
    assert invoker.runtime_session.drain(Stream(chunks), deadline=float("inf"))[:2] == (
        "none",
        1,
    )


def test_a_silent_stream_is_a_timeout(invoker):
    chunks = [STARTED, TimeoutError("timed out")]
    assert invoker.runtime_session.drain(Stream(chunks), deadline=float("inf"))[:2] == (
        "timeout",
        1,
    )


def test_a_run_past_its_budget_is_stopped_and_the_app_told(invoker, monkeypatch):
    sent = _transport(invoker, monkeypatch, chunks=[STARTED])
    ticks = iter([0.0, 2.0])
    monkeypatch.setattr(invoker, "_run_deadline", lambda context: 1.0)
    monkeypatch.setattr(invoker.time, "monotonic", lambda: next(ticks, 2.0))
    invoker.handler(_event(), None)
    stop = sent[1]
    assert stop["url"].endswith("/stopruntimesession?qualifier=DEFAULT")
    assert stop["headers"]["x-amzn-bedrock-agentcore-runtime-session-id"] == SESSION
    (record,) = invoker.published
    assert record == {
        "channel": CHANNEL,
        "run_id": "run-1",
        "seq_start": 2,
        "events": [invoker.NOT_FINISHED],
        "waited": True,
    }


def test_the_closing_error_numbers_after_the_agents_events(invoker, monkeypatch):
    _transport(
        invoker,
        monkeypatch,
        chunks=[STARTED, b'data: {"type":"TEXT_MESSAGE_CONTENT","delta":"hi"}\n\n'],
    )
    invoker.handler(_event(), None)
    (record,) = invoker.published
    assert record["seq_start"] == 3


def test_a_runtime_that_refuses_the_call_still_tells_the_app(
    invoker, monkeypatch, capsys
):
    def urlopen(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url, 424, "Failed Dependency", {}, None
        )

    monkeypatch.setattr(invoker.runtime_session.urllib.request, "urlopen", urlopen)
    invoker.handler(_event(), None)
    assert invoker.published[0]["seq_start"] == 1
    assert "[RUN] run run-1 failed: HTTPError 424" in capsys.readouterr().out


def test_a_subject_run_releases_its_claim_however_it_ends(
    invoker, monkeypatch, hooks_module
):
    hooks_module(
        "released = []\n\n\ndef release(subject, run_id):\n"
        "    released.append((subject['id'], run_id))\n"
    )
    _transport(invoker, monkeypatch)
    invoker.handler(_event(subject=SUBJECT), None)
    monkeypatch.setattr(invoker, "_run_deadline", lambda context: 0.0)
    invoker.handler(_event(subject=SUBJECT, run_id="run-2"), None)
    import probe_hooks

    assert probe_hooks.released == [("ap-k7m2", "run-1"), ("ap-k7m2", "run-2")]


def test_a_release_that_fails_does_not_raise(
    invoker, monkeypatch, hooks_module, capsys
):
    hooks_module(
        "def release(subject, run_id):\n    raise RuntimeError('table down')\n"
    )
    _transport(invoker, monkeypatch)
    assert invoker.handler(_event(subject=SUBJECT), None) == {}
    assert "[RUN] could not release" in capsys.readouterr().out


def test_the_deadline_comes_from_the_lambda_budget(invoker, monkeypatch):
    monkeypatch.setattr(invoker.time, "monotonic", lambda: 1000.0)
    context = mock.Mock(get_remaining_time_in_millis=lambda: 600_000)
    assert (
        invoker._run_deadline(context)
        == 1000.0 + 600 - invoker._DEADLINE_MARGIN_SECONDS
    )
    assert invoker._run_deadline(None) == 1000.0 + invoker._FALLBACK_RUN_BUDGET_SECONDS
    tiny = mock.Mock(get_remaining_time_in_millis=lambda: 1000)
    assert invoker._run_deadline(tiny) == 1000.0 + invoker._MIN_RUN_BUDGET_SECONDS


def test_a_stream_that_ends_early_still_releases_and_tells_the_app(
    invoker, monkeypatch, hooks_module
):
    hooks_module(
        "released = []\n\n\ndef release(subject, run_id):\n"
        "    released.append((subject['id'], run_id))\n"
    )
    _transport(invoker, monkeypatch, chunks=[STARTED])
    invoker.handler(_event(subject=SUBJECT), None)
    import probe_hooks

    assert probe_hooks.released == [("ap-k7m2", "run-1")]
    assert invoker.published[0]["events"] == [invoker.NOT_FINISHED]


def test_a_failing_release_does_not_mask_the_runs_outcome_or_leak(
    invoker, monkeypatch, hooks_module, capsys
):
    hooks_module(
        "def release(subject, run_id):\n    raise RuntimeError('tok-secret')\n"
    )
    _transport(invoker, monkeypatch, chunks=[STARTED])
    assert invoker.handler(_event(subject=SUBJECT), None) == {}
    out = capsys.readouterr().out
    assert "RuntimeError" in out and "tok-secret" not in out
    assert invoker.published[0]["events"] == [invoker.NOT_FINISHED]


def test_a_subject_run_without_hooks_releases_nothing_and_logs_nothing(
    invoker, monkeypatch, capsys
):
    _transport(invoker, monkeypatch)
    invoker.handler(_event(subject=SUBJECT), None)
    assert "could not release" not in capsys.readouterr().out


def _stops(invoker, monkeypatch):
    stops = []
    monkeypatch.setattr(
        invoker.runtime_session,
        "stop",
        lambda session_id, **kw: stops.append(session_id),
    )
    return stops


@pytest.mark.parametrize(
    "error",
    [TimeoutError("t"), urllib.error.URLError(TimeoutError("t"))],
)
def test_a_timeout_before_any_answer_stops_the_session(
    invoker, monkeypatch, hooks_module, error
):
    hooks_module(
        "released = []\n\n\ndef release(subject, run_id):\n"
        "    released.append(run_id)\n"
    )
    stops = _stops(invoker, monkeypatch)

    def urlopen(request, timeout=None):
        raise error

    monkeypatch.setattr(invoker.runtime_session.urllib.request, "urlopen", urlopen)
    invoker.handler(_event(subject=SUBJECT), None)
    import probe_hooks

    assert stops == [SESSION]
    assert invoker.published[0]["events"] == [invoker.NOT_FINISHED]
    assert probe_hooks.released == ["run-1"]


def test_a_refused_call_does_not_stop_the_session(invoker, monkeypatch):
    stops = _stops(invoker, monkeypatch)

    def urlopen(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 424, "x", {}, None)

    monkeypatch.setattr(invoker.runtime_session.urllib.request, "urlopen", urlopen)
    invoker.handler(_event(), None)
    assert stops == []


def test_a_failed_invoke_keeps_the_bearer_out_of_the_logs(invoker, monkeypatch, capsys):
    def urlopen(request, timeout=None):
        raise RuntimeError("Bearer tok leaked")

    monkeypatch.setattr(invoker.runtime_session.urllib.request, "urlopen", urlopen)
    invoker.handler(_event(), None)
    out = capsys.readouterr().out
    assert "RuntimeError" in out and "tok" not in out


from sap_kit import proposal as _proposal

PID = "proposal-0b6f3c1e-2a4d-4e8f-9c71-5d2e8a9b0c13"
INTERRUPT_ID = "v1:before_tool_call:t-1:8c1f0b3e-4d6a-5f2b-9e7c-1a2b3c4d5e6f"
APPROVED_WRITE = {
    "op": "update",
    "service": "API_BUSINESS_PARTNER",
    "entity": "A_SupplierCompany",
    "key": {"Supplier": "10300001", "CompanyCode": "1010"},
    "fields": [{"name": "PaymentTerms", "current": "0004", "proposed": "NT30"}],
}


def _approved_item(**extra):
    import time as _time

    return {
        "proposal_id": PID,
        "subject_key": "session/s-1",
        "created_at": 1,
        "session_id": SESSION,
        "channel": CHANNEL,
        "person": "person-1",
        "target": "sap-s4",
        "options": [
            {
                "id": "apply",
                "label": "Make this change",
                "write": APPROVED_WRITE,
                "digest": _proposal.digest(APPROVED_WRITE),
            },
            {"id": "leave", "label": "Change nothing"},
        ],
        "option_id": "apply",
        "approved_by": ["console:approver-0", "console:approver-1"],
        "decision": "approved",
        "decided_at": int(_time.time()),
        "tool_use_id": "t-1",
        "interrupt_id": INTERRUPT_ID,
        **extra,
    }


STOP_NAME = "/p/use-cases/probe/emergency-stop"


@pytest.fixture
def stop(invoker, monkeypatch, fake_ssm):
    monkeypatch.setenv("EMERGENCY_STOP_PARAMETER", STOP_NAME)
    ssm = fake_ssm({STOP_NAME: json.dumps({"stands": False})})
    monkeypatch.setattr(invoker.emergency_stop, "_ssm", ssm)
    return ssm


@pytest.fixture
def resumable(invoker, monkeypatch, fake_table, stop):
    monkeypatch.setenv("WRITER_CLIENT_ID", "writer")
    tables = (fake_table("proposal_id", [_approved_item()]), fake_table("run_id"))
    monkeypatch.setattr(invoker, "_tables", lambda: tables)
    return tables


def test_a_resume_runs_the_stored_write_with_a_grant_for_its_digest(
    invoker, monkeypatch, resumable
):
    proposals, grants = resumable
    minted, held_during = [], []
    real_mint = invoker.run_grant.mint
    monkeypatch.setattr(
        invoker.run_grant,
        "mint",
        lambda table, **kw: minted.append(kw) or real_mint(table, **kw),
    )
    sent = _transport(invoker, monkeypatch)
    real_urlopen = invoker.runtime_session.urllib.request.urlopen

    def urlopen(request, timeout=None):
        held_during.append(dict(grants.items))
        return real_urlopen(request, timeout=timeout)

    monkeypatch.setattr(invoker.runtime_session.urllib.request, "urlopen", urlopen)
    assert (
        invoker.handler(
            {"run_id": "run-2", "approved_proposal_id": PID, "prompt": "ignored"}, None
        )
        == {}
    )
    (call,) = sent
    header = invoker.run_grant.RUNTIME_GRANT_HEADER.lower()
    assert call["headers"][header]
    assert call["headers"]["x-amzn-bedrock-agentcore-runtime-session-id"] == SESSION
    body = call["body"]
    assert body["threadId"] == SESSION and body["runId"] == "run-2"
    assert body["forwardedProps"] == {
        "run": {"channel": CHANNEL, "subject": None, "owner": "person-1"}
    }
    assert body["messages"] == []
    assert body["resume"] == [
        {
            "interruptId": INTERRUPT_ID,
            "status": "resolved",
            "payload": {
                "decision": "approved",
                "option_id": "apply",
                "proposal_id": PID,
            },
        }
    ]
    (kw,) = minted
    assert kw["client_id"] == "writer" and kw["digest"] == _proposal.digest(
        APPROVED_WRITE
    )
    assert kw["target"] == "sap-s4"
    assert 0 < kw["expires_at"] - __import__("time").time() <= 1200
    assert "ignored" not in json.dumps(call["body"])
    assert list(held_during[0]) == ["run-2"]  # held while the run went
    assert proposals.items[PID]["consumed_by"] == "run-2"
    assert grants.items == {}  # revoked as the run ended


def test_the_grant_is_revoked_when_the_invoke_fails(invoker, monkeypatch, resumable):
    _, grants = resumable

    def boom(request, timeout=None):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(invoker.runtime_session.urllib.request, "urlopen", boom)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    assert grants.items == {}


def test_a_grant_its_write_already_spent_ends_the_run_quietly(
    invoker, monkeypatch, resumable, capsys
):
    from botocore.exceptions import ClientError

    def spent(table, run_id, secret):
        raise ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException"}}, "DeleteItem"
        )

    monkeypatch.setattr(invoker.run_grant, "revoke", spent)
    _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    assert "not revoked" not in capsys.readouterr().out


def test_the_secret_is_never_logged(invoker, monkeypatch, resumable, capsys):
    secrets = []
    real_mint = invoker.run_grant.mint
    monkeypatch.setattr(
        invoker.run_grant,
        "mint",
        lambda table, **kw: secrets.append(real_mint(table, **kw)) or secrets[-1],
    )
    _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    out = capsys.readouterr()
    assert secrets and secrets[0] not in out.out + out.err


def test_a_proposal_naming_no_system_is_not_resumed(
    invoker, monkeypatch, fake_table, stop
):
    monkeypatch.setenv("WRITER_CLIENT_ID", "writer")
    item = _approved_item()
    del item["target"]
    proposals, grants = fake_table("proposal_id", [item]), fake_table("run_id")
    monkeypatch.setattr(invoker, "_tables", lambda: (proposals, grants))
    minted = []
    monkeypatch.setattr(invoker.run_grant, "mint", lambda *a, **kw: minted.append(kw))
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    assert sent == [] and minted == [] and grants.items == {}
    (told,) = invoker.published
    (event,) = told["events"]
    assert event["code"] == "NOT_APPROVED" and "names no SAP system" in event["message"]


def test_a_second_resume_of_one_approval_runs_nothing(invoker, monkeypatch, resumable):
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    invoker.handler({"run_id": "run-3", "approved_proposal_id": PID}, None)
    assert len(sent) == 1
    (told,) = [r for r in invoker.published if r["run_id"] == "run-3"]
    (event,) = told["events"]
    assert (
        event["code"] == "NOT_APPROVED" and "already went to a run" in event["message"]
    )
    assert told["channel"] == CHANNEL


def test_no_resume_while_the_stop_stands(invoker, monkeypatch, resumable, stop):
    proposals, grants = resumable
    stop.values[STOP_NAME] = json.dumps(
        invoker.emergency_stop.pulled(by="console:p-1", reason="drill", now=1)
    )
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    assert sent == [] and grants.items == {}
    assert "consumed_by" not in proposals.items[PID]


def test_no_resume_without_a_stop_parameter(invoker, monkeypatch, resumable):
    proposals, grants = resumable
    monkeypatch.delenv("EMERGENCY_STOP_PARAMETER", raising=False)
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    assert sent == [] and grants.items == {}
    assert "consumed_by" not in proposals.items[PID]
    (told,) = invoker.published
    (event,) = told["events"]
    assert event["code"] == "NOT_APPROVED" and "not configured" in event["message"]


def test_a_stop_that_cannot_be_read_resumes_nothing(
    invoker, monkeypatch, resumable, stop
):
    proposals, grants = resumable
    stop.broken = True
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    assert sent == [] and grants.items == {}
    assert "consumed_by" not in proposals.items[PID]


def test_a_consumed_approval_is_logged_with_its_ids_alone(
    invoker, monkeypatch, resumable, capsys
):
    _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    (line,) = [
        x for x in capsys.readouterr().out.splitlines() if x.startswith("[APPROVALS] ")
    ]
    word, fields = line.split(" ", 2)[1:]
    assert word == "consumed"
    assert json.loads(fields) == {
        "proposal_id": PID,
        "option_id": "apply",
        "by": "console:approver-1",
        "run_id": "run-2",
    }


def test_a_missing_writer_client_leaves_the_approval_unspent(
    invoker, monkeypatch, resumable
):
    proposals, grants = resumable
    monkeypatch.delenv("WRITER_CLIENT_ID")
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    assert sent == [] and grants.items == {}
    assert "consumed_by" not in proposals.items[PID]


def test_a_resume_without_its_tables_runs_nothing(invoker, monkeypatch):
    monkeypatch.delenv("PROPOSALS_TABLE", raising=False)
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    assert sent == []


def test_an_option_without_a_write_resumes_with_no_grant(
    invoker, monkeypatch, fake_table, stop
):
    item = _approved_item(option_id="leave")
    del item["target"]  # no write, so no SAP system to name
    proposals, grants = fake_table("proposal_id", [item]), fake_table("run_id")
    monkeypatch.setattr(invoker, "_tables", lambda: (proposals, grants))
    minted = []
    monkeypatch.setattr(invoker.run_grant, "mint", lambda *a, **kw: minted.append(kw))
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    (call,) = sent
    assert invoker.run_grant.RUNTIME_GRANT_HEADER.lower() not in call["headers"]
    (entry,) = call["body"]["resume"]
    assert entry["payload"]["option_id"] == "leave"
    assert "approved" not in call["body"]["forwardedProps"]["run"]
    assert minted == [] and proposals.items[PID]["consumed_by"] == "run-2"


def test_an_undecided_proposal_is_not_resumed_and_the_app_hears_why(
    invoker, monkeypatch, fake_table, stop
):
    item = _approved_item()
    for key in ("decision", "decided_at", "option_id"):
        del item[key]
    proposals, grants = fake_table("proposal_id", [item]), fake_table("run_id")
    monkeypatch.setattr(invoker, "_tables", lambda: (proposals, grants))
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    assert sent == [] and grants.items == {}
    (told,) = invoker.published
    (event,) = told["events"]
    assert event["code"] == "NOT_APPROVED" and "not approved" in event["message"]


def _denied(invoker, monkeypatch, fake_table, **extra):
    item = _approved_item(decision="denied", denied_by="console:approver-1", **extra)
    del item["option_id"], item["approved_by"]
    proposals, grants = fake_table("proposal_id", [item]), fake_table("run_id")
    monkeypatch.setattr(invoker, "_tables", lambda: (proposals, grants))
    minted = []
    monkeypatch.setattr(invoker.run_grant, "mint", lambda *a, **kw: minted.append(kw))
    return proposals, grants, minted


def test_a_denial_resumes_the_run_as_cancelled_with_no_grant(
    invoker, monkeypatch, fake_table, stop
):
    proposals, grants, minted = _denied(invoker, monkeypatch, fake_table)
    stop.values[STOP_NAME] = json.dumps(
        invoker.emergency_stop.pulled(by="console:p-1", reason="drill", now=1)
    )  # a cancel writes nothing, so the stop does not hold it back
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "denied_proposal_id": PID}, None)
    (call,) = sent
    assert call["body"]["resume"] == [
        {"interruptId": INTERRUPT_ID, "status": "cancelled"}
    ]
    assert call["body"]["messages"] == [] and call["body"]["threadId"] == SESSION
    assert invoker.run_grant.RUNTIME_GRANT_HEADER.lower() not in call["headers"]
    assert minted == [] and grants.items == {}
    assert "consumed_by" not in proposals.items[PID]


def test_a_cancel_of_a_proposal_that_is_not_denied_runs_nothing(
    invoker, monkeypatch, resumable
):
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "denied_proposal_id": PID}, None)
    assert sent == []
    (told,) = invoker.published
    assert "not denied" in told["events"][0]["message"]


def test_a_new_turn_supersedes_the_sessions_open_proposal(
    invoker, monkeypatch, fake_table
):
    item = _approved_item(subject_key=f"session/{SESSION}")
    for key in ("decision", "decided_at", "option_id"):
        del item[key]
    proposals = fake_table("proposal_id", [item])
    monkeypatch.setenv("PROPOSALS_TABLE", "proposals")
    monkeypatch.setattr(invoker, "_tables", lambda: (proposals, None))
    sent = _transport(invoker, monkeypatch)
    invoker.handler(_event(), None)
    assert len(sent) == 1 and proposals.items[PID]["decision"] == "superseded"


def test_a_turn_without_approvals_reads_no_proposals(invoker, monkeypatch):
    monkeypatch.delenv("PROPOSALS_TABLE", raising=False)
    monkeypatch.setattr(invoker, "_tables", lambda: pytest.fail("read the tables"))
    sent = _transport(invoker, monkeypatch)
    invoker.handler(_event(), None)
    assert len(sent) == 1


def test_a_failed_supersede_still_runs_the_turn(invoker, monkeypatch, fake_table):
    monkeypatch.setenv("PROPOSALS_TABLE", "proposals")
    broken = fake_table("proposal_id", broken=True)
    monkeypatch.setattr(invoker, "_tables", lambda: (broken, None))
    sent = _transport(invoker, monkeypatch)
    invoker.handler(_event(), None)
    assert len(sent) == 1


OTHER_PID = "proposal-1c7e4d2f-3b5e-4f90-8d82-6e3f9bac1d24"


def test_a_resume_supersedes_the_sessions_other_open_proposals(
    invoker, monkeypatch, resumable
):
    proposals, _ = resumable
    proposals.items[PID]["created_at"] = 2
    other = {**_approved_item(), "proposal_id": OTHER_PID, "created_at": 1}
    for key in ("decision", "decided_at", "option_id"):
        del other[key]
    proposals.items[OTHER_PID] = other
    _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    assert proposals.items[PID]["consumed_by"] == "run-2"
    assert proposals.items[OTHER_PID]["decision"] == "superseded"


@pytest.mark.parametrize(
    "chunks,code",
    [
        (
            [b'data: {"type":"RUN_ERROR","code":"MAX_TURNS_REACHED"}\n\n'],
            "MAX_TURNS_REACHED",
        ),
        ([b'data: {"type":"RUN_ERROR"}\n\n'], ""),
        ([b'data: {"type":"RUN_ERROR","code":7}\n\n'], ""),
        ([b'data: {"type":"RUN_ERROR","code":"' + b"x" * 101 + b'"}\n\n'], ""),
        (FINISHED, ""),
    ],
)
def test_the_outcome_carries_a_short_run_error_code(invoker, chunks, code):
    assert (
        invoker.runtime_session.drain(Stream(chunks), deadline=float("inf")).code
        == code
    )


def test_the_core_runs_any_body_for_a_caller_of_its_own(runs, monkeypatch):
    session = runs("runtime_session")
    sent = _transport(mock.Mock(runtime_session=session), monkeypatch)
    body = {"threadId": SESSION, "runId": "r", "forwardedProps": {"own": 1}}
    outcome = session.invoke(
        body,
        session_id=SESSION,
        deadline=float("inf"),
        person="person-1",
        grant="secret",
        token=lambda: "own-token",
        runtime_arn=ARN,
        region="eu-west-1",
    )
    assert outcome == ("RUN_FINISHED", 2, "")
    (call,) = sent
    assert call["body"] == body and call["url"].startswith(
        "https://bedrock-agentcore.eu-west-1.amazonaws.com/"
    )
    assert call["headers"]["authorization"] == "Bearer own-token"
    assert call["headers"][session.GRANT_HEADER.lower()] == "secret"


def test_the_core_names_the_grant_header_the_agent_reads(runs):
    session, grant = runs("runtime_session"), runs("run_grant")
    assert session.GRANT_HEADER == grant.RUNTIME_GRANT_HEADER


USER_TOKEN = "x-amzn-bedrock-agentcore-runtime-custom-user-token"


def test_a_forwarded_token_goes_on_its_header_and_nowhere_else(invoker, monkeypatch):
    sent = _transport(invoker, monkeypatch)
    invoker.handler(_event(user_token="person-token"), None)
    invoker.handler(_event(), None)
    assert sent[0]["headers"][USER_TOKEN] == "person-token"
    assert "person-token" not in json.dumps(sent[0]["body"])
    assert USER_TOKEN not in sent[1]["headers"]


def test_a_failed_run_keeps_the_forwarded_token_out_of_the_logs(
    invoker, monkeypatch, capsys
):
    def urlopen(request, timeout=None):
        raise RuntimeError(
            f"bad {request.get_header('X-amzn-bedrock-agentcore-runtime-custom-user-token')}"
        )

    monkeypatch.setattr(invoker.runtime_session.urllib.request, "urlopen", urlopen)
    invoker.handler(_event(user_token="person-token"), None)
    out = capsys.readouterr().out
    assert "RuntimeError" in out and "person-token" not in out


GRANT_HOOKS = """
minted, revoked = [], []


def grant(run, caller):
    minted.append((run, caller))
    return "hook-secret"


def revoke(run, secret):
    revoked.append((run["run_id"], secret))
"""


def _person_token(**claims):
    import base64

    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"h.{payload}.s"


def test_props_reach_the_agent_beside_the_channel(invoker, monkeypatch):
    sent = _transport(invoker, monkeypatch)
    invoker.handler(_event(props={"intent": "ask"}), None)
    assert sent[0]["body"]["forwardedProps"] == {
        "run": {"channel": CHANNEL, "subject": None, "props": {"intent": "ask"}}
    }


def test_a_grant_hook_mints_the_turns_grant_and_revokes_it(
    invoker, monkeypatch, hooks_module
):
    hooks_module(GRANT_HOOKS)
    sent = _transport(invoker, monkeypatch)
    invoker.handler(_event(props={"intent": "ask"}), None)
    import probe_hooks

    ((run, caller),) = probe_hooks.minted
    assert run == {
        "run_id": "run-1",
        "session_id": SESSION,
        "channel": CHANNEL,
        "person": "person-1",
        "subject": None,
        "props": {"intent": "ask"},
    }
    assert caller == ""
    header = invoker.run_grant.RUNTIME_GRANT_HEADER.lower()
    assert sent[0]["headers"][header] == "hook-secret"
    assert probe_hooks.revoked == [("run-1", "hook-secret")]


def test_a_forwarded_persons_grant_names_that_person(
    invoker, monkeypatch, hooks_module
):
    hooks_module(GRANT_HOOKS)
    _transport(invoker, monkeypatch)
    token = _person_token(scp="access", oid="oid-7", azp="console")
    invoker.handler(_event(user_token=token), None)
    import probe_hooks

    ((run, caller),) = probe_hooks.minted
    assert caller == "user:oid-7" and token not in json.dumps(run)


def test_a_grant_is_revoked_when_the_invoke_fails(invoker, monkeypatch, hooks_module):
    hooks_module(GRANT_HOOKS)

    def down(request, timeout=None):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(invoker.runtime_session.urllib.request, "urlopen", down)
    invoker.handler(_event(), None)
    import probe_hooks

    assert probe_hooks.revoked == [("run-1", "hook-secret")]


@pytest.mark.parametrize(
    "hooks",
    [
        (
            "def grant(run, caller):\n    raise RuntimeError('tok-secret')\n"
            "\n\ndef revoke(run, secret):\n    pass\n"
        ),
        "def grant(run, caller):\n    return 'secret'\n",
        "def grant(run, caller):\n    return 7\n\n\ndef revoke(run, secret):\n    pass\n",
    ],
    ids=["raises", "no-revoke", "not-a-secret"],
)
def test_a_grant_that_cannot_be_minted_starts_no_run(
    invoker, monkeypatch, hooks_module, capsys, hooks
):
    hooks_module(
        hooks + "\nreleased = []\n\n\ndef release(subject, run_id):\n"
        "    released.append(run_id)\n"
    )
    sent = _transport(invoker, monkeypatch)
    invoker.handler(_event(subject=SUBJECT), None)
    import probe_hooks

    assert sent == [] and probe_hooks.released == ["run-1"]
    assert invoker.published[0]["events"] == [invoker.NOT_FINISHED]
    assert "tok-secret" not in capsys.readouterr().out


def test_a_grant_hook_that_mints_none_sends_no_grant(
    invoker, monkeypatch, hooks_module
):
    hooks_module(
        "revoked = []\n\n\ndef grant(run, caller):\n    return None\n\n\n"
        "def revoke(run, secret):\n    revoked.append(secret)\n"
    )
    sent = _transport(invoker, monkeypatch)
    invoker.handler(_event(), None)
    import probe_hooks

    assert invoker.run_grant.RUNTIME_GRANT_HEADER.lower() not in sent[0]["headers"]
    assert probe_hooks.revoked == []


def test_a_revoke_that_fails_is_logged_by_class(
    invoker, monkeypatch, hooks_module, capsys
):
    hooks_module(
        "def grant(run, caller):\n    return 's'\n\n\n"
        "def revoke(run, secret):\n    raise RuntimeError('tok-secret')\n"
    )
    _transport(invoker, monkeypatch)
    assert invoker.handler(_event(), None) == {}
    out = capsys.readouterr().out
    assert "RuntimeError" in out and "tok-secret" not in out


def test_a_malformed_forwarded_token_starts_no_run(invoker, monkeypatch, hooks_module):
    hooks_module(GRANT_HOOKS)
    sent = _transport(invoker, monkeypatch)
    invoker.handler(_event(user_token="not-a-jwt"), None)
    assert sent == []


def test_hooks_that_will_not_import_start_no_turn(invoker, monkeypatch):
    monkeypatch.setenv("RUN_HOOKS", "no_such_hooks_module")
    sent = _transport(invoker, monkeypatch)
    invoker.handler(_event(), None)
    assert sent == [] and invoker.published[0]["events"] == [invoker.NOT_FINISHED]


def test_a_resume_mints_no_hook_grant(invoker, monkeypatch, resumable, hooks_module):
    hooks_module("def grant(run, caller):\n    raise RuntimeError('called')\n")
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    assert len(sent) == 1


IDENTITY = "x-amzn-bedrock-agentcore-runtime-custom-user-identity"


def _approver_token(**claims):
    import time as _time

    return _person_token(
        **{
            "sub": "approver-1",
            "scp": "access",
            "oid": "oid-9",
            "exp": int(_time.time()) + 300,
            **claims,
        }
    )


@pytest.mark.parametrize("decision", ["approved", "denied"])
def test_a_resume_acts_as_the_person_who_decided(
    invoker, monkeypatch, fake_table, resumable, decision
):
    if decision == "denied":
        _denied(invoker, monkeypatch, fake_table)
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", f"{decision}_proposal_id": PID}, None)
    (call,) = sent
    assert call["headers"][IDENTITY] == "approver-1"
    # The thread is the starter's: its Memory, and the interrupt it paused on, are theirs.
    assert call["body"]["forwardedProps"]["run"]["owner"] == "person-1"


def test_a_decision_that_names_no_person_resumes_nothing(
    invoker, monkeypatch, fake_table, stop
):
    item = _approved_item(approved_by=["adapter-7"])
    proposals = fake_table("proposal_id", [item])
    monkeypatch.setattr(invoker, "_tables", lambda: (proposals, fake_table("run_id")))
    sent = _transport(invoker, monkeypatch)
    invoker.handler({"run_id": "run-2", "approved_proposal_id": PID}, None)
    assert sent == [] and "consumed_by" not in proposals.items[PID]


@pytest.fixture
def forwarding(invoker, monkeypatch):
    monkeypatch.setenv("FORWARD_USER_TOKEN", "true")


def test_a_forwarded_resume_carries_the_approvers_token_and_grant(
    invoker, monkeypatch, resumable, forwarding
):
    minted = []
    real_mint = invoker.run_grant.mint
    monkeypatch.setattr(
        invoker.run_grant,
        "mint",
        lambda table, **kw: minted.append(kw) or real_mint(table, **kw),
    )
    monkeypatch.delenv(
        "WRITER_CLIENT_ID"
    )  # the approver's own token reaches the Gateway
    sent = _transport(invoker, monkeypatch)
    token = _approver_token()
    invoker.handler(
        {"run_id": "run-2", "approved_proposal_id": PID, "user_token": token}, None
    )
    (call,) = sent
    assert call["headers"][USER_TOKEN] == token
    assert call["headers"][IDENTITY] == "approver-1"
    assert token not in json.dumps(call["body"])
    (kw,) = minted
    assert kw["client_id"] == "user:oid-9"


def test_a_forwarded_denial_carries_the_deniers_token(
    invoker, monkeypatch, fake_table, stop, forwarding
):
    _denied(invoker, monkeypatch, fake_table)
    sent = _transport(invoker, monkeypatch)
    token = _approver_token()
    invoker.handler(
        {"run_id": "run-2", "denied_proposal_id": PID, "user_token": token}, None
    )
    (call,) = sent
    assert call["headers"][USER_TOKEN] == token


@pytest.mark.parametrize(
    "token",
    [
        None,
        "not-a-jwt",
        _person_token(sub="person-1", scp="access", oid="oid-1", exp=2**40),
        _person_token(sub="approver-1", scp="access", oid="oid-9", exp=1),
        _person_token(scp="access", oid="oid-9", exp=2**40),
    ],
    ids=["missing", "malformed", "another-person", "expired", "no-subject"],
)
@pytest.mark.parametrize("decision", ["approved", "denied"])
def test_a_forwarded_resume_without_the_deciders_token_runs_nothing(
    invoker, monkeypatch, fake_table, resumable, forwarding, capsys, token, decision
):
    if decision == "denied":
        _denied(invoker, monkeypatch, fake_table)
    proposals = invoker._tables()[0]
    sent = _transport(invoker, monkeypatch)
    event = {"run_id": "run-2", f"{decision}_proposal_id": PID}
    if token is not None:
        event["user_token"] = token
    invoker.handler(event, None)
    assert sent == []
    assert "consumed_by" not in proposals.items[PID]
    (told,) = invoker.published
    assert told["events"][0]["code"] == "NOT_APPROVED"
    if token:
        assert token not in capsys.readouterr().out


@pytest.mark.parametrize(
    "token",
    [
        None,
        "not-a-jwt",
        _person_token(sub="someone-else", scp="access", oid="oid-2", exp=2**40),
        _person_token(sub="person-1", scp="access", oid="oid-1", exp=1),
    ],
    ids=["missing", "malformed", "another-person", "expired"],
)
def test_a_forwarded_new_turn_without_its_persons_token_runs_nothing(
    invoker, monkeypatch, forwarding, capsys, token
):
    # Whoever may invoke the invoker could otherwise name any person, and the agent would
    # reach the Gateway as its own client.
    sent = _transport(invoker, monkeypatch)
    invoker.handler(_event(**({"user_token": token} if token else {})), None)
    assert sent == []
    (told,) = invoker.published
    assert told["events"][0]["type"] == "RUN_ERROR"
    if token:
        assert token not in capsys.readouterr().out


def test_a_forwarded_new_turn_with_its_persons_token_runs(
    invoker, monkeypatch, forwarding
):
    sent = _transport(invoker, monkeypatch)
    token = _approver_token(sub="person-1")
    invoker.handler(_event(user_token=token), None)
    (call,) = sent
    assert call["headers"][USER_TOKEN] == token
