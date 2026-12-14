# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/runs/approvals_api.py: the proposal routes and the emergency stop."""

from __future__ import annotations

import json

import pytest

from sap_kit import emergency_stop as stop
from sap_kit import proposal

A = "proposal-0b6f3c1e-2a4d-4e8f-9c71-5d2e8a9b0c13"
CONSOLE, USERS = "console-client", "probe-users"
STOP_NAME = "/p/use-cases/probe/emergency-stop"
#: The stop as a deploy creates it (approvals_routes): there, not standing.
CLEAR = {STOP_NAME: json.dumps({"stands": False})}
ADMINS = f"{USERS} probe-admins"
WRITE = {
    "op": "update",
    "service": "API_BUSINESS_PARTNER",
    "entity": "A_SupplierCompany",
    "key": {"Supplier": "10300001", "CompanyCode": "1010"},
    "fields": [{"name": "PaymentTerms", "current": "0004", "proposed": "NT30"}],
}
ALLOWED = {
    "API_BUSINESS_PARTNER": {
        "A_SupplierCompany": {
            "ops": ["update"],
            "key": ["Supplier", "CompanyCode"],
            "fields": ["PaymentTerms"],
        }
    }
}
ITEM = {
    "proposal_id": A,
    "subject_key": "session/s-1",
    "created_at": 1,
    "session_id": "probe-s-1",
    "channel": "/runs/s-1",
    "person": "person-1",
    "target": "sap-s4",
    "options": [
        {
            "id": "apply",
            "label": "Make this change",
            "write": WRITE,
            "digest": proposal.digest(WRITE),
        },
        {"id": "leave", "label": "Change nothing"},
    ],
}
APPROVE = {"option_id": "apply", "digest": proposal.digest(WRITE)}


