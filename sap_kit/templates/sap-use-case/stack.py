# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""{{name}} — {{summary}}

Scaffolded from sap_kit/templates/sap-use-case/. It reads SAP through the SAP
layer (layers/sap/) and writes nothing. Its stack `<prefix>-uc-{{name}}` holds
what is this use case's own on the layer:

- its claim, `layers/sap/claims/{{name}}`: its `reader` client reads every system
  its `layers.sap.access.{{name}}` row allows, and writes nothing;
- with Cedar on, a read permit per system on that system's target, keyed on
  `uc-{{name}}/read`.

`sap_kit.agent_stack.sap_agent` builds `<prefix>-uc-{{name}}-agent` from `agent/`: an agent
that reads SAP as the reader client with the SAP layer's read tools on the systems the claim
reads, and writes nothing. It needs brokered identity (Cognito).

Add what the use case does beside them. A write needs more than a claim; see
sap_kit/skills/dev-add-sap-use-case/SKILL.md before adding one.
# {{#app}}

With its starter app (`usecase new --with app`), `sap_kit.webapp` also builds
`<prefix>-uc-{{name}}-console` and, in the main stack, sign-in, the web app's API around
`frontend/` and `api/`, which this use case owns, and the chat's backend: the run channel,
`POST /runs` and the invoker (`sap_kit/webapp_runs.py`). The API reads SAP as the reader
client.
# {{/app}}
# {{#approvals}}

With approvals (`usecase new --with app --with approvals`) the claim writes too, as the
`writer` client: what the access row lets it write on its systems, governed by this use case's
own interceptor check, `{{module}}_check/` (sap_kit/approvals_check.py), which lets through only
the write a person approved; `{{module}}_check/allowed.py` lists what it may write. The model
may call the write tools, and the agent's hook (agent/kit/approvals.py) pauses each call as a
proposal until people approve it. `sap_kit.approvals` adds the proposals, the run grants
and the emergency stop to the web app's API; `approvals_required` in this use case's
platform.yaml settings is how many people approve each proposal.
# {{/approvals}}
"""

from pathlib import Path

import aws_cdk as cdk
from sap_layer import access
from sap_layer.names import LISTED_READ_TOOLS

from infra_utils.use_case_context import UseCaseContext
from sap_kit.agent_stack import sap_agent

NAME = "{{name}}"
# {{#approvals}}
#: The check package; its allowed.py is what the agent may propose and the check lets through.
CHECK = Path(__file__).resolve().parent / "{{module}}_check"
# {{/approvals}}


def build(app, ctx: UseCaseContext, config: dict) -> None:
    """Entry point the platform calls for each enabled use case."""
    stack = cdk.Stack(app, f"{ctx.prefix}-uc-{NAME}", env=ctx.cdk_env)
    sap = access.SapAccess(ctx, NAME)
    # {{^approvals}}
    reader = ctx.ssm_value(stack, f"gateway/use-case-clients/{NAME}/reader/client-id")
    sap.claim(stack, callers=[reader], read=sap.reads)
    # {{/approvals}}
    # {{#approvals}}
    from sap_kit import approvals

    approvals.require_check(ctx.platform, NAME)
    allowed, _ = approvals.allowed(CHECK)
    # The reader and the writer: the layer passes a governed write, so the check gates both,
    # and its settings name the same two (approvals_routes).
    sap.claim(
        stack,
        callers=approvals.callers(stack, ctx, NAME),
        read=sap.reads,
        write=approvals.writes(sap),
        governed_by=approvals.check_package(NAME),
    )
    # {{/approvals}}
    if ctx.platform.security.cedar.enabled:
        # Brokered (Cognito) identity: the permit keys on the token's scope. Under
        # identity.mode direct, pass principals=, the app ids each scope admits.
        # {{^approvals}}
        sap.permits(stack, read=sap.reads, scope_prefix=f"uc-{NAME}")
        # {{/approvals}}
        # {{#approvals}}
        sap.permits(
            stack,
            read=sap.reads,
            write=approvals.writes(sap),
            scope_prefix=f"uc-{NAME}",
        )
        # {{/approvals}}
    # The agent: the SAP layer's read tools on every system the claim reads.
    sap_agent(
        app,
        ctx,
        name=NAME,
        source_dir=Path(__file__).resolve().parent / "agent",
        tools=[sap.tool(s, t) for s in sap.reads for t in LISTED_READ_TOOLS],
        # {{#approvals}}
        # The writer client, and the write tools that the agent's hook holds for approval.
        **approvals.agent_options(ctx, NAME, sap, allowed=allowed),
        # {{/approvals}}
        # {{^app}}
        run_events=False,  # no app, so no run channel to publish on
        # {{/app}}
    )
    # {{#approvals}}
    # The agent's role may put a new proposal, and nothing else on the approvals tables.
    approvals.grant_agent(
        app.node.find_child(f"{ctx.prefix}-uc-{NAME}-agent"), ctx, name=NAME
    )
    # {{/approvals}}
    # {{#app}}
    _console(app, stack, ctx, sap)


def _console(app, stack: cdk.Stack, ctx: UseCaseContext, sap) -> None:
    """The starter app. Add a route to `routes` and its branch in api/index.py."""
    from aws_cdk import aws_iam as iam

    from sap_kit.webapp import starter_console

    root = Path(__file__).resolve().parent
    web = starter_console(
        app,
        stack,
        ctx,
        name=NAME,
        root=root,
        routes=["systems", "services"],
        agent=NAME,
    )
    # The API reads SAP as the reader client: its SSM parameters and its secret.
    base = f"arn:{stack.partition}:ssm:{stack.region}:{stack.account}:parameter{ctx.ssm_prefix}"
    clients = f"gateway/use-case-clients/{NAME}/reader"
    web.fn.add_to_role_policy(
        iam.PolicyStatement(
            actions=["ssm:GetParameter"],
            resources=[
                f"{base}/gateway/url",
                f"{base}/auth/domain-url",
                f"{base}/{clients}/*",
                f"{base}/layers/sap/claims/{NAME}",
                f"{base}/layers/sap/systems",
            ],
        )
    )
    secret = ctx.ssm_value(stack, f"{clients}/client-secret-name")
    web.fn.add_to_role_policy(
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
    # {{#approvals}}
    # Proposals, run grants and the emergency stop on the web app's API.
    from aws_cdk import aws_cognito as cognito

    from sap_kit import approvals

    # Only its members approve and deny, so whoever starts a run is not by default someone
    # who may approve its writes. Its members must also be in {{name}}-users.
    approvers = f"{NAME}-approvers"
    cognito.CfnUserPoolGroup(
        stack,
        "ApproversGroup",
        user_pool_id=ctx.ssm_value(stack, "auth/user-pool-id"),
        group_name=approvers,
        description=f"{NAME}: may approve and deny proposed SAP writes",
    )
    settings = ctx.platform.use_cases.get(NAME) or {}
    approvals.approvals_routes(
        stack,
        ctx,
        name=NAME,
        console=web,
        allowed=approvals.allowed(CHECK)[0],
        approvals_required=settings.get("approvals_required", 1),
        approvers_group=approvers,
    )
    # {{/approvals}}
    # {{/app}}
