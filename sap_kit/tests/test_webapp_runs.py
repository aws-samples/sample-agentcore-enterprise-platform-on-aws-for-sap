# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit.webapp_runs: the run channel, the run routes and the invoker, synthesized."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import aws_cdk as cdk
import pytest
from aws_cdk import aws_apigateway as apigw
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_lambda as _lambda
from aws_cdk.assertions import Template

from infra_utils.use_case_context import UseCaseContext
from sap_kit import names, webapp_runs

RUNS = Path(__file__).resolve().parents[1] / "runs"
USER_POOLS = [{"AuthType": "AMAZON_COGNITO_USER_POOLS"}]
LAYER = "arn:aws:lambda:us-east-1:111111111111:layer:probe-hooks:1"


def _ctx(mode="cognito"):
    return UseCaseContext(
        project="p",
        environment="dev",
        platform=SimpleNamespace(identity=SimpleNamespace(mode=mode)),
    )


def _synth(hooks_for=None) -> list[dict]:
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    env = cdk.Environment(account="111111111111", region="us-east-1")
    stack = cdk.Stack(app, "S", env=env)
    ctx = _ctx()
    rest = apigw.RestApi(stack, "Api")
    pool = cognito.UserPool.from_user_pool_id(stack, "Pool", "us-east-1_abc")
    authorizer = apigw.CognitoUserPoolsAuthorizer(
        stack, "Auth", cognito_user_pools=[pool]
    )
    common = {
        "name": "probe",
        "console_client_id": "console-client",
        "users_group": "probe-users",
        "hooks": hooks_for(stack) if hooks_for else None,
    }
    events = webapp_runs.run_events(stack, ctx, **common)
    webapp_runs.run_routes(
        stack,
        ctx,
        events=events,
        rest=rest,
        authorizer=authorizer,
        console_url="https://console.example",
        agent="probe",
        **common,
    )
    return list(Template.from_stack(stack).to_json()["Resources"].values())


def _of(resources, kind):
    return [r["Properties"] for r in resources if r["Type"] == kind]


def _functions(resources) -> dict:
    return {f["Handler"]: f for f in _of(resources, "AWS::Lambda::Function")}


def _statements(resources) -> list[dict]:
    return [
        s
        for p in _of(resources, "AWS::IAM::Policy")
        for s in p["PolicyDocument"]["Statement"]
    ]


def test_the_channel_takes_app_sign_ins_and_publishes_over_iam():
    (api,) = _of(_synth(), "AWS::AppSync::Api")
    config = api["EventConfig"]
    assert api["Name"] == "p-dev-probe-run-events"
    providers = config["AuthProviders"]
    assert [p["AuthType"] for p in providers] == [
        "AWS_IAM",
        "AMAZON_COGNITO_USER_POOLS",
    ]
    assert providers[1]["CognitoConfig"]["AppIdClientRegex"] == "console-client"
    assert config["ConnectionAuthModes"] == USER_POOLS
    assert config["DefaultSubscribeAuthModes"] == USER_POOLS
    assert config["DefaultPublishAuthModes"] == [{"AuthType": "AWS_IAM"}]


def test_every_subscribe_runs_the_kits_check():
    resources = _synth()
    (namespace,) = _of(resources, "AWS::AppSync::ChannelNamespace")
    assert namespace["Name"] == webapp_runs.NAMESPACE == "runs"
    subscribe = namespace["HandlerConfigs"]["OnSubscribe"]
    assert subscribe["Behavior"] == "DIRECT"
    assert subscribe["Integration"]["LambdaConfig"]["InvokeType"] == "REQUEST_RESPONSE"
    check = _functions(resources)["run_subscribe.handler"]
    assert check["Environment"]["Variables"] == {
        "CONSOLE_CLIENT_ID": "console-client",
        "USERS_GROUP": "probe-users",
    }


def test_the_channel_is_published_where_the_agent_reads_it():
    published = {p["Name"] for p in _of(_synth(), "AWS::SSM::Parameter")}
    assert published == {
        f"/p/dev/use-cases/probe/{key}"
        for key in (
            "run-events-api-id",
            "run-events-http-domain",
            "run-events-realtime-domain",
        )
    }


def test_starting_and_stopping_are_posts_behind_the_apps_authorizer():
    resources = _synth()
    posts = [
        m
        for m in _of(resources, "AWS::ApiGateway::Method")
        if m["HttpMethod"] == "POST"
    ]
    assert len(posts) == 2
    assert all(m["AuthorizationType"] == "COGNITO_USER_POOLS" for m in posts)
    paths = {r["PathPart"] for r in _of(resources, "AWS::ApiGateway::Resource")}
    assert paths == {"runs", "stop"}