@pytest.fixture
def api(runs, monkeypatch, fake_table, fake_ssm):
    for key, value in {
        "USE_CASE": "probe",
        "CONSOLE_CLIENT_ID": CONSOLE,
        "USERS_GROUP": USERS,
        "CONSOLE_URL": "https://console.example",
        "PROPOSALS_TABLE": "proposals",
        "GRANTS_TABLE": "grants",
        "INVOKER_FUNCTION_NAME": "invoker",
        "SELF_APPROVAL": "false",
        "APPROVALS_ALLOWED": json.dumps(ALLOWED),
        "EMERGENCY_STOP_PARAMETER": STOP_NAME,
        "ADMINS_GROUP": "probe-admins",
        "EMERGENCY_STOP_MISSING_STANDS": "true",
    }.items():
        monkeypatch.setenv(key, value)
    for key in ("RUN_HOOKS", "APPROVALS_REQUIRED", "FORWARD_USER_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    mod = runs("approvals_api")
    mod.tables = {
        "proposals": fake_table("proposal_id", [ITEM]),
        "grants": fake_table("run_id", [{"run_id": "r1"}]),
    }
    monkeypatch.setattr(
        mod,
        "_table",
        lambda env: mod.tables[
            {"PROPOSALS_TABLE": "proposals", "GRANTS_TABLE": "grants"}[env]
        ],
    )
    mod.invoked = []
    monkeypatch.setattr(mod, "_invoke", mod.invoked.append)
    mod.stop_module, mod.ssm = mod.emergency_stop, fake_ssm(CLEAR)
    monkeypatch.setattr(mod.stop_module, "_ssm", mod.ssm)
    return mod


def _call(
    api, resource, method="POST", body=None, sub="person-2", groups=USERS, headers=None
):
    event = {
        "headers": headers or {},
        "resource": resource,
        "httpMethod": method,
        "pathParameters": {"proposal_id": A} if "{proposal_id}" in resource else None,
        "body": json.dumps(body or {}),
        "requestContext": {
            "authorizer": {
                "claims": {"aud": CONSOLE, "cognito:groups": groups, "sub": sub}
            }
        },
    }
    answer = api.handler(event, None)
    return answer["statusCode"], json.loads(answer["body"])


def test_get_returns_the_stored_proposal_and_its_status(api):
    status, body = _call(api, "/proposals/{proposal_id}", "GET")
    assert status == 200 and body["status"] == "open"
    apply, leave = body["options"]
    assert apply["digest"] == proposal.digest(WRITE)
    assert apply["write"] == proposal.narrow(WRITE) and "write" not in leave
    assert (body["approvals"], body["required"]) == (0, 1)


def test_a_person_outside_the_group_is_refused(api):
    status, _ = _call(api, "/proposals/{proposal_id}", "GET", groups="other-users")
    assert status == 403


def test_an_approval_records_it_and_resumes_the_agent(api):
    status, body = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert status == 202 and body["status"] == "approved"
    stored = api.tables["proposals"].items[A]
    assert stored["approved_by"] == ["console:person-2"]
    assert stored["option_id"] == "apply"
    assert api.invoked == [{"run_id": body["run_id"], "approved_proposal_id": A}]


def _decisions(capsys) -> list[tuple[str, dict]]:
    return [
        (word, json.loads(fields))
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("[APPROVALS] ")
        for _, word, fields in [line.split(" ", 2)]
    ]


def test_each_decision_is_logged_with_its_ids_alone(api, capsys):
    _, body = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    ((word, fields),) = _decisions(capsys)
    assert word == "approved"
    assert fields == {
        "proposal_id": A,
        "option_id": "apply",
        "by": "console:person-2",
        "approvals": "1 of 1",
        "run_id": body["run_id"],
    }
    api.tables["proposals"].items[A] = dict(ITEM)
    _, body = _call(api, "/proposals/{proposal_id}/deny")
    assert _decisions(capsys) == [
        (
            "denied",
            {"proposal_id": A, "by": "console:person-2", "run_id": body["run_id"]},
        )
    ]


def test_an_approval_short_of_the_count_is_logged_too(api, monkeypatch, capsys):
    monkeypatch.setenv("APPROVALS_REQUIRED", "2")
    _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    ((word, fields),) = _decisions(capsys)
    assert word == "approved" and fields["approvals"] == "1 of 2"
    assert "run_id" not in fields


def test_a_refused_approval_logs_no_decision(api, capsys):
    _call(
        api,
        "/proposals/{proposal_id}/approve",
        body={"option_id": "apply", "digest": "0" * 64},
    )
    assert _decisions(capsys) == []


def test_a_stale_digest_is_409_and_resumes_nothing(api):
    status, body = _call(
        api,
        "/proposals/{proposal_id}/approve",
        body={"option_id": "apply", "digest": "0" * 64},
    )
    assert status == 409 and "stale" in body["error"] and api.invoked == []


def test_the_requester_may_not_approve_their_own_proposal(api):
    status, body = _call(
        api,
        "/proposals/{proposal_id}/approve",
        body=APPROVE,
        sub="person-1",
    )
    assert status == 409 and "own proposal" in body["error"]
    assert "decision" not in api.tables["proposals"].items[A]


def test_self_approval_can_be_allowed(api, monkeypatch):
    monkeypatch.setenv("SELF_APPROVAL", "true")
    status, _ = _call(
        api,
        "/proposals/{proposal_id}/approve",
        body=APPROVE,
        sub="person-1",
    )
    assert status == 202


@pytest.mark.parametrize("self_approval", ["false", "true"])
@pytest.mark.parametrize("person", ["", None, "missing"])
def test_a_proposal_that_names_no_person_is_never_approved(
    api, monkeypatch, self_approval, person
):
    monkeypatch.setenv("SELF_APPROVAL", self_approval)
    item = dict(ITEM)
    if person == "missing":
        del item["person"]
    else:
        item["person"] = person
    api.tables["proposals"].items[A] = item
    for sub in ("person-1", "person-2"):
        status, body = _call(
            api, "/proposals/{proposal_id}/approve", body=APPROVE, sub=sub
        )
        assert status == 409 and "names no person" in body["error"]
    assert api.invoked == [] and "approved_by" not in api.tables["proposals"].items[A]


def test_a_write_outside_the_allowlist_is_not_approved(api, monkeypatch):
    monkeypatch.setenv("APPROVALS_ALLOWED", json.dumps({}))
    status, body = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert status == 409 and "not a write" in body["error"]


def test_the_hook_can_refuse_an_approval(api, hooks_module):
    hooks_module(
        "seen = []\n"
        "def on_approve(proposal, approver):\n"
        "    seen.append(\n"
        "        (proposal['proposal_id'], approver['sub'], approver['option_id'])\n"
        "    )\n"
        "    return 'the payment terms do not exist'\n"
    )
    status, body = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert status == 409 and body["error"] == "the payment terms do not exist"
    import probe_hooks

    assert probe_hooks.seen == [(A, "person-2", "apply")]
    assert "decision" not in api.tables["proposals"].items[A]


def test_the_hook_sees_the_groups_of_the_claims_group_claims_names(
    api, monkeypatch, hooks_module
):
    monkeypatch.setenv("GROUP_CLAIMS", "roles")
    hooks_module(
        "seen = []\n"
        "def on_approve(proposal, approver):\n"
        "    seen.append(approver['groups'])\n"
    )
    event = {
        "resource": "/proposals/{proposal_id}/approve",
        "httpMethod": "POST",
        "pathParameters": {"proposal_id": A},
        "body": json.dumps(APPROVE),
        "requestContext": {
            "authorizer": {
                "aud": "platform-app",
                "azp": CONSOLE,
                "sub": "person-2",
                "roles": json.dumps([USERS, "probe-approvers"]),
            }
        },
    }
    assert api.handler(event, None)["statusCode"] == 202
    import probe_hooks

    assert probe_hooks.seen == [["probe-approvers", USERS]]


def test_only_the_approvers_group_approves_or_denies(api, monkeypatch):
    monkeypatch.setenv("APPROVERS_GROUP", "probe-approvers")
    for route, body in (("approve", APPROVE), ("deny", None)):
        status, answer = _call(api, f"/proposals/{{proposal_id}}/{route}", body=body)
        assert status == 403 and "probe-approvers" in answer["error"]
    assert api.invoked == [] and "decision" not in api.tables["proposals"].items[A]
    both = f"{USERS} probe-approvers"
    status, _ = _call(
        api, "/proposals/{proposal_id}/approve", body=APPROVE, groups=both
    )
    assert status == 202


SUBJECT = {"kind": "case", "id": "case-7"}


@pytest.mark.parametrize(
    "follows, status",
    [("True", 202), ("False", 403), ("'yes'", 403), ("1 / 0", 503)],
)
def test_an_approver_must_follow_the_proposals_subject(
    api, hooks_module, follows, status
):
    api.tables["proposals"].items[A] = {**ITEM, "subject": SUBJECT}
    hooks_module(
        "seen = []\n"
        "def place(subject):\n"
        "    return {'prefix': 'cases', 'session_id': 'x' * 40}\n"
        "def may_follow(claims, prefix, subject_id):\n"
        "    seen.append((claims['sub'], claims['cognito:groups'], prefix, subject_id))\n"
        f"    return {follows}\n"
    )
    assert _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)[0] == status
    import probe_hooks

    assert probe_hooks.seen == [("person-2", USERS, "cases", "case-7")]
    if status != 202:
        assert api.invoked == []
        assert "approved_by" not in api.tables["proposals"].items[A]


