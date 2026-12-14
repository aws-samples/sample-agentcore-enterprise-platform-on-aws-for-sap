# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The checks app.py runs over the synthesized templates, and what each one sees.

A guard is a pure function from ``{stack_name: template}`` to a list of findings. Its
scope decides which templates it gets: every stack in the app, or one owner's stacks
at a time, where an owner is each enabled layer and use case, in turn. ``run`` runs
every guard and fails the synth with all of their findings at once.

A core patch adds a guard by appending to ``GUARDS``, not by editing app.py.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import infra_utils.platform_config as pc
from infra_utils.idp_group_guard import idp_group_write_violations
from infra_utils.public_outputs import secret_public_outputs
from infra_utils.shared_role_grants import (
    _is_own,
    foreign_key_grant_violations,
    inline_policy_name_collisions,
    shared_role_grant_violations,
)


@dataclass(frozen=True)
class Scope:
    """What a guard is checking: the deployment's names, and the owner if it has one."""

    prefix: str  # "<project>-<environment>"
    ssm_prefix: str  # "/<project>/<environment>"
    manifest: Any = None  # the owner's manifest; None when the guard sees every stack
    extensions: tuple = ()  # gateway.interceptor_extensions


Check = Callable[[dict[str, dict], Scope], list[str]]


@dataclass(frozen=True)
class Guard:
    title: str  # the heading of the synth error
    check: Check
    per_owner: bool = False  # each owner's stacks in turn, instead of every stack


def _shared_role(templates: dict[str, dict], s: Scope) -> list[str]:
    # The Gateway and interceptor roles, and the people Gateway's, serve every tenant,
    # so a grant on anything an owner does not define reaches every tenant.
    return shared_role_grant_violations(
        templates,
        role_names=[f"{s.prefix}-gateway-role", f"{s.prefix}-people-gateway-role"],
        role_arn_parameters=[
            f"{s.ssm_prefix}/gateway/role-arn",
            f"{s.ssm_prefix}/gateway/interceptor-role-arn",
            f"{s.ssm_prefix}/people-gateway/role-arn",
        ],
        key_arn_parameters=(f"{s.ssm_prefix}/security/kms-key-arn",),
        # A use case's own parameters, written at run time, sit under its own path.
        own_parameter_path=(
            f"{s.ssm_prefix}/{pc.USE_CASES_DIR.name}/{s.manifest.name}/"
            if isinstance(s.manifest, pc.UseCaseManifest)
            else None
        ),
    )


_REPO = Path(__file__).resolve().parents[1]


def _foreign_prefix_targets(templates: dict[str, dict], s: Scope) -> list[str]:
    # An interceptor check decides every target its prefixes match, so a target named
    # with another owner's prefix is refused by, or decided by, that owner's check.
    root = (
        pc.LAYERS_DIR if isinstance(s.manifest, pc.LayerManifest) else pc.USE_CASES_DIR
    )
    home = (root / s.manifest.name).resolve()

    def prefixes(own: bool) -> set[str]:
        return {
            p
            for e in s.extensions
            if (_REPO / e.path).resolve().is_relative_to(home) == own
            for p in e.target_prefixes
        }

    # Nothing says Gateway target names are case-sensitive, so neither is the match.
    foreign = {p.lower() for p in prefixes(False)} - {p.lower() for p in prefixes(True)}
    return [
        f"{stack}/{rid}: target {name!r} starts with {p!r}, which another "
        "owner's interceptor check governs"
        for stack, t in templates.items()
        for rid, r in t.get("Resources", {}).items()
        if r.get("Type") == "AWS::BedrockAgentCore::GatewayTarget"
        and isinstance(name := r.get("Properties", {}).get("Name"), str)
        for p in sorted(foreign)
        if name.lower().startswith(p)
    ]


def _target_resources(value, endpoints: bool):
    """What a target configuration names for the Gateway to call: each Lambda ARN,
    each id or ARN among a connector's parameter values and, with `endpoints`, each
    MCP server endpoint."""
    if isinstance(value, list):
        for v in value:
            yield from _target_resources(v, endpoints)
    elif isinstance(value, dict):
        for k, v in value.items():
            if k.lower() == "lambdaarn" or (endpoints and k.lower() == "endpoint"):
                yield v
            elif k.lower() == "parametervalues" and isinstance(v, dict):
                yield from (
                    p for n, p in v.items() if n.lower().endswith(("id", "arn"))
                )
            else:
                yield from _target_resources(v, endpoints)


