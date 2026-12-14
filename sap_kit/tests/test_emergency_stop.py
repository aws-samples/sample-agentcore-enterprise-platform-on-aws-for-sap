# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/emergency_stop.py: one SSM parameter; unreadable stands; only stands:false clears."""

import json

import pytest

from sap_kit import emergency_stop as stop

NAME = "/p/use-cases/probe/emergency-stop"


def test_a_missing_parameter_stands_where_the_deploy_creates_it(fake_ssm, monkeypatch):
    # Under approvals_routes the parameter exists from the first deploy, so a missing one
    # was deleted: never read as no stop.
    monkeypatch.setenv(stop.MISSING_STANDS_ENV, "true")
    state = stop.standing(fake_ssm(), NAME)
    assert state["stands"] is True and "missing" in state["reason"]
    monkeypatch.delenv(stop.MISSING_STANDS_ENV)
    state = stop.standing(fake_ssm(), NAME, missing_stands=True)
    assert state["stands"] is True and "missing" in state["reason"]


def test_a_missing_parameter_is_no_stop_where_nothing_creates_it(fake_ssm, monkeypatch):
    # A use case whose stop parameter appears only when someone pulls it.
    monkeypatch.delenv(stop.MISSING_STANDS_ENV, raising=False)
    assert stop.standing(fake_ssm(), NAME) is None


def test_no_parameter_named_is_no_stop(fake_ssm, monkeypatch):
    monkeypatch.delenv(stop.PARAMETER_ENV, raising=False)
    assert stop.standing(fake_ssm()) is None


@pytest.mark.parametrize("raw", ["not json", "[1]"])
def test_an_unparsable_stop_stands(fake_ssm, raw):
    assert stop.standing(fake_ssm({NAME: raw}), NAME)["unreadable"] is True


def test_an_unreadable_stop_stands(fake_ssm):
    assert stop.standing(fake_ssm(broken=True), NAME)["stands"] is True


def test_the_public_state_says_when_the_stop_could_not_be_read(fake_ssm):
    state = stop.public(stop.standing(fake_ssm(broken=True), NAME))
    assert state["stands"] is True and state["unreadable"] is True
    assert "unreadable" not in stop.public(stop.pulled(by="a", reason="r", now=1))


def test_pull_then_clear(fake_ssm):
    ssm = fake_ssm()
    stop.write(stop.pulled(by="console:p-1", reason="drill", now=1), ssm, NAME)
    state = stop.standing(ssm, NAME)
    assert state["reason"] == "drill" and "drill" in stop.refusal(state)
    stop.write(stop.cleared(state, by="console:p-2", reason="done", now=2), ssm, NAME)
    assert stop.standing(ssm, NAME) is None
    assert json.loads(ssm.values[NAME])["stopped_by"] == "console:p-1"


def test_the_name_argument_wins_over_the_environment(fake_ssm, monkeypatch):
    monkeypatch.setenv(stop.PARAMETER_ENV, "/other")
    ssm = fake_ssm({NAME: json.dumps(stop.pulled(by="a", reason="r", now=1))})
    assert stop.standing(ssm, NAME)["reason"] == "r"
    assert "missing" in stop.standing(ssm, missing_stands=True)["reason"]


def test_the_client_hook_is_used_when_set(fake_ssm, monkeypatch):
    ssm = fake_ssm({NAME: json.dumps(stop.pulled(by="a", reason="r", now=1))})
    monkeypatch.setattr(stop, "_ssm", ssm)
    assert stop.standing(name=NAME)["stands"] is True
