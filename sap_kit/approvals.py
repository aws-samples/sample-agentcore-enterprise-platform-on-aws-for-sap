# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The approvals part of a SAP use case: proposals, run grants and the emergency stop.

A use case scaffolded `--with approvals` calls these from its stack.py:

- `check_package(name)` is its own interceptor check, `<module>_check/`, for
  `SapAccess.claim(governed_by=)`; `require_check` refuses a synth whose platform.yaml does not
  list it after the SAP layer's check, with request headers, on the `sap-` targets.
- `allowed(check_dir)` reads the check's allowlist, `allowed.py`, which the agent and the
  approvals API refuse by early and the check enforces.
- `callers(stack, ctx, name)` is the claim's `callers=`: the check's settings name the same
  apps, so it decides exactly the calls the claim lets through.
- `writes`, `write_tools`, `agent_env`, `agent_options` and `grant_agent` give the agent the
  `writer` client, the writes its claim makes, the Proposals table, and only a PutItem of an
  item with PROPOSAL_ATTRIBUTES. IAM cannot require the item to be new, so that put can
  replace a stored proposal, which drops its decision and reopens it; each decision is also
  logged (`[APPROVALS]` lines of the approvals API and the invoker), where the agent cannot
  write.
- `approvals_routes` builds the tables, the check's settings, the approvals API on the starter
  app, the invoker's resume and the emergency stop's grants.

The emergency stop is one SSM parameter, `<ssm_prefix>/use-cases/<name>/emergency-stop`, that
the approvals API writes. It is not a CloudFormation resource, so no stack update resets it: the
deploy only creates it, clear, when it is missing (`_create_stop`), and a missing one stands as a
stop. Any of the web app's users may pull it; only the admins group clears it. Every write to it, by the
API or anyone else, alarms on the platform's ops topic (`_alert_on_stop`).

What each part does at run time: sap_kit/agent/approvals.py, sap_kit/runs/approvals_api.py,
sap_kit/runs/run_invoker.py, sap_kit/emergency_stop.py and sap_kit/approvals_check.py.
"""

from __future__ import annotations

import json
import runpy
from dataclasses import dataclass
from pathlib import Path

import aws_cdk as cdk
from aws_cdk import aws_apigateway as apigw
from aws_cdk import aws_cloudwatch as cloudwatch
from aws_cdk import aws_cloudwatch_actions as cw_actions
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_events as events
from aws_cdk import aws_events_targets as targets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as _lambda
from aws_cdk import aws_sns as sns
from aws_cdk import aws_sqs as sqs
from aws_cdk import aws_ssm as ssm
from aws_cdk import custom_resources as cr

from sap_kit import proposal
from sap_kit.agent.approvals import PROPOSAL_ATTRIBUTES, PROPOSAL_PREFIX
from sap_kit.emergency_stop import MISSING_STANDS_ENV, PARAMETER_ENV
from sap_kit.functions import uc_function
from sap_kit.run_grant import RUNTIME_GRANT_HEADER
from sap_kit.webapp_runs import FUNCTIONS, Hooks

#: The SSM calls that change or remove a parameter.
_SSM_WRITES = ["PutParameter", "DeleteParameter", "DeleteParameters"]
#: The Proposals table's index by subject (sap_kit/runs/approval_store.py SUBJECT_INDEX).
SUBJECT_INDEX = "subject-index"
_LAYER_CHECK = "sap_check"


def check_package(name: str) -> str:
    return f"{name.replace('-', '_')}_check"


def check_path(name: str) -> str:
    return f"use-cases/{name}/{check_package(name)}"


def stop_parameter(ctx, name: str) -> str:
    """The emergency stop's SSM parameter name."""
    return f"{ctx.ssm_prefix}/use-cases/{name}/emergency-stop"


def allowed(check_dir: Path) -> tuple[dict, list[str] | None]:
    """`ALLOWED` and `READS` from the check package's `allowed.py`."""
    values = runpy.run_path(str(Path(check_dir) / "allowed.py"))
    reads = values.get("READS")
    return values["ALLOWED"], None if reads is None else list(reads)


