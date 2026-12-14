# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The runtime role must not hand a compromised agent the whole account.

Regression guard for Checkov CKV_AWS_108 (data exfiltration) on the runtime
role's inline policy. Two statements were unscoped:

  - ECR pull on resources=["*"] — any runtime could pull every image in the
    account, and the repository ARN was already being passed into the function
    and ignored.
  - ssm:GetParameter on resources=["*"] — any parameter in the account, while
    infra_utils/agentcore_role.py (which calls itself the reference policy)
    scoped the same actions to the project path.

Every check reads a synthesized template, so it fails on the grant itself.
"""

import json
import sys
from pathlib import Path

import aws_cdk as cdk
import pytest
from app_synth import synth_app
from aws_cdk.assertions import Template

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from stacks.runtime_stack import RuntimeStack

# Actions that read data and DO support resource-level permissions, so a "*"
# here is a real finding rather than an AWS limitation.
MUST_BE_SCOPED = (
    "ecr:BatchGetImage",
    "ecr:GetDownloadUrlForLayer",
    "ssm:GetParameter",
    "ssm:GetParameters",
)

# Actions AWS only accepts with "*". Kept explicit so the test documents which
# wildcards are deliberate instead of silently tolerating any of them.
WILDCARD_ALLOWED = {
    "ecr:GetAuthorizationToken",
    "xray:PutTraceSegments",
    "xray:PutTelemetryRecords",
    "cloudwatch:PutMetricData",
    # AgentCore data plane — scoping tracked separately, see the comment on the
    # AgentCoreAccess statement. Listed one by one (not a "bedrock-agentcore:"
    # prefix) so workload-identity actions can never ride along on "*".
    "bedrock-agentcore:InvokeAgentRuntime",
    "bedrock-agentcore:InvokeGateway",
    "bedrock-agentcore:GetGateway",
    "bedrock-agentcore:ListGateways",
    "bedrock-agentcore:CreateEvent",
    "bedrock-agentcore:GetEvent",
    "bedrock-agentcore:ListEvents",
    "bedrock-agentcore:DeleteEvent",
    "bedrock-agentcore:ListSessions",
    "bedrock-agentcore:RetrieveMemoryRecords",
    "bedrock-agentcore:StartBrowserSession",
    "bedrock-agentcore:StopBrowserSession",
    "bedrock-agentcore:ConnectBrowserAutomationStream",
}

# Workload-identity / token-vault actions: must never be granted on "*".
WORKLOAD_IDENTITY_ACTIONS = (
    "bedrock-agentcore:GetResourceOauth2Token",
    "bedrock-agentcore:CreateWorkloadIdentity",
    "bedrock-agentcore:GetWorkloadAccessToken",
    "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
    "bedrock-agentcore:GetWorkloadAccessTokenForUserId",
)


def _synth(component: str = "orchestrator", **kw) -> dict:
    """The resources of one synthesized RuntimeStack."""
    stack = RuntimeStack(
        cdk.App(),
        "RuntimeScopingTest",
        project_name="proj",
        environment="dev",
        component_name=component,
        source_dir="infra_utils",
        env=cdk.Environment(account="111122223333", region="us-east-1"),
        **kw,
    )
    return Template.from_stack(stack).to_json()["Resources"]


def _statements(resources: dict, *, role_only: bool = False) -> list[dict]:
    """The stack's IAM policy statements; with role_only, the runtime role's."""
    (runtime,) = [
        r for r in resources.values() if r["Type"] == "AWS::BedrockAgentCore::Runtime"
    ]
    role = {"Ref": runtime["Properties"]["RoleArn"]["Fn::GetAtt"][0]}
    return [
        s
        for r in resources.values()
        if r["Type"] == "AWS::IAM::Policy"
        and (not role_only or role in r["Properties"]["Roles"])
        for s in r["Properties"]["PolicyDocument"]["Statement"]
    ]


@pytest.fixture(scope="module")
def orchestrator() -> dict:
    return _synth()


@pytest.fixture(scope="module")
def synth_statements(orchestrator) -> list[dict]:
    """Every statement of the synthesized runtime stack's IAM policies."""
    return _statements(orchestrator)