def test_without_place_and_may_follow_the_on_approve_hook_decides_alone(
    api, hooks_module
):
    # A use case that serves only approvals (no subject runs) has no `place`; its own
    # on_approve says who may approve.
    api.tables["proposals"].items[A] = {**ITEM, "subject": SUBJECT}
    hooks_module(
        "seen = []\n"
        "def may_follow(claims, prefix, subject_id):\n"
        "    raise AssertionError('not asked without place')\n"
        "def on_approve(proposal, approver):\n"
        "    seen.append(approver['sub'])\n"
    )
    assert _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)[0] == 202
    import probe_hooks

    assert probe_hooks.seen == ["person-2"]


def test_a_subject_proposal_with_hooks_that_will_not_load_is_not_approved(
    api, monkeypatch
):
    api.tables["proposals"].items[A] = {**ITEM, "subject": SUBJECT}
    monkeypatch.setenv("RUN_HOOKS", "no_such_module_anywhere")
    assert _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)[0] == 503
    assert api.invoked == []


def test_a_hook_that_fails_refuses(api, hooks_module):
    hooks_module(
        "def on_approve(proposal, approver):\n    raise RuntimeError('down')\n"
    )
    status, _ = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert status == 503


def test_no_approval_while_the_stop_stands(api):
    api.ssm.values[STOP_NAME] = json.dumps(
        stop.pulled(by="console:p-1", reason="drill", now=1)
    )
    status, body = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert (
        status == 409 and "emergency stop" in body["error"] and "drill" in body["error"]
    )
    assert api.invoked == [] and "decision" not in api.tables["proposals"].items[A]