def require_check(platform, name: str) -> None:
    """Refuse a synth whose interceptor extensions do not run this use case's check after the
    SAP layer's, with the request's headers, on the `sap-` targets."""
    extensions = list(platform.gateway.interceptor_extensions)
    names = [Path(e.path.rstrip("/")).name for e in extensions]
    mine = check_package(name)
    entry = (
        f"{{path: {check_path(name)}, target_prefixes: [sap-], request_headers: true}}"
    )
    if mine not in names:
        raise ValueError(
            f"{name}: gateway.interceptor_extensions lists no {mine}; add {entry} after layers/sap/sap_check"
        )
    extension = extensions[names.index(mine)]
    if not extension.request_headers:
        raise ValueError(
            f"{name}: {mine} needs request_headers: true, or it cannot see a run's grant"
        )
    if not any("sap-".startswith(p) for p in extension.target_prefixes):
        raise ValueError(f"{name}: {mine} must cover the sap- targets")
    if _LAYER_CHECK not in names or names.index(_LAYER_CHECK) > names.index(mine):
        raise ValueError(
            f"{name}: {mine} must follow layers/sap/sap_check in gateway.interceptor_extensions"
        )


def callers(stack, ctx, name: str) -> list[str]:
    """The apps the claim names and the check decides: the reader and the writer.

    Their client ids (under direct identity, the app registrations' ids, which are a token's
    `azp`) as the platform publishes them; the writer's is the one the invoker mints grants for.
    """
    return [
        ctx.ssm_value(stack, f"gateway/use-case-clients/{name}/{client}/client-id")
        for client in ("reader", "writer")
    ]


def writes(sap) -> dict[str, list[str]]:
    """The operations a proposal may make (`proposal.OPS`) on each system the access row lets
    the use case write."""
    return {
        system: [op for op in ops if op in proposal.OPS]
        for system, ops in sorted(sap.writes.items())
        if any(op in proposal.OPS for op in ops)
    }


def write_tools(sap) -> list[str]:
    from sap_layer.names import WRITE_TOOLS

    return [
        sap.tool(s, WRITE_TOOLS[op]) for s, ops in writes(sap).items() for op in ops
    ]


def agent_env(ctx, name: str, *, allowed: dict) -> dict[str, str]:
    return {
        "PROPOSALS_TABLE": ctx.ssm_ref(f"use-cases/{name}/proposals-table"),
        "APPROVALS_ALLOWED": json.dumps(allowed, sort_keys=True),
    }


def agent_options(ctx, name: str, sap, *, allowed: dict) -> dict:
    """`sap_agent`'s keywords for an agent that proposes writes: the `writer` client with read
    and write scopes, the run grant's runtime header admitted, and the approvals environment.

    The model is offered the reads (`tools=`, `AGENT_TOOLS`) and the write tools
    (`APPROVALS_WRITE_TOOLS`); the agent's ApprovalHook pauses each write call until people
    approve it, and the check lets through only the approved write.
    """
    return {
        "client": "writer",
        "scopes": ("read", "write"),
        "headers": [RUNTIME_GRANT_HEADER],
        "env": {
            **agent_env(ctx, name, allowed=allowed),
            "APPROVALS_WRITE_TOOLS": ",".join(write_tools(sap)),
        },
    }


def agent_role_name(ctx, name: str) -> str:
    """The agent runtime's role, as RuntimeStack names it for `sap_agent(name=)`. The
    Proposals table's policy admits its puts by this name, since the agent's stack deploys
    after the table's."""
    return f"{ctx.prefix}-{name}-runtime-role"


