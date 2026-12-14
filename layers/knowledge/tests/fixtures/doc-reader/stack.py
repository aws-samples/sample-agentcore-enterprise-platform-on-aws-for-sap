# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
import aws_cdk as cdk
from aws_cdk import aws_ssm as ssm
from knowledge_layer import access


def build(app, ctx, config):
    stack = cdk.Stack(app, f"{ctx.prefix}-uc-doc-reader", env=ctx.cdk_env)
    kb = access.KnowledgeAccess(ctx, "doc-reader")
    client_id = ssm.StringParameter.value_for_string_parameter(
        stack, f"{ctx.ssm_prefix}/gateway/use-case-clients/doc-reader/agent/client-id"
    )
    bases = config.get("bases", ["policies"])
    kb.claim(stack, callers=[client_id], bases=bases)
    # Brokered (Cognito) identity: the permit keys on the token's scope. With Cedar
    # off it adds nothing.
    kb.permits(stack, bases=bases, scope_prefix="uc-doc-reader")
    cdk.CfnOutput(stack, "Tool", value=kb.tool("policies"))
    return stack
