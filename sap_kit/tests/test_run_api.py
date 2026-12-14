# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/runs/run_api.py and runtime_session.py: POST /runs and /runs/stop."""

from __future__ import annotations

import json
import sys

import pytest

SESSION = "0b6f3c1e-2a4d-4e8f-9c71-5d2e8a9b0c13"
CONSOLE, USERS, URL = "console-client", "probe-users", "https://console.example"
SUBJECT = {"kind": "case", "id": "ap-k7m2", "label": "Invoice 5100001506"}
SUBJECT_SESSION = "probe-case-ap-k7m2-" + "0" * 15
ARN = "arn:aws:bedrock-agentcore:us-east-1:111111111111:runtime/p_dev_probe-abc"

HOOKS = """
calls = []
held = {}


def place(subject):
    if subject["kind"] != "case":
        raise ValueError("probe takes runs about cases only")
    return {
        "prefix": subject["id"].split("-")[0],
        "session_id": "probe-case-" + subject["id"] + "-" + "0" * 15,
    }


def may_follow(claims, prefix, subject_id):
    calls.append(("may_follow", claims["cognito:groups"], prefix, subject_id))
    return "denied" not in claims["cognito:groups"].split()


def claim(subject, run_id):
    calls.append(("claim", subject["id"], run_id))
    return held.get(subject["id"], "")


def release(subject, run_id):
    calls.append(("release", subject["id"], run_id))
"""


@pytest.fixture
def api(runs, monkeypatch):
    for key, value in {
        "USE_CASE": "probe",
        "CONSOLE_CLIENT_ID": CONSOLE,
        "USERS_GROUP": USERS,
        "CONSOLE_URL": URL,
        "PROJECT_NAME": "p",
        "ENVIRONMENT": "dev",
        "INVOKER_FUNCTION_NAME": "invoker",
        "RUNTIME_ARN_PARAMETER": "/p/dev/runtimes/probe/arn",
    }.items():
        monkeypatch.setenv(key, value)
    for key in (
        "RUN_HOOKS",
        "GROUP_CLAIMS",
        "CONSOLE_CLIENT_CLAIM",
        "FORWARD_USER_TOKEN",
    ):
        monkeypatch.delenv(key, raising=False)
    mod = runs("run_api")
    mod.invoked, mod.stopped = [], []
    monkeypatch.setattr(mod, "_invoke", mod.invoked.append)

    def stop(session_id):
        mod.stopped.append(session_id)
        return True

    monkeypatch.setattr(mod, "_stop_session", stop)
    return mod


def _call(api, body, resource="/runs", groups=USERS, aud=CONSOLE, raw=None):
    event = {
        "resource": resource,
        "body": raw if raw is not None else json.dumps(body),
        "requestContext": {
            "authorizer": {
                "claims": {"aud": aud, "cognito:groups": groups, "sub": "person-1"}
            }
        },
    }
    answer = api.handler(event, None)
    return answer["statusCode"], json.loads(answer["body"]), answer["headers"]


def _start(**extra):
    return {"session_id": SESSION, "prompt": "Which systems?", **extra}


def test_a_conversation_hands_its_run_to_the_invoker(api):
    status, body, headers = _call(api, _start(prompt=" Which systems? "))
    assert status == 202 and headers["Access-Control-Allow-Origin"] == URL
    (payload,) = api.invoked
    assert payload == {
        "run_id": body["run_id"],
        "session_id": f"probe-{SESSION}",
        "channel": f"/runs/{SESSION}",
        "prompt": "Which systems?",
        "person": "person-1",
        "subject": None,
    }
    assert body == {
        "run_id": payload["run_id"],
        "session_id": SESSION,
        "channel": f"/runs/{SESSION}",
    }


def test_a_conversation_claims_nothing(api):
    assert [_call(api, _start())[0] for _ in range(2)] == [202, 202]
    assert len({p["run_id"] for p in api.invoked}) == 2


@pytest.mark.parametrize("groups,aud", [("other-users", CONSOLE), (USERS, "other")])
def test_only_the_apps_users_may_start_or_stop(api, groups, aud):
    for resource in ("/runs", "/runs/stop"):
        assert _call(api, _start(), resource, groups, aud)[0] == 403
    assert api.invoked == [] and api.stopped == []


