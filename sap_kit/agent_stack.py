# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""A use case's agent on AgentCore Runtime, with the wiring every SAP agent repeats.

`sap_agent` wraps the platform's `RuntimeStack` (the remote arm64 build of `source_dir`,
the scoped role, the model allowlist and the guardrail deny) as the stack
`<prefix>-uc-<name>-agent` (or `stack_id`, an existing stack's name, so a use case moving
onto the kit keeps its runtime), which deploys after the use case's main stack. It adds:

- inbound: the runtime's authorizer admits the reader client alone, the invoker's
  (`sap_kit/runs/run_invoker.py`), or the `callers` given, and allowlists the
  delegated-identity header, which `sap_kit/agent/identity.py` believes only from those
  clients. Whoever holds such a client's secret may name any person to the runtime: the
  web app's API function, the runs function, the invoker, an operator running `verify.py`,
  and the agent itself through its own token-vault provider while `client` is the reader. Add no other client while the
  header is allowlisted;
- outbound: the Gateway as the use case's `client` (`reader` by default), from a token-vault
  provider of its own, `<prefix>-<name>-agent`, with that client's `scopes`, and
  `AGENT_TOOLS`, the full names of the tools the agent offers its model (optional);
- Memory: the platform's, under the actor prefix `uc-<name>:`, and the key's grant through
  AgentCore when the platform encrypts it (`security.cloudtrail_alerting`);
- the run events: the use case's channel (`sap_kit.webapp_runs`), the publish grant, and
  the namespace its lost copies are counted in;
- the models: `MODEL_ID` is `agents.model_id`, else Claude Sonnet 5.5's inference profile
  in this Region; `models` adds or replaces other variables, each refused at synth outside
  `agents.allowed_models`;
- the guardrail floor, through `ctx.runtime_kwargs()`.

It returns the `RuntimeStack`: `runtime_role` for the use case's own grants, `runtime` for
property overrides.

Under direct identity `callers` is required: the authorizer pins them as the audience and
admits no Cognito client, the container sets `RUNTIME_DELEGATING_ONLY` so it re-checks
`azp`, and `GATEWAY_SCOPES` is the platform app's `.default`, whatever `scopes` says.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import aws_cdk as cdk
from aws_cdk import aws_bedrockagentcore as agentcore
from aws_cdk import aws_iam as iam

from infra_utils.use_case_context import UseCaseContext
from sap_kit.names import credential_provider_name, inference_profile, runtime_component
from sap_kit.webapp_runs import NAMESPACE, Hooks, RunEvents
from sap_kit.webapp_runs import run_events as _run_events
from stacks.runtime_stack import RuntimeStack

DELEGATED_IDENTITY_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-User-Identity"  # publication-gate: allow wording
DEFAULT_MODEL = "anthropic.claude-sonnet-5-5"