def test_the_invoker_runs_once_for_up_to_fifteen_minutes():
    resources = _synth()
    invoker = _functions(resources)["run_invoker.handler"]
    assert invoker["Timeout"] == webapp_runs.INVOKER_TIMEOUT_SECONDS == 900
    (config,) = _of(resources, "AWS::Lambda::EventInvokeConfig")
    assert config["MaximumRetryAttempts"] == 0
    env = invoker["Environment"]["Variables"]
    assert env["RUNTIME_ARN_PARAMETER"] == "/p/dev/runtimes/probe/arn"
    assert env["RUN_EVENTS_NAMESPACE"] == "runs" and "RUN_EVENTS_HTTP_DOMAIN" in env
    # The invoker's own budget arithmetic reads the same number.
    assert "_FUNCTION_TIMEOUT_SECONDS = 900" in (RUNS / "run_invoker.py").read_text()


def test_the_routes_hand_off_and_reach_the_runtime_as_the_reader():
    resources = _synth()
    env = _functions(resources)["run_api.handler"]["Environment"]["Variables"]
    assert env["USE_CASE"] == "probe" and env["USERS_GROUP"] == "probe-users"
    assert env["CONSOLE_URL"] == "https://console.example"
    assert "INVOKER_FUNCTION_NAME" in env
    text = json.dumps(_statements(resources))
    for action in (
        "lambda:InvokeFunction",
        "appsync:EventPublish",
        "secretsmanager:GetSecretValue",
    ):
        assert action in text
    assert ":parameter/p/dev/runtimes/probe/arn" in text
    assert ":parameter/p/dev/gateway/use-case-clients/probe/reader/client-id" in text


def test_hooks_reach_every_function_through_their_layers():
    def hooks(stack):
        layer = _lambda.LayerVersion.from_layer_version_arn(stack, "HookLayer", LAYER)
        return webapp_runs.Hooks(
            "probe_hooks", layers=[layer], environment={"REGISTRY_BUCKET": "b"}
        )

    functions = _functions(_synth(hooks))
    assert len(functions) == 3
    for function in functions.values():
        assert function["Layers"] == [LAYER]
        env = function["Environment"]["Variables"]
        assert (env["RUN_HOOKS"], env["REGISTRY_BUCKET"]) == ("probe_hooks", "b")


def test_without_hooks_no_function_names_one():
    for function in _functions(_synth()).values():
        assert "RUN_HOOKS" not in function["Environment"]["Variables"]
        assert "Layers" not in function


def test_an_event_api_name_is_cut_to_the_limit_and_checked():
    assert names.event_api_name("a" * 60, "probe") == "a" * 50
    with pytest.raises(ValueError, match="Event API"):
        names.event_api_name("p-dev", "bad.name")


def test_the_app_csp_opens_only_the_channels_domains():
    assert webapp_runs.CONNECT == (
        "https://*.appsync-api.{region}.amazonaws.com",
        "wss://*.appsync-realtime-api.{region}.amazonaws.com",
    )


def _security():
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    env = cdk.Environment(account="111111111111", region="us-east-1")
    stack = cdk.Stack(app, "S", env=env)
    ctx = _ctx()
    rest = apigw.RestApi(stack, "Api")
    pool = cognito.UserPool.from_user_pool_id(stack, "Pool", "us-east-1_abc")
    auth = apigw.CognitoUserPoolsAuthorizer(stack, "Auth", cognito_user_pools=[pool])
    common = {"name": "probe", "console_client_id": "c", "users_group": "g"}
    events = webapp_runs.run_events(stack, ctx, **common)
    webapp_runs.run_routes(
        stack,
        ctx,
        events=events,
        rest=rest,
        authorizer=auth,
        console_url="https://x",
        agent="probe",
        **common,
    )
    return Template.from_stack(stack).to_json()["Resources"]


def _fn_id(res, handler):
    return next(
        k
        for k, v in res.items()
        if v["Type"] == "AWS::Lambda::Function"
        and v["Properties"]["Handler"] == handler
    )


def _role_of(res, handler) -> str:
    return res[_fn_id(res, handler)]["Properties"]["Role"]["Fn::GetAtt"][0]