@pytest.mark.parametrize(
    "body,raw",
    [
        ({"session_id": SESSION}, None),
        (_start(prompt="   "), None),
        (_start(prompt="x" * 32_001), None),
        ({"prompt": "hi"}, None),
        (_start(session_id=SESSION.upper()), None),
        (_start(session_id=SUBJECT_SESSION), None),
        (None, "not json"),
        (None, "[1, 2]"),
    ],
)
def test_a_malformed_start_is_a_400(api, body, raw):
    assert _call(api, body, raw=raw)[0] == 400
    assert api.invoked == []


@pytest.mark.parametrize(
    "subject",
    [
        {"kind": "case", "id": "ap/k7m2"},
        {"kind": "case", "id": "x" * 51},
        {"id": "ap-k7m2"},
        {"kind": "case", "id": "ap-k7m2", "label": "x" * 201},
        "ap-k7m2",
    ],
)
def test_a_malformed_subject_is_a_400(api, hooks_module, subject):
    hooks_module(HOOKS)
    assert _call(api, _start(subject=subject))[0] == 400


def test_a_subject_run_without_hooks_is_refused(api):
    status, body, _ = _call(api, _start(subject=SUBJECT))
    assert (status, body["error"]) == (400, "probe takes no runs about a subject")


def test_a_subject_run_needs_every_hook(api, hooks_module):
    hooks_module("def may_follow(claims, prefix, subject_id):\n    return True\n")
    assert _call(api, _start(subject=SUBJECT))[0] == 400


def test_hooks_that_will_not_import_refuse_a_subject_run(api, monkeypatch):
    monkeypatch.setenv("RUN_HOOKS", "no_such_hooks_module")
    assert _call(api, _start(subject=SUBJECT))[0] == 503
    assert api.invoked == []


def test_a_subject_run_is_placed_checked_and_claimed(api, hooks_module):
    hooks_module(HOOKS)
    status, body, _ = _call(api, _start(subject=SUBJECT), groups="[a probe-users]")
    assert status == 202 and body["channel"] == "/runs/ap/ap-k7m2"
    (payload,) = api.invoked
    assert payload["session_id"] == SUBJECT_SESSION and payload["subject"] == SUBJECT
    assert sys.modules["probe_hooks"].calls == [
        ("may_follow", "a probe-users", "ap", "ap-k7m2"),
        ("claim", "ap-k7m2", body["run_id"]),
    ]


def test_a_subject_the_person_may_not_follow_is_a_403(api, hooks_module):
    hooks_module(HOOKS)
    assert _call(api, _start(subject=SUBJECT), groups="probe-users denied")[0] == 403
    assert [c[0] for c in sys.modules["probe_hooks"].calls] == ["may_follow"]


def test_a_subject_another_run_holds_is_a_409_naming_it(api, hooks_module):
    hooks_module(HOOKS + "\nheld['ap-k7m2'] = 'run-0'\n")
    status, body, _ = _call(api, _start(subject=SUBJECT))
    assert (status, body) == (409, {"error": "already_running", "run_id": "run-0"})
    assert api.invoked == []
    assert all(c[0] != "release" for c in sys.modules["probe_hooks"].calls)


def test_a_subject_the_use_case_does_not_take_is_a_400_in_its_words(api, hooks_module):
    hooks_module(HOOKS)
    status, body, _ = _call(api, _start(subject={"kind": "vendor", "id": "v-1"}))
    assert (status, body["error"]) == (400, "probe takes runs about cases only")


def test_a_failed_hand_off_releases_the_subject(api, hooks_module, monkeypatch):
    hooks_module(HOOKS)

    def down(payload):
        raise RuntimeError("throttled")

    monkeypatch.setattr(api, "_invoke", down)
    assert _call(api, _start(subject=SUBJECT))[0] == 502
    claim, release = [
        c for c in sys.modules["probe_hooks"].calls if c[0] != "may_follow"
    ]
    assert release == ("release", "ap-k7m2", claim[2])


def test_stopping_a_conversation_ends_its_runtime_session(api):
    status, body, _ = _call(api, {"session_id": SESSION}, "/runs/stop")
    assert (status, body) == (202, {"stopped": True})
    assert api.stopped == [f"probe-{SESSION}"]


