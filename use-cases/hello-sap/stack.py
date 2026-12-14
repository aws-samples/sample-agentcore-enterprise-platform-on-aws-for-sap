# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""hello-sap — Reference SAP use case — reads SAP through the SAP layer as its own Gateway client, and writes nothing.

Scaffolded from sap_kit/templates/sap-use-case/. It reads SAP through the SAP
layer (layers/sap/) and writes nothing. Its stack `<prefix>-uc-hello-sap` holds
what is this use case's own on the layer:

- its claim, `layers/sap/claims/hello-sap`: its `reader` client reads every system
  its `layers.sap.access.hello-sap` row allows, and writes nothing;
- with Cedar on, a read permit per system on that system's target, keyed on
  `uc-hello-sap/read`.

`sap_kit.agent_stack.sap_agent` builds `<prefix>-uc-hello-sap-agent` from `agent/`: an agent
that reads SAP as the reader client with the SAP layer's read tools on the systems the claim
reads, and writes nothing. It needs brokered identity (Cognito).

Add what the use case does beside them. A write needs more than a claim; see
sap_kit/skills/dev-add-sap-use-case/SKILL.md before adding one.
"""

from pathlib import Path

import aws_cdk as cdk
from sap_layer import access
from sap_layer.names import LISTED_READ_TOOLS

from infra_utils.use_case_context import UseCaseContext
from sap_kit.agent_stack import sap_agent

NAME = "hello-sap"


def build(app, ctx: UseCaseContext, config: dict) -> None:
    """Entry point the platform calls for each enabled use case."""
    stack = cdk.Stack(app, f"{ctx.prefix}-uc-{NAME}", env=ctx.cdk_env)
    sap = access.SapAccess(ctx, NAME)
    reader = ctx.ssm_value(stack, f"gateway/use-case-clients/{NAME}/reader/client-id")
    sap.claim(stack, callers=[reader], read=sap.reads)
    if ctx.platform.security.cedar.enabled:
        # Brokered (Cognito) identity: the permit keys on the token's scope. Under
        # identity.mode direct, pass principals=, the app ids each scope admits.
        sap.permits(stack, read=sap.reads, scope_prefix=f"uc-{NAME}")
    # The agent: the SAP layer's read tools on every system the claim reads.
    sap_agent(
        app,
        ctx,
        name=NAME,
        source_dir=Path(__file__).resolve().parent / "agent",
        tools=[sap.tool(s, t) for s in sap.reads for t in LISTED_READ_TOOLS],
        run_events=False,  # no app, so no run channel to publish on
    )