def _grants(res):
    """Every statement of every policy in the stack: (role logical ids, action list, statement)."""
    for r in res.values():
        if r["Type"] != "AWS::IAM::Policy":
            continue
        roles = {x["Ref"] for x in r["Properties"]["Roles"]}
        for s in r["Properties"]["PolicyDocument"]["Statement"]:
            actions = s["Action"] if isinstance(s["Action"], list) else [s["Action"]]
            yield roles, actions, s


def _with(res, service):
    return [
        (roles, s)
        for roles, actions, s in _grants(res)
        if any(a.startswith(service) for a in actions)
    ]


def _resources(statement) -> list:
    r = statement["Resource"]
    return r if isinstance(r, list) else [r]


def test_only_the_runs_function_may_invoke_the_invoker_and_nothing_is_public():
    res = _security()
    invoker, runs = _fn_id(res, "run_invoker.handler"), _fn_id(res, "run_api.handler")
    reaching = [
        roles
        for roles, s in _with(res, "lambda:")
        if any(invoker in json.dumps(r) or r == "*" for r in _resources(s))
    ]
    assert reaching == [{_role_of(res, "run_api.handler")}]
    assert {"AWS::Lambda::Url"}.isdisjoint(v["Type"] for v in res.values())
    for key, v in res.items():
        if v["Type"] == "AWS::Lambda::Permission":
            assert invoker not in json.dumps(v["Properties"]["FunctionName"]), key
    assert runs  # the grant above is the runs function's, found by its role


def test_secret_and_parameter_grants_are_exact_and_only_where_needed():
    res = _security()
    allowed = {_role_of(res, "run_api.handler"), _role_of(res, "run_invoker.handler")}
    secrets = _with(res, "secretsmanager:")
    assert sorted(next(iter(roles)) for roles, _ in secrets) == sorted(allowed)
    for roles, s in secrets:
        assert len(roles) == 1 and roles <= allowed
        assert not isinstance(s["Resource"], list)
        flat = json.dumps(s["Resource"])
        assert flat.count("*") == 0 and flat.count("-??????") == 1
        assert flat.count("?") == 6
    for _, s in _with(res, "ssm:"):
        assert all("*" not in json.dumps(r) for r in _resources(s))


def test_publish_is_the_invokers_alone_and_scoped_to_the_runs_channel():
    res = _security()
    ((roles, statement),) = _with(res, "appsync:")
    assert roles == {_role_of(res, "run_invoker.handler")}
    assert statement["Action"] == "appsync:EventPublish"
    (resource,) = _resources(statement)
    assert json.dumps(resource).endswith('"/channelNamespace/runs"]]}')


def test_publish_is_iam_only_with_no_key_and_no_open_mode():
    res = _security()
    assert "AWS::AppSync::ApiKey" not in {v["Type"] for v in res.values()}
    (api,) = [v["Properties"] for v in res.values() if v["Type"] == "AWS::AppSync::Api"]
    cfg = api["EventConfig"]
    assert cfg["DefaultPublishAuthModes"] == [{"AuthType": "AWS_IAM"}]
    assert {p["AuthType"] for p in cfg["AuthProviders"]} == {
        "AWS_IAM",
        "AMAZON_COGNITO_USER_POOLS",
    }
    # A namespace override would let app users publish: it may carry none, or the defaults.
    (ns,) = [
        v["Properties"]
        for v in res.values()
        if v["Type"] == "AWS::AppSync::ChannelNamespace"
    ]
    assert ns.get("PublishAuthModes", cfg["DefaultPublishAuthModes"]) == [
        {"AuthType": "AWS_IAM"}
    ]
    assert ns.get("SubscribeAuthModes", USER_POOLS) == USER_POOLS


def test_the_routes_allow_only_authorized_posts():
    res = _security()
    (authorizer,) = [
        k for k, v in res.items() if v["Type"] == "AWS::ApiGateway::Authorizer"
    ]
    resources = {
        k
        for k, v in res.items()
        if v["Type"] == "AWS::ApiGateway::Resource"
        and v["Properties"]["PathPart"] in ("runs", "stop")
    }
    methods = [
        v["Properties"]
        for v in res.values()
        if v["Type"] == "AWS::ApiGateway::Method"
        and v["Properties"]["ResourceId"].get("Ref") in resources
        and v["Properties"]["HttpMethod"] != "OPTIONS"
    ]
    assert len(methods) == 2
    for m in methods:
        assert m["HttpMethod"] == "POST"
        assert m["AuthorizationType"] == "COGNITO_USER_POOLS"
        assert m["AuthorizerId"] == {"Ref": authorizer}


_COMMON = {
    "name": "probe",
    "console_client_id": "console-client",
    "users_group": "probe-users",
}