def test_stopping_a_subject_run_ends_its_session_and_releases_nothing(
    api, hooks_module, monkeypatch
):
    hooks_module(HOOKS)
    import probe_hooks

    def stop(session_id):
        probe_hooks.calls.append(("stop", session_id))
        return True

    monkeypatch.setattr(api, "_stop_session", stop)
    assert _call(api, {"subject": SUBJECT}, "/runs/stop")[0] == 202
    assert probe_hooks.calls[1:] == [("stop", SUBJECT_SESSION)]


def test_stopping_a_subject_the_person_may_not_follow_is_a_403(api, hooks_module):
    hooks_module(HOOKS)
    status, _, _ = _call(
        api, {"subject": SUBJECT}, "/runs/stop", groups="probe-users denied"
    )
    assert status == 403 and api.stopped == []


def test_a_person_in_the_body_is_ignored(api):
    _call(api, _start(person="mallory", sub="mallory"))
    assert api.invoked[0]["person"] == "person-1"


@pytest.mark.parametrize(
    "where",
    [
        '{"prefix": "ap", "session_id": "short"}',
        '{"prefix": "a/b", "session_id": "s" * 40}',
        # AgentCore Memory caps a session id at 100 characters.
        '{"prefix": "ap", "session_id": "s" * 101}',
    ],
)
def test_a_bad_placement_is_a_readable_500_and_claims_nothing(api, hooks_module, where):
    hooks_module(HOOKS + f"\ndef place(subject):\n    return {where}\n")
    status, body, headers = _call(api, _start(subject=SUBJECT))
    assert (
        status == 500 and "error" in body and "Access-Control-Allow-Origin" in headers
    )
    assert api.invoked == []
    assert all(c[0] != "claim" for c in sys.modules["probe_hooks"].calls)


def test_a_claim_that_raises_is_a_readable_500(api, hooks_module):
    hooks_module(HOOKS + "\ndef claim(subject, run_id):\n    raise KeyError('tok')\n")
    status, body, headers = _call(api, _start(subject=SUBJECT))
    assert status == 500 and "tok" not in json.dumps(body)
    assert "Access-Control-Allow-Origin" in headers and api.invoked == []


def test_a_release_that_raises_after_a_failed_hand_off_is_still_a_502(
    api, hooks_module, monkeypatch
):
    hooks_module(HOOKS + "\ndef release(subject, run_id):\n    raise KeyError('x')\n")

    def down(payload):
        raise RuntimeError("throttled")

    monkeypatch.setattr(api, "_invoke", down)
    assert _call(api, _start(subject=SUBJECT))[0] == 502


def test_a_stop_needs_a_session_or_a_subject(api):
    assert _call(api, {}, "/runs/stop")[0] == 400 and api.stopped == []


def test_a_stop_asks_the_runtime_with_the_readers_bearer(runs, monkeypatch):
    session = runs("runtime_session")
    sent = []

    class _Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return b"{}"

    def urlopen(request, timeout=None):
        headers = {k.lower(): v for k, v in request.header_items()}
        sent.append((request.full_url, headers, timeout))
        return _Answer()

    monkeypatch.setattr(session.urllib.request, "urlopen", urlopen)
    assert session.stop(
        f"probe-{SESSION}", runtime_arn=ARN, region="us-east-1", token=lambda: "tok"
    )
    ((url, headers, timeout),) = sent
    assert url == (
        "https://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/"
        "arn%3Aaws%3Abedrock-agentcore%3Aus-east-1%3A111111111111%3Aruntime%2F"
        "p_dev_probe-abc/stopruntimesession?qualifier=DEFAULT"
    )
    assert headers["authorization"] == "Bearer tok"
    assert headers["x-amzn-bedrock-agentcore-runtime-session-id"] == f"probe-{SESSION}"
    assert timeout == session.TIMEOUT_SECONDS


