# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The model allow-list must be enforceable, not decorative.

agents.allowed_models in platform.yaml does two things: validation refuses a
model_id outside the list, and the runtime role's Bedrock IAM statement is
scoped to exactly those models. Three invariants pinned here, each with a
failure mode that would otherwise surface only in a live account:

  - allowed_models without model_id must be rejected: when model_id is empty,
    MODEL_ID is never injected and each agent container falls back to its
    baked-in DEFAULT_MODEL_ID — the allow-list would be silently bypassed.
  - allowed_model_resources() must emit BOTH the inference-profile ARN and the
    base foundation-model ARN for geo-prefixed entries: invoking through a
    profile also needs foundation-model permissions in the target regions, so
    profile-only scoping breaks every invoke.
  - The shipped DEFAULT_MODEL_IDs must pass the allow-list validation, so a
    user CAN allow-list the defaults instead of being forced off them.

The IAM side reads the synthesized runtime role.
"""

import re
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from infra_utils.platform_config import (
    AgentsConfig,
    allowed_model_resources,
)

SONNET = "us.anthropic.claude-sonnet-4-6"
OPUS = "us.anthropic.claude-opus-4-6-v1"


# ── Validation ──


def test_allowlist_without_model_id_is_rejected_as_a_bypass():
    with pytest.raises(ValidationError, match="bypass"):
        AgentsConfig(allowed_models=[SONNET])


def test_model_id_off_list_is_rejected():
    with pytest.raises(ValidationError, match="not in"):
        AgentsConfig(model_id=OPUS, allowed_models=[SONNET])


def test_model_id_on_list_is_valid():
    config = AgentsConfig(model_id=SONNET, allowed_models=[SONNET, OPUS])
    assert config.allowed_models == [SONNET, OPUS]


def test_empty_allowlist_keeps_todays_behavior():
    assert AgentsConfig(model_id=OPUS).allowed_models == []
    assert AgentsConfig().allowed_models == []


@pytest.mark.parametrize("bad", ["example.model", "not a model id!"])
def test_placeholder_and_garbage_entries_are_rejected(bad):
    with pytest.raises(ValidationError, match="not a Bedrock model id"):
        AgentsConfig(model_id=bad, allowed_models=[bad])


APP_PROFILE = (
    "arn:aws:bedrock:us-east-1:111111111111:application-inference-profile/a1b2c3d4e5f6"
)
PROVISIONED = "arn:aws:bedrock:us-east-1:111111111111:provisioned-model/abcdef123456"


def test_bedrock_arns_are_allowed_and_granted_as_written():
    config = AgentsConfig(
        model_id=APP_PROFILE, allowed_models=[APP_PROFILE, PROVISIONED, SONNET]
    )
    assert config.allowed_models[:2] == [APP_PROFILE, PROVISIONED]
    resources = allowed_model_resources(config.allowed_models)
    assert resources[:2] == [APP_PROFILE, PROVISIONED]


@pytest.mark.parametrize(
    "bad",
    [
        "arn:aws:s3:::bucket/key",
        "arn:aws:bedrock:us-east-1:111111111111:agent/ABC",
        "arn:aws:bedrock:us-east-1:111111111111:application-inference-profile/*",
    ],
)
def test_other_arns_are_rejected(bad):
    with pytest.raises(ValidationError, match="not a Bedrock model id"):
        AgentsConfig(model_id=SONNET, allowed_models=[SONNET, bad])


# ── ARN derivation ──


def test_geo_prefixed_entry_emits_profile_and_base_foundation_model():
    assert allowed_model_resources([SONNET]) == [
        f"arn:aws:bedrock:*:*:inference-profile/{SONNET}",
        "arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-4-6*",
    ]


def test_plain_entry_emits_only_the_foundation_model_arn():
    assert allowed_model_resources(["anthropic.claude-opus-4-6-v1"]) == [
        "arn:aws:bedrock:*::foundation-model/anthropic.claude-opus-4-6-v1*"
    ]


def test_duplicates_dedupe_and_order_is_preserved():
    resources = allowed_model_resources([SONNET, OPUS, SONNET])
    assert len(resources) == len(set(resources))
    assert resources[0] == f"arn:aws:bedrock:*:*:inference-profile/{SONNET}"
    assert f"arn:aws:bedrock:*:*:inference-profile/{OPUS}" in resources


GLOBAL_SONNET = "global.anthropic.claude-sonnet-4-6"


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        (
            GLOBAL_SONNET,
            [
                f"arn:aws:bedrock:*:*:inference-profile/{GLOBAL_SONNET}",
                "arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-4-6*",
                "arn:aws:bedrock:::foundation-model/anthropic.claude-sonnet-4-6*",
            ],
        ),
        (
            SONNET,
            [
                f"arn:aws:bedrock:*:*:inference-profile/{SONNET}",
                "arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-4-6*",
            ],
        ),
        (
            "eu.anthropic.claude-sonnet-4-6",
            [
                "arn:aws:bedrock:*:*:inference-profile/eu.anthropic.claude-sonnet-4-6",
                "arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-4-6*",
            ],
        ),
        (
            "anthropic.claude-sonnet-4-6",
            ["arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-4-6*"],
        ),
    ],
    ids=["global", "us", "eu", "bare"],
)
def test_resources_per_profile_kind(model, expected):
    assert allowed_model_resources([model]) == expected


def test_global_profile_passes_validation():
    config = AgentsConfig(model_id=GLOBAL_SONNET, allowed_models=[GLOBAL_SONNET])
    assert config.allowed_models == [GLOBAL_SONNET]


def test_global_and_geo_mixed_dedupe_shared_foundation_model():
    resources = allowed_model_resources([GLOBAL_SONNET, SONNET])
    assert len(resources) == len(set(resources))
    assert resources[0] == f"arn:aws:bedrock:*:*:inference-profile/{GLOBAL_SONNET}"
    assert f"arn:aws:bedrock:*:*:inference-profile/{SONNET}" in resources


# ── IAM: the runtime role's Bedrock grant ──


def _bedrock_resources(**kw) -> list[str]:
    from test_runtime_role_scoping import _statements, _synth

    (statement,) = [
        s
        for s in _statements(_synth(**kw), role_only=True)
        if s.get("Sid") == "BedrockModels"
    ]
    return statement["Resource"]


def test_bedrock_statement_is_scoped_by_the_allowlist_with_wildcard_fallback():
    assert _bedrock_resources(allowed_models=[SONNET]) == allowed_model_resources(
        [SONNET], "aws"
    )
    # The fallback (empty allow-list) stays the historical wildcards, so existing
    # deployments synthesize byte-identical templates.
    assert _bedrock_resources() == [
        "arn:aws:bedrock:*::foundation-model/*",
        "arn:aws:bedrock:*:*:inference-profile/*",
    ]


# ── Defaults stay allow-listable ──


def _shipped_default_model_ids() -> set[str]:
    found = set()
    for agent in sorted((REPO / "agent-code").glob("*/agent.py")):
        match = re.search(
            r'^DEFAULT_MODEL_ID = "([^"]+)"', agent.read_text(), re.MULTILINE
        )
        if match:
            found.add(match.group(1))
    return found


def test_every_shipped_default_model_id_passes_the_allowlist():
    """A user must be able to allow-list the defaults the containers ship with.

    If a DEFAULT_MODEL_ID ever stops matching the field validator, setting
    allowed_models to the shipped defaults becomes impossible — the feature
    would force users onto other models.
    """
    defaults = _shipped_default_model_ids()
    assert defaults, "no DEFAULT_MODEL_ID found under agent-code/*/agent.py"
    for model in defaults:
        config = AgentsConfig(model_id=model, allowed_models=[model])
        assert config.allowed_models == [model]
        assert allowed_model_resources([model]), f"no ARNs derived for {model!r}"


# ── The security preset ships the allow-list on ──


def test_security_preset_pins_the_allowlist():
    """security-focused promises governed inference — dropping the pinned
    model + allow-list would silently widen the runtime IAM back to any model
    (owner decision 2026-08-31)."""
    from infra_utils.platform_config import load_platform_config

    config = load_platform_config(REPO / "presets" / "security-focused.yaml")
    assert config.agents.allowed_models == [SONNET]
    assert config.agents.model_id == SONNET


def test_the_model_grant_is_in_the_stacks_partition():
    # In GovCloud an arn:aws: grant never matches, so every model call is denied.
    from infra_utils.platform_config import allowed_model_resources

    model = "us-gov.anthropic.claude-sonnet-4-5-20250929-v1:0"
    assert allowed_model_resources([model], "aws-us-gov") == [
        f"arn:aws-us-gov:bedrock:*:*:inference-profile/{model}",
        "arn:aws-us-gov:bedrock:*::foundation-model/anthropic.claude-sonnet-4-5-20250929-v1:0*",
    ]
