# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""design_plan(): the Design-phase read-back is pure, complete and honest."""

from __future__ import annotations

from pathlib import Path

import pytest

import infra_utils.platform_config as pc
from infra_utils.platform_config import (
    PlatformConfig,
    design_plan,
    load_platform_config,
)

PRESETS = Path(__file__).resolve().parents[1] / "presets"
USE_CASES = Path(__file__).resolve().parent / "fixtures" / "platform" / "use-cases"


@pytest.fixture
def fixture_use_cases(monkeypatch):
    """The platform tests' own use cases stand in for the installed ones."""
    monkeypatch.setattr(
        pc, "discover_use_cases", lambda: pc._discover(USE_CASES, pc.UseCaseManifest)
    )


def text(config: PlatformConfig, account: str = "") -> str:
    return "\n".join(design_plan(config, account))


def test_greenfield_plan_names_the_footprint_and_deploys_nothing(fixture_use_cases):
    config = load_platform_config(PRESETS / "greenfield.yaml")
    t = text(config)
    assert "Topology: centralized" in t
    assert "Sign-in: cognito" in t
    assert f"Stacks ({len(config.expected_stacks())}):" in t
    assert "agentcore-workshop-dev-gateway" in t
    assert "Controls on: none" in t
    assert "Use cases: none enabled" in t
    # Each installed use case is offered with the page to start from.
    assert "tenant-a" in t and "use-cases/tenant-a/walkthrough.md" in t
    assert "Nothing has been deployed" in t


def test_controls_and_use_cases_show_up(fixture_use_cases):
    c = PlatformConfig(
        project="proj",
        security={"networking": True, "require_guardrails": True},
        observability={"alarms": True, "alarm_email": "ops@corp.internal"},
        use_cases={"tenant-a": {}},
    )
    t = text(c)
    assert "private networking (VPC mode)" in t
    assert "guardrail-enforced inference" in t
    assert "alarms + dashboard" in t
    assert "uc-tenant-a" in t
    assert "proj-dev-networking" in t


def test_federated_plan_is_per_side(monkeypatch):
    monkeypatch.setenv("PLATFORM_ALLOW_PLACEHOLDERS", "1")
    c = load_platform_config(PRESETS / "federated.yaml")
    platform = text(c, "000000000000")
    workload = text(c, "123456789012")
    assert "this account is the platform side" in platform and "-auth" in platform
    assert (
        "this account is the workload side" in workload
        and "runtime-orchestrator" in workload
    )
    assert "-auth" not in workload
    # Unlisted account: say so, do not invent a footprint.
    assert "deploy from a listed account" in text(c, "999999999999")


def test_migration_plan_is_embedded(monkeypatch):
    monkeypatch.setenv("PLATFORM_ALLOW_PLACEHOLDERS", "1")
    t = text(load_platform_config(PRESETS / "migration.yaml"))
    assert "Adapter mapping" in t and "POST /invocations" in t
    assert "Warnings:" in t  # the placeholders, surfaced not hidden


def test_migration_plan_keeps_its_final_non_warning_line():
    config = PlatformConfig(
        project="mig",
        migration={
            "source": {
                "platform": "ec2",
                "build": {"context": "./app"},
                "port": 8000,
                "invoke_path": "/run",
                "env": {"FINAL_VALUE": "kept"},
            }
        },
    )
    t = text(config)
    assert "FINAL_VALUE=kept" in t


def test_plan_is_plain_text():
    for line in design_plan(load_platform_config(PRESETS / "greenfield.yaml")):
        assert "\x1b" not in line and "\t" not in line


def test_runtime_replacement_generation_is_explicit():
    t = text(PlatformConfig(agents={"orchestrator_runtime_generation": 2}))
    assert "orchestrator runtime generation 2 (controlled replacement)" in t


def test_production_plan_names_mode_and_retention(monkeypatch):
    monkeypatch.setenv("PLATFORM_ALLOW_PLACEHOLDERS", "1")
    t = text(load_platform_config(PRESETS / "production.yaml"))
    assert "Mode: production" in t
    assert "Lifecycle: retained stateful resources" in t
    assert "90-day logs" in t
    assert "30-day memory events" in t