def test_a_failed_stop_is_false_and_logs_no_credential(runs, monkeypatch, caplog):
    session = runs("runtime_session")

    def urlopen(request, timeout=None):
        raise ValueError("Invalid header value 'Bearer secret-token'")

    monkeypatch.setattr(session.urllib.request, "urlopen", urlopen)
    stopped = session.stop(
        "s" * 33, runtime_arn=ARN, region="us-east-1", token=lambda: "secret-token"
    )
    assert stopped is False
    assert "ValueError" in caplog.text and "secret-token" not in caplog.text


STOP_NAME = "/p/use-cases/probe/emergency-stop"


@pytest.fixture
def stop(api, monkeypatch, fake_ssm):
    """The parameter named, a fake SSM behind it: set `.values[STOP_NAME]` to pull it."""
    monkeypatch.setenv("EMERGENCY_STOP_PARAMETER", STOP_NAME)
    ssm = fake_ssm({STOP_NAME: json.dumps({"stands": False})})
    monkeypatch.setattr(api.emergency_stop, "_ssm", ssm)
    return ssm


def test_no_run_starts_while_the_stop_stands(api, stop):
    stop.values[STOP_NAME] = json.dumps(
        api.emergency_stop.pulled(by="console:p-1", reason="drill", now=1)
    )
    status, body, _ = _call(api, _start())
    assert status == 409 and "emergency stop stands" in body["error"]
    assert "drill" in body["error"] and api.invoked == []


def test_a_lifted_stop_lets_a_run_start(api, stop):
    stop.values[STOP_NAME] = json.dumps({"stands": False})
    assert _call(api, _start())[0] == 202


def test_a_missing_stop_parameter_stands_as_a_stop(api, stop, monkeypatch):
    monkeypatch.setenv("EMERGENCY_STOP_MISSING_STANDS", "true")
    del stop.values[STOP_NAME]
    status, body, _ = _call(api, _start())
    assert status == 409 and "missing" in body["error"] and api.invoked == []


def test_an_unreadable_stop_starts_no_run(api, stop):
    stop.broken = True
    status, body, _ = _call(api, _start())
    assert status == 409 and "could not be read" in body["error"]
    assert api.invoked == []


def test_a_use_case_without_a_stop_parameter_starts_runs(api):
    assert _call(api, _start())[0] == 202


def _entra(api, body, resource="/runs", roles=f'["{USERS}", "bo-tax"]', azp=CONSOLE):
    """A call behind a use case's Entra TOKEN authorizer: its flat context."""
    event = {
        "resource": resource,
        "body": json.dumps(body),
        "headers": {"Authorization": "Bearer person-token"},
        "requestContext": {
            "authorizer": {
                "principalId": "person-1",
                "sub": "person-1",
                "azp": azp,
                "aud": "platform-app",
                "roles": roles,
            }
        },
    }
    answer = api.handler(event, None)
    return answer["statusCode"], json.loads(answer["body"])


@pytest.fixture
def direct(api, monkeypatch):
    monkeypatch.setenv("GROUP_CLAIMS", "roles")
    monkeypatch.setenv("CONSOLE_CLIENT_CLAIM", "azp")
    return api


def test_an_entra_caller_with_the_users_role_starts_a_run(direct):
    status, _ = _entra(direct, _start())
    assert status == 202 and direct.invoked[0]["person"] == "person-1"


@pytest.mark.parametrize(
    "roles,azp",
    [('["bo-tax"]', CONSOLE), ("[]", CONSOLE), (f'["{USERS}"]', "platform-app")],
)
def test_an_entra_caller_without_the_role_or_the_apps_client_is_refused(
    direct, roles, azp
):
    for resource in ("/runs", "/runs/stop"):
        assert _entra(direct, _start(), resource, roles=roles, azp=azp)[0] == 403
    assert direct.invoked == [] and direct.stopped == []


def test_hooks_see_an_entra_callers_roles_as_their_groups(direct, hooks_module):
    hooks_module(HOOKS)
    _entra(direct, _start(subject=SUBJECT))
    (follow, *_) = sys.modules["probe_hooks"].calls
    assert follow == ("may_follow", f"bo-tax {USERS}", "ap", "ap-k7m2")