def sap_agent(
    app: cdk.App,
    ctx: UseCaseContext,
    *,
    name: str,
    source_dir: Path,
    tools: Sequence[str] = (),
    client: str = "reader",
    scopes: Sequence[str] = ("read",),
    callers: Sequence[str] | None = None,
    headers: Sequence[str] = (),
    env: Mapping[str, str] | None = None,
    models: Mapping[str, str] | None = None,
    guardrail_policy: dict | None = None,
    run_events: bool = True,
    stack_id: str | None = None,
) -> RuntimeStack:
    """The runtime stack for `name`'s agent, built from `source_dir` (its Dockerfile)."""
    if not ctx.cognito_issuer_url:
        raise ValueError(f"{name}: the agent needs the platform's issuer; require auth")
    runtime_component(ctx.project, ctx.environment, name)
    provider = credential_provider_name(ctx.prefix, name)
    clients = f"gateway/use-case-clients/{name}"
    direct = ctx.platform.identity.mode == "direct"
    if direct and not callers:
        raise ValueError(
            f"{name}: under direct identity the agent needs its callers' app ids (callers=)"
        )
    callers = list(callers or [ctx.ssm_ref(f"{clients}/reader/client-id")])
    authorizer = (
        {"cognito_allowed_clients": [], "allowed_audience": callers}
        if direct
        else {"cognito_allowed_clients": callers}
    )
    gateway_scopes = (
        f"{ctx.platform.identity.client_id}/.default"
        if direct
        else " ".join(f"uc-{name}/{s}" for s in scopes)
    )
    tiers = {
        "MODEL_ID": ctx.model_id or inference_profile(DEFAULT_MODEL, ctx.region),
        **(models or {}),
    }
    outside = sorted(
        f"{k}={v}"
        for k, v in tiers.items()
        if ctx.allowed_models and v not in ctx.allowed_models
    )
    if outside:
        raise ValueError(
            f"{name}: {', '.join(outside)} not in agents.allowed_models. Add them there, "
            "or set agents.model_id to an allowed model."
        )
    kit_env = {
        *tiers,
        "MEMORY_ID",
        "MEMORY_ACTOR_PREFIX",
        "GATEWAY_URL",
        "GATEWAY_CREDENTIAL_PROVIDER_NAME",
        "GATEWAY_SCOPES",
        "AGENT_TOOLS",
        "RUNTIME_JWT_DISCOVERY_URL",
        "RUNTIME_DELEGATING_CLIENTS",
        "RUNTIME_DELEGATING_ONLY",
        "METRICS_NAMESPACE",
        "RUN_EVENTS_HTTP_DOMAIN",
        "RUN_EVENTS_NAMESPACE",
    }
    taken = sorted(k for k in env or () if k in kit_env or k.startswith("MODEL_ID"))
    if taken:
        raise ValueError(
            f"{name}: env= sets {', '.join(taken)}, which sap_agent owns "
            "(models= sets the MODEL_ID variables)."
        )
    metrics = f"{ctx.prefix}/{name}"
    issuer = ctx.cognito_issuer_url
    rt = RuntimeStack(
        app,
        stack_id or f"{ctx.prefix}-uc-{name}-agent",
        project_name=ctx.project,
        environment=ctx.environment,
        component_name=name,
        source_dir=str(source_dir),
        protocol="AGUI",
        **authorizer,
        extra_request_headers=[DELEGATED_IDENTITY_HEADER, *headers],
        credential_provider_names=[provider],
        memory_actor_prefix=f"uc-{name}:",
        guardrail_policy=guardrail_policy,
        extra_env_vars={
            **tiers,
            "MEMORY_ID": ctx.ssm_ref("memory/memory-id"),
            "GATEWAY_URL": ctx.ssm_ref("gateway/url"),
            "GATEWAY_CREDENTIAL_PROVIDER_NAME": provider,
            "GATEWAY_SCOPES": gateway_scopes,
            **({"AGENT_TOOLS": ",".join(tools)} if tools else {}),
            "RUNTIME_JWT_DISCOVERY_URL": f"{issuer}/.well-known/openid-configuration",
            "RUNTIME_DELEGATING_CLIENTS": ",".join(callers),
            **({"RUNTIME_DELEGATING_ONLY": "true"} if direct else {}),
            "METRICS_NAMESPACE": metrics,
            **(
                {
                    "RUN_EVENTS_HTTP_DOMAIN": ctx.ssm_ref(
                        f"use-cases/{name}/run-events-http-domain"
                    ),
                    "RUN_EVENTS_NAMESPACE": NAMESPACE,
                }
                if run_events
                else {}
            ),
            **(env or {}),
        },
        **ctx.runtime_kwargs(),
        env=ctx.cdk_env,
    )

    agentcore.CfnOAuth2CredentialProvider(
        rt,
        "GatewayClient",
        name=provider,
        credential_provider_vendor="CustomOauth2",
        oauth2_provider_config_input=agentcore.CfnOAuth2CredentialProvider.Oauth2ProviderConfigInputProperty(
            custom_oauth2_provider_config=agentcore.CfnOAuth2CredentialProvider.CustomOauth2ProviderConfigInputProperty(
                oauth_discovery=agentcore.CfnOAuth2CredentialProvider.Oauth2DiscoveryProperty(
                    discovery_url=f"{issuer}/.well-known/openid-configuration"
                ),
                client_id=ctx.ssm_value(rt, f"{clients}/{client}/client-id"),
                # A dynamic reference: the secret never appears in the template or cdk.out.
                client_secret=cdk.SecretValue.secrets_manager(
                    ctx.ssm_value(rt, f"{clients}/{client}/client-secret-name")
                ).unsafe_unwrap(),
            )
        ),
    )

    rt._sap_run_events = run_events
    role = rt.runtime_role
    role.add_to_policy(
        iam.PolicyStatement(
            sid="OwnMetrics",
            actions=["cloudwatch:PutMetricData"],
            resources=["*"],  # PutMetricData takes no resource; the namespace scopes it
            conditions={"StringEquals": {"cloudwatch:namespace": metrics}},
        )
    )
    if run_events:
        api_id = ctx.ssm_value(rt, f"use-cases/{name}/run-events-api-id")
        role.add_to_policy(
            iam.PolicyStatement(
                sid="RunEventsPublish",
                actions=["appsync:EventPublish"],
                resources=[
                    (
                        f"arn:{rt.partition}:appsync:{rt.region}:{rt.account}"
                        f":apis/{api_id}/channelNamespace/{NAMESPACE}"
                    )
                ],
            )
        )
    if ctx.platform.security.cloudtrail_alerting:
        # The platform's Memory is encrypted with the security stack's key, on the caller's
        # identity: without this every CreateEvent fails and a run hangs.
        role.add_to_policy(
            iam.PolicyStatement(
                sid="MemoryKey",
                actions=["kms:Decrypt", "kms:GenerateDataKey*", "kms:DescribeKey"],
                resources=[ctx.ssm_value(rt, "security/kms-key-arn")],
                conditions={
                    "StringEquals": {
                        "kms:ViaService": f"bedrock-agentcore.{rt.region}.amazonaws.com"
                    }
                },
            )
        )
    return rt


def agent_channel(
    rt: RuntimeStack,
    ctx: UseCaseContext,
    *,
    name: str,
    console_client_id: str,
    users_group: str,
    hooks: Hooks | None = None,
    subscribe_id: str = "RunEventsSubscribe",
) -> RunEvents:
    """The run channel in the agent's own stack, for an agent built with `run_events=False`.

    For a use case whose Events API already stands in the agent's stack. The agent's role
    may publish on the `runs` namespace only. The SSM parameters are the keys `run_events`
    always writes, so the API and invoker that read them see no difference.
    """
    if getattr(rt, "_sap_run_events", True):
        raise ValueError(f"{name}: agent_channel needs sap_agent(run_events=False)")
    events = _run_events(
        rt,
        ctx,
        name=name,
        console_client_id=console_client_id,
        users_group=users_group,
        hooks=hooks,
        subscribe_id=subscribe_id,
    )
    events.namespace.grant_publish(rt.runtime_role)
    rt.runtime.add_property_override(
        "EnvironmentVariables.RUN_EVENTS_HTTP_DOMAIN", events.api.http_dns
    )
    rt.runtime.add_property_override(
        "EnvironmentVariables.RUN_EVENTS_NAMESPACE", NAMESPACE
    )
    return events
