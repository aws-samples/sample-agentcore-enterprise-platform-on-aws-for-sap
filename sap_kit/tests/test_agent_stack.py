# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit.agent_stack.sap_agent: the wiring every SAP agent repeats, synthesized."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template

from infra_utils.use_case_context import UseCaseContext
from sap_kit import names
from sap_kit.agent import identity
from sap_kit.agent_stack import DELEGATED_IDENTITY_HEADER, sap_agent

KIT = Path(__file__).resolve().parents[1]
ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_abc"
TOOLS = ["sap-s4___find_sap_services", "sap-s4___odata_read"]
READER = "{{resolve:ssm:/p/dev/gateway/use-case-clients/probe/reader/client-id}}"


def _ctx(*, mode="cognito", cloudtrail=False, issuer=ISSUER, client_id="", **kw):
    platform = SimpleNamespace(
        identity=SimpleNamespace(mode=mode, client_id=client_id),
        security=SimpleNamespace(cloudtrail_alerting=cloudtrail),
    )
    return UseCaseContext(
        project="p",
        environment="dev",
        platform=platform,
        cognito_issuer_url=issuer,
        cdk_env=cdk.Environment(account="111111111111", region="us-east-1"),
        **kw,
    )


def _synth(tmp_path, ctx=None, *, name="probe", tools=TOOLS, **kw):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "Dockerfile").write_text("FROM scratch\n")
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    rt = sap_agent(
        app, ctx or _ctx(), name=name, source_dir=tmp_path, tools=tools, **kw
    )
    template = Template.from_stack(rt).to_json()
    _synth.template = template
    resources = list(template["Resources"].values())
    (runtime,) = [
        r["Properties"]
        for r in resources
        if r["Type"] == "AWS::BedrockAgentCore::Runtime"
    ]
    statements = [
        s
        for r in resources
        if r["Type"] == "AWS::IAM::Policy"
        for s in r["Properties"]["PolicyDocument"]["Statement"]
    ]
    defaults = {p.get("Default") for p in (template.get("Parameters") or {}).values()}
    return rt, runtime, resources, statements, defaults


def _sid(statements, sid):
    return [s for s in statements if s.get("Sid") == sid]


def test_the_agent_is_its_own_stack(tmp_path):
    rt, *_ = _synth(tmp_path)
    assert rt.stack_name == "p-dev-uc-probe-agent"


def test_only_the_reader_may_call_it_and_name_a_person(tmp_path):
    _, runtime, *_ = _synth(tmp_path)
    jwt = runtime["AuthorizerConfiguration"]["CustomJWTAuthorizer"]
    assert jwt["AllowedClients"] == [READER]
    allowlist = runtime["RequestHeaderConfiguration"]["RequestHeaderAllowlist"]
    assert allowlist == ["Authorization", DELEGATED_IDENTITY_HEADER]
    env = runtime["EnvironmentVariables"]
    assert env["RUNTIME_DELEGATING_CLIENTS"] == READER
    assert (
        env["RUNTIME_JWT_DISCOVERY_URL"] == f"{ISSUER}/.well-known/openid-configuration"
    )


def test_the_header_is_the_one_the_agent_and_the_invoker_name():
    assert DELEGATED_IDENTITY_HEADER == identity._TRUSTED_IDENTITY_HEADER
    invoker = (KIT / "runs" / "runtime_session.py").read_text()
    assert f'DELEGATED_IDENTITY_HEADER = "{DELEGATED_IDENTITY_HEADER}"' in invoker


def test_it_reaches_the_gateway_as_its_client_with_the_tools_it_names(tmp_path):
    _, runtime, resources, _, defaults = _synth(tmp_path)
    env = runtime["EnvironmentVariables"]
    assert env["GATEWAY_URL"] == "{{resolve:ssm:/p/dev/gateway/url}}"
    assert env["GATEWAY_CREDENTIAL_PROVIDER_NAME"] == "p-dev-probe-agent"
    assert env["GATEWAY_SCOPES"] == "uc-probe/read"
    assert env["AGENT_TOOLS"] == ",".join(TOOLS)
    (provider,) = [
        r["Properties"]
        for r in resources
        if r["Type"] == "AWS::BedrockAgentCore::OAuth2CredentialProvider"
    ]
    assert provider["Name"] == "p-dev-probe-agent"
    assert "/p/dev/gateway/use-case-clients/probe/reader/client-secret-name" in defaults