def _foreign_refs(value, resources: dict, own_exports: tuple[str, ...]):
    """Each reference in `value` to neither a pseudo parameter nor the owner's own."""
    if isinstance(value, list):
        for v in value:
            yield from _foreign_refs(v, resources, own_exports)
    elif isinstance(value, dict):
        if {"Ref", "Fn::GetAtt", "Fn::ImportValue"} & value.keys():
            if not str(value.get("Ref", "")).startswith("AWS::") and not _is_own(
                value, resources, own_exports
            ):
                yield value
        elif isinstance(sub := value.get("Fn::Sub"), str):
            for name in re.findall(r"\$\{([^}!]+)\}", sub):
                if not name.startswith("AWS::") and name.split(".")[0] not in resources:
                    yield {"Ref": name}
        else:
            for v in value.values():
                yield from _foreign_refs(v, resources, own_exports)


def _foreign_target_resources(templates: dict[str, dict], s: Scope) -> list[str]:
    # The Gateway calls every target with its one role, which other owners have granted
    # their knowledge bases, tool Lambdas and runtimes, and the interceptor picks a check
    # by target name. So a target pointing at another owner's resource skips that
    # owner's check. A layer may front a runtime it does not define (one an operator
    # names), so only a use case's endpoints are held to its own.
    endpoints = isinstance(s.manifest, pc.UseCaseManifest)
    own_exports = tuple(f"{name}:" for name in templates)
    findings = []
    for stack, t in templates.items():
        resources = t.get("Resources", {})
        for rid, r in resources.items():
            props = r.get("Properties", {})
            if r.get("Type") != "AWS::BedrockAgentCore::GatewayTarget" or (
                "GATEWAY_IAM_ROLE"
                not in json.dumps(props.get("CredentialProviderConfigurations"))
            ):
                continue
            findings += [
                f"{stack}/{rid}: target {props.get('Name')!r} points at "
                f"{json.dumps(bad)}, which this owner's stacks do not define; reach "
                "another owner's resource through that owner's targets"
                for ref in _target_resources(
                    props.get("TargetConfiguration"), endpoints
                )
                for bad in (
                    [ref]
                    if not _is_own(ref, resources, own_exports)
                    else list(_foreign_refs(ref, resources, own_exports))[:1]
                )
            ]
    return findings


GUARDS: list[Guard] = [
    # custom:idp_groups becomes cognito:groups at every token issue, so no client
    # on the pool, the platform's or a use case's, may let a user write it.
    Guard(
        "A user pool client would let a user write custom:idp_groups and so "
        "grant themselves a mapped group",
        lambda templates, _: idp_group_write_violations(templates),
    ),
    # An imported role's default policy is named after its construct path, so two
    # stacks importing one role under one id write one inline policy in turn.
    Guard(
        "Two stacks attach an inline policy of the same name to one role, so each "
        "deploy replaces the other's grants; import the role under another id",
        lambda templates, _: inline_policy_name_collisions(templates),
    ),
    Guard(
        "A use case grants a shared platform role access to something it does not own",
        _shared_role,
        per_owner=True,
    ),
    # The deploy summary and export print every public output.
    Guard(
        "A use case declares a public output that resolves a secret; the deploy "
        "summary and export would print it",
        lambda templates, s: secret_public_outputs(
            templates, s.manifest.public_outputs
        ),
        per_owner=True,
    ),
    # security/kms-key-arn's key policy trusts the account, so the IAM grant is the
    # whole control: only through a service (kms:ViaService), never a bare Decrypt.
    Guard(
        "A use case grants direct use of a KMS key it does not own",
        lambda templates, _: foreign_key_grant_violations(templates),
        per_owner=True,
    ),
    Guard(
        "A Gateway target is named with a prefix another owner's interceptor check "
        "governs; name it with your own",
        _foreign_prefix_targets,
        per_owner=True,
    ),
    Guard(
        "A Gateway target on the shared Gateway role points at a resource its owner "
        "does not define",
        _foreign_target_resources,
        per_owner=True,
    ),
]


def run(
    templates: dict[str, dict],
    *,
    prefix: str,
    ssm_prefix: str,
    owners: Iterable[Any] = (),
    extensions: Iterable[Any] = (),
) -> None:
    """Run every guard; raise one ValueError listing every finding.

    `owners` are the enabled layers' and use cases' manifests; each one's stacks are
    `<prefix>-<suffix>` for every suffix in its `stacks`. `extensions` are
    gateway.interceptor_extensions.
    """
    extensions = tuple(extensions)
    everything = Scope(prefix, ssm_prefix, extensions=extensions)
    scoped = [
        (
            Scope(prefix, ssm_prefix, m, extensions),
            {
                name: t
                for name, t in templates.items()
                if name in {f"{prefix}-{s}" for s in m.stacks}
            },
        )
        for m in owners
    ]
    errors = []
    for guard in GUARDS:
        findings = (
            [f for scope, own in scoped for f in guard.check(own, scope)]
            if guard.per_owner
            else guard.check(templates, everything)
        )
        if findings:
            errors.append(f"{guard.title}:\n  " + "\n  ".join(findings))
    if errors:
        raise ValueError("\n".join(errors))
