# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/approvals.py: the approvals part's tables, routes, grants, settings and guard."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template
from sap_layer import access

from infra_utils.platform_config import PlatformConfig
from infra_utils.use_case_context import UseCaseContext
from sap_kit import approvals, webapp
from sap_kit.agent.approvals import PROPOSAL_ATTRIBUTES

NAME = "approvals-probe"
FIXTURE = Path(__file__).parent / "fixtures" / "approvals_probe_check"
STOP = f"/p/dev/use-cases/{NAME}/emergency-stop"
ALLOWED = {
    "API_BUSINESS_PARTNER": {
        "A_SupplierCompany": {
            "ops": ["update"],
            "key": ["Supplier", "CompanyCode"],
            "fields": ["PaymentTerms"],
        }
    }
}
LAYER_CHECK = {
    "path": "layers/sap/sap_check",
    "target_prefixes": ["sap-"],
    "request_headers": True,
}
OWN_CHECK = {
    "path": "sap_kit/tests/fixtures/approvals_probe_check",
    "target_prefixes": ["sap-"],
    "request_headers": True,
}
SYSTEM = {
    "system_role": "sandbox",
    "base_url": "https://sap.example.com/sap/opu/odata/sap/",
    "secret_name": "x/sap/s4",
}


@pytest.fixture(autouse=True)
def _installed(monkeypatch):
    """The probe is listed in platform.yaml as an installed use case would be."""
    from infra_utils import platform_config as pc

    found = pc.discover_use_cases

    def discover(*args, **kw):
        return {**found(*args, **kw), NAME: None}

    monkeypatch.setattr(pc, "discover_use_cases", discover)


def _platform():
    return PlatformConfig.model_validate(
        {
            # The deployment's names come from the context; the platform needs its own.
            "project": "acme",
            "environment": "dev",
            "region": "us-east-1",
            "gateway": {"interceptor_extensions": [LAYER_CHECK, OWN_CHECK]},
            "layers": {
                "sap": {
                    "systems": {"s4": SYSTEM},
                    "access": {NAME: {"read": ["s4"]}},
                }
            },
        }
    )


def _built(tmp_path, *, claim=False, **kw):
    (tmp_path / "frontend").mkdir(parents=True)
    (tmp_path / "api").mkdir()
    (tmp_path / "api" / "index.py").write_text(
        "def handler(event, context):\n    return {}\n"
    )
    ctx = UseCaseContext(
        project="p",
        environment="dev",
        platform=_platform(),
        cdk_env=cdk.Environment(account="111111111111", region="us-east-1"),
    )
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    stack = cdk.Stack(app, f"p-dev-uc-{NAME}", env=ctx.cdk_env)
    if claim:
        sap = access.SapAccess(ctx, NAME)
        sap.claim(
            stack,
            callers=approvals.callers(stack, ctx, NAME),
            read=sap.reads,
            governed_by=approvals.check_package(NAME),
        )
    made = webapp.starter_console(
        app, stack, ctx, name=NAME, root=tmp_path, routes=["systems"], agent=NAME
    )
    built = approvals.approvals_routes(
        stack, ctx, name=NAME, console=made, allowed=ALLOWED, **kw
    )
    return built, made, Template.from_stack(stack).to_json()


def _of(template, kind):
    return [r for r in template["Resources"].values() if r["Type"] == kind]


def _function_env(template, logical_prefix):
    (fn,) = [
        r
        for k, r in template["Resources"].items()
        if r["Type"] == "AWS::Lambda::Function" and k.startswith(logical_prefix)
    ]
    return fn["Properties"]["Environment"]["Variables"]


def _role_of(template, logical_prefix) -> dict:
    (fn,) = [
        r
        for k, r in template["Resources"].items()
        if r["Type"] == "AWS::Lambda::Function" and k.startswith(logical_prefix)
    ]
    return fn["Properties"]["Role"]["Fn::GetAtt"][0]


def _statements(template, role_ref) -> list[dict]:
    """Every statement of every inline policy attached to `role_ref` (a logical id or a dict
    that the Roles list holds)."""
    needle = json.dumps(role_ref)
    return [
        s
        for r in _of(template, "AWS::IAM::Policy")
        if needle in json.dumps(r["Properties"]["Roles"])
        for s in r["Properties"]["PolicyDocument"]["Statement"]
    ]


def _actions(statement) -> list[str]:
    actions = statement["Action"]
    return actions if isinstance(actions, list) else [actions]