def test_an_unreadable_stop_means_no_approval_either(api):
    api.ssm.broken = True
    status, body = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert status == 409 and "could not be read" in body["error"]
    assert api.invoked == []


def test_a_denial_closes_the_proposal_and_resumes_the_run_to_say_so(api):
    status, body = _call(api, "/proposals/{proposal_id}/deny")
    assert status == 200 and body["status"] == "denied"
    assert api.invoked == [{"run_id": body["run_id"], "denied_proposal_id": A}]


def test_a_denial_stands_when_the_run_cannot_be_resumed(api, monkeypatch):
    def down(payload):
        raise RuntimeError("throttled")

    monkeypatch.setattr(api, "_invoke", down)
    status, body = _call(api, "/proposals/{proposal_id}/deny")
    assert status == 200 and body["status"] == "denied" and "run_id" not in body
    assert api.tables["proposals"].items[A]["decision"] == "denied"


def test_approve_and_deny_need_no_ticketing_setting(api, monkeypatch):
    monkeypatch.delenv("SAMPLE_TICKETING", raising=False)
    monkeypatch.delenv("TICKETS_TABLE", raising=False)
    status, _ = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert status == 202


def test_the_stop_stands_revokes_every_grant_and_lifts(api):
    status, body = _call(api, "/stop", "POST", {"reason": "drill"})
    assert (status, body) == (200, {"stands": True, "revoked": 1})
    assert api.tables["grants"].items == {}
    status, body = _call(api, "/stop", "DELETE", {"reason": "done"}, groups=ADMINS)
    assert (status, body) == (200, {"stands": False})


def test_any_user_pulls_the_stop_and_only_an_admin_clears_it(api):
    # Pulling fails safe: it stops runs, it never starts one.
    assert _call(api, "/stop", "GET")[1] == {"stands": False}
    assert _call(api, "/stop", "POST", {"reason": "drill"})[0] == 200
    status, body = _call(api, "/stop", "GET")
    assert status == 200 and body["stands"] is True and body["reason"] == "drill"
    assert body["stopped_by"] == "console:person-2"
    status, body = _call(api, "/stop", "DELETE", {"reason": "done"}, sub="person-3")
    assert status == 403 and "probe-admins" in body["error"]
    assert _call(api, "/stop", "GET")[1]["stands"] is True
    status, _ = _call(
        api, "/stop", "DELETE", {"reason": "done"}, sub="person-3", groups=ADMINS
    )
    assert status == 200
    status, body = _call(api, "/stop", "GET")
    assert body["stands"] is False and body["cleared_by"] == "console:person-3"
    assert body["stopped_by"] == "console:person-2"


def test_without_an_admins_group_no_one_clears_the_stop(api, monkeypatch):
    monkeypatch.delenv("ADMINS_GROUP")
    api.ssm.values[STOP_NAME] = json.dumps(stop.pulled(by="p", reason="r", now=1))
    status, _ = _call(api, "/stop", "DELETE", {"reason": "done"}, groups=ADMINS)
    assert status == 403 and json.loads(api.ssm.values[STOP_NAME])["stands"] is True