def _direct_ctx(**identity):
    return UseCaseContext(
        project="p",
        environment="dev",
        platform=SimpleNamespace(identity=SimpleNamespace(**identity)),
    )


def _channel(ctx, **kw):
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    env = cdk.Environment(account="111111111111", region="us-east-1")
    stack = cdk.Stack(app, "S", env=env)
    webapp_runs.run_events(stack, ctx, **_COMMON, **kw)
    return Template.from_stack(stack).to_json()


def _function_env(template, handler):
    (fn,) = [
        r["Properties"]
        for r in template["Resources"].values()
        if r["Type"] == "AWS::Lambda::Function"
        and r["Properties"].get("Handler") == handler
    ]
    return fn["Environment"]["Variables"]


def test_direct_identity_subscribes_with_an_oidc_token_and_reads_roles():
    issuer = "https://login.microsoftonline.com/t/v2.0"
    t = _channel(
        _direct_ctx(mode="direct", client_id="platform-app", direct_issuer_url=issuer)
    )
    (api,) = [r for r in t["Resources"].values() if r["Type"] == "AWS::AppSync::Api"]
    cfg = api["Properties"]["EventConfig"]
    oidc = [p for p in cfg["AuthProviders"] if p["AuthType"] == "OPENID_CONNECT"]
    assert oidc[0]["OpenIDConnectConfig"]["Issuer"] == issuer
    assert oidc[0]["OpenIDConnectConfig"]["ClientId"] == "platform-app"
    assert [p["AuthType"] for p in cfg["DefaultSubscribeAuthModes"]] == [
        "OPENID_CONNECT"
    ]
    assert [p["AuthType"] for p in cfg["DefaultPublishAuthModes"]] == ["AWS_IAM"]
    assert _function_env(t, "run_subscribe.handler")["GROUP_CLAIMS"] == "roles"
    assert _function_env(t, "run_subscribe.handler")["CONSOLE_CLIENT_CLAIM"] == "azp"


def test_cognito_sets_no_group_claims():
    t = _channel(_ctx())
    env = _function_env(t, "run_subscribe.handler")
    assert "GROUP_CLAIMS" not in env and "CONSOLE_CLIENT_CLAIM" not in env


def test_a_subscribe_id_names_the_function_and_its_source():
    ids = _channel(_ctx(), subscribe_id="RunEventsAuth")["Resources"]
    assert any(
        i.startswith("RunEventsAuth") and r["Type"] == "AWS::Lambda::Function"
        for i, r in ids.items()
    )
    assert any(
        "RunEventsAuthSource" in i and r["Type"] == "AWS::AppSync::DataSource"
        for i, r in ids.items()
    )


def test_the_default_subscribe_ids_are_unchanged():
    ids = _channel(_ctx())["Resources"]
    assert any(i.startswith("RunEventsSubscribe") for i in ids)
    assert any("RunEventsSubscribeSource" in i for i in ids)


ISSUER = "https://login.microsoftonline.com/tenant-1/v2.0"
ENTRA = {
    "mode": "direct",
    "idp": "entra_id",
    "tenant_id": "tenant-1",
    "client_id": "platform-app",
    "direct_issuer_url": ISSUER,
}
SECRET_NAME = "probe/delegating"


def _routes(ctx, *, delegating=True, token_authorizer=True, **kw):
    """run_routes in a stack of its own; the template, or the error synth raises."""
    from aws_cdk import aws_secretsmanager as secretsmanager

    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    env = cdk.Environment(account="111111111111", region="us-east-1")
    stack = cdk.Stack(app, "S", env=env)
    rest = apigw.RestApi(stack, "Api")
    if token_authorizer:
        fn = _lambda.Function(
            stack,
            "AuthFn",
            runtime=_lambda.Runtime.PYTHON_3_13,
            handler="index.handler",
            code=_lambda.Code.from_inline("def handler(e, c): pass"),
        )
        authorizer = apigw.TokenAuthorizer(stack, "Auth", handler=fn)
    else:
        pool = cognito.UserPool.from_user_pool_id(stack, "Pool", "us-east-1_abc")
        authorizer = apigw.CognitoUserPoolsAuthorizer(
            stack, "Auth", cognito_user_pools=[pool]
        )
    if delegating:
        kw["delegating"] = webapp_runs.Delegating(
            client_id="delegating-app",
            secret=secretsmanager.Secret.from_secret_name_v2(stack, "D", SECRET_NAME),
            scope="delegating-app/.default",
            **({} if delegating is True else delegating),
        )
    events = webapp_runs.run_events(stack, ctx, **_COMMON)
    webapp_runs.run_routes(
        stack,
        ctx,
        events=events,
        rest=rest,
        authorizer=authorizer,
        console_url="https://console.example",
        agent="probe",
        **_COMMON,
        **kw,
    )
    return Template.from_stack(stack).to_json()["Resources"]


