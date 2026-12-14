# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/runs/run_subscribe.py: who may subscribe to which run channel.

The channel's Cognito mode admits anyone who signs in through the web app's client, so
this is the only group and subject check on it. A prefix rule stands in for a use case's
`may_follow` hook.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

RUNS = Path(__file__).resolve().parents[1] / "runs"
SESSION = "0b6f3c1e-2a4d-4e8f-9c71-5d2e8a9b0c13"
CONSOLE, USERS = "console-client", "probe-users"


@pytest.fixture
def check(runs, monkeypatch):
    monkeypatch.setenv("CONSOLE_CLIENT_ID", CONSOLE)
    monkeypatch.setenv("USERS_GROUP", USERS)
    monkeypatch.delenv("RUN_HOOKS", raising=False)
    monkeypatch.delenv("GROUP_CLAIMS", raising=False)
    monkeypatch.delenv("CONSOLE_CLIENT_CLAIM", raising=False)
    return runs("run_subscribe")


def _sub(path, groups=(USERS,), claims=None):
    return {
        "identity": {
            "sub": "u-1",
            "groups": list(groups),
            "claims": claims or {"aud": CONSOLE},
        },
        "info": {"channel": {"path": path}, "operation": "SUBSCRIBE"},
    }


def test_the_functions_folder_links_the_shared_modules():
    for shared in ("webapp_api.py", "run_events.py", "mcp_gateway_proxy.py"):
        link = RUNS / shared
        assert link.is_symlink() and os.readlink(link) == f"../{shared}"


def test_a_user_may_follow_their_session(check):
    assert check.handler(_sub(f"/runs/{SESSION}"), None) is None


def test_an_access_token_from_the_app_client_is_admitted(check):
    assert (
        check.verdict(_sub(f"/runs/{SESSION}", claims={"client_id": CONSOLE})) is None
    )


@pytest.mark.parametrize("groups", [(), ("other-tenant",), (f"{USERS}-admins",)])
def test_a_pool_user_outside_the_users_group_is_refused(check, groups):
    assert check.handler(_sub(f"/runs/{SESSION}", groups=groups), None) == check.REFUSED


def test_another_clients_token_is_refused(check):
    refused = check.verdict(_sub(f"/runs/{SESSION}", claims={"aud": "other-client"}))
    assert refused == check.REFUSED


@pytest.mark.parametrize(
    "path",
    [
        "/runs/*",
        "/runs/ap/*",
        "/runs/ap/ap-k7m2",
        f"/runs/{SESSION.upper()}",
        "/runs/not-a-session",
        "/runs/ap/*/x",
        f"/other/{SESSION}",
        "",
        f"/runs/{SESSION}\n",
    ],
)
def test_without_a_hook_only_session_channels_open(check, path):
    assert check.verdict(_sub(path)) == check.REFUSED


FOLLOW_AP = (
    "def may_follow(claims, prefix, subject_id):\n"
    "    return prefix == 'ap' and (subject_id == '*' or subject_id.startswith('ap-'))\n"
)


def test_a_hook_decides_subject_channels(check, hooks_module):
    hooks_module(FOLLOW_AP)
    assert check.verdict(_sub("/runs/ap/*")) is None
    assert check.verdict(_sub("/runs/ap/ap-k7m2")) is None
    # A subject filed under a prefix it does not belong to, and a prefix the hook refuses.
    assert check.verdict(_sub("/runs/ap/tx-k7m2")) == check.REFUSED
    assert check.verdict(_sub("/runs/tx/*")) == check.REFUSED


def test_the_floor_and_the_grammar_come_before_the_hook(check, hooks_module):
    hooks_module("def may_follow(claims, prefix, subject_id):\n    return True\n")
    assert check.verdict(_sub("/runs/ap/*", groups=())) == check.REFUSED
    assert check.verdict(_sub("/runs/*/*")) == check.REFUSED  # `*` is never a prefix
    assert check.verdict(_sub("/runs/ap/a b")) == check.REFUSED


def test_the_hook_sees_the_callers_groups_as_one_string(check, hooks_module):
    hooks_module(
        "seen = []\n\n\ndef may_follow(claims, prefix, subject_id):\n"
        "    seen.append((claims['cognito:groups'], prefix, subject_id))\n"
        "    return False\n"
    )
    check.verdict(_sub("/runs/ap/ap-1", groups=(USERS, "bo-tax")))
    assert sys.modules["probe_hooks"].seen == [(f"{USERS} bo-tax", "ap", "ap-1")]


@pytest.mark.parametrize(
    "body",
    [
        "def may_follow(claims, prefix, subject_id):\n    raise RuntimeError('down')\n",
        "def may_follow(claims, prefix, subject_id):\n    return 'yes'\n",
        "VALUE = 1\n",
    ],
    ids=["raises", "truthy-not-true", "no-may-follow"],
)
def test_a_hook_that_fails_or_does_not_say_yes_refuses(check, hooks_module, body):
    hooks_module(body)
    assert check.verdict(_sub("/runs/ap/*")) == check.REFUSED


