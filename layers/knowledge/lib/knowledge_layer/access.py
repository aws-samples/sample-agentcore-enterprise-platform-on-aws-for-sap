# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""What a use case that requires `layer-knowledge` builds its access with, at synth.

```python
kb = access.KnowledgeAccess(ctx, "<use case>")   # its row of layers.knowledge.access
kb.tool("policies")                              # "kb-policies___Retrieve"
kb.claim(stack, callers=[...], bases=["policies"])
kb.permits(stack, bases=["policies"], scope_prefix="uc-<name>")  # Cedar, when on
```

`claim` writes `layers/knowledge/claims/<use case>`, which the layer's check reads.
`permits` adds the Cedar permit the platform's default-deny engine needs under
ENFORCE. Both refuse at synth a base outside the operator's ceiling.
"""

from __future__ import annotations

import aws_cdk as cdk
from aws_cdk import aws_bedrockagentcore as agentcore
from aws_cdk import aws_iam as iam
from aws_cdk import aws_ssm as ssm

from infra_utils.use_case_context import UseCaseContext
from knowledge_layer import names
from knowledge_layer.config import KnowledgeConfig
from knowledge_layer.config import load as load_config
from sap_kit.cedar_policies import PolicySpec, add_policies, scoped_permit
from sap_kit.names import policy_name, tool_name

CHECK_PATH = "layers/knowledge/knowledge_check"
#: The description of the parameters the check trusts, which only CloudFormation writes.
TRUSTED = "Written by CloudFormation only"
#: A use case's Gateway resource server is `uc-<use case>` (stacks/gateway_stack.py).
USE_CASE_SCOPE_PREFIX = "uc-"


def config(ctx: UseCaseContext) -> KnowledgeConfig:
    """`layers.knowledge`, validated. Raises when the layer is not enabled."""
    if names.NAME not in ctx.platform.layers:
        raise ValueError(
            "the knowledge layer is not enabled: add `layers: {knowledge: {...}}` to "
            "platform.yaml (layers/knowledge/walkthrough.md)"
        )
    return load_config(ctx.platform.layers[names.NAME])


def require_check(platform, cfg: KnowledgeConfig) -> None:
    """Refuse bases unless the layer's check is listed with exactly the `kb-` prefix.

    A narrower prefix (`kb-policies`) leaves the other bases unchecked; a wider one
    would refuse other tenants' calls.
    """
    if not cfg.bases:
        return
    for e in platform.gateway.interceptor_extensions:
        if e.path.rstrip("/") == CHECK_PATH:
            if (
                names.TARGET_PREFIX in e.target_prefixes
                and all(p.startswith(names.TARGET_PREFIX) for p in e.target_prefixes)
                and e.request_headers
            ):
                return
            break
    raise ValueError(
        "layers.knowledge defines bases, so it needs its interceptor check with exactly "
        f"the {names.TARGET_PREFIX} targets' prefix. Add to platform.yaml:\n"
        "gateway:\n"
        "  interceptor_extensions:\n"
        f"    - path: {CHECK_PATH}\n"
        f"      target_prefixes: [{names.TARGET_PREFIX}]\n"
        "      request_headers: true"
    )


def interceptor_role(
    stack: cdk.Stack, ctx: UseCaseContext, owner: str = names.NAME
) -> iam.IRole:
    """The platform interceptor's role, imported once per stack for `owner`."""
    id = "KnowledgeCheckInterceptorRole" + ("" if owner == names.NAME else f"-{owner}")
    found = stack.node.try_find_child(id)
    return found or iam.Role.from_role_arn(
        stack, id, ctx.ssm_value(stack, "gateway/interceptor-role-arn")
    )


