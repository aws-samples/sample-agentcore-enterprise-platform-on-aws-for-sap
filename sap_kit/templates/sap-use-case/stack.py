# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""{{name}} — {{summary}}

Scaffolded from sap_kit/templates/sap-use-case/. It reads SAP through the SAP
layer (layers/sap/) and writes nothing. Its one stack, `<prefix>-uc-{{name}}`,
holds what is this use case's own on the layer:

- its claim, `layers/sap/claims/{{name}}`: its `reader` client reads every system
  its `layers.sap.access.{{name}}` row allows, and writes nothing;
- with Cedar on, a read permit per system on that system's target, keyed on
  `uc-{{name}}/read`.

Add what the use case does beside them. A write needs more than a claim; see
sap_kit/skills/dev-add-sap-use-case/SKILL.md before adding one.
# {{#console}}

With its starter console (`usecase new --with console`), `sap_kit.console` also builds
`<prefix>-uc-{{name}}-console` and, in the main stack, sign-in and the console's API
around `frontend/` and `api/`, which this use case owns. The API reads SAP as the
reader client.
# {{/console}}
"""

import aws_cdk as cdk
from sap_layer import access

from infra_utils.use_case_context import UseCaseContext

NAME = "{{name}}"


def build(app, ctx: UseCaseContext, config: dict) -> None:
    """Entry point the platform calls for each enabled use case."""
    stack = cdk.Stack(app, f"{ctx.prefix}-uc-{NAME}", env=ctx.cdk_env)
    sap = access.SapAccess(ctx, NAME)
    reader = ctx.ssm_value(stack, f"gateway/use-case-clients/{NAME}/reader/client-id")
    sap.claim(stack, callers=[reader], read=sap.reads)
    if ctx.platform.security.cedar.enabled:
        # Brokered (Cognito) identity: the permit keys on the token's scope. Under
        # identity.mode direct, pass principals= as business-operations does.
        sap.permits(stack, read=sap.reads, scope_prefix=f"uc-{NAME}")
    # {{#console}}
    _console(app, stack, ctx)


def _console(app, stack: cdk.Stack, ctx: UseCaseContext) -> None:
    """The starter console. Add a route to `routes` and its branch in api/index.py."""
    from pathlib import Path

    from aws_cdk import aws_iam as iam

    from sap_kit.console import starter_console

    web = starter_console(
        app,
        stack,
        ctx,
        name=NAME,
        root=Path(__file__).resolve().parent,
        routes=["systems", "services"],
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
    # {{/console}}