def grant_agent(rt, ctx, *, name: str) -> None:
    """The agent's role may put a proposal item with PROPOSAL_ATTRIBUTES, nothing more: no
    decision or consumption attributes, no update or delete, and nothing read back. IAM
    cannot require the item to be new, so the put may replace a stored proposal, and that
    reopens it."""
    role = rt.runtime_role.node.default_child.role_name
    if role != agent_role_name(ctx, name):
        raise ValueError(
            f"{name}: the agent's role is {role}; the Proposals table admits puts from "
            f"{agent_role_name(ctx, name)} alone"
        )
    table = ctx.ssm_value(rt, f"use-cases/{name}/proposals-table")
    rt.runtime_role.add_to_principal_policy(
        iam.PolicyStatement(
            actions=["dynamodb:PutItem"],
            resources=[
                f"arn:{rt.partition}:dynamodb:{rt.region}:{rt.account}:table/{table}"
            ],
            conditions={
                # ForAllValues holds for an absent key, so each key must be present.
                "Null": {
                    "dynamodb:LeadingKeys": "false",
                    "dynamodb:Attributes": "false",
                },
                "ForAllValues:StringLike": {
                    "dynamodb:LeadingKeys": [f"{PROPOSAL_PREFIX}*"]
                },
                "ForAllValues:StringEquals": {
                    "dynamodb:Attributes": list(PROPOSAL_ATTRIBUTES)
                },
                "StringEqualsIfExists": {"dynamodb:ReturnValues": "NONE"},
            },
        )
    )


def _create_stop(stack, name: str, arn: str) -> None:
    """Create the stop parameter, clear, if it does not exist; never overwrite it, and never
    delete it, so neither a deploy nor a stack deletion lifts a stop that stands."""
    call = cr.AwsSdkCall(
        service="SSM",
        action="putParameter",
        parameters={
            "Name": name,
            "Value": json.dumps({"stands": False}),
            "Type": "String",
            "Overwrite": False,
        },
        physical_resource_id=cr.PhysicalResourceId.of(name),
        ignore_error_codes_matching="ParameterAlreadyExists",
    )
    cr.AwsCustomResource(
        stack,
        "EmergencyStopCreate",
        on_create=call,
        on_update=call,
        policy=cr.AwsCustomResourcePolicy.from_statements(
            [iam.PolicyStatement(actions=["ssm:PutParameter"], resources=[arn])]
        ),
        install_latest_aws_sdk=False,
    )


def _alert_on_stop(stack, ctx, name: str) -> None:
    """Alarm on the ops topic within five minutes of any write to the stop parameter, a pull,
    a clear or a deletion, by anyone. The rule sees CloudTrail's management events only while a
    trail logs them (the platform's security stack, or an organization trail); its queue keeps
    each event, naming the call and the principal, for 14 days. The topic exists: approvals
    need the SAP layer, whose manifest asks for it (`alarm_topic`)."""
    queue = sqs.Queue(
        stack,
        "EmergencyStopWrites",
        encryption=sqs.QueueEncryption.SQS_MANAGED,
        enforce_ssl=True,
        retention_period=cdk.Duration.days(14),
    )
    names = [name]
    events.Rule(
        stack,
        "EmergencyStopWritten",
        description=f"{name}: the emergency stop was written",
        event_pattern=events.EventPattern(
            source=["aws.ssm"],
            detail_type=["AWS API Call via CloudTrail"],
            detail={
                "eventSource": ["ssm.amazonaws.com"],
                "eventName": _SSM_WRITES,
                "$or": [
                    {"requestParameters": {"name": names}},
                    {"requestParameters": {"names": names}},
                ],
            },
        ),
        targets=[targets.SqsQueue(queue)],
    )
    alarm = cloudwatch.Alarm(
        stack,
        "EmergencyStopWrittenAlarm",
        alarm_description=f"{name}: the emergency stop was written; read the "
        "EmergencyStopWrites queue for who and how",
        metric=queue.metric_number_of_messages_sent(period=cdk.Duration.minutes(5)),
        threshold=1,
        evaluation_periods=1,
        comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
    )
    alarm.add_alarm_action(
        cw_actions.SnsAction(
            sns.Topic.from_topic_arn(
                stack, "EmergencyStopOpsTopic", ctx.ssm_value(stack, "ops-topic/arn")
            )
        )
    )


