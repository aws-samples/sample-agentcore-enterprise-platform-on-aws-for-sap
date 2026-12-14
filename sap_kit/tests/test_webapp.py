# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit.webapp on its own, for a use case other than the one that first used it."""

import json
from types import SimpleNamespace

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template

from infra_utils.use_case_context import UseCaseContext
from sap_kit import webapp


def _ctx(mode: str = "cognito") -> UseCaseContext:
    return UseCaseContext(
        project="p",
        environment="dev",
        platform=SimpleNamespace(identity=SimpleNamespace(mode=mode)),
    )


def test_the_csp_names_only_what_the_use_case_adds():
    plain = webapp.csp("eu-west-1", "https://auth.example")
    assert "appsync" not in plain and "script-src 'self';" in plain
    extra = webapp.csp("eu-west-1", "https://auth.example", ["wss://*.x.{region}.y"])
    assert "connect-src" in extra and "wss://*.x.eu-west-1.y" in extra


def test_sign_in_asks_for_the_api_scope_only_in_direct_mode():
    base = {"issuer_url": "https://i", "client_id": "c", "url": "https://u"}
    assert webapp.sign_in(**base)["scope"] == "openid email profile"
    assert "apiToken" not in webapp.sign_in(**base)
    direct = webapp.sign_in(**base, api_scope="api://app/s")
    assert direct["scope"].endswith("offline_access api://app/s")
    assert direct["apiToken"] == "access"


def test_an_app_stack_publishes_under_its_own_use_case(tmp_path):
    (tmp_path / "web").mkdir()
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    stack = webapp.ConsoleStack(
        app, "C", ctx=_ctx(), name="hello", root=tmp_path, frontend="web"
    )
    t = Template.from_stack(stack).to_json()
    params = {
        r["Properties"]["Name"]
        for r in t["Resources"].values()
        if r["Type"] == "AWS::SSM::Parameter"
    }
    assert params == {
        f"/p/dev/use-cases/hello/{k}"
        for k in ("console-url", "console-bucket", "console-distribution-id")
    }
    (policy,) = [
        r["Properties"]
        for r in t["Resources"].values()
        if r["Type"] == "AWS::CloudFront::ResponseHeadersPolicy"
    ]
    config = policy["ResponseHeadersPolicyConfig"]
    assert config["Comment"] == "hello console: CSP and security headers"


def test_the_api_admits_only_the_apps_own_users(monkeypatch):
    from sap_kit import webapp_api

    monkeypatch.setenv("CONSOLE_CLIENT_ID", "console-client")
    monkeypatch.setenv("USERS_GROUP", "demo-users")

    def ok(aud: str, groups: str) -> bool:
        return webapp_api.admitted({"aud": aud, "cognito:groups": groups})

    # Another client of the shared pool, or a user outside the group, is refused.
    assert not ok("another-client", "demo-users")
    assert not ok("console-client", "other-users")
    assert not ok("console-client", "[demo-users-admins]")
    assert not ok("console-client", "")
    assert not webapp_api.admitted({})
    assert ok("console-client", "[a demo-users]") and ok(
        "console-client", "a,demo-users"
    )
    event = {"requestContext": {"authorizer": {"claims": {"aud": "x"}}}}
    assert webapp_api.claims(event) == {"aud": "x"} and webapp_api.claims({}) == {}


def test_an_app_in_an_opt_in_region_stops_at_synth(tmp_path):
    # CloudFront's legacy logging cannot deliver to a bucket there: the deploy fails.
    import dataclasses

    import pytest

    (tmp_path / "web").mkdir()
    ctx = dataclasses.replace(_ctx(), region="eu-south-2")
    with pytest.raises(ValueError, match="opt-in Region"):
        webapp.ConsoleStack(
            cdk.App(), "C", ctx=ctx, name="hello", root=tmp_path, frontend="web"
        )


def _spa(root, spec=None):
    web = root / "use-cases" / "hello" / "frontend"
    web.mkdir(parents=True)
    deps = {"react": "^19"} | ({webapp.KIT_PACKAGE: spec} if spec else {})
    (web / "package.json").write_text(json.dumps({"dependencies": deps}))
    return web.parent


def test_an_app_on_the_kit_mounts_it_where_its_file_spec_points(tmp_path):
    uc = _spa(tmp_path, "file:../../../sap_kit/app-kit")
    host, container = webapp.kit_mount(uc, "frontend")
    assert host == (tmp_path / "sap_kit" / "app-kit").resolve()
    # /asset-input/frontend/../../../ climbs past the filesystem root, so the kit lands at /.
    assert container == "/sap_kit/app-kit"