def test_a_deleted_stop_parameter_stands_until_an_admin_clears_it(api):
    del api.ssm.values[STOP_NAME]
    status, body = _call(api, "/stop", "GET")
    assert body["stands"] is True and "missing" in body["reason"]
    status, body = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert status == 409 and "missing" in body["error"] and api.invoked == []
    assert _call(api, "/stop", "DELETE", {"reason": "back"}, groups=ADMINS)[0] == 200
    assert json.loads(api.ssm.values[STOP_NAME])["stands"] is False


@pytest.mark.parametrize(
    "body", [{}, {"reason": " "}, {"reason": 3}, {"reason": "x" * 501}]
)
def test_a_stop_change_says_why(api, body):
    for method in ("POST", "DELETE"):
        assert _call(api, "/stop", method, body, groups=ADMINS)[0] == 400
    assert api.ssm.values == CLEAR and api.tables["grants"].items != {}


def test_without_a_stop_parameter_nothing_is_approved_or_changed(api, monkeypatch):
    monkeypatch.delenv("EMERGENCY_STOP_PARAMETER")
    status, body = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert status == 503 and "not configured" in body["error"] and api.invoked == []
    assert "decision" not in api.tables["proposals"].items[A]
    for method in ("GET", "POST", "DELETE"):
        assert _call(api, "/stop", method, {"reason": "drill"})[0] == 503
    assert api.ssm.values == CLEAR and api.tables["grants"].items != {}


def test_clearing_after_a_failed_read_stores_no_unreadable_marker(api):
    api.ssm.broken = True
    assert _call(api, "/stop", "DELETE", {"reason": "done"}, groups=ADMINS)[0] == 200
    api.ssm.broken = False
    stored = json.loads(api.ssm.values[STOP_NAME])
    assert stored["stands"] is False and "unreadable" not in stored
    assert "reason" not in stored


def test_a_stop_change_by_a_token_without_a_person_is_refused(api):
    for method in ("POST", "DELETE"):
        status, _ = _call(
            api, "/stop", method, {"reason": "drill"}, sub="", groups=ADMINS
        )
        assert status == 403
    assert api.ssm.values == CLEAR and api.tables["grants"].items != {}


def test_a_failed_resume_says_so(api, monkeypatch):
    def fail(payload):
        raise RuntimeError("throttled")

    monkeypatch.setattr(api, "_invoke", fail)
    status, body = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert status == 502 and "could not resume" in body["error"]


def test_a_token_for_another_client_is_refused_on_every_route(api):
    for resource, method in (
        ("/proposals/{proposal_id}", "GET"),
        ("/proposals/{proposal_id}/approve", "POST"),
        ("/proposals/{proposal_id}/deny", "POST"),
        ("/stop", "POST"),
        ("/stop", "DELETE"),
    ):
        event = {
            "resource": resource,
            "httpMethod": method,
            "body": "{}",
            "pathParameters": {"proposal_id": A},
            "requestContext": {
                "authorizer": {
                    "claims": {
                        "aud": "other-client",
                        "cognito:groups": USERS,
                        "sub": "person-2",
                    }
                }
            },
        }
        assert api.handler(event, None)["statusCode"] == 403
    assert api.invoked == [] and "decision" not in api.tables["proposals"].items[A]
    assert api.ssm.values == CLEAR


def test_a_broken_proposals_table_means_no_approval(api):
    api.tables["proposals"].broken = True
    status, _ = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert status == 503 and api.invoked == []
    api.tables["proposals"].broken = False
    assert "decision" not in api.tables["proposals"].items[A]


def test_a_token_without_a_subject_approves_nothing(api):
    status, _ = _call(
        api,
        "/proposals/{proposal_id}/approve",
        body=APPROVE,
        sub="",
    )
    assert status == 403 and api.invoked == []


def test_an_unknown_method_on_the_stop_changes_nothing(api):
    status, _ = _call(api, "/stop", "PUT", {"reason": "drill"})
    assert status == 404 and api.ssm.values == CLEAR


def test_a_hook_that_cannot_load_refuses(api, monkeypatch):
    monkeypatch.setenv("RUN_HOOKS", "no_such_module_anywhere")
    status, _ = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert status == 503 and "decision" not in api.tables["proposals"].items[A]