def _resources(statement) -> list:
    res = statement["Resource"]
    return res if isinstance(res, list) else [res]


def _stop_arn_text(resource) -> str:
    """An ARN join, its tokens as `<token>`."""
    parts = resource["Fn::Join"][1]
    return "".join(p if isinstance(p, str) else "<token>" for p in parts)


def _grants_on_stop(statements) -> set[str]:
    return {
        a
        for s in statements
        if s["Effect"] == "Allow"
        and any(
            isinstance(r, dict)
            and "Fn::Join" in r
            and _stop_arn_text(r).endswith(f":parameter{STOP}")
            for r in _resources(s)
        )
        for a in _actions(s)
    }


def _interceptor_role(template) -> dict:
    (param,) = [
        k
        for k, p in template["Parameters"].items()
        if p.get("Default") == "/p/dev/gateway/interceptor-role-arn"
    ]
    return {"Ref": param}


def test_the_tables_are_unnamed_with_pitr_and_the_subject_index(tmp_path):
    _, _, template = _built(tmp_path)
    tables = _of(template, "AWS::DynamoDB::Table")
    assert len(tables) == 2
    for t in tables:
        assert "TableName" not in t["Properties"]
        assert (
            t["Properties"]["PointInTimeRecoverySpecification"][
                "PointInTimeRecoveryEnabled"
            ]
            is True
        )
    (indexed,) = [t for t in tables if t["Properties"].get("GlobalSecondaryIndexes")]
    assert indexed["Properties"]["GlobalSecondaryIndexes"][0]["IndexName"] == (
        approvals.SUBJECT_INDEX
    )
    (ttl,) = [t for t in tables if t["Properties"].get("TimeToLiveSpecification")]
    assert ttl["Properties"]["TimeToLiveSpecification"]["AttributeName"] == "expires_at"


def test_only_the_invoker_writes_grants(tmp_path):
    _, _, template = _built(tmp_path)
    (grants,) = [
        t
        for t in _of(template, "AWS::DynamoDB::Table")
        if t["Properties"].get("TimeToLiveSpecification")
    ]
    statements = grants["Properties"]["ResourcePolicy"]["PolicyDocument"]["Statement"]
    sids = {s.get("Sid"): s for s in statements}
    assert sids["OnlyTheInvokerWritesGrants"]["Effect"] == "Deny"
    assert "dynamodb:PutItem" in sids["OnlyTheInvokerWritesGrants"]["Action"]
    revoke = sids["OnlyTheInvokerTheStopAndTheCheckDeleteGrants"]
    assert revoke["Effect"] == "Deny" and "dynamodb:DeleteItem" in revoke["Action"]
    deleters = revoke["Condition"]["ArnNotEquals"]["aws:PrincipalArn"]
    assert len(deleters) == 3
    assert _interceptor_role(template) in deleters


def _proposals_policy(template) -> dict:
    (proposals,) = [
        t
        for t in _of(template, "AWS::DynamoDB::Table")
        if t["Properties"].get("GlobalSecondaryIndexes")
    ]
    statements = proposals["Properties"]["ResourcePolicy"]["PolicyDocument"][
        "Statement"
    ]
    return {s.get("Sid"): s for s in statements}


def _role_arn(template, logical_prefix) -> dict:
    return {"Fn::GetAtt": [_role_of(template, logical_prefix), "Arn"]}


def test_only_the_agent_puts_and_only_the_api_and_the_invoker_decide_proposals(
    tmp_path,
):
    _, _, template = _built(tmp_path)
    sids = _proposals_policy(template)
    put = sids["OnlyTheAgentPutsProposals"]
    assert put["Effect"] == "Deny" and _actions(put) == ["dynamodb:PutItem"]
    assert put["Principal"] == {"AWS": "*"} and put["Resource"] == "*"
    agent = put["Condition"]["ArnNotEquals"]["aws:PrincipalArn"]
    assert _stop_arn_text(agent).endswith(":role/p-dev-approvals-probe-runtime-role")
    assert (
        approvals.agent_role_name(SimpleNamespace(prefix="p-dev"), NAME)
        == "p-dev-approvals-probe-runtime-role"
    )
    decide = sids["OnlyTheApprovalsAndTheInvokerDecideProposals"]
    assert decide["Effect"] == "Deny" and decide["Resource"] == "*"
    assert set(_actions(decide)) == {
        "dynamodb:UpdateItem",
        "dynamodb:DeleteItem",
        "dynamodb:BatchWriteItem",
        "dynamodb:PartiQLInsert",
        "dynamodb:PartiQLUpdate",
        "dynamodb:PartiQLDelete",
    }
    deciders = decide["Condition"]["ArnNotEquals"]["aws:PrincipalArn"]
    assert sorted(map(json.dumps, deciders)) == sorted(
        json.dumps(_role_arn(template, p)) for p in ("ApprovalsApi", "RunInvoker")
    )
    assert set(sids) == {
        "OnlyTheAgentPutsProposals",
        "OnlyTheApprovalsAndTheInvokerDecideProposals",
    }