@dataclass(frozen=True)
class Approvals:
    proposals: dynamodb.Table
    grants: dynamodb.Table
    fn: _lambda.Function
    stop_parameter_name: str


def _table(stack, ctx, id: str, key: str, ttl: str | None = None) -> dynamodb.Table:
    # Unnamed: CloudFormation will not replace a custom-named table on a key change.
    return dynamodb.Table(
        stack,
        id,
        partition_key=dynamodb.Attribute(name=key, type=dynamodb.AttributeType.STRING),
        billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
        point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
            point_in_time_recovery_enabled=True
        ),
        encryption=dynamodb.TableEncryption.AWS_MANAGED,
        time_to_live_attribute=ttl,
        deletion_protection=ctx.production,
        removal_policy=cdk.RemovalPolicy.RETAIN
        if ctx.production
        else cdk.RemovalPolicy.DESTROY,
    )


def approvals_routes(
    stack,
    ctx,
    *,
    name: str,
    console,
    allowed: dict,
    approvals_required: int = 1,
    self_approval: bool = False,
    hooks: Hooks | None = None,
    approvers_group: str | None = None,
    admins_group: str | None = None,
) -> Approvals:
    """The approvals part on `console`, the web app a `starter_console(agent=...)` built.

    `approvers_group` names the group whose members approve and deny, `<name>-...`, which the
    use case creates (or maps in `identity.group_map`); its members must also be in
    `<name>-users`, as every route admits only them. Unset, every user may.

    `admins_group` names the group whose members clear the emergency stop, a `<name>-` group
    the use case already has. Unset, this creates `<name>-admins` and uses it. Its members
    must also be in `<name>-users`.
    """
    from sap_layer import access

    require_check(ctx.platform, name)
    runs = console.runs
    if runs is None or console.authorizer is None:
        raise ValueError(
            f"{name}: approvals need the starter app's agent (starter_console(agent=))"
        )
    if not isinstance(approvals_required, int) or approvals_required < 1:
        raise ValueError(f"{name}: approvals_required is a whole number, 1 or more")
    if approvers_group is not None and not approvers_group.startswith(f"{name}-"):
        raise ValueError(f"{name}: approvers_group must start with {name}-")
    if admins_group is not None and not admins_group.startswith(f"{name}-"):
        raise ValueError(f"{name}: admins_group must start with {name}-")
    if admins_group is None:
        admins_group = f"{name}-admins"
        cognito.CfnUserPoolGroup(
            stack,
            "AdminsGroup",
            user_pool_id=ctx.ssm_value(stack, "auth/user-pool-id"),
            group_name=admins_group,
            description=f"{name}: may clear the emergency stop",
        )
    proposals = _table(stack, ctx, "Proposals", "proposal_id")
    proposals.add_global_secondary_index(
        index_name=SUBJECT_INDEX,
        partition_key=dynamodb.Attribute(
            name="subject_key", type=dynamodb.AttributeType.STRING
        ),
        sort_key=dynamodb.Attribute(
            name="created_at", type=dynamodb.AttributeType.NUMBER
        ),
        projection_type=dynamodb.ProjectionType.KEYS_ONLY,
    )
    grants = _table(stack, ctx, "RunGrants", "run_id", ttl="expires_at")
    ssm.StringParameter(
        stack,
        "Out-proposals-table",
        parameter_name=f"{ctx.ssm_prefix}/use-cases/{name}/proposals-table",
        string_value=proposals.table_name,
    )

    stop_name = stop_parameter(ctx, name)
    # The stack's own partition, Region and account, as the shared-role guard admits them.
    stop_arn = (
        f"arn:{cdk.Aws.PARTITION}:ssm:{cdk.Aws.REGION}:{cdk.Aws.ACCOUNT_ID}"
        f":parameter{stop_name}"
    )

    read_stop = iam.PolicyStatement(actions=["ssm:GetParameter"], resources=[stop_arn])
    _create_stop(stack, stop_name, stop_arn)
    _alert_on_stop(stack, ctx, stop_name)

    env = {
        "PROJECT_NAME": ctx.project,
        "ENVIRONMENT": ctx.environment,
        "USE_CASE": name,
        "CONSOLE_CLIENT_ID": console.client.user_pool_client_id,
        "USERS_GROUP": console.users_group,
        # Unset, every user approves, as the web app admits them all.
        **({"APPROVERS_GROUP": approvers_group} if approvers_group else {}),
        "ADMINS_GROUP": admins_group,
        "CONSOLE_URL": console.url,
        "PROPOSALS_TABLE": proposals.table_name,
        "GRANTS_TABLE": grants.table_name,
        "INVOKER_FUNCTION_NAME": runs.invoker.function_name,
        PARAMETER_ENV: stop_name,
        MISSING_STANDS_ENV: "true",
        "APPROVALS_REQUIRED": str(approvals_required),
        "SELF_APPROVAL": "true" if self_approval else "false",
        "APPROVALS_ALLOWED": json.dumps(allowed, sort_keys=True),
        # A decision hands the invoker the decider's token, which the resume acts with.
        **({"FORWARD_USER_TOKEN": "true"} if runs.forwards_user_token else {}),
    }
    extra = hooks.env() if hooks else {}
    # A hook's environment adds to the approvals' own; it never loosens one of them.
    taken = sorted(set(extra) & {*env, "WRITER_CLIENT_ID"})
    if taken:
        raise ValueError(f"{name}: hooks may not set {', '.join(taken)}")
    fn = uc_function(
        stack,
        "ApprovalsApi",
        ctx,
        FUNCTIONS,
        handler="approvals_api.handler",
        layers=hooks.layers if hooks else (),
        timeout=30,
        environment={**env, **extra},
    )
    # The store: read and decide a proposal, find the newest on its subject; the stop's
    # revocation scans and deletes every grant.
    proposals.grant(fn, "dynamodb:GetItem", "dynamodb:Query", "dynamodb:UpdateItem")
    grants.grant(fn, "dynamodb:Scan", "dynamodb:DeleteItem")
    runs.invoker.grant_invoke(fn)
    fn.add_to_role_policy(
        iam.PolicyStatement(
            actions=["ssm:GetParameter", "ssm:PutParameter"], resources=[stop_arn]
        )
    )

    applications = callers(stack, ctx, name)
    writer = applications[1]
    for key, value in (
        ("PROPOSALS_TABLE", proposals.table_name),
        ("GRANTS_TABLE", grants.table_name),
        ("WRITER_CLIENT_ID", writer),
        (PARAMETER_ENV, stop_name),
        (MISSING_STANDS_ENV, "true"),
    ):
        runs.invoker.add_environment(key, value)
    proposals.grant(
        runs.invoker, "dynamodb:GetItem", "dynamodb:Query", "dynamodb:UpdateItem"
    )
    grants.grant(runs.invoker, "dynamodb:PutItem", "dynamodb:DeleteItem")
    runs.invoker.add_to_role_policy(read_stop)
    runs.fn.add_environment(PARAMETER_ENV, stop_name)
    # The deploy creates the parameter (_create_stop), so a missing one was deleted: it stands.
    runs.fn.add_environment(MISSING_STANDS_ENV, "true")
    runs.fn.add_to_role_policy(read_stop)

    role = access.interceptor_role(stack, ctx, name)
    # Only the invoker mints a grant, whatever IAM grants elsewhere in the account; only it,
    # the stop and the check, which spends a grant on its write, delete one. A table's own
    # policy cannot name its ARN (CDK: circular reference).
    grants.add_to_resource_policy(
        iam.PolicyStatement(
            sid="OnlyTheInvokerWritesGrants",
            effect=iam.Effect.DENY,
            principals=[iam.AnyPrincipal()],
            actions=[
                "dynamodb:PutItem",
                "dynamodb:UpdateItem",
                "dynamodb:BatchWriteItem",
                "dynamodb:PartiQLInsert",
                "dynamodb:PartiQLUpdate",
            ],
            resources=["*"],
            conditions={
                "ArnNotEquals": {"aws:PrincipalArn": runs.invoker.role.role_arn}
            },
        )
    )
    grants.add_to_resource_policy(
        iam.PolicyStatement(
            sid="OnlyTheInvokerTheStopAndTheCheckDeleteGrants",
            effect=iam.Effect.DENY,
            principals=[iam.AnyPrincipal()],
            actions=["dynamodb:DeleteItem", "dynamodb:PartiQLDelete"],
            resources=["*"],
            conditions={
                "ArnNotEquals": {
                    "aws:PrincipalArn": [
                        runs.invoker.role.role_arn,
                        fn.role.role_arn,
                        role.role_arn,
                    ]
                }
            },
        )
    )
    # The agent only puts a proposal; only the approvals API and the invoker decide one, so no
    # other principal in the account changes its decision or approvers.
    proposals.add_to_resource_policy(
        iam.PolicyStatement(
            sid="OnlyTheAgentPutsProposals",
            effect=iam.Effect.DENY,
            principals=[iam.AnyPrincipal()],
            actions=["dynamodb:PutItem"],
            resources=["*"],
            conditions={
                "ArnNotEquals": {
                    "aws:PrincipalArn": (
                        f"arn:{cdk.Aws.PARTITION}:iam::{cdk.Aws.ACCOUNT_ID}:role/"
                        f"{agent_role_name(ctx, name)}"
                    )
                }
            },
        )
    )
    proposals.add_to_resource_policy(
        iam.PolicyStatement(
            sid="OnlyTheApprovalsAndTheInvokerDecideProposals",
            effect=iam.Effect.DENY,
            principals=[iam.AnyPrincipal()],
            actions=[
                "dynamodb:UpdateItem",
                "dynamodb:DeleteItem",
                "dynamodb:BatchWriteItem",
                "dynamodb:PartiQLInsert",
                "dynamodb:PartiQLUpdate",
                "dynamodb:PartiQLDelete",
            ],
            resources=["*"],
            conditions={
                "ArnNotEquals": {
                    "aws:PrincipalArn": [runs.invoker.role.role_arn, fn.role.role_arn]
                }
            },
        )
    )

    settings = ssm.StringParameter(
        stack,
        "ApprovalsCheck",
        parameter_name=f"{ctx.ssm_prefix}/use-cases/{name}/approvals-check",
        description=access.trusted_description(stack),
        string_value=stack.to_json_string(
            {
                "grants_table": grants.table_name,
                "callers": applications,
                "stop_parameter": stop_name,
                "stop_missing_stands": True,
            }
        ),
    )
    settings.grant_read(role)
    grants.grant(role, "dynamodb:GetItem", "dynamodb:DeleteItem")
    role.add_to_principal_policy(read_stop)

    integration = apigw.LambdaIntegration(fn)
    auth = {
        "authorizer": console.authorizer,
        "authorization_type": apigw.AuthorizationType.COGNITO,
    }
    one = console.api.root.add_resource("proposals").add_resource("{proposal_id}")
    one.add_method("GET", integration, **auth)
    for verb in ("approve", "deny"):
        one.add_resource(verb).add_method("POST", integration, **auth)
    stop = console.api.root.add_resource(
        "stop",
        default_cors_preflight_options=apigw.CorsOptions(
            allow_origins=[console.url],
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", "Authorization"],
        ),
    )
    for method in ("GET", "POST", "DELETE"):
        stop.add_method(method, integration, **auth)
    return Approvals(proposals, grants, fn, stop_name)