def test_no_answer_carries_the_grant_secret_or_a_token(api):
    api.tables["grants"].items["r1"]["secret_sha256"] = "s3cr3t-hash"
    for resource, method in (("/proposals/{proposal_id}", "GET"), ("/stop", "POST")):
        event = {
            "resource": resource,
            "httpMethod": method,
            "pathParameters": {"proposal_id": A},
            "body": '{"reason": "drill"}',
            "requestContext": {
                "authorizer": {
                    "claims": {
                        "aud": CONSOLE,
                        "cognito:groups": USERS,
                        "sub": "person-2",
                    }
                }
            },
        }
        assert "s3cr3t" not in api.handler(event, None)["body"]


def test_with_two_required_the_first_approval_waits_and_the_second_resumes(
    api, monkeypatch
):
    monkeypatch.setenv("APPROVALS_REQUIRED", "2")
    status, body = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert (status, body) == (
        202,
        {"proposal_id": A, "status": "open", "approvals": 1, "required": 2},
    )
    assert api.invoked == [] and "decision" not in api.tables["proposals"].items[A]
    assert _call(api, "/proposals/{proposal_id}", "GET")[1]["approvals"] == 1
    status, body = _call(
        api, "/proposals/{proposal_id}/approve", body=APPROVE, sub="person-3"
    )
    assert status == 202 and body["status"] == "approved"
    assert api.invoked == [{"run_id": body["run_id"], "approved_proposal_id": A}]
    assert api.tables["proposals"].items[A]["approved_by"] == [
        "console:person-2",
        "console:person-3",
    ]


def test_each_approver_is_checked_and_the_requester_is_never_one(
    api, monkeypatch, hooks_module
):
    monkeypatch.setenv("APPROVALS_REQUIRED", "2")
    hooks_module(
        "seen = []\n"
        "def on_approve(proposal, approver):\n"
        "    seen.append(approver['sub'])\n"
    )
    assert _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)[0] == 202
    status, body = _call(
        api, "/proposals/{proposal_id}/approve", body=APPROVE, sub="person-1"
    )
    assert status == 409 and "own proposal" in body["error"]
    assert _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)[0] == 409
    import probe_hooks

    assert probe_hooks.seen == ["person-2", "person-2"]
    assert api.invoked == []


def test_an_option_without_a_write_needs_no_allowlist_and_takes_no_digest(
    api, monkeypatch
):
    monkeypatch.setenv("APPROVALS_ALLOWED", json.dumps({}))
    status, body = _call(
        api,
        "/proposals/{proposal_id}/approve",
        body={"option_id": "leave", "digest": proposal.digest(WRITE)},
    )
    assert status == 409 and api.invoked == []
    status, body = _call(
        api, "/proposals/{proposal_id}/approve", body={"option_id": "leave"}
    )
    assert status == 202 and body["status"] == "approved"
    assert api.tables["proposals"].items[A]["option_id"] == "leave"


@pytest.mark.parametrize(
    "body",
    [
        {"option_id": "apply", "digest": "\u00e9" * 64},
        {"option_id": "apply", "digest": 7},
        {"option_id": "apply"},
        {"option_id": "other"},
        {"digest": proposal.digest(WRITE)},
    ],
)
def test_a_bad_option_or_digest_is_409_not_a_failure(api, body):
    status, _ = _call(api, "/proposals/{proposal_id}/approve", body=body)
    assert status == 409 and api.invoked == []
    assert "decision" not in api.tables["proposals"].items[A]


@pytest.mark.parametrize("required", ["0", "-1", "two", "1.5"])
def test_a_required_count_that_is_not_a_positive_number_refuses(
    api, monkeypatch, required
):
    monkeypatch.setenv("APPROVALS_REQUIRED", required)
    status, body = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert status == 503 and "not configured" in body["error"]
    assert api.invoked == [] and "approved_by" not in api.tables["proposals"].items[A]
    assert _call(api, "/proposals/{proposal_id}", "GET")[0] == 503


FORWARDED = {"Authorization": "Bearer approver-token"}


