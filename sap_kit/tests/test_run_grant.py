# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/run_grant.py: the run-grant mechanics a use case's run checks share.

Each use case's own tests cover how its check and invoker use them; the fixture consumer
is in tests/test_interceptor_extensions.py.
"""

from __future__ import annotations

import base64
import hashlib
import json

import pytest

from sap_kit import run_grant

SECRET = "the-secret"
GRANT = run_grant.Grant(
    run_id="r1",
    client_id="app",
    expires_at=100,
    secret_sha256=hashlib.sha256(SECRET.encode()).hexdigest(),
)


def test_a_grant_is_live_for_its_own_caller_secret_and_time():
    assert run_grant.live(GRANT, "app", SECRET, 99)
    assert not run_grant.live(GRANT, "other", SECRET, 99)
    assert not run_grant.live(GRANT, "app", SECRET, 100)  # expires_at is exclusive
    assert not run_grant.live(GRANT, "app", "wrong", 99)
    assert not run_grant.live(GRANT, "app", None, 99)


def test_a_grant_with_no_hash_matches_no_secret():
    blank = run_grant.Grant(run_id="r", client_id="app", expires_at=100)
    assert not run_grant.holds_secret(blank, "")
    assert not run_grant.holds_secret(blank, SECRET)


def test_a_row_is_a_rehearsal_only_when_it_says_true():
    row = {"run_id": "r", "client_id": "a", "expires_at": 1}
    assert run_grant.Grant.of({**row, "rehearsal": True}).rehearsal is True
    assert run_grant.Grant.of({**row, "rehearsal": "yes"}).rehearsal is False
    assert run_grant.Grant.of(row).secret_sha256 == ""


def test_the_grant_is_read_consistently():
    class Table:
        def get_item(self, Key, ConsistentRead):
            assert Key == {"run_id": "r1"} and ConsistentRead is True
            return {}

    assert run_grant.read(Table(), "r1") is None


def _bearer(claims: dict) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    return f"h.{payload.rstrip('=')}.s"


@pytest.mark.parametrize("prefix", ["Bearer ", "bearer ", ""])
def test_headers_and_claims_are_read_in_any_case(prefix):
    headers = {"AUTHORIZATION": prefix + _bearer({"client_id": "c"})}
    assert run_grant.header(headers, "authorization") == headers["AUTHORIZATION"]
    assert run_grant.header(None, "authorization") is None
    assert run_grant.bearer_claims(headers) == {"client_id": "c"}


@pytest.mark.parametrize(
    ("claims", "key"),
    [
        ({"client_id": "c", "azp": "a"}, "c"),
        ({"azp": "a", "scp": "x", "oid": "o"}, "user:o"),  # a person
        ({"azp": "a"}, "a"),  # an app
    ],
)
def test_the_caller_key(claims, key):
    assert run_grant.caller_key(claims) == key


def test_a_minted_grant_keeps_only_the_secrets_hash_and_its_digest(fake_table):
    table = fake_table("run_id")
    secret = run_grant.mint(
        table, run_id="run-1", client_id="writer", expires_at=2000, digest="d" * 64
    )
    item = table.items["run-1"]
    assert secret not in json.dumps(item)
    grant = run_grant.Grant.of(item)
    assert grant.digest == "d" * 64
    assert run_grant.live(grant, "writer", secret, 1000)
    assert not run_grant.live(grant, "writer", secret + "x", 1000)


def test_a_run_gets_one_grant(fake_table):
    table = fake_table("run_id")
    run_grant.mint(table, run_id="run-1", client_id="writer", expires_at=2000)
    with pytest.raises(Exception, match="ConditionalCheckFailed"):
        run_grant.mint(table, run_id="run-1", client_id="writer", expires_at=2000)


def test_revoke_deletes_only_the_grant_holding_the_secret(fake_table):
    table = fake_table("run_id")
    secret = run_grant.mint(table, run_id="run-1", client_id="writer", expires_at=2000)
    with pytest.raises(Exception, match="ConditionalCheckFailed"):
        run_grant.revoke(table, "run-1", "another secret")
    run_grant.revoke(table, "run-1", secret)
    assert table.items == {}


def test_the_runtime_header_is_one_the_runtime_allowlists():
    assert run_grant.RUNTIME_GRANT_HEADER.startswith(
        "X-Amzn-Bedrock-AgentCore-Runtime-Custom-"
    )


def test_a_minted_grant_pins_its_target(fake_table):
    table = fake_table("run_id")
    run_grant.mint(
        table, run_id="run-1", client_id="writer", expires_at=2000, target="sap-s4"
    )
    assert run_grant.Grant.of(table.items["run-1"]).target == "sap-s4"
    run_grant.mint(table, run_id="run-2", client_id="writer", expires_at=2000)
    assert run_grant.Grant.of(table.items["run-2"]).target == ""


class _ConditionFailed(Exception):
    def __init__(self):
        super().__init__("condition")
        self.response = {"Error": {"Code": "ConditionalCheckFailedException"}}


class _UpdateTable:
    def __init__(self, error=None):
        self.calls, self.error = [], error

    def update_item(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error


SPENDABLE = run_grant.Grant(
    run_id="r1", client_id="app", expires_at=100, secret_sha256="h", digest="d"
)


def test_spending_a_write_marks_the_grant_and_keeps_it():
    table = _UpdateTable()
    assert run_grant.spend_write(table, SPENDABLE, now=7) is True
    (call,) = table.calls
    assert call["Key"] == {"run_id": "r1"}
    assert call["UpdateExpression"] == "SET spent_at = :t"
    assert call["ConditionExpression"] == (
        "secret_sha256 = :h AND digest = :d AND attribute_not_exists(spent_at)"
    )
    assert call["ExpressionAttributeValues"] == {":h": "h", ":d": "d", ":t": 7}


def test_a_write_spent_already_or_a_changed_grant_is_not_spent_again():
    assert run_grant.spend_write(_UpdateTable(_ConditionFailed()), SPENDABLE) is False


def test_a_grant_without_a_digest_has_no_write_to_spend():
    table = _UpdateTable()
    blank = run_grant.Grant(run_id="r", client_id="a", expires_at=1, secret_sha256="h")
    assert run_grant.spend_write(table, blank) is False
    assert table.calls == []


def test_any_other_spend_failure_raises():
    with pytest.raises(RuntimeError):
        run_grant.spend_write(_UpdateTable(RuntimeError("throttled")), SPENDABLE)


def test_a_spent_grant_holds_no_write():
    row = {"run_id": "r", "client_id": "a", "expires_at": 1, "digest": "d"}
    assert run_grant.Grant.of(row).spent is False
    assert run_grant.Grant.of({**row, "spent_at": 5}).spent is True