def test_the_routes_are_exactly_these_and_sit_behind_the_apps_authorizer(tmp_path):
    _, _, template = _built(tmp_path)
    resources = {k: r["Properties"] for k, r in template["Resources"].items()}

    def path(ref) -> str:
        if "Fn::GetAtt" in ref:  # the API's root
            return ""
        props = resources[ref["Ref"]]
        return f"{path(props['ParentId'])}/{props['PathPart']}"

    methods = [m["Properties"] for m in _of(template, "AWS::ApiGateway::Method")]
    routes = {
        (m["HttpMethod"], path(m["ResourceId"]))
        for m in methods
        if m["HttpMethod"] != "OPTIONS"
    }
    assert routes - {
        ("GET", "/systems"),
        ("POST", "/runs"),
        ("POST", "/runs/stop"),
    } == {
        ("GET", "/proposals/{proposal_id}"),
        ("POST", "/proposals/{proposal_id}/approve"),
        ("POST", "/proposals/{proposal_id}/deny"),
        ("GET", "/stop"),
        ("POST", "/stop"),
        ("DELETE", "/stop"),
    }
    assert not any("{proxy+}" in json.dumps(r) for r in resources.values())
    assert all(m["HttpMethod"] != "ANY" for m in methods)
    (authorizer,) = [
        k
        for k, r in template["Resources"].items()
        if r["Type"] == "AWS::ApiGateway::Authorizer"
    ]
    for m in methods:
        if m["HttpMethod"] == "OPTIONS":
            # The preflight answers itself: no function, no authorizer.
            assert m["Integration"]["Type"] == "MOCK"
            assert m["AuthorizationType"] == "NONE"
        else:
            assert m["AuthorizationType"] == "COGNITO_USER_POOLS"
            assert m["AuthorizerId"] == {"Ref": authorizer}
    header = "method.response.header.Access-Control-Allow-Methods"
    stop_preflight = [
        m["Integration"]["IntegrationResponses"][0]["ResponseParameters"][header]
        for m in methods
        if m["HttpMethod"] == "OPTIONS" and path(m["ResourceId"]) == "/stop"
    ]
    assert stop_preflight == ["'GET,POST,DELETE,OPTIONS'"]


def test_the_check_settings_name_the_claims_callers_and_the_stop(tmp_path):
    _, _, template = _built(tmp_path, claim=True)
    params = {
        json.dumps(p["Properties"]["Name"]): p["Properties"]
        for p in _of(template, "AWS::SSM::Parameter")
    }
    (settings,) = [v for k, v in params.items() if "approvals-check" in k]
    (claim,) = [v for k, v in params.items() if f"claims/{NAME}" in k]
    assert "Written by CloudFormation only" in json.dumps(settings["Description"])

    def value(props) -> dict:
        # to_json_string: a Join of literal JSON and the tokens it names.
        parts = props["Value"]["Fn::Join"][1]
        tokens = []
        text = ""
        for p in parts:
            if isinstance(p, str):
                text += p
            else:
                text += f"<{len(tokens)}>"
                tokens.append(p)
        return json.loads(text), tokens

    (check, check_tokens), (made, claim_tokens) = value(settings), value(claim)
    resolve = lambda v, toks: toks[int(v[1:-1])]
    check_callers = [resolve(c, check_tokens) for c in check["callers"]]
    claim_callers = [resolve(c, claim_tokens) for c in made["callers"]]
    assert check_callers == claim_callers and len(check_callers) == 2
    assert check["stop_parameter"] == STOP
    assert set(check) == {
        "grants_table",
        "callers",
        "stop_parameter",
        "stop_missing_stands",
    }
    assert check["stop_missing_stands"] is True
    # The writer the check admits is the client the invoker mints every grant for.
    writer = template["Parameters"][check_callers[1]["Ref"]]["Default"]
    assert writer == f"/p/dev/gateway/use-case-clients/{NAME}/writer/client-id"
    assert _function_env(template, "RunInvoker")["WRITER_CLIENT_ID"] == check_callers[1]


