# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""One stack with an output and no platform reads: its edges come from `requires`."""

import aws_cdk as cdk

from infra_utils.use_case_context import UseCaseContext


def build(app, ctx: UseCaseContext, config: dict) -> None:
    stack = cdk.Stack(app, f"{ctx.prefix}-uc-tenant-a", env=ctx.cdk_env)
    cdk.CfnOutput(stack, "Greeting", value=config.get("greeting", "hello"))