def test_a_writer_agent_names_the_writers_client_and_scopes(tmp_path):
    _, runtime, _, _, defaults = _synth(
        tmp_path, client="writer", scopes=("read", "write")
    )
    assert (
        runtime["EnvironmentVariables"]["GATEWAY_SCOPES"]
        == "uc-probe/read uc-probe/write"
    )
    assert "/p/dev/gateway/use-case-clients/probe/writer/client-id" in defaults


def test_memory_is_the_platforms_under_the_use_cases_actors(tmp_path):
    _, runtime, _, statements, _ = _synth(tmp_path)
    env = runtime["EnvironmentVariables"]
    assert env["MEMORY_ID"] == "{{resolve:ssm:/p/dev/memory/memory-id}}"
    assert env["MEMORY_ACTOR_PREFIX"] == "uc-probe:"
    assert _sid(statements, "MemoryKey") == []


def test_an_encrypted_memory_gets_its_key_through_agentcore_only(tmp_path):
    _, _, _, statements, defaults = _synth(tmp_path, _ctx(cloudtrail=True))
    (key,) = _sid(statements, "MemoryKey")
    assert key["Condition"] == {
        "StringEquals": {"kms:ViaService": "bedrock-agentcore.us-east-1.amazonaws.com"}
    }
    assert "/p/dev/security/kms-key-arn" in defaults


def test_it_publishes_its_runs_on_the_use_cases_channel(tmp_path):
    _, runtime, _, statements, defaults = _synth(tmp_path)
    env = runtime["EnvironmentVariables"]
    assert env["RUN_EVENTS_HTTP_DOMAIN"] == (
        "{{resolve:ssm:/p/dev/use-cases/probe/run-events-http-domain}}"
    )
    assert env["RUN_EVENTS_NAMESPACE"] == "runs"
    (publish,) = _sid(statements, "RunEventsPublish")
    assert publish["Action"] == "appsync:EventPublish"
    assert "/channelNamespace/runs" in json.dumps(publish["Resource"])
    assert "/p/dev/use-cases/probe/run-events-api-id" in defaults
    (metrics,) = _sid(statements, "OwnMetrics")
    assert metrics["Condition"] == {
        "StringEquals": {"cloudwatch:namespace": "p-dev/probe"}
    }
    assert env["METRICS_NAMESPACE"] == "p-dev/probe"


def test_an_agent_without_a_channel_publishes_nowhere(tmp_path):
    _, runtime, _, statements, _ = _synth(tmp_path, run_events=False)
    assert "RUN_EVENTS_HTTP_DOMAIN" not in runtime["EnvironmentVariables"]
    assert _sid(statements, "RunEventsPublish") == []


def test_the_model_is_the_platforms_or_sonnet_in_this_geography(tmp_path):
    _, runtime, *_ = _synth(tmp_path)
    assert (
        runtime["EnvironmentVariables"]["MODEL_ID"] == "us.anthropic.claude-sonnet-5-5"
    )
    ctx = _ctx(model_id="us.anthropic.claude-haiku-5-5")
    haiku = {"MODEL_ID_HAIKU": "us.anthropic.claude-haiku-5-5"}
    _, runtime, *_ = _synth(tmp_path / "set", ctx, models=haiku)
    env = runtime["EnvironmentVariables"]
    assert env["MODEL_ID"] == "us.anthropic.claude-haiku-5-5"
    assert env["MODEL_ID_HAIKU"] == "us.anthropic.claude-haiku-5-5"


def test_a_model_outside_the_allowlist_stops_the_synth(tmp_path):
    allowed = ("us.anthropic.claude-sonnet-5-5",)
    ctx = _ctx(model_id=allowed[0], allowed_models=allowed)
    with pytest.raises(ValueError, match="allowed_models"):
        _synth(tmp_path, ctx, models={"MODEL_ID_OPUS": "us.anthropic.claude-opus-5-5"})