@pytest.fixture(scope="module")
def every_grant() -> list[dict]:
    """The runtime role's statements with every optional grant turned on: token-vault
    providers, the baseline guardrail, the Memory key, and the A2A SDK identity."""
    statements = []
    for runtime_type in ("orchestrator", "a2a_agent"):
        statements += _statements(
            _synth(
                runtime_type=runtime_type,
                credential_provider_names=["provider-a"],
                require_guardrails=True,
                memory_kms_key_arn="arn:aws:kms:us-east-1:111122223333:key/k",
            ),
            role_only=True,
        )
    sids = {s.get("Sid") for s in statements}
    assert {
        "AgentCoreTokenVaultOwnProviders",
        "DenyUngovernedInference",
        "AgentCoreMemoryKey",
        "AgentCoreSdkLocalIdentity",
    } <= sids, sids
    return statements


def test_readable_data_actions_are_never_on_star(every_grant):
    offenders = []
    for statement in every_grant:
        # A Deny on "*" is the point, not a scoping miss — a deny that does not
        # cover everything is a bypass (DenyUngovernedInference).
        if statement["Effect"] == "Deny":
            continue
        if "*" not in _as_list(statement["Resource"]):
            continue
        for action in _as_list(statement["Action"]):
            if action in MUST_BE_SCOPED:
                offenders.append(f"{statement.get('Sid')}: {action}")
    assert not offenders, (
        "these actions support resource-level permissions and must not use "
        f'resources=["*"]: {offenders}'
    )


def test_every_remaining_wildcard_is_a_known_aws_limitation(every_grant):
    """A new unscoped statement should fail here rather than ship quietly."""
    unexplained = []
    for statement in every_grant:
        # Deny statements are exempt for the same reason as above: a Deny must
        # cover everything to enforce anything.
        if statement["Effect"] == "Deny":
            continue
        if "*" not in _as_list(statement["Resource"]):
            continue
        for action in _as_list(statement["Action"]):
            if action not in WILDCARD_ALLOWED:
                unexplained.append(f"{statement.get('Sid')}: {action}")
    assert not unexplained, (
        "wildcard resource on actions that are not documented as requiring it: "
        f"{unexplained}. Scope them, or add them to WILDCARD_ALLOWED with a reason."
    )


def test_ecr_pull_is_scoped_to_the_repository_arn(orchestrator):
    (repo,) = [
        lid for lid, r in orchestrator.items() if r["Type"] == "AWS::ECR::Repository"
    ]
    (pull,) = [
        s
        for s in _statements(orchestrator, role_only=True)
        if "ecr:BatchGetImage" in _as_list(s["Action"])
    ]
    assert pull["Resource"] == {"Fn::GetAtt": [repo, "Arn"]}


def test_code_interpreter_session_actions_are_complete_and_scoped(synth_statements):
    """The shipped clients start, invoke, and optionally stop one system tool."""
    statements = {s.get("Sid"): s for s in synth_statements}
    code_interpreter = statements["AgentCoreCodeInterpreter"]
    assert code_interpreter["Action"] == [
        "bedrock-agentcore:StartCodeInterpreterSession",
        "bedrock-agentcore:InvokeCodeInterpreter",
        "bedrock-agentcore:StopCodeInterpreterSession",
    ]
    assert _render(code_interpreter["Resource"]) == (
        "arn:${AWS::Partition}:bedrock-agentcore:us-east-1:aws:"
        "code-interpreter/aws.codeinterpreter.v1"
    )

    broad_actions = _as_list(statements["AgentCoreAccess"]["Action"])
    assert not any("CodeInterpreter" in action for action in broad_actions)


RT_NAME = "proj_dev_orchestrator"


def _as_list(value) -> list:
    return value if isinstance(value, list) else [value]