@pytest.mark.parametrize("route", ["approve", "deny"])
def test_a_forwarded_decision_hands_the_invoker_the_deciders_token(
    api, monkeypatch, capsys, route
):
    monkeypatch.setenv("FORWARD_USER_TOKEN", "true")
    status, _ = _call(
        api, f"/proposals/{{proposal_id}}/{route}", body=APPROVE, headers=FORWARDED
    )
    assert status in (200, 202)
    (payload,) = api.invoked
    assert payload["user_token"] == "approver-token"
    assert "approver-token" not in capsys.readouterr().out


@pytest.mark.parametrize("route", ["approve", "deny"])
@pytest.mark.parametrize("headers", [None, {"Authorization": "Bearer "}])
def test_a_forwarded_decision_without_a_bearer_records_nothing(
    api, monkeypatch, route, headers
):
    monkeypatch.setenv("FORWARD_USER_TOKEN", "true")
    status, _ = _call(
        api, f"/proposals/{{proposal_id}}/{route}", body=APPROVE, headers=headers
    )
    assert status == 401 and api.invoked == []
    assert api.tables["proposals"].items[A] == ITEM


def test_without_forwarding_no_token_rides_with_a_decision(api, monkeypatch):
    monkeypatch.delenv("FORWARD_USER_TOKEN", raising=False)
    _call(api, "/proposals/{proposal_id}/approve", body=APPROVE, headers=FORWARDED)
    assert "user_token" not in api.invoked[0]


def test_a_hook_may_raise_the_approvals_a_proposal_needs(api, hooks_module):
    hooks_module(
        "seen = []\n"
        "def approvals_required(proposal):\n"
        "    seen.append(proposal['proposal_id'])\n"
        "    return 2\n"
    )
    assert _call(api, "/proposals/{proposal_id}", "GET")[1]["required"] == 2
    status, body = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert (status, body["status"], body["required"]) == (202, "open", 2)
    assert api.invoked == []
    status, body = _call(
        api, "/proposals/{proposal_id}/approve", body=APPROVE, sub="person-3"
    )
    assert status == 202 and body["status"] == "approved"
    import probe_hooks

    assert A in probe_hooks.seen


def test_a_hook_never_lowers_the_approvals_a_proposal_needs(
    api, monkeypatch, hooks_module
):
    monkeypatch.setenv("APPROVALS_REQUIRED", "2")
    hooks_module("def approvals_required(proposal):\n    return 1\n")
    status, body = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert (status, body["status"], body["required"]) == (202, "open", 2)


@pytest.mark.parametrize(
    "returns", ["0", "-1", "True", "1.5", "'2'", "None", "raise RuntimeError('down')"]
)
def test_a_hook_count_that_is_not_a_whole_number_refuses(api, hooks_module, returns):
    body = returns if returns.startswith("raise") else f"return {returns}"
    hooks_module(f"def approvals_required(proposal):\n    {body}\n")
    status, _ = _call(api, "/proposals/{proposal_id}/approve", body=APPROVE)
    assert status == 503 and api.invoked == []
    assert "approved_by" not in api.tables["proposals"].items[A]
    assert _call(api, "/proposals/{proposal_id}", "GET")[0] == 503


def test_answer_serves_the_routes_without_the_transport(api):
    token = {"sub": "person-2"}
    status, body = api.answer("/proposals/{proposal_id}", "GET", A, {}, token)
    assert status == 200 and body["proposal_id"] == A
    status, body = api.answer(
        "/proposals/{proposal_id}/approve", "POST", A, APPROVE, token
    )
    assert status == 202 and body["status"] == "approved"
    assert api.invoked == [{"run_id": body["run_id"], "approved_proposal_id": A}]
    assert api.answer("/nowhere", "GET", None, {}, token) == (
        404,
        {"error": "no such route"},
    )


def test_answer_turns_a_failed_store_into_a_503(api, monkeypatch):
    def down(_env):
        raise RuntimeError("down")

    monkeypatch.setattr(api, "_table", down)
    status, body = api.answer("/proposals/{proposal_id}", "GET", A, {}, {"sub": "p"})
    assert status == 503 and "down" not in body["error"]


