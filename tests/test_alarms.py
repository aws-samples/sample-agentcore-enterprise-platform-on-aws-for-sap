# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""observability.alarms: config plumbing and the live-verified metric facts.

The metric names and dimensions in the observability stack were read off a
live deployment — the AWS/Bedrock-AgentCore namespace is not documented well
enough to guess, and a wrong dimension is an alarm that can never fire. The
stack-side facts are read off a synthesized template.
"""

import json
import sys
from pathlib import Path

import pytest
import yaml
from app_synth import synth_app
from pydantic import ValidationError

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from infra_utils.platform_config import PlatformConfig, to_env

# ── config ──


def test_default_is_off():
    config = PlatformConfig()
    assert config.observability.alarms is False
    assert config.observability.alarm_email == ""


def test_real_email_validates():
    config = PlatformConfig.model_validate(
        {"observability": {"alarms": True, "alarm_email": "ops@corpmail.io"}}
    )
    assert config.observability.alarm_email == "ops@corpmail.io"


@pytest.mark.parametrize(
    "email",
    [
        "user@example.com",  # trips the placeholder pattern — deliberately
        "REPLACE_ME@corp.io",
        "changeme@corp.io",
        "not-an-email",
        "a@b",  # no domain dot
        "two words@corp.io",
    ],
)
def test_placeholder_and_garbage_emails_rejected(email, monkeypatch):
    monkeypatch.delenv("PLATFORM_ALLOW_PLACEHOLDERS", raising=False)
    with pytest.raises(ValidationError, match="email"):
        PlatformConfig.model_validate({"observability": {"alarm_email": email}})


def test_to_env_carries_flag_and_email():
    config = PlatformConfig.model_validate(
        {"observability": {"alarms": True, "alarm_email": "ops@corpmail.io"}}
    )
    env = to_env(config)
    assert env["ENABLE_ALARMS"] == "true"
    assert env["ALARM_EMAIL"] == "ops@corpmail.io"


def test_empty_email_is_dropped_from_env():
    env = to_env(PlatformConfig())
    assert env["ENABLE_ALARMS"] == "false"
    assert "ALARM_EMAIL" not in env


# ── preset ──


def test_platform_team_preset_enables_alarms():
    raw = yaml.safe_load((REPO / "presets" / "platform-team.yaml").read_text())
    config = PlatformConfig.model_validate(raw)
    assert config.observability.alarms is True


# ── synthesized stacks (live-verified facts) ──


@pytest.fixture(scope="module")
def alarmed():
    """Resources by stack suffix, with alarms on and the orchestrator replaced once."""
    config = {
        "observability": {"alarms": True, "alarm_email": "ops@corpmail.io"},
        "agents": {"orchestrator_runtime_generation": 2},
    }
    result, out = synth_app(yaml.safe_dump(config))
    assert result.returncode == 0, result.stderr[-2000:]

    def resources(stack: str, type_: str) -> dict:
        path = out / f"agentcore-workshop-dev-{stack}.template.json"
        return {
            lid: r.get("Properties", {})
            for lid, r in json.loads(path.read_text())["Resources"].items()
            if r["Type"] == type_
        }

    return resources


def _alarms(alarmed) -> list[dict]:
    alarms = list(alarmed("observability", "AWS::CloudWatch::Alarm").values())
    assert alarms
    return alarms


def test_stack_uses_the_live_verified_namespaces(alarmed):
    namespaces = {a["Namespace"] for a in _alarms(alarmed)}
    # Model inference is a separate, account-level namespace.
    assert {"AWS/Bedrock-AgentCore", "AWS/Bedrock"} <= namespaces


def test_missing_data_never_breaches(alarmed):
    # Error metrics only emit when nonzero — missing data is good news, not
    # an alarm. Without this every quiet period would flap INSUFFICIENT_DATA.
    assert {a["TreatMissingData"] for a in _alarms(alarmed)} == {"notBreaching"}


def test_runtime_name_dimension_matches_runtime_stack(alarmed):
    # The Name dimension on runtime metrics is the runtime's AgentCore name +
    # "::DEFAULT". RuntimeStack and ObservabilityStack derive that name
    # independently, so a rename on either side must fail here instead of
    # silently un-matching every runtime alarm's dimensions.
    runtimes = alarmed("runtime-orchestrator", "AWS::BedrockAgentCore::Runtime")
    (name,) = [r["AgentRuntimeName"] for r in runtimes.values()]
    assert name.endswith("_g2")
    dimensions = {
        d["Value"]
        for a in _alarms(alarmed)
        for d in a.get("Dimensions", [])
        if d["Name"] == "Name"
    }
    assert dimensions == {f"{name}::DEFAULT"}


def test_runtime_replacement_creates_a_new_log_delivery_source(alarmed):
    sources = alarmed("observability", "AWS::Logs::DeliverySource")
    assert sources["SourceRuntimeorchestratorG2"]["Name"].endswith(
        "-runtime-orchestrator-app-logs-g2"
    )
    assert "DeliveryRuntimeorchestratorG2" in alarmed(
        "observability", "AWS::Logs::Delivery"
    )
    # Only the replaced runtime's binding moves; the others keep their IDs.
    assert {"SourceGateway", "SourceMemory"} <= set(sources)
