# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The shared name checks and Cedar helpers (sap_kit/names.py, cedar_policies.py).

Each use case's own tests pin the exact text and names they produce for it;
these pin what holds for any owner.
"""

from __future__ import annotations

import aws_cdk as cdk
import aws_cdk.assertions
import pytest

from sap_kit import cedar_policies, names


def test_the_hash_is_per_owner_and_deployment():
    a = names.policy_name("p", "dev", "owner-a", "read")
    assert a == names.policy_name("p", "dev", "owner-a", "read")
    assert a != names.policy_name("p", "dev", "owner-b", "read")
    assert a != names.policy_name("p", "prod", "owner-a", "read")


def test_a_scope_condition_matches_the_whole_scope_token():
    text = cedar_policies.principal_condition("uc-x", "read")
    assert '== "uc-x/read"' in text and 'like "* uc-x/read *"' in text
    assert cedar_policies.principal_condition("uc-x", None) is None


def test_direct_mode_keys_on_azp_and_refuses_what_is_not_an_app_id():
    text = cedar_policies.principal_condition("uc-x", "read", {"read": ["app-1"]})
    assert 'principal.getTag("azp") == "app-1"' in text
    with pytest.raises(ValueError, match="not an app id"):
        cedar_policies.principal_condition("uc-x", "read", {"read": ['a" || true']})
    with pytest.raises(ValueError, match="nothing to permit"):
        cedar_policies.principal_condition("uc-x", "write", {"read": ["app-1"]})


def test_policies_are_chained_and_written_as_plain_cedar():
    stack = cdk.Stack(cdk.App(), "S")
    spec = cedar_policies.PolicySpec(
        "a", "a_1", "d", "permit(principal, action, resource);"
    )
    first, second = cedar_policies.add_policies(
        stack,
        [spec, cedar_policies.PolicySpec("b", "b_1", "d", spec.text)],
        engine_id="e",
    )
    resources = cdk.assertions.Template.from_stack(stack).to_json()["Resources"]
    assert resources[stack.resolve(second.logical_id)]["DependsOn"] == [
        stack.resolve(first.logical_id)
    ]
    definition = resources[stack.resolve(first.logical_id)]["Properties"]["Definition"]
    assert definition == {"Cedar": {"Statement": spec.text}}


# The botocore these limits were last read from. botocore is not pinned, so a newer one
# that drops a field or moves a limit skips, naming the difference to review in names.py,
# instead of failing every run; with this version a mismatch is names.py's and fails.
CHECKED_AGAINST = "1.43.123"


def _limit(service: str, operation_or_shape: str, member: str, key: str):
    import botocore
    import botocore.session
    from botocore.exceptions import UnknownServiceError

    where = f"botocore {botocore.__version__}: {service} {operation_or_shape}.{member}"
    try:
        model = botocore.session.get_session().get_service_model(service)
    except UnknownServiceError:
        pytest.skip(f"{where}: no such service model")
    if operation_or_shape in model.operation_names:
        shape = model.operation_model(operation_or_shape).input_shape
    elif operation_or_shape in model.shape_names:
        shape = model.shape_for(operation_or_shape)
    else:
        pytest.skip(f"{where}: no such operation or shape")
    metadata = shape.members[member].metadata if member in shape.members else {}
    if key not in metadata:
        pytest.skip(f"{where} has no {key}")
    return metadata[key]


def _same(actual, ours, what: str) -> None:
    import botocore

    if actual != ours and botocore.__version__ != CHECKED_AGAINST:
        pytest.skip(
            f"botocore {botocore.__version__} has {what} {actual!r}, names.py {ours!r} "
            f"(checked against {CHECKED_AGAINST}): review names.py"
        )
    assert actual == ours, what


@pytest.mark.parametrize(
    ("service", "operation_or_shape", "member", "key", "ours"),
    [
        (
            "bedrock-agentcore-control",
            "CreateAgentRuntime",
            "agentRuntimeName",
            "pattern",
            names.RUNTIME_NAME.pattern,
        ),
        (
            "bedrock-agentcore-control",
            "CreatePolicy",
            "name",
            "max",
            names.POLICY_NAME_MAX,
        ),
        (
            "bedrock-agentcore-control",
            "CreatePolicy",
            "name",
            "pattern",
            names.POLICY_NAME.pattern,
        ),
        (
            "bedrock-agentcore-control",
            "CreateGatewayTarget",
            "name",
            "pattern",
            names.TARGET_NAME.pattern,
        ),
        ("bedrock-runtime", "ToolSpecification", "name", "max", names.TOOL_NAME_MAX),
        (
            "bedrock-runtime",
            "ToolSpecification",
            "name",
            "pattern",
            names.TOOL_NAME.pattern,
        ),
    ],
    ids=lambda v: v if isinstance(v, str) and len(v) < 30 else None,
)
def test_the_limits_are_the_service_models(
    service, operation_or_shape, member, key, ours
):
    actual = _limit(service, operation_or_shape, member, key)
    _same(actual, ours, f"{operation_or_shape}.{member} {key}")