def test_an_app_without_the_kit_mounts_nothing(tmp_path):
    assert webapp.kit_mount(_spa(tmp_path), "frontend") is None
    assert webapp.kit_mount(tmp_path, "missing") is None


def test_a_kit_given_by_version_is_not_mounted(tmp_path):
    assert webapp.kit_mount(_spa(tmp_path, "^0.1.0"), "frontend") is None


def test_the_api_admits_an_access_token_by_its_client_id(monkeypatch):
    from sap_kit import webapp_api

    monkeypatch.setenv("CONSOLE_CLIENT_ID", "console-client")
    monkeypatch.setenv("USERS_GROUP", "demo-users")
    assert webapp_api.admitted(
        {"client_id": "console-client", "cognito:groups": "demo-users"}
    )
    assert not webapp_api.admitted(
        {"client_id": "another-client", "cognito:groups": "demo-users"}
    )


def test_hooks_are_the_module_run_hooks_names(monkeypatch, tmp_path):
    from sap_kit import webapp_api

    monkeypatch.delenv("RUN_HOOKS", raising=False)
    assert webapp_api.hooks() is None
    (tmp_path / "probe_named_hooks.py").write_text("NAMED = True\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("RUN_HOOKS", "probe_named_hooks")
    assert webapp_api.hooks().NAMED is True
    monkeypatch.setenv("RUN_HOOKS", "no_such_hooks_module")
    with pytest.raises(ModuleNotFoundError):
        webapp_api.hooks()


def _starter(tmp_path, delegating=False, **kw):
    (tmp_path / "frontend").mkdir()
    (tmp_path / "api").mkdir()
    (tmp_path / "api" / "index.py").write_text(
        "def handler(event, context):\n    return {}\n"
    )
    identity = SimpleNamespace(mode="cognito", idp="cognito", group_claim=None)
    ctx = UseCaseContext(
        project="p",
        environment="dev",
        platform=SimpleNamespace(identity=identity),
        cdk_env=cdk.Environment(account="111111111111", region="us-east-1"),
    )
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    stack = cdk.Stack(app, "p-dev-uc-hello", env=ctx.cdk_env)
    if delegating:
        from aws_cdk import aws_secretsmanager as secretsmanager

        from sap_kit.webapp_runs import Delegating

        kw["delegating"] = Delegating(
            client_id="delegating-client",
            secret=secretsmanager.Secret.from_secret_name_v2(
                stack, "Delegating", "hello/delegating"
            ),
            scope="uc-hello/runtime",
        )
    made = webapp.starter_console(
        app, stack, ctx, name="hello", root=tmp_path, routes=["systems"], **kw
    )
    main = list(Template.from_stack(stack).to_json()["Resources"].values())
    web = list(Template.from_stack(made.web).to_json()["Resources"].values())
    return made, main, web


def _allowed_methods(resources) -> set[str]:
    header = "method.response.header.Access-Control-Allow-Methods"
    return {
        r["Properties"]["Integration"]["IntegrationResponses"][0]["ResponseParameters"][
            header
        ]
        for r in resources
        if r["Type"] == "AWS::ApiGateway::Method"
        and r["Properties"]["HttpMethod"] == "OPTIONS"
    }


def _csp(web) -> str:
    (policy,) = [
        r["Properties"]
        for r in web
        if r["Type"] == "AWS::CloudFront::ResponseHeadersPolicy"
    ]
    security = policy["ResponseHeadersPolicyConfig"]["SecurityHeadersConfig"]
    # A Fn::Join: the sign-in domain is an SSM token.
    return json.dumps(security["ContentSecurityPolicy"]["ContentSecurityPolicy"])


def test_a_starter_app_without_an_agent_has_no_chat(tmp_path):
    made, main, web = _starter(tmp_path)
    assert made.runs is None
    assert "appsync" not in _csp(web)
    methods = _allowed_methods(main)
    assert methods and all("POST" not in m for m in methods)
    assert not [r for r in main if r["Type"] == "AWS::AppSync::Api"]


def test_a_starter_app_with_an_agent_gets_the_chats_backend(tmp_path):
    made, main, web = _starter(tmp_path, agent="hello")
    assert made.runs is not None
    assert "wss://*.appsync-realtime-api.us-east-1.amazonaws.com" in _csp(web)
    assert all("POST" in m for m in _allowed_methods(main))
    (config,) = [r for r in main if r["Type"] == "Custom::CDKBucketDeployment"]
    # aws-exports.json names the channel's two domains, from the API's attributes.
    assert "Dns.Http" in json.dumps(config) and "Dns.Realtime" in json.dumps(config)


def test_a_starter_app_can_reach_its_agent_as_a_delegating_client(tmp_path):
    # So the runtime need not believe the reader's delegated-identity header.
    _, main, _ = _starter(tmp_path, agent="hello", delegating=True)
    functions = [r for r in main if r["Type"] == "AWS::Lambda::Function"]
    runs = [
        f["Properties"]["Environment"]["Variables"]
        for f in functions
        if f["Properties"].get("Handler") in ("run_api.handler", "run_invoker.handler")
    ]
    assert len(runs) == 2
    assert all(env["DELEGATING_CLIENT_ID"] == "delegating-client" for env in runs)
    policies = json.dumps(
        [r for r in main if r["Type"] == "AWS::IAM::Policy" and "Run" in json.dumps(r)]
    )
    assert "hello/delegating" in policies


def test_a_delegating_client_needs_an_agent(tmp_path):
    with pytest.raises(ValueError, match="delegating"):
        _starter(tmp_path, delegating=True)


def test_the_starter_app_returns_its_authorizer_and_publishes_extra_config(
    tmp_path, monkeypatch
):
    published = []
    monkeypatch.setattr(
        webapp, "publish_config", lambda *a, config, **kw: published.append(config)
    )
    made, _, _ = _starter(tmp_path, agent="hello", config={"approvals": True})
    assert made.authorizer is not None
    ((config),) = published
    assert config["approvals"] is True and "apiUrl" in config


def test_extra_config_may_not_replace_a_kit_key(tmp_path):
    with pytest.raises(ValueError, match="apiUrl"):
        _starter(tmp_path, agent="hello", config={"apiUrl": "https://elsewhere"})


def test_a_lambda_authorizers_flat_context_is_the_claims(monkeypatch):
    from sap_kit import webapp_api

    # A TOKEN authorizer's context: strings, its list claim as JSON.
    context = {"azp": "console-client", "roles": '["a", "demo-users"]', "sub": "s"}
    event = {"requestContext": {"authorizer": {**context, "principalId": "s"}}}
    assert webapp_api.claims(event)["azp"] == "console-client"
    monkeypatch.setenv("CONSOLE_CLIENT_ID", "console-client")
    monkeypatch.setenv("USERS_GROUP", "demo-users")
    monkeypatch.setenv("GROUP_CLAIMS", "roles")
    assert webapp_api.admitted(webapp_api.claims(event))
    assert not webapp_api.admitted({**context, "roles": '["a"]'})
    assert not webapp_api.admitted({**context, "azp": "other"})
    # Cognito's groups never count where GROUP_CLAIMS names roles.
    assert not webapp_api.admitted(
        {"azp": "console-client", "cognito:groups": "demo-users"}
    )


def test_under_direct_identity_only_azp_names_the_app(monkeypatch):
    from sap_kit import webapp_api

    monkeypatch.setenv("CONSOLE_CLIENT_ID", "console-app")
    monkeypatch.setenv("USERS_GROUP", "demo-users")
    monkeypatch.setenv("GROUP_CLAIMS", "roles")
    roles = '["demo-users"]'
    # A token issued to another app for this app's client as its audience.
    other = {"aud": "console-app", "azp": "other-app", "roles": roles}
    # Brokered: the web app's id token names it in aud.
    assert webapp_api.admitted(other)
    monkeypatch.setenv("CONSOLE_CLIENT_CLAIM", "azp")
    assert not webapp_api.admitted(other)
    assert not webapp_api.admitted({"client_id": "console-app", "roles": roles})
    assert webapp_api.admitted(
        {"aud": "platform-app", "azp": "console-app", "roles": roles}
    )


@pytest.mark.parametrize(
    "value,expected",
    [
        ('["a", "b c"]', {"a", "b c"}),
        ("[a b]", {"a", "b"}),
        ('["a"', {'"a"'}),
        ("[1, 2]", {"1", "2"}),
        ('{"a": 1}', {'{"a":', "1}"}),
    ],
)
def test_groups_reads_a_json_array_and_cognitos_forms(value, expected):
    from sap_kit import webapp_api

    assert webapp_api.groups(value) == expected