def test_the_persons_verified_token_rides_with_the_run_only_when_forwarded(
    direct, monkeypatch
):
    status, body = _entra(direct, _start())
    assert status == 202 and "user_token" not in direct.invoked[0]
    monkeypatch.setenv("FORWARD_USER_TOKEN", "true")
    status, body = _entra(direct, _start())
    assert status == 202 and direct.invoked[1]["user_token"] == "person-token"
    assert "person-token" not in json.dumps(body)


def test_forwarding_without_a_bearer_starts_no_run(direct, monkeypatch):
    monkeypatch.setenv("FORWARD_USER_TOKEN", "true")
    event = {
        "resource": "/runs",
        "body": json.dumps(_start()),
        "headers": {"authorization": "Bearer "},
        "requestContext": {
            "authorizer": {"azp": CONSOLE, "roles": f'["{USERS}"]', "sub": "p"}
        },
    }
    assert direct.handler(event, None)["statusCode"] == 401
    assert direct.invoked == []


START = """
seen = []


def start(claims, body, subject):
    seen.append((claims["cognito:groups"], body, subject))
    if body.get("intent", "ask") not in ("ask", "process"):
        raise ValueError("intent must be ask or process")
    return {"intent": body.get("intent", "ask"), "groups": claims["cognito:groups"]}
"""


def test_the_start_hook_decides_the_runs_props(api, hooks_module):
    hooks_module(START)
    body = _start(intent="process", props={"intent": "forged"})
    assert _call(api, body)[0] == 202
    (payload,) = api.invoked
    assert payload["props"] == {"intent": "process", "groups": USERS}
    (seen,) = sys.modules["probe_hooks"].seen
    assert seen == (USERS, body, None)


def test_without_a_start_hook_a_run_carries_no_props(api, hooks_module):
    _call(api, _start(props={"intent": "process"}))
    hooks_module(HOOKS)
    _call(api, _start(props={"intent": "process"}))
    assert ["props" in p for p in api.invoked] == [False, False]


def test_the_start_hook_runs_after_may_follow_and_before_the_claim(api, hooks_module):
    hooks_module(
        HOOKS + "\n\ndef start(claims, body, subject):\n"
        "    calls.append(('start', subject['id']))\n    return {}\n"
    )
    assert _call(api, _start(subject=SUBJECT))[0] == 202
    assert [c[0] for c in sys.modules["probe_hooks"].calls] == [
        "may_follow",
        "start",
        "claim",
    ]
    assert "props" not in api.invoked[0]


REFUSING = """
class Settled(Exception):
    status = 409


def start(claims, body, subject):
    kind = body["refuse"]
    if kind == "settled":
        raise Settled("This case is settled")
    if kind == "forbidden":
        raise PermissionError("Not entitled to this pack")
    if kind == "bad":
        raise ValueError("intent must be ask or process")
    if kind == "odd-status":
        error = RuntimeError("tok-secret")
        error.status = 302
        raise error
    raise RuntimeError("tok-secret")
"""


@pytest.mark.parametrize(
    "kind,status,error",
    [
        ("settled", 409, "This case is settled"),
        ("forbidden", 403, "Not entitled to this pack"),
        ("bad", 400, "intent must be ask or process"),
        ("crash", 500, "the use case's run hooks failed"),
        ("odd-status", 500, "the use case's run hooks failed"),
    ],
)
def test_a_start_hook_refuses_in_its_own_words(api, hooks_module, kind, status, error):
    hooks_module(HOOKS + REFUSING)
    answer = _call(api, _start(subject=SUBJECT, refuse=kind))
    assert answer[:2] == (status, {"error": error})
    assert api.invoked == []
    assert all(c[0] != "claim" for c in sys.modules["probe_hooks"].calls)


@pytest.mark.parametrize(
    "returned", ["['not', 'a', 'dict']", "None", "{'big': 'x' * 5000}", "{'s': {1, 2}}"]
)
def test_props_that_are_not_a_small_json_object_refuse(api, hooks_module, returned):
    hooks_module(f"def start(claims, body, subject):\n    return {returned}\n")
    assert _call(api, _start())[0] == 500 and api.invoked == []


def test_hooks_that_will_not_import_refuse_every_run(api, monkeypatch):
    monkeypatch.setenv("RUN_HOOKS", "no_such_hooks_module")
    assert _call(api, _start())[0] == 503 and api.invoked == []