def test_a_hook_that_will_not_import_refuses(check, monkeypatch, capsys):
    monkeypatch.setenv("RUN_HOOKS", "no_such_hooks_module")
    assert check.verdict(_sub("/runs/ap/*")) == check.REFUSED
    assert "may_follow failed: ModuleNotFoundError" in capsys.readouterr().out


#: An Entra access token: its client in `azp`, the platform's app in `aud`, groups in `roles`.
ENTRA = {"azp": CONSOLE, "aud": "api://platform", "roles": [USERS, "bo-tax"]}


def test_an_entra_token_is_admitted_by_its_app_and_its_roles(check, monkeypatch):
    monkeypatch.setenv("GROUP_CLAIMS", "roles")
    assert check.verdict(_sub(f"/runs/{SESSION}", groups=(), claims=ENTRA)) is None


def test_an_entra_token_without_the_users_role_is_refused(check, monkeypatch):
    monkeypatch.setenv("GROUP_CLAIMS", "roles")
    claims = {**ENTRA, "roles": ["bo-tax"]}
    refused = check.verdict(_sub(f"/runs/{SESSION}", groups=(), claims=claims))
    assert refused == check.REFUSED


def test_roles_count_only_where_group_claims_names_them(check):
    refused = check.verdict(_sub(f"/runs/{SESSION}", groups=(), claims=ENTRA))
    assert refused == check.REFUSED


@pytest.mark.parametrize("roles", [None, 7, {USERS: True}, [], ""])
def test_a_roles_claim_of_the_wrong_type_or_missing_is_refused(
    check, monkeypatch, roles
):
    monkeypatch.setenv("GROUP_CLAIMS", "roles")
    claims = {**ENTRA, "roles": roles}
    refused = check.verdict(_sub(f"/runs/{SESSION}", groups=(), claims=claims))
    assert refused == check.REFUSED


def test_an_entra_token_for_the_apps_client_from_another_app_is_refused(
    check, monkeypatch
):
    # Under direct identity the web app's own client is `azp`; an `aud` naming it proves nothing.
    monkeypatch.setenv("GROUP_CLAIMS", "roles")
    monkeypatch.setenv("CONSOLE_CLIENT_CLAIM", "azp")
    claims = {**ENTRA, "aud": CONSOLE, "azp": "someone-else"}
    refused = check.verdict(_sub(f"/runs/{SESSION}", groups=(), claims=claims))
    assert refused == check.REFUSED


def test_an_entra_token_naming_another_client_is_refused(check, monkeypatch):
    monkeypatch.setenv("GROUP_CLAIMS", "roles")
    claims = {**ENTRA, "azp": "someone-else"}
    refused = check.verdict(_sub(f"/runs/{SESSION}", groups=(), claims=claims))
    assert refused == check.REFUSED


@pytest.mark.parametrize(
    "path",
    [
        f"//runs/{SESSION}",
        f"/runs/{SESSION}/",
        f"runs/{SESSION}",
        "/runs/ap/*/",
        "//runs/ap/*",
        f"/runs//{SESSION}",
        "/runs/ap%2Fx/*",
    ],
)
def test_the_whole_path_is_the_channel(check, hooks_module, path):
    hooks_module("def may_follow(claims, prefix, subject_id):\n    return True\n")
    assert check.verdict(_sub(path)) == check.REFUSED


def test_a_mixed_token_is_judged_by_the_claims_group_claims_names(check, monkeypatch):
    monkeypatch.setenv("GROUP_CLAIMS", "roles")
    claims = {**ENTRA, "roles": ["bo-tax"]}
    refused = check.verdict(_sub(f"/runs/{SESSION}", groups=(USERS,), claims=claims))
    assert refused == check.REFUSED


@pytest.mark.parametrize("wrong", [{USERS: True}, [1, 2], 7])
def test_identity_groups_of_the_wrong_type_are_refused(check, wrong):
    event = _sub(f"/runs/{SESSION}")
    event["identity"]["groups"] = wrong
    assert check.verdict(event) == check.REFUSED


def test_an_empty_users_group_refuses_everyone(check, monkeypatch):
    monkeypatch.setenv("USERS_GROUP", "")
    monkeypatch.setenv("GROUP_CLAIMS", "roles")
    claims = {**ENTRA, "roles": [""]}
    event = _sub(f"/runs/{SESSION}", groups=("",), claims=claims)
    assert check.verdict(event) == check.REFUSED


def test_an_empty_app_client_refuses_everyone(check, monkeypatch):
    monkeypatch.setenv("CONSOLE_CLIENT_ID", "")
    event = _sub(f"/runs/{SESSION}", claims={"aud": "", "client_id": ""})
    assert check.verdict(event) == check.REFUSED


def test_under_group_claims_the_hook_sees_those_groups(
    check, hooks_module, monkeypatch
):
    monkeypatch.setenv("GROUP_CLAIMS", "roles")
    hooks_module(
        "seen = []\n\n\ndef may_follow(claims, prefix, subject_id):\n"
        "    seen.append(claims['cognito:groups'])\n"
        "    return True\n"
    )
    assert check.verdict(_sub("/runs/ap/*", groups=("lifted",), claims=ENTRA)) is None
    assert sys.modules["probe_hooks"].seen == [f"bo-tax {USERS}"]