def test_direct_identity_puts_the_routes_behind_the_use_cases_token_authorizer():
    res = _routes(_direct_ctx(**ENTRA))
    posts = [
        v["Properties"]
        for v in res.values()
        if v["Type"] == "AWS::ApiGateway::Method"
        and v["Properties"]["HttpMethod"] == "POST"
    ]
    assert len(posts) == 2 and {m["AuthorizationType"] for m in posts} == {"CUSTOM"}
    env = _functions(list(res.values()))["run_api.handler"]["Environment"]["Variables"]
    assert env["GROUP_CLAIMS"] == "roles" and "FORWARD_USER_TOKEN" not in env
    assert env["CONSOLE_CLIENT_CLAIM"] == "azp"


def test_the_run_functions_reach_the_runtime_as_the_delegating_client_alone():
    res = _routes(_direct_ctx(**ENTRA))
    functions = _functions(list(res.values()))
    for handler in ("run_api.handler", "run_invoker.handler"):
        env = functions[handler]["Environment"]["Variables"]
        assert env["DELEGATING_CLIENT_ID"] == "delegating-app"
        assert env["DELEGATING_SCOPE"] == "delegating-app/.default"
        assert env["DELEGATING_TOKEN_URL"] == (
            "https://login.microsoftonline.com/tenant-1/oauth2/v2.0/token"
        )
        assert "DELEGATING_SECRET_ARN" in env
    allowed = {_role_of(res, "run_api.handler"), _role_of(res, "run_invoker.handler")}
    secrets = _with(res, "secretsmanager:")
    assert {next(iter(roles)) for roles, _ in secrets} == allowed
    assert all(SECRET_NAME in json.dumps(s["Resource"]) for _, s in secrets)
    # The reader's secret and settings are no longer theirs to read.
    assert "use-case-clients/probe/reader" not in json.dumps(
        [s for _, _, s in _grants(res)]
    )


def test_forwarding_tells_the_runs_function_to_send_the_persons_token():
    res = _routes(_direct_ctx(**ENTRA), forward_user_token=True)
    functions = _functions(list(res.values()))
    # The invoker too: a resume without the decider's token runs nothing.
    for handler in ("run_api.handler", "run_invoker.handler"):
        env = functions[handler]["Environment"]["Variables"]
        assert env["FORWARD_USER_TOKEN"] == "true"


def test_a_brokered_delegating_client_gets_its_token_from_the_pools_domain():
    res = _routes(_ctx(), token_authorizer=False)
    functions = _functions(list(res.values()))
    url = functions["run_invoker.handler"]["Environment"]["Variables"][
        "DELEGATING_TOKEN_URL"
    ]
    assert "/oauth2/token" in json.dumps(url) and "authdomainurl" in json.dumps(url)
    assert "use-case-clients/probe/reader" not in json.dumps(
        [s for _, _, s in _grants(res)]
    )


@pytest.mark.parametrize(
    "ctx,kw,match",
    [
        (_direct_ctx(**ENTRA), {"delegating": False}, "delegating client"),
        (
            _ctx(),
            {"forward_user_token": True, "token_authorizer": False},
            "direct identity",
        ),
        (
            _direct_ctx(**ENTRA),
            {"forward_user_token": True, "delegating": False},
            "delegating client",
        ),
        (_direct_ctx(**{**ENTRA, "idp": "okta"}), {}, "token_url"),
        (
            _direct_ctx(**{**ENTRA, "client_id": "console-client"}),
            {},
            "platform app",
        ),
    ],
)
def test_a_direct_or_forwarding_setup_that_cannot_hold_stops_at_synth(ctx, kw, match):
    with pytest.raises(ValueError, match=match):
        _routes(ctx, **kw)


def test_a_direct_identity_token_url_may_be_given():
    ctx = _direct_ctx(**{**ENTRA, "idp": "okta"})
    res = _routes(ctx, delegating={"token_url": "https://idp.example/token"})
    env = _functions(list(res.values()))["run_api.handler"]["Environment"]["Variables"]
    assert env["DELEGATING_TOKEN_URL"] == "https://idp.example/token"