def test_an_approvers_groups_come_from_the_group_claims(api, monkeypatch, hooks_module):
    hooks_module(
        "seen = []\n"
        "def on_approve(proposal, approver):\n"
        "    seen.append(approver['groups'])\n"
    )
    monkeypatch.setenv("GROUP_CLAIMS", "roles")
    token = {"sub": "person-2", "roles": ["probe-users", "probe-approvers"]}
    status, _ = api.answer(
        "/proposals/{proposal_id}/approve", "POST", A, APPROVE, token
    )
    import probe_hooks

    assert status == 202
    assert probe_hooks.seen == [["probe-approvers", "probe-users"]]


def test_answer_hands_a_forwarded_bearer_on_and_refuses_an_empty_one(api):
    token = {"sub": "person-2"}
    route = "/proposals/{proposal_id}/approve"
    assert api.answer(route, "POST", A, APPROVE, token, "")[0] == 401
    assert api.invoked == []
    status, _ = api.answer(route, "POST", A, APPROVE, token, "approver-token")
    assert status == 202 and api.invoked[0]["user_token"] == "approver-token"


def test_the_hook_can_refuse_a_denial(api, hooks_module):
    hooks_module(
        "seen = []\n"
        "def on_deny(proposal, decider):\n"
        "    seen.append((proposal['proposal_id'], decider['sub'], decider['groups']))\n"
        "    return 'not an approver of this pack'\n"
    )
    status, body = _call(api, "/proposals/{proposal_id}/deny")
    assert status == 409 and body["error"] == "not an approver of this pack"
    import probe_hooks

    assert probe_hooks.seen == [(A, "person-2", [USERS])]
    assert "decision" not in api.tables["proposals"].items[A] and not api.invoked


def test_a_deny_hook_that_fails_refuses(api, hooks_module):
    hooks_module("def on_deny(proposal, decider):\n    raise RuntimeError('down')\n")
    status, _ = _call(api, "/proposals/{proposal_id}/deny")
    assert status == 503
    assert "decision" not in api.tables["proposals"].items[A] and not api.invoked


def test_the_hook_can_refuse_a_view(api, hooks_module):
    hooks_module(
        "def on_view(proposal, viewer):\n"
        "    return None if viewer['sub'] == 'person-2' else 'not your pack'\n"
    )
    assert _call(api, "/proposals/{proposal_id}", "GET")[0] == 200
    status, body = _call(api, "/proposals/{proposal_id}", "GET", sub="person-3")
    assert status == 403 and body == {"error": "not your pack"}


def test_a_view_hook_that_fails_refuses(api, hooks_module):
    hooks_module("def on_view(proposal, viewer):\n    raise RuntimeError('down')\n")
    status, body = _call(api, "/proposals/{proposal_id}", "GET")
    assert status == 503 and "options" not in body


@pytest.mark.parametrize(
    "route, method, body, allowed",
    [
        ("/proposals/{proposal_id}", "GET", None, 200),
        ("/proposals/{proposal_id}/deny", "POST", None, 200),
    ],
    ids=["view", "deny"],
)
@pytest.mark.parametrize("follows", [True, False])
def test_viewing_or_denying_a_subjects_proposal_needs_may_follow(
    api, hooks_module, route, method, body, allowed, follows
):
    api.tables["proposals"].items[A] = {**ITEM, "subject": SUBJECT}
    hooks_module(
        "def place(subject):\n"
        "    return {'prefix': 'cases', 'session_id': 'x' * 40}\n"
        "def may_follow(claims, prefix, subject_id):\n"
        f"    return {follows}\n"
    )
    status, _ = _call(api, route, method, body=body)
    assert status == (allowed if follows else 403)
    if not follows:
        assert "decision" not in api.tables["proposals"].items[A]
        assert api.invoked == []


def test_a_denial_needs_a_token_that_names_a_person(api):
    status, answer = _call(api, "/proposals/{proposal_id}/deny", sub="")
    assert status == 403 and "names no person" in answer["error"]
    assert "decision" not in api.tables["proposals"].items[A]