def test_the_stop_parameter_is_no_cloudformation_resource(tmp_path):
    built, _, template = _built(tmp_path)
    assert built.stop_parameter_name == STOP
    names = [
        json.dumps(p["Properties"]["Name"])
        for p in _of(template, "AWS::SSM::Parameter")
    ]
    assert not [n for n in names if "emergency-stop" in n]


def test_the_stop_is_created_clear_once_and_never_overwritten(tmp_path):
    # A missing parameter stands as a stop, so the deploy creates it; an existing one, a
    # standing stop included, is left as it is.
    _, _, template = _built(tmp_path)
    (creator,) = _of(template, "Custom::AWS")
    props = creator["Properties"]
    assert "Delete" not in props
    for phase in ("Create", "Update"):
        raw = props[phase]
        if isinstance(raw, dict):  # a join around the stack's tokens
            raw = "".join(p if isinstance(p, str) else "" for p in raw["Fn::Join"][1])
        call = json.loads(raw)
        assert (call["service"], call["action"]) == ("SSM", "putParameter")
        assert call["parameters"] == {
            "Name": STOP,
            "Value": json.dumps({"stands": False}),
            "Type": "String",
            "Overwrite": False,
        }
        assert call["ignoreErrorCodesMatching"] == "ParameterAlreadyExists"


def test_a_write_to_the_stop_parameter_alarms_on_the_ops_topic(tmp_path):
    _, _, template = _built(tmp_path)
    (rule,) = _of(template, "AWS::Events::Rule")
    detail = rule["Properties"]["EventPattern"]["detail"]
    assert set(detail["eventName"]) >= {"PutParameter", "DeleteParameter"}
    assert {"requestParameters": {"name": [STOP]}} in detail["$or"]
    assert {"requestParameters": {"names": [STOP]}} in detail["$or"]
    ((target,),) = [rule["Properties"]["Targets"]]
    (queue,) = [
        k for k, r in template["Resources"].items() if r["Type"] == "AWS::SQS::Queue"
    ]
    assert target["Arn"] == {"Fn::GetAtt": [queue, "Arn"]}
    (alarm,) = _of(template, "AWS::CloudWatch::Alarm")
    props = alarm["Properties"]
    assert props["MetricName"] == "NumberOfMessagesSent"
    assert props["Dimensions"][0]["Value"] == {"Fn::GetAtt": [queue, "QueueName"]}
    (topic,) = [
        k
        for k, p in template["Parameters"].items()
        if p.get("Default") == "/p/dev/ops-topic/arn"
    ]
    assert props["AlarmActions"] == [{"Ref": topic}]


def test_only_an_admins_group_clears_the_stop(tmp_path):
    _, _, template = _built(tmp_path / "default")
    groups = [
        g["Properties"]["GroupName"]
        for g in _of(template, "AWS::Cognito::UserPoolGroup")
    ]
    assert f"{NAME}-admins" in groups
    assert _function_env(template, "ApprovalsApi")["ADMINS_GROUP"] == f"{NAME}-admins"
    # A group the use case already has is named, not created again.
    _, _, template = _built(tmp_path / "own", admins_group=f"{NAME}-operators")
    groups = [
        g["Properties"]["GroupName"]
        for g in _of(template, "AWS::Cognito::UserPoolGroup")
    ]
    assert groups == [f"{NAME}-users"]
    env = _function_env(template, "ApprovalsApi")
    assert env["ADMINS_GROUP"] == f"{NAME}-operators"
    with pytest.raises(ValueError, match="admins_group"):
        _built(tmp_path / "other", admins_group="other-admins")


