# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/runs/runtime_session.py: the bearer the run functions reach the runtime with."""

from __future__ import annotations

import base64
import urllib.parse

import pytest

ARN = "arn:aws:bedrock-agentcore:us-east-1:111111111111:runtime/p_dev_probe-abc"
TOKEN_URL = "https://login.example/tenant/oauth2/v2.0/token"
SECRET = "s~cr:et+/="


class _Answer:
    def __init__(self, body: bytes):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return self.body


@pytest.fixture
def session(runs, monkeypatch):
    mod = runs("runtime_session")
    for key, value in {
        "DELEGATING_CLIENT_ID": "delegating-app",
        "DELEGATING_SECRET_ARN": "arn:aws:secretsmanager:us-east-1:1:secret:d-AbCdEf",
        "DELEGATING_SCOPE": "delegating-app/.default",
        "DELEGATING_TOKEN_URL": TOKEN_URL,
    }.items():
        monkeypatch.setenv(key, value)
    mod.secret_reads, mod.sent = [], []

    class Secrets:
        def get_secret_value(self, SecretId):
            mod.secret_reads.append(SecretId)
            return {"SecretString": SECRET}

    monkeypatch.setattr("boto3.client", lambda service, **_: Secrets())

    def urlopen(request, timeout=None):
        mod.sent.append(
            {
                "url": request.full_url,
                "headers": {k.lower(): v for k, v in request.header_items()},
                "form": urllib.parse.parse_qs(request.data.decode()),
                "timeout": timeout,
            }
        )
        return _Answer(b'{"access_token": "delegated", "expires_in": 3600}')

    monkeypatch.setattr(mod.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(mod, "reader_token", lambda: "reader")
    return mod


def test_the_delegating_token_is_client_credentials_at_its_endpoint(session):
    assert session.delegating_token() == "delegated"
    (call,) = session.sent
    assert call["url"] == TOKEN_URL and call["timeout"] == session.TIMEOUT_SECONDS
    assert call["form"] == {
        "grant_type": ["client_credentials"],
        "scope": ["delegating-app/.default"],
    }
    # Form-encoded before Basic (RFC 6749 2.3.1): an Entra secret can carry `~` or `:`.
    pair = base64.b64decode(call["headers"]["authorization"].split()[1]).decode()
    assert pair == f"delegating-app:{urllib.parse.quote_plus(SECRET)}"


def test_the_delegating_token_is_cached_until_a_minute_before_it_expires(
    session, monkeypatch
):
    now = [1000.0]
    monkeypatch.setattr(session.time, "monotonic", lambda: now[0])
    session.delegating_token()
    now[0] += 3600 - 61
    session.delegating_token()
    assert len(session.sent) == 1
    now[0] += 2
    session.delegating_token()
    assert len(session.sent) == 2


def test_a_plain_http_endpoint_is_refused_before_the_secret_is_read(
    session, monkeypatch
):
    monkeypatch.setenv("DELEGATING_TOKEN_URL", "http://login.example/token")
    with pytest.raises(ValueError, match="https"):
        session.delegating_token()
    assert session.secret_reads == [] and session.sent == []


@pytest.mark.parametrize(
    "unset", ["DELEGATING_SECRET_ARN", "DELEGATING_SCOPE", "DELEGATING_TOKEN_URL"]
)
def test_a_delegating_client_missing_a_setting_mints_nothing(
    session, monkeypatch, unset
):
    monkeypatch.delenv(unset)
    with pytest.raises(KeyError):
        session.caller_token()
    assert session.sent == []


def test_the_caller_is_the_delegating_client_when_one_is_set(session, monkeypatch):
    assert session.caller_token() == "delegated"
    monkeypatch.delenv("DELEGATING_CLIENT_ID")
    assert session.caller_token() == "reader"


def test_invoke_and_stop_reach_the_runtime_as_the_caller(session, monkeypatch):
    seen = []

    def urlopen(request, timeout=None):
        seen.append(dict(request.header_items()).get("Authorization"))
        return _Answer(b"")

    session.delegating_token()  # cached, so the calls below reach only the runtime
    monkeypatch.setattr(session.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(_Answer, "read1", lambda self, size=-1: b"", raising=False)
    session.invoke({}, session_id="s" * 33, deadline=float("inf"), runtime_arn=ARN)
    session.stop(
        "s" * 33, runtime_arn=ARN, region="us-east-1", token=session.caller_token
    )
    assert seen == ["Bearer delegated", "Bearer delegated"]


def test_a_failed_token_request_logs_no_secret(session, monkeypatch, caplog):
    def urlopen(request, timeout=None):
        raise ValueError(
            f"Invalid header value {request.get_header('Authorization')!r}"
        )

    monkeypatch.setattr(session.urllib.request, "urlopen", urlopen)
    stopped = session.stop(
        "s" * 33, runtime_arn=ARN, region="us-east-1", token=session.caller_token
    )
    assert stopped is False
    assert "ValueError" in caplog.text and "Basic" not in caplog.text