def test_the_use_cases_own_environment_comes_last(tmp_path):
    _, runtime, *_ = _synth(tmp_path, env={"OWN": "1"})
    assert runtime["EnvironmentVariables"]["OWN"] == "1"


@pytest.mark.parametrize(
    "ctx,kw,error,match",
    [
        (_ctx(issuer=""), {}, ValueError, "issuer"),
        # p_dev_ plus 43 characters is 49, one over the runtime name's 48.
        (
            _ctx(),
            {"name": "a-very-long-use-case-name-for-a-runtime-xyz"},
            ValueError,
            "Agent runtime",
        ),
    ],
    ids=["no-issuer", "name-too-long"],
)
def test_what_stops_the_synth(tmp_path, ctx, kw, error, match):
    with pytest.raises(error, match=match):
        _synth(tmp_path, ctx, **kw)


def test_inference_profiles_follow_the_regions_geography():
    base = "anthropic.claude-sonnet-5-5"
    assert names.inference_profile(base, "us-west-2") == f"us.{base}"
    assert names.inference_profile(base, "eu-west-1") == f"eu.{base}"
    assert names.inference_profile(base, "ap-northeast-1") == f"global.{base}"


def test_a_component_too_long_for_its_runtime_name_stops_the_synth():
    assert names.runtime_component("p", "dev", "probe") == "probe"
    with pytest.raises(ValueError, match="Agent runtime"):
        names.runtime_component(
            "agentcore-workshop", "foxtrot", "a-very-long-use-case-name"
        )
    assert names.credential_provider_name("p-dev", "probe") == "p-dev-probe-agent"


def test_the_role_holds_memory_to_the_use_cases_actors(tmp_path):
    _, _, _, statements, _ = _synth(tmp_path)
    (events,) = _sid(statements, "AgentCoreMemoryEvents")
    assert events["Condition"] == {
        "StringLike": {"bedrock-agentcore:actorId": "uc-probe:*"}
    }


def _actions(statement):
    action = statement["Action"]
    return [action] if isinstance(action, str) else list(action)


def _role_policy_statements(template, runtime):
    """The statements of the policy attached to the runtime's own role."""
    role = runtime["RoleArn"]["Fn::GetAtt"][0]
    return [
        s
        for r in template["Resources"].values()
        if r["Type"] == "AWS::IAM::Policy" and {"Ref": role} in r["Properties"]["Roles"]
        for s in r["Properties"]["PolicyDocument"]["Statement"]
    ]


def _param(template, default):
    (logical,) = [
        k for k, v in template["Parameters"].items() if v.get("Default") == default
    ]
    return logical


def test_publishing_is_the_runs_namespace_of_this_api_alone(tmp_path):
    _, runtime, resources, _, _ = _synth(tmp_path)
    template = _synth.template
    reaching = [
        s
        for r in resources
        if r["Type"] == "AWS::IAM::Policy"
        for s in r["Properties"]["PolicyDocument"]["Statement"]
        if any(
            a.startswith("appsync:") or a == "*" or a.endswith(":*")
            for a in _actions(s)
        )
    ]
    (publish,) = reaching
    assert publish["Sid"] == "RunEventsPublish"
    assert _actions(publish) == ["appsync:EventPublish"]
    api_id = {"Ref": _param(template, "/p/dev/use-cases/probe/run-events-api-id")}
    parts = publish["Resource"]["Fn::Join"][1]
    assert parts[parts.index(api_id) + 1] == "/channelNamespace/runs"
    assert publish in _role_policy_statements(template, runtime)


def test_the_grants_are_the_runtime_roles_own(tmp_path):
    _, runtime, *_ = _synth(tmp_path, _ctx(cloudtrail=True))
    template = _synth.template
    own = _role_policy_statements(template, runtime)
    sids = {s.get("Sid") for s in own}
    assert {"OwnMetrics", "RunEventsPublish", "MemoryKey"} <= sids
    (key,) = [s for s in own if s.get("Sid") == "MemoryKey"]
    assert key["Resource"] == {"Ref": _param(template, "/p/dev/security/kms-key-arn")}