def test_the_functions_get_their_tables_the_writer_and_the_stop(tmp_path):
    _, _, template = _built(tmp_path, approvals_required=2)
    api = _function_env(template, "ApprovalsApi")
    invoker = _function_env(template, "RunInvoker")
    runs = _function_env(template, "Runs")
    for env in (api, invoker, runs):
        assert env["EMERGENCY_STOP_PARAMETER"] == STOP
        # The deploy creates the parameter, so a missing one stands.
        assert env["EMERGENCY_STOP_MISSING_STANDS"] == "true"
    assert {"PROPOSALS_TABLE", "GRANTS_TABLE", "WRITER_CLIENT_ID"} <= set(invoker)
    assert {"PROPOSALS_TABLE", "GRANTS_TABLE", "INVOKER_FUNCTION_NAME"} <= set(api)
    # The starter app is brokered: no person's token rides with a decision.
    assert "FORWARD_USER_TOKEN" not in {*api, *invoker}
    assert api["APPROVALS_REQUIRED"] == "2" and api["SELF_APPROVAL"] == "false"
    assert json.loads(api["APPROVALS_ALLOWED"]) == ALLOWED
    for env in (api, invoker, runs):
        assert not {"STOP_TABLE", "TICKETS_TABLE", "SAMPLE_TICKETING"} & set(env)
    assert "PROPOSALS_TABLE" not in runs


def test_approvals_required_is_one_or_more(tmp_path):
    with pytest.raises(ValueError, match="approvals_required"):
        _built(tmp_path, approvals_required=0)


def test_the_approvers_are_the_users_unless_a_group_of_the_use_cases_is_named(
    tmp_path,
):
    _, _, template = _built(tmp_path / "default")
    assert "APPROVERS_GROUP" not in _function_env(template, "ApprovalsApi")
    _, _, template = _built(tmp_path / "named", approvers_group=f"{NAME}-approvers")
    approvers = _function_env(template, "ApprovalsApi")["APPROVERS_GROUP"]
    assert approvers == f"{NAME}-approvers"
    with pytest.raises(ValueError, match="approvers_group"):
        _built(tmp_path / "other", approvers_group="other-approvers")


def _table_actions(template, role, table_prefix) -> set[str]:
    """The DynamoDB actions `role` holds on the table whose logical id starts so."""
    (table,) = [
        k
        for k, r in template["Resources"].items()
        if r["Type"] == "AWS::DynamoDB::Table" and k.startswith(table_prefix)
    ]
    return {
        a
        for s in _statements(template, role)
        if s["Effect"] == "Allow" and table in json.dumps(s["Resource"])
        for a in _actions(s)
        if a.startswith("dynamodb:")
    }


def test_each_function_holds_only_the_table_actions_it_uses(tmp_path):
    _, _, template = _built(tmp_path)
    api = {"Ref": _role_of(template, "ApprovalsApi")}
    invoker = {"Ref": _role_of(template, "RunInvoker")}
    runs = {"Ref": _role_of(template, "Runs")}
    assert _table_actions(template, invoker, "Proposals") == {
        "dynamodb:GetItem",
        "dynamodb:Query",
        "dynamodb:UpdateItem",
    }
    assert _table_actions(template, invoker, "RunGrants") == {
        "dynamodb:PutItem",
        "dynamodb:DeleteItem",
    }
    assert _table_actions(template, api, "Proposals") == {
        "dynamodb:GetItem",
        "dynamodb:Query",
        "dynamodb:UpdateItem",
    }
    assert _table_actions(template, api, "RunGrants") == {
        "dynamodb:Scan",
        "dynamodb:DeleteItem",
    }
    assert _table_actions(template, runs, "Proposals") == set()
    assert _table_actions(template, runs, "RunGrants") == set()
    # The query on the subject index needs the index ARN.
    (query,) = [
        s for s in _statements(template, invoker) if "dynamodb:Query" in _actions(s)
    ]
    assert "/index/*" in json.dumps(query["Resource"])


def test_only_the_approvals_api_writes_the_stop_and_four_read_it(tmp_path):
    _, _, template = _built(tmp_path)
    holders = {
        "api": {"Ref": _role_of(template, "ApprovalsApi")},
        "invoker": {"Ref": _role_of(template, "RunInvoker")},
        "runs": {"Ref": _role_of(template, "Runs")},
        "interceptor": _interceptor_role(template),
    }
    held = {k: _grants_on_stop(_statements(template, v)) for k, v in holders.items()}
    assert held["api"] == {"ssm:GetParameter", "ssm:PutParameter"}
    assert (
        held["invoker"] == held["runs"] == held["interceptor"] == {"ssm:GetParameter"}
    )
    # No other statement in the stack writes it, or any parameter by wildcard.
    # The deploy creates it too, without overwriting (test_the_stop_is_created_...).
    (creator,) = [
        {"Ref": k}
        for k, r in template["Resources"].items()
        if r["Type"] == "AWS::IAM::Role" and k.startswith("AWS679f53fac002430cb0da5b79")
    ]
    for policy in _of(template, "AWS::IAM::Policy"):
        for s in policy["Properties"]["PolicyDocument"]["Statement"]:
            if "ssm:PutParameter" in _actions(s):
                assert json.dumps(policy["Properties"]["Roles"]) in (
                    json.dumps([holders["api"]]),
                    json.dumps([creator]),
                )
                assert "*" not in json.dumps(s["Resource"])