class KnowledgeAccess:
    """One use case's access to the knowledge layer, capped by its `access` row."""

    def __init__(self, ctx: UseCaseContext, use_case: str):
        self.ctx = ctx
        self.use_case = use_case
        self.config = config(ctx)
        if use_case not in self.config.access:
            raise ValueError(
                f"layers.knowledge.access.{use_case} is not set: the operator names "
                "the bases each use case may read there"
            )

    def tool(self, base: str, tool: str = "Retrieve") -> str:
        """The target-prefixed tool name, `kb-<base>___<tool>`."""
        if base not in self.config.bases:
            raise ValueError(f"no knowledge base {base!r} in layers.knowledge.bases")
        return tool_name(names.target(base), tool)

    def _within(self, bases: list[str]) -> None:
        ceiling = set(self.config.access[self.use_case])
        beyond = sorted(set(bases) - ceiling)
        if beyond:
            raise ValueError(
                f"{self.use_case} claims knowledge bases {beyond} outside "
                f"layers.knowledge.access.{self.use_case} {sorted(ceiling)}"
            )
        if not bases:
            raise ValueError("a claim names at least one knowledge base")

    def claim(
        self, stack: cdk.Stack, *, callers: list[str], bases: list[str]
    ) -> ssm.StringParameter:
        """Publish `layers/knowledge/claims/<use case>`, which the layer's check reads."""
        self._within(bases)
        # ponytail: shape only. Whether each id is this use case's own app cannot be
        # proven at synth (threat-model.md, KB-13).
        if not (
            isinstance(callers, list)
            and callers
            and all(isinstance(c, str) and c for c in callers)
        ):
            raise ValueError(
                "a claim names its calling apps as a non-empty list of app ids"
            )
        require_check(self.ctx.platform, self.config)
        parameter = ssm.StringParameter(
            stack,
            "KnowledgeClaim",
            parameter_name=f"{self.ctx.ssm_prefix}/layers/{names.NAME}/claims/{self.use_case}",
            description=TRUSTED,
            string_value=stack.to_json_string(
                {
                    "use_case": self.use_case,
                    "callers": callers,
                    "bases": sorted(set(bases)),
                }
            ),
        )
        # The claim is this use case's own parameter, so the shared role may read it.
        parameter.grant_read(interceptor_role(stack, self.ctx, self.use_case))
        return parameter

    def permits(
        self,
        stack: cdk.Stack,
        *,
        bases: list[str],
        scope_prefix: str,
        scope: str = "read",
        principals: dict[str | None, list[str]] | None = None,
        after: agentcore.CfnPolicy | None = None,
    ) -> list[agentcore.CfnPolicy]:
        """With Cedar on, one permit on `bases`' tools for holders of `<scope_prefix>/<scope>`.

        Named `policy_name(..., <use case>, "knowledge_read")`. Brokered (Cognito) keys
        on the token's scope; under identity.mode direct, `principals` maps the scope
        to the app ids (`azp`) holding it. With Cedar off it adds nothing.

        Refuses, Cedar on or off, a permit with no scope, which would admit every
        caller, and a `scope_prefix` other than the use case's own, `uc-<use case>`
        (its Gateway resource server's identifier).
        """
        self._within(bases)
        if not scope:
            raise ValueError("a knowledge permit names the scope its holders need")
        if scope_prefix != f"{USE_CASE_SCOPE_PREFIX}{self.use_case}":
            raise ValueError(
                f"scope_prefix {scope_prefix!r}: {self.use_case} permits holders of "
                f"its own scopes only, {USE_CASE_SCOPE_PREFIX}{self.use_case}"
            )
        if not self.ctx.platform.security.cedar.enabled:
            return []
        ctx = self.ctx
        gateway_id = ctx.ssm_value(stack, "gateway/id")
        gateway_arn = f"arn:aws:bedrock-agentcore:{stack.region}:{stack.account}:gateway/{gateway_id}"
        # Orders the stack after the layer (app.py derives edges from SSM reads):
        # CreatePolicy refuses an action on a target not attached yet.
        if not stack.node.try_find_child("KnowledgeBases"):
            cdk.CfnOutput(
                stack,
                "KnowledgeBases",
                description="The knowledge layer's bases these permits were rendered against",
                value=ctx.ssm_value(stack, f"layers/{names.NAME}/bases"),
            )
        tools = [self.tool(b, t) for b in sorted(set(bases)) for t in names.TOOLS]
        return add_policies(
            stack,
            [
                PolicySpec(
                    id="knowledge_read",
                    name=policy_name(
                        ctx.project, ctx.environment, self.use_case, "knowledge_read"
                    ),
                    description=f"{ctx.prefix} {self.use_case}: knowledge bases read",
                    text=scoped_permit(
                        tools,
                        scope,
                        gateway_arn,
                        scope_prefix=scope_prefix,
                        principals=principals,
                    ),
                )
            ],
            engine_id=ctx.ssm_value(stack, "gateway/policy-engine-id"),
            after=after,
        )
