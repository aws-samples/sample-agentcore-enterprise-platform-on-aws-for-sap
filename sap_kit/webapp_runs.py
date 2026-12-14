# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""An app's runs: the run channel, `POST /runs` and `/runs/stop`, and the invoker.

Built in the use case's main stack, beside its app's API (`sap_kit.webapp`), or in the
agent's stack through `sap_kit.agent_stack.agent_channel`:

- `run_events`: the use case's own AppSync Events API. The app connects and
  subscribes with an id token from its own client (Cognito, which pins the client) or an
  Entra token addressed to the platform app (direct identity). Every subscribe runs
  `runs/run_subscribe.py`, which holds the web app's client (`aud`, `client_id` or `azp`;
  `azp` alone under direct identity, CONSOLE_CLIENT_CLAIM) and its group (`cognito:groups`; `roles` under direct identity). The agent publishes
  over IAM.
  The API's id and domains go to SSM under `use-cases/<name>/run-events-*`, where the
  agent's stack reads them (`sap_kit.agent_stack`).
- `run_routes`: `POST /runs` and `POST /runs/stop` on the web app's API, behind its
  authorizer (`runs/run_api.py`), and the invoker, which runs the turn on the agent's
  runtime as the reader client (`runs/run_invoker.py`).

One Events API per use case: its Cognito provider pins one app client, quotas count per
API, it has no fixed cost, and removing the use case deletes it.

A use case adds code to these functions with `Hooks`: a module in one of its Lambda layers,
which `RUN_HOOKS` names. It may define

- `may_follow(claims, prefix, subject_id) -> bool`: whether this person may follow
  `/runs/<prefix>/<subject_id>` (`subject_id` is `*` for every run under the prefix), and
  run or stop a run about that subject. `claims` are the token's, with `cognito:groups`
  as one space-separated string. Without it only session channels open.
- `place(subject) -> {"prefix", "session_id"}`: the subject's channel prefix and its runtime
  session id (33 to 100 characters: the agent uses it as its Memory session id, which AgentCore caps at 100). A ValueError refuses the subject with its message.
- `claim(subject, run_id) -> str`: "" once `run_id` holds the subject, else the id of the
  run already holding it.
- `release(subject, run_id)`: free the subject if `run_id` holds it; "" frees whichever
  run does.

A run about a subject needs all four. A hook that will not import, or that raises, refuses.

Any run, with or without a subject, may also use

- `start(claims, body, subject) -> dict`: the run's props, decided from the verified claims
  and the request (an intent, say, which the body only asks for): a JSON object of at most
  4 KB that reaches the agent as `forwardedProps.run.props` and the `grant` hook. An error
  with a `status` of 400 to 499 answers that status in its message, PermissionError 403,
  ValueError 400.
- `grant(run, caller) -> str | None` and `revoke(run, secret)`, in the invoker: mint a new
  turn's run grant in the use case's own table and return its secret, which the run carries
  on `run_grant.RUNTIME_GRANT_HEADER`; drop it when the run ends. `caller` is the forwarded
  person's caller key (`user:<oid>`), else "". A grant hook that raises starts no run.