def test_the_interceptor_reads_its_settings_and_the_grants(tmp_path):
    _, _, template = _built(tmp_path)
    statements = _statements(template, _interceptor_role(template))
    assert any(
        "ssm:GetParameterHistory" in _actions(s)
        and "ApprovalsCheck" in json.dumps(s["Resource"])
        for s in statements
    )
    # It reads a grant, and spends it on the write it admits.
    assert _table_actions(template, _interceptor_role(template), "RunGrants") == {
        "dynamodb:GetItem",
        "dynamodb:DeleteItem",
    }
    assert _table_actions(template, _interceptor_role(template), "Proposals") == set()


class _Runtime(cdk.Stack):
    @property
    def runtime_role(self):
        return self._role


def _runtime(role_name="p-dev-approvals-probe-runtime-role"):
    ctx = UseCaseContext(
        project="p",
        environment="dev",
        platform=_platform(),
        cdk_env=cdk.Environment(account="111111111111", region="us-east-1"),
    )
    rt = _Runtime(cdk.App(), "p-dev-uc-approvals-probe-agent", env=ctx.cdk_env)
    from aws_cdk import aws_iam as iam

    rt._role = iam.Role(
        rt,
        "Role",
        assumed_by=iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
        role_name=role_name,
    )
    return rt, ctx


def test_the_agent_role_must_be_the_one_the_proposals_policy_admits():
    rt, ctx = _runtime("p-dev-other-runtime-role")
    with pytest.raises(ValueError, match="admits puts from p-dev-approvals-probe"):
        approvals.grant_agent(rt, ctx, name=NAME)


def test_the_agent_may_only_put_a_proposal_with_its_own_attributes():
    rt, ctx = _runtime()
    approvals.grant_agent(rt, ctx, name=NAME)
    template = Template.from_stack(rt).to_json()
    statements = [
        s
        for p in _of(template, "AWS::IAM::Policy")
        for s in p["Properties"]["PolicyDocument"]["Statement"]
    ]
    (put,) = statements
    assert put["Effect"] == "Allow" and _actions(put) == ["dynamodb:PutItem"]
    condition = put["Condition"]
    attributes = condition["ForAllValues:StringEquals"]["dynamodb:Attributes"]
    assert attributes == list(PROPOSAL_ATTRIBUTES)
    decision = {
        "decision",
        "decided_at",
        "consumed_by",
        "approved_by",
        "option_id",
        "denied_by",
    }
    assert not decision & set(attributes)
    assert condition["ForAllValues:StringLike"]["dynamodb:LeadingKeys"] == [
        "proposal-*"
    ]
    assert condition["Null"] == {
        "dynamodb:LeadingKeys": "false",
        "dynamodb:Attributes": "false",
    }
    assert condition["StringEqualsIfExists"]["dynamodb:ReturnValues"] == "NONE"
    assert "/p/dev/use-cases/approvals-probe/proposals-table" in json.dumps(template)


def test_the_agent_env_names_the_table_and_the_allowlist():
    ctx = SimpleNamespace(ssm_ref=lambda name: f"{{{{resolve:ssm:{name}}}}}")
    env = approvals.agent_env(ctx, "demo", allowed=ALLOWED)
    assert env["PROPOSALS_TABLE"] == "{{resolve:ssm:use-cases/demo/proposals-table}}"
    assert json.loads(env["APPROVALS_ALLOWED"]) == ALLOWED


def test_writes_follow_the_operations_a_proposal_makes():
    from sap_kit import proposal

    sap = SimpleNamespace(
        writes={"s4": ["create", "update", "delete"], "ecc": ["delete"]}
    )
    assert approvals.writes(sap) == {
        "s4": [op for op in ("create", "update") if op in proposal.OPS]
    }