def _render(value) -> str:
    """Flatten a synthesized ARN (Fn::Join / Ref) into a comparable string."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and "Fn::Join" in value:
        sep, parts = value["Fn::Join"]
        return sep.join(_render(part) for part in parts)
    if isinstance(value, dict) and "Ref" in value:
        ref = value["Ref"]
        return f"${{{ref}}}"
    return json.dumps(value, sort_keys=True)


def test_synth_runtime_role_cannot_mint_tokens_for_arbitrary_users(
    synth_statements,
):
    """ForUserId takes an unverified user id: an impersonation path (Bug H8)."""
    for statement in synth_statements:
        assert "bedrock-agentcore:GetWorkloadAccessTokenForUserId" not in _as_list(
            statement["Action"]
        ), f"{statement.get('Sid')} grants GetWorkloadAccessTokenForUserId"


def test_synth_workload_identity_actions_are_never_on_star(synth_statements):
    offenders = []
    for statement in synth_statements:
        if statement["Effect"] == "Deny":
            continue
        if "*" not in _as_list(statement["Resource"]):
            continue
        for action in _as_list(statement["Action"]):
            if action in WORKLOAD_IDENTITY_ACTIONS:
                offenders.append(f"{statement.get('Sid')}: {action}")
    assert not offenders, f"workload-identity actions on '*': {offenders}"


def test_synth_workload_identity_statement_is_scoped_to_own_identity(
    synth_statements,
):
    by_sid = {s.get("Sid"): s for s in synth_statements}
    wid = by_sid["AgentCoreWorkloadIdentity"]
    actions = _as_list(wid["Action"])
    resources = _as_list(wid["Resource"])
    assert "*" not in resources
    assert all(a in WORKLOAD_IDENTITY_ACTIONS for a in actions)
    assert "bedrock-agentcore:GetWorkloadAccessTokenForUserId" not in actions

    rendered = [_render(r) for r in resources]
    assert not any(r.endswith(":*") or r == "*" for r in rendered), rendered
    identity_arns = [r for r in rendered if "/workload-identity/" in r]
    assert identity_arns, rendered
    assert all(
        r.endswith(f"workload-identity-directory/default/workload-identity/{RT_NAME}-*")
        for r in identity_arns
    ), identity_arns

    broad = _as_list(by_sid["AgentCoreAccess"]["Action"])
    assert not any(a in WORKLOAD_IDENTITY_ACTIONS for a in broad)


def test_ssm_reads_are_scoped_to_the_project_path(synth_statements):
    (ssm,) = [s for s in synth_statements if s.get("Sid") == "SSMAccess"]
    assert ssm["Resource"] == "arn:aws:ssm:*:*:parameter/proj/*", (
        "SSM reads must be scoped to this project's parameter path"
    )


# ── Token vault: each runtime names its own workload identity and providers ──
# The vault is shared by every runtime in the account and a provider holds its
# own exchange config, so GetResourceOauth2Token on "*" let any runtime (any
# use case's included) mint any provider's token. Synthesized, because the
# resources are built from the runtime name and the declared providers.

IDENTITY_ACTIONS = {
    "bedrock-agentcore:GetResourceOauth2Token",
    "bedrock-agentcore:CreateWorkloadIdentity",
    "bedrock-agentcore:GetWorkloadAccessToken",
    "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
    "bedrock-agentcore:GetWorkloadAccessTokenForUserId",
}


def _role_statements(tmp_path, component: str, providers: list[str] | None, **kw):
    import json

    import aws_cdk as cdk
    from aws_cdk.assertions import Template

    from stacks.runtime_stack import RuntimeStack

    (tmp_path / "Dockerfile").write_text("FROM scratch\n")
    stack = RuntimeStack(
        cdk.App(),
        f"rt-{component}",
        project_name="proj",
        environment="dev",
        component_name=component,
        source_dir=str(tmp_path),
        credential_provider_names=providers,
        env=cdk.Environment(account="111111111111", region="us-east-1"),
        **kw,
    )
    template = Template.from_stack(stack).to_json()
    statements = [
        s
        for r in template["Resources"].values()
        if r["Type"] == "AWS::IAM::Policy"
        for s in r["Properties"]["PolicyDocument"]["Statement"]
    ]
    return statements, json.dumps(statements)


def _actions(statement) -> set[str]:
    a = statement["Action"]
    return set(a if isinstance(a, list) else [a])


def test_token_vault_actions_are_never_on_star(tmp_path):
    statements, _ = _role_statements(tmp_path, "agent-a", ["provider-a"])
    for s in statements:
        if _actions(s) & IDENTITY_ACTIONS:
            assert s["Resource"] != "*" and "*" not in s["Resource"], s
    secrets = [s for s in statements if "secretsmanager:GetSecretValue" in _actions(s)]
    assert "oauth2/*" not in str(secrets)


def test_a_runtime_names_its_own_workload_identity_and_providers(tmp_path):
    _, text = _role_statements(tmp_path, "agent-a", ["provider-a"])
    assert "workload-identity/proj_dev_agent_a-*" in text
    assert "oauth2credentialprovider/provider-a" in text
    assert "oauth2/provider-a-*" in text


def test_a_second_runtime_cannot_be_granted_another_runtimes_provider(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    _, a = _role_statements(tmp_path / "a", "agent-a", ["provider-a"])
    _, b = _role_statements(tmp_path / "b", "agent-b", ["provider-b"])
    assert "provider-b" not in a and "proj_dev_agent_b" not in a
    assert "provider-a" not in b and "proj_dev_agent_a" not in b


def test_a_runtime_that_declares_no_provider_gets_no_token(tmp_path):
    statements, _ = _role_statements(tmp_path, "agent-c", None)
    assert not any(
        "bedrock-agentcore:GetResourceOauth2Token" in _actions(s) for s in statements
    )


def test_the_platforms_runtimes_declare_what_they_use():
    # Orchestrator: the Gateway M2M provider plus any configured 3LO providers;
    # research-agent: the Gateway provider (web search); code-agent: none.
    result, out = synth_app(
        REPO / "no-such-platform.yaml",
        env={"GOOGLE_CLIENT_ID": "id", "GOOGLE_CLIENT_SECRET_NAME": "google"},
    )
    assert result.returncode == 0, result.stderr[-2000:]
    providers = {}
    for path in out.glob("*-runtime-*.template.json"):
        resources = json.loads(path.read_text())["Resources"]
        secrets = [
            _render(r)
            for s in _statements(resources, role_only=True)
            if s.get("Sid") == "AgentCoreIdentityTokenVaultSecrets"
            for r in _as_list(s["Resource"])
        ]
        component = path.name.removesuffix(".template.json").split("-runtime-")[1]
        providers[component] = {
            r.rsplit("/oauth2/agentcore-workshop-dev-", 1)[1] for r in secrets
        }
    assert providers == {
        "orchestrator": {"gateway-m2m-*", "google-oauth-*"},
        "research-agent": {"gateway-m2m-*"},
        "code-agent": set(),
    }


def test_a_runtime_may_invoke_only_this_deployments_runtimes(tmp_path):

    # On "*", every runtime role could SigV4-invoke any runtime in the account, a tool
    # server a use case fronts with the Gateway included, and skip the Gateway's policy
    # and interceptor. A2A delegation only ever targets RuntimeStack's own names.
    statements, _ = _role_statements(tmp_path, "agent-a", None)
    invoke = [
        s for s in statements if "bedrock-agentcore:InvokeAgentRuntime" in _actions(s)
    ]
    assert len(invoke) == 1, invoke
    resource = _render(invoke[0]["Resource"])
    assert resource.endswith(":111111111111:runtime/proj_dev_*"), resource


# ── Memory: one shared resource, partitioned by actor id ──

MEMORY_EVENT_ACTIONS = {
    "bedrock-agentcore:CreateEvent",
    "bedrock-agentcore:GetEvent",
    "bedrock-agentcore:ListEvents",
    "bedrock-agentcore:DeleteEvent",
    "bedrock-agentcore:ListSessions",
}


def _memory_conditions(statements) -> list:
    return [
        s.get("Condition") for s in statements if _actions(s) & MEMORY_EVENT_ACTIONS
    ]


def test_a_platform_runtime_is_refused_every_use_cases_memory_actors(tmp_path):
    statements, _ = _role_statements(tmp_path, "agent-a", None)
    # Bare subjects, which the platform agents use, still match.
    assert _memory_conditions(statements) == [
        {"StringNotLike": {"bedrock-agentcore:actorId": "uc-*"}}
    ]


def test_a_use_case_runtime_touches_only_its_own_memory_actors(tmp_path):
    statements, _ = _role_statements(
        tmp_path, "agent-a", None, memory_actor_prefix="uc-tenant-a:"
    )
    assert _memory_conditions(statements) == [
        {"StringLike": {"bedrock-agentcore:actorId": "uc-tenant-a:*"}}
    ]


def test_memory_events_are_held_to_this_deployments_memory(tmp_path):

    # The event actions take the memory resource type: on "*" a runtime's actor
    # partition would reach every other deployment's Memory in the account.
    (tmp_path / "p").mkdir()
    (tmp_path / "u").mkdir()
    platform, _ = _role_statements(tmp_path / "p", "agent-a", None)
    tenant, _ = _role_statements(
        tmp_path / "u", "agent-a", None, memory_actor_prefix="uc-tenant-a:"
    )
    for statements in (platform, tenant):
        (s,) = [x for x in statements if "bedrock-agentcore:CreateEvent" in _actions(x)]
        assert s["Resource"] != "*"
        assert _render(s["Resource"]).endswith(
            ":111111111111:memory/proj_dev_memory-*"
        ), s["Resource"]


def _retrieve(statements) -> list:
    return [
        s
        for s in statements
        if "bedrock-agentcore:RetrieveMemoryRecords" in _actions(s)
    ]


def test_memory_retrieval_is_held_to_the_partition_on_the_namespace(tmp_path):

    # RetrieveMemoryRecords carries no actorId (Service Authorization Reference), so
    # the namespace keys hold it to the same partition, on this deployment's Memory.
    keys = ("bedrock-agentcore:namespace", "bedrock-agentcore:namespacePath")
    (tmp_path / "p").mkdir()
    (tmp_path / "u").mkdir()
    platform, _ = _role_statements(tmp_path / "p", "agent-a", None)
    tenant, _ = _role_statements(
        tmp_path / "u", "agent-a", None, memory_actor_prefix="uc-tenant-a:"
    )
    for statements, condition in (
        (
            platform,
            {
                # Read as a prefix, "u" or "uc" would cover every "uc-" actor.
                "StringNotLike": {
                    k: ["/users/uc-*", "/users/u", "/users/uc"] for k in keys
                },
                # Both keys name an actor, so no search spans every actor's records.
                "StringLikeIfExists": dict.fromkeys(keys, "/users/?*"),
            },
        ),
        (
            tenant,
            {"StringLikeIfExists": dict.fromkeys(keys, "/users/uc-tenant-a:*")},
        ),
    ):
        (s,) = _retrieve(statements)
        assert s["Condition"] == condition
        assert _render(s["Resource"]).endswith(
            ":111111111111:memory/proj_dev_memory-*"
        ), s["Resource"]


def test_a_memory_actor_prefix_outside_the_reserved_shape_is_refused(tmp_path):
    import pytest

    # Without the colon "uc-a" would also match "uc-ab:..."; without "uc-" a platform
    # runtime would not be refused it.
    for bad in ("uc-tenant-a", "tenant-a:", "uc-:"):
        with pytest.raises(ValueError):
            _role_statements(tmp_path, "agent-a", None, memory_actor_prefix=bad)


def _synth_statements_for(runtime_type: str, component: str) -> list[dict]:
    return _statements(_synth(component, runtime_type=runtime_type))


def test_a2a_runtime_may_mint_tokens_only_for_sdk_local_identities():
    """A2A runtimes get no WorkloadAccessToken from the service (SigV4 inbound), so the
    SDK's local path creates a "workload-<hex>" identity and calls ForUserId on it.
    That grant must cover only SDK-created identities, never a runtime's own."""
    statements = _synth_statements_for("a2a_agent", "research-agent")
    sdk = [s for s in statements if s.get("Sid") == "AgentCoreSdkLocalIdentity"]
    assert len(sdk) == 1
    actions = set(_as_list(sdk[0]["Action"]))
    assert "bedrock-agentcore:GetWorkloadAccessTokenForUserId" in actions
    rendered = [_render(r) for r in _as_list(sdk[0]["Resource"])]
    identities = [r for r in rendered if "/workload-identity/" in r]
    assert identities and all(
        r.endswith("workload-identity-directory/default/workload-identity/workload-*")
        for r in identities
    ), identities
    for statement in statements:
        if statement.get("Sid") == "AgentCoreSdkLocalIdentity":
            continue
        assert "bedrock-agentcore:GetWorkloadAccessTokenForUserId" not in _as_list(
            statement["Action"]
        )


def test_http_runtime_has_no_sdk_local_identity_statement(synth_statements):
    assert not any(
        s.get("Sid") == "AgentCoreSdkLocalIdentity" for s in synth_statements
    )