`run_routes` takes the web app API's authorizer of either kind: the pool's Cognito one, or
under direct identity the use case's own Lambda (TOKEN) authorizer for Entra, whose context
carries the verified claims (`azp`, `sub`, `roles` as a JSON array; `sap_kit/webapp_api.py`).
Under direct identity it needs a `Delegating` client, the one the agent's runtime admits
(`sap_agent(callers=[<its client id>])`); under brokered identity one is optional and stands
in for the reader, whose secret pollers, MCP hosts and `verify.py` also hold. With
`forward_user_token` (direct identity only) the person's verified token rides with each new
turn, and the decider's with each resume after an approval (`approvals_routes`); the agent then needs `sap_agent(headers=[USER_TOKEN_HEADER],
env={"RUNTIME_USER_TOKEN_AUDIENCE": <the platform app>})`. The token rides in the invoker's
asynchronous payload, so the invoker has no failure destination that would keep it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import aws_cdk as cdk
from aws_cdk import aws_apigateway as apigw
from aws_cdk import aws_appsync as appsync
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as _lambda
from aws_cdk import aws_secretsmanager as secretsmanager
from aws_cdk import aws_ssm as ssm

from infra_utils.use_case_context import UseCaseContext
from sap_kit.functions import uc_function
from sap_kit.names import event_api_name

NAMESPACE = "runs"
#: The app's CSP `connect-src` entries for the channel (`ConsoleStack(connect=)`).
CONNECT = (
    "https://*.appsync-api.{region}.amazonaws.com",
    "wss://*.appsync-realtime-api.{region}.amazonaws.com",
)
#: The functions' source: flat modules, and links to the sap_kit files they share.
FUNCTIONS = Path(__file__).resolve().parent / "runs"
INVOKER_TIMEOUT_SECONDS = 900
#: The header a forwarded person's token rides on (`runs/runtime_session.py`).
USER_TOKEN_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-User-Token"


@dataclass(frozen=True)
class Hooks:
    """A use case's run hooks: `module`, importable from one of `layers`."""

    module: str
    layers: Sequence[_lambda.ILayerVersion] = ()
    environment: Mapping[str, str] = field(default_factory=dict)

    def env(self) -> dict[str, str]:
        return {"RUN_HOOKS": self.module, **self.environment}


@dataclass(frozen=True)
class Delegating:
    """The client the run functions reach the agent's runtime as, held by them alone.

    `scope` is what its client_credentials token asks for: under direct identity its own
    `<client_id>/.default`, so the token is good at the runtime and nowhere else.
    `token_url` defaults to the platform's token endpoint (the pool's domain, or Entra's
    under direct identity); any other direct issuer needs it given.
    """

    client_id: str
    secret: secretsmanager.ISecret
    scope: str
    token_url: str = ""


@dataclass(frozen=True)
class RunEvents:
    api: appsync.EventApi
    namespace: appsync.ChannelNamespace
    subscribe: _lambda.Function

    @property
    def config(self) -> dict[str, str]:
        """What the web app's aws-exports.json names the channel by."""
        return {
            "runEventsHttpDomain": self.api.http_dns,
            "runEventsRealtimeDomain": self.api.realtime_dns,
        }


@dataclass(frozen=True)
class RunRoutes:
    events: RunEvents
    fn: _lambda.Function
    invoker: _lambda.Function
    #: The person's token rides with each run, a resume's included (approvals_routes).
    forwards_user_token: bool = False


def _own(name: str, key: str) -> str:
    return f"use-cases/{name}/{key}"


def run_events(
    stack: cdk.Stack,
    ctx: UseCaseContext,
    *,
    name: str,
    console_client_id: str,
    users_group: str,
    hooks: Hooks | None = None,
    subscribe_id: str = "RunEventsSubscribe",
) -> RunEvents:
    """The use case's run channel and its subscribe check.

    `subscribe_id` is the check function's construct id; its data source is
    `<subscribe_id>Source`.
    """
    direct = ctx.platform.identity.mode == "direct"
    user = (
        appsync.AppSyncAuthorizationType.OIDC
        if direct
        else appsync.AppSyncAuthorizationType.USER_POOL
    )
    if direct:
        # AppSync checks the issuer and that `aud` is the platform app; the use
        # case's own app (`azp`) is the subscribe check's to hold.
        user_auth = appsync.AppSyncAuthProvider(
            authorization_type=user,
            open_id_connect_config=appsync.AppSyncOpenIdConnectConfig(
                oidc_provider=ctx.platform.identity.direct_issuer_url,
                client_id=ctx.platform.identity.client_id,
            ),
        )
    else:
        pool = cognito.UserPool.from_user_pool_id(
            stack, "RunEventsPool", ctx.ssm_value(stack, "auth/user-pool-id")
        )
        user_auth = appsync.AppSyncAuthProvider(
            authorization_type=user,
            cognito_config=appsync.AppSyncCognitoConfig(
                user_pool=pool,
                # The pool is shared: only the web app's own client connects.
                app_id_client_regex=console_client_id,
            ),
        )
    api = appsync.EventApi(
        stack,
        "RunEvents",
        api_name=event_api_name(ctx.prefix, name),
        authorization_config=appsync.EventApiAuthConfig(
            auth_providers=[
                appsync.AppSyncAuthProvider(
                    authorization_type=appsync.AppSyncAuthorizationType.IAM
                ),
                user_auth,
            ],
            connection_auth_mode_types=[user],
            default_subscribe_auth_mode_types=[user],
            default_publish_auth_mode_types=[appsync.AppSyncAuthorizationType.IAM],
        ),
    )
    check = uc_function(
        stack,
        subscribe_id,
        ctx,
        FUNCTIONS,
        handler="run_subscribe.handler",
        layers=hooks.layers if hooks else (),
        timeout=10,
        environment={
            "CONSOLE_CLIENT_ID": console_client_id,
            "USERS_GROUP": users_group,
            **(
                {"GROUP_CLAIMS": "roles", "CONSOLE_CLIENT_CLAIM": "azp"}
                if direct
                else {}
            ),
            **(hooks.env() if hooks else {}),
        },
    )
    namespace = api.add_channel_namespace(
        "Runs",
        channel_namespace_name=NAMESPACE,
        subscribe_handler_config=appsync.HandlerConfig(
            direct=True,
            data_source=api.add_lambda_data_source(f"{subscribe_id}Source", check),
            lambda_invoke_type=appsync.LambdaInvokeType.REQUEST_RESPONSE,
        ),
    )
    for key, value in (
        ("run-events-api-id", api.api_id),
        ("run-events-http-domain", api.http_dns),
        ("run-events-realtime-domain", api.realtime_dns),
    ):
        ssm.StringParameter(
            stack,
            f"Out-{key}",
            parameter_name=f"{ctx.ssm_prefix}/{_own(name, key)}",
            string_value=value,
        )
    return RunEvents(api, namespace, check)


def _grant_reader(
    stack: cdk.Stack,
    ctx: UseCaseContext,
    name: str,
    fn: _lambda.Function,
    arn_param: str,
) -> None:
    """What reaching the runtime as the reader takes: its parameters, its secret, the ARN."""
    base = f"arn:{stack.partition}:ssm:{stack.region}:{stack.account}:parameter"
    clients = f"gateway/use-case-clients/{name}/reader"
    fn.add_to_role_policy(
        iam.PolicyStatement(
            actions=["ssm:GetParameter"],
            resources=[
                f"{base}{ctx.ssm_prefix}/gateway/url",
                f"{base}{ctx.ssm_prefix}/auth/domain-url",
                f"{base}{ctx.ssm_prefix}/{clients}/client-id",
                f"{base}{ctx.ssm_prefix}/{clients}/client-secret-name",
                f"{base}{arn_param}",
            ],
        )
    )
    secret = ctx.ssm_value(stack, f"{clients}/client-secret-name")
    fn.add_to_role_policy(
        iam.PolicyStatement(
            actions=["secretsmanager:GetSecretValue"],
            resources=[
                (
                    f"arn:{stack.partition}:secretsmanager:{stack.region}:{stack.account}"
                    f":secret:{secret}-??????"
                )
            ],
        )
    )


def _token_url(stack: cdk.Stack, ctx: UseCaseContext, delegating: Delegating) -> str:
    if delegating.token_url:
        return delegating.token_url
    identity = ctx.platform.identity
    if identity.mode != "direct":
        return ctx.ssm_value(stack, "auth/domain-url") + "/oauth2/token"
    if getattr(identity, "idp", "") == "entra_id":
        return (
            f"https://login.microsoftonline.com/{identity.tenant_id}/oauth2/v2.0/token"
        )
    raise ValueError("Delegating(token_url=) is required for this direct issuer")


def _check_identity(
    name: str,
    ctx: UseCaseContext,
    console_client_id: str,
    delegating: Delegating | None,
    forward_user_token: bool,
) -> None:
    """Refuse at synth a setup whose checks could not hold."""
    direct = ctx.platform.identity.mode == "direct"
    if forward_user_token and not direct:
        raise ValueError(f"{name}: forward_user_token is for direct identity only")
    if direct and delegating is None:
        raise ValueError(
            f"{name}: under direct identity the run routes need a delegating client "
            "(delegating=), the one the agent's runtime admits"
        )
    # Every Entra token for the API names the platform app in `aud`, so an app client
    # equal to it would admit any app in the tenant (webapp_api.admitted).
    if direct and console_client_id == ctx.platform.identity.client_id:
        raise ValueError(
            f"{name}: console_client_id is the platform app; name the use case's own app"
        )


def run_routes(
    stack: cdk.Stack,
    ctx: UseCaseContext,
    *,
    name: str,
    events: RunEvents,
    rest: apigw.RestApi,
    authorizer: apigw.IAuthorizer,
    console_client_id: str,
    users_group: str,
    console_url: str,
    agent: str,
    hooks: Hooks | None = None,
    delegating: Delegating | None = None,
    forward_user_token: bool = False,
) -> RunRoutes:
    """`POST /runs` and `/runs/stop` on `rest`, and the invoker for runtime `agent`."""
    _check_identity(name, ctx, console_client_id, delegating, forward_user_token)
    direct = ctx.platform.identity.mode == "direct"
    layers = hooks.layers if hooks else ()
    arn_param = f"{ctx.ssm_prefix}/runtimes/{agent}/arn"
    common = {
        "PROJECT_NAME": ctx.project,
        "ENVIRONMENT": ctx.environment,
        "USE_CASE": name,
        "RUNTIME_ARN_PARAMETER": arn_param,
        **(hooks.env() if hooks else {}),
        **(
            {
                "DELEGATING_CLIENT_ID": delegating.client_id,
                "DELEGATING_SECRET_ARN": delegating.secret.secret_arn,
                "DELEGATING_SCOPE": delegating.scope,
                "DELEGATING_TOKEN_URL": _token_url(stack, ctx, delegating),
            }
            if delegating
            else {}
        ),
        # The invoker refuses a resume without the token of the person who decided.
        **({"FORWARD_USER_TOKEN": "true"} if forward_user_token else {}),
    }
    invoker = uc_function(
        stack,
        "RunInvoker",
        ctx,
        FUNCTIONS,
        handler="run_invoker.handler",
        layers=layers,
        timeout=INVOKER_TIMEOUT_SECONDS,
        # A failed run is told on its channel; a retry would run it twice. No failure
        # destination either: the event can carry a person's token.
        retry_attempts=0,
        environment={
            **common,
            "RUN_EVENTS_HTTP_DOMAIN": events.api.http_dns,
            "RUN_EVENTS_NAMESPACE": NAMESPACE,
        },
    )
    events.namespace.grant_publish(invoker)
    fn = uc_function(
        stack,
        "Runs",
        ctx,
        FUNCTIONS,
        handler="run_api.handler",
        layers=layers,
        timeout=30,
        environment={
            **common,
            "CONSOLE_CLIENT_ID": console_client_id,
            "USERS_GROUP": users_group,
            "CONSOLE_URL": console_url,
            "INVOKER_FUNCTION_NAME": invoker.function_name,
            **(
                {"GROUP_CLAIMS": "roles", "CONSOLE_CLIENT_CLAIM": "azp"}
                if direct
                else {}
            ),
        },
    )
    invoker.grant_invoke(fn)
    for function in (fn, invoker):
        if delegating is None:
            _grant_reader(stack, ctx, name, function, arn_param)
            continue
        delegating.secret.grant_read(function)
        function.add_to_role_policy(
            iam.PolicyStatement(
                actions=["ssm:GetParameter"],
                resources=[
                    (
                        f"arn:{stack.partition}:ssm:{stack.region}:{stack.account}"
                        f":parameter{arn_param}"
                    )
                ],
            )
        )
    integration = apigw.LambdaIntegration(fn)
    runs = rest.root.add_resource("runs")
    for resource in (runs, runs.add_resource("stop")):
        # The method's type follows the authorizer: Cognito, or a use case's TOKEN one.
        resource.add_method("POST", integration, authorizer=authorizer)
    return RunRoutes(events, fn, invoker, forward_user_token)