def test_approvals_need_the_apps_agent(tmp_path):
    made = SimpleNamespace(runs=None, authorizer=None)
    ctx = SimpleNamespace(platform=_platform())
    with pytest.raises(ValueError, match="starter_console"):
        approvals.approvals_routes(None, ctx, name=NAME, console=made, allowed={})


def _ext(path, prefixes=("sap-",), request_headers=True):
    return SimpleNamespace(
        path=path, target_prefixes=list(prefixes), request_headers=request_headers
    )


def _listing(*extensions):
    return SimpleNamespace(
        gateway=SimpleNamespace(interceptor_extensions=list(extensions))
    )


@pytest.mark.parametrize(
    "extensions, says",
    [
        ((_ext("layers/sap/sap_check"),), "lists no hello_check"),
        (
            (
                _ext("layers/sap/sap_check"),
                _ext("use-cases/hello/hello_check", request_headers=False),
            ),
            "request_headers",
        ),
        (
            (
                _ext("layers/sap/sap_check"),
                _ext("use-cases/hello/hello_check", prefixes=("people-",)),
            ),
            "sap- targets",
        ),
        (
            (_ext("use-cases/hello/hello_check"), _ext("layers/sap/sap_check")),
            "must follow",
        ),
    ],
)
def test_the_guard_refuses_a_check_listed_wrong(extensions, says):
    with pytest.raises(ValueError, match=says):
        approvals.require_check(_listing(*extensions), "hello")


def test_the_guard_passes_a_check_listed_right():
    approvals.require_check(
        _listing(_ext("layers/sap/sap_check"), _ext("use-cases/hello/hello_check")),
        "hello",
    )


def test_the_allowlist_loads_from_the_check_package():
    allowed, reads = approvals.allowed(FIXTURE)
    assert "A_SupplierCompany" in allowed["API_BUSINESS_PARTNER"]
    assert reads == ["API_BUSINESS_PARTNER"]


def test_the_store_and_the_cdk_agree_on_the_index(runs):
    assert runs("approval_store").SUBJECT_INDEX == approvals.SUBJECT_INDEX


def test_the_shared_role_guard_passes_the_approvals_stack(tmp_path):
    from infra_utils import platform_config as pc
    from infra_utils import synth_guards

    _, _, template = _built(tmp_path, claim=True)
    manifest = pc.UseCaseManifest.model_construct(name=NAME)
    scope = synth_guards.Scope("p-dev", "/p/dev", manifest)
    assert synth_guards._shared_role({f"p-dev-uc-{NAME}": template}, scope) == []


def test_hooks_may_not_replace_the_approvals_own_environment(tmp_path):
    from sap_kit.webapp_runs import Hooks

    for key in (
        "SELF_APPROVAL",
        "APPROVALS_REQUIRED",
        "EMERGENCY_STOP_PARAMETER",
        "GRANTS_TABLE",
        "WRITER_CLIENT_ID",
    ):
        with pytest.raises(ValueError, match=key):
            _built(
                tmp_path / key,
                hooks=Hooks(module="probe_hooks", environment={key: "x"}),
            )


def test_hooks_add_their_own_environment(tmp_path):
    from sap_kit.webapp_runs import Hooks

    _, _, template = _built(
        tmp_path, hooks=Hooks(module="probe_hooks", environment={"TEAM": "a"})
    )
    api = _function_env(template, "ApprovalsApi")
    assert api["RUN_HOOKS"] == "probe_hooks" and api["TEAM"] == "a"
    assert api["SELF_APPROVAL"] == "false"


def test_agent_options_make_the_agent_the_writer_and_admit_the_grant_header():
    from sap_kit import proposal, run_grant

    sap = SimpleNamespace(
        writes={"s4": ["create", "update", "function_import", "delete"]},
        tool=lambda system, tool: f"sap-{system}___{tool}",
    )
    ctx = SimpleNamespace(ssm_ref=lambda name: f"{{{{resolve:ssm:{name}}}}}")
    options = approvals.agent_options(ctx, "demo", sap, allowed={})
    assert options["client"] == "writer"
    assert options["scopes"] == ("read", "write")
    assert options["headers"] == [run_grant.RUNTIME_GRANT_HEADER]
    tools = options["env"]["APPROVALS_WRITE_TOOLS"].split(",")
    assert tools == [
        f"sap-s4___{proposal.OPS[op]}"
        for op in ("create", "update", "function_import")
        if op in proposal.OPS
    ]
    assert "PROPOSALS_TABLE" in options["env"] and "TICKETS_TABLE" not in options["env"]