@pytest.mark.parametrize(
    "key",
    [
        "MODEL_ID",
        "MODEL_ID_OPUS",
        "MEMORY_ACTOR_PREFIX",
        "RUNTIME_DELEGATING_ONLY",
        "GATEWAY_URL",
        "RUN_EVENTS_NAMESPACE",
    ],
)
def test_env_cannot_override_what_the_kit_owns(tmp_path, key):
    with pytest.raises(ValueError, match=key):
        _synth(tmp_path, env={key: "x"})


def test_a_stack_id_keeps_an_existing_stacks_name(tmp_path):
    rt, *_ = _synth(tmp_path, stack_id="p-dev-uc-probe-runtime")
    assert rt.stack_name == "p-dev-uc-probe-runtime"


def test_an_agent_without_tools_names_none(tmp_path):
    _, runtime, *_ = _synth(tmp_path, tools=())
    assert "AGENT_TOOLS" not in runtime["EnvironmentVariables"]


def test_direct_identity_pins_the_callers_audience(tmp_path):
    ctx = _ctx(mode="direct", client_id="platform-app")
    _, runtime, *_ = _synth(tmp_path, ctx, callers=["delegating-app"])
    jwt = runtime["AuthorizerConfiguration"]["CustomJWTAuthorizer"]
    assert jwt["AllowedAudience"] == ["delegating-app"]
    assert not jwt.get("AllowedClients")
    env = runtime["EnvironmentVariables"]
    assert env["RUNTIME_DELEGATING_CLIENTS"] == "delegating-app"
    assert env["RUNTIME_DELEGATING_ONLY"] == "true"
    assert env["GATEWAY_SCOPES"] == "platform-app/.default"


def test_direct_identity_needs_its_callers(tmp_path):
    with pytest.raises(ValueError, match="callers="):
        _synth(tmp_path, _ctx(mode="direct", client_id="platform-app"))


def test_brokered_sets_no_delegating_only(tmp_path):
    _, runtime, *_ = _synth(tmp_path)
    assert "RUNTIME_DELEGATING_ONLY" not in runtime["EnvironmentVariables"]


def _agent(tmp_path, **kw):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "Dockerfile").write_text("FROM scratch\n")
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    return sap_agent(app, _ctx(), name="probe", source_dir=tmp_path, tools=TOOLS, **kw)


def test_the_channel_can_live_in_the_agents_own_stack(tmp_path):
    from sap_kit.agent_stack import agent_channel

    rt = _agent(tmp_path, run_events=False)
    agent_channel(
        rt, _ctx(), name="probe", console_client_id="console", users_group="probe-users"
    )
    t = Template.from_stack(rt).to_json()
    types = [r["Type"] for r in t["Resources"].values()]
    assert "AWS::AppSync::Api" in types and "AWS::AppSync::ChannelNamespace" in types
    (runtime,) = [
        r["Properties"]
        for r in t["Resources"].values()
        if r["Type"] == "AWS::BedrockAgentCore::Runtime"
    ]
    env = runtime["EnvironmentVariables"]
    assert env["RUN_EVENTS_NAMESPACE"] == "runs"
    assert "Fn::GetAtt" in json.dumps(env["RUN_EVENTS_HTTP_DOMAIN"])
    publish = [
        s
        for r in t["Resources"].values()
        if r["Type"] == "AWS::IAM::Policy"
        for s in r["Properties"]["PolicyDocument"]["Statement"]
        if s["Action"] == "appsync:EventPublish"
    ]
    assert len(publish) == 1
    assert "channelNamespace/runs" in json.dumps(publish[0]["Resource"])
    assert "*" not in json.dumps(publish[0]["Resource"])


def test_agent_channel_refuses_an_agent_that_reads_the_main_stacks_channel(tmp_path):
    from sap_kit.agent_stack import agent_channel

    rt = _agent(tmp_path)
    with pytest.raises(ValueError, match="run_events=False"):
        agent_channel(rt, _ctx(), name="probe", console_client_id="c", users_group="g")
