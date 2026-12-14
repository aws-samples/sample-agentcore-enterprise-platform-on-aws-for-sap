# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""What app.py hands the core stacks from platform.yaml, read off synthesized templates.

Each case synthesizes a contract fixture (shared with the other synth tests through
app_synth) and checks the resource the wiring produces, so a test fails when the
argument is wired wrong rather than when app.py is reworded.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from app_synth import synth_app

import infra_utils.platform_config as pc
from infra_utils.platform_config import PlatformConfig

REPO = Path(__file__).resolve().parents[1]
CONTRACT = REPO / "tests" / "fixtures" / "contract"
# The platform's own test use cases (tests/fixtures/platform/use-cases/), so these
# hold with every shipped use case removed. tenant-a declares a Gateway client.
USE_CASES = REPO / "tests" / "fixtures" / "platform" / "use-cases"
TENANT = {"use_cases": {"tenant-a": {}}}


def _resources(
    config: Path | str, stack_suffix: str, type_: str, use_cases: Path | None = None
) -> list[dict]:
    result, out = synth_app(config, use_cases=use_cases)
    assert result.returncode == 0, result.stderr[-2000:]
    (path,) = out.glob(f"*-{stack_suffix}.template.json")
    resources = json.loads(path.read_text())["Resources"].values()
    return [r["Properties"] for r in resources if r["Type"] == type_]


def _client_names(config, use_cases: Path | None = None) -> set[str]:
    """The Gateway's Cognito client names (a use case's own tests reuse this)."""
    return {
        p.get("ClientName", "")
        for p in _resources(
            config, "gateway", "AWS::Cognito::UserPoolClient", use_cases
        )
    }


def test_the_gateway_gets_clients_from_enabled_use_cases_only():
    on = _client_names(yaml.safe_dump(TENANT), USE_CASES)
    off = _client_names(yaml.safe_dump({}), USE_CASES)
    assert any("tenant-a" in n for n in on)
    assert not any("tenant-a" in n for n in off)


def _sids(config) -> set[str]:
    return {
        st.get("Sid")
        for p in _resources(config, "gateway", "AWS::IAM::Policy")
        for st in p["PolicyDocument"]["Statement"]
    }


def test_the_gateway_may_exchange_tokens_in_direct_mode_only():
    assert "TokenExchangeVault" in _sids(CONTRACT / "direct.yaml")
    assert "TokenExchangeVault" not in _sids(REPO / "no-such-platform.yaml")


def test_the_auth_stack_gets_the_group_map_of_enabled_use_cases_only():
    config = {
        "deployment": {"platform_account": "111111111111"},
        "identity": {
            "idp": "entra_id",
            "mode": "brokered",
            "tenant_id": "11111111-2222-3333-4444-555555555555",
            "client_id": "c",
            "client_secret_name": "s",
            "group_claim": "groups",
            "group_map": {
                "tenant-a": {"g1": ["tenant-a-readers"]},
                "needs-demo": {"g2": ["needs-demo-x"]},
            },
        },
        **TENANT,
    }
    (trigger,) = [
        p
        for p in _resources(
            yaml.safe_dump(config), "auth", "AWS::Lambda::Function", USE_CASES
        )
        if "GROUP_MAP" in p.get("Environment", {}).get("Variables", {})
    ]
    assert json.loads(trigger["Environment"]["Variables"]["GROUP_MAP"]) == {
        "g1": ["tenant-a-readers"]
    }


def test_pattern_none_deploys_a_use_case_without_the_sample_orchestrator(monkeypatch):
    config = {**TENANT, "agents": {"pattern": "none"}}
    result, out = synth_app(yaml.safe_dump(config), use_cases=USE_CASES)
    assert result.returncode == 0, result.stderr[-2000:]
    built = {t.name.removesuffix(".template.json") for t in out.glob("*.template.json")}
    monkeypatch.setattr(
        pc, "discover_use_cases", lambda: pc._discover(USE_CASES, pc.UseCaseManifest)
    )
    assert built == set(PlatformConfig.model_validate(config).expected_stacks())
    assert "agentcore-workshop-dev-uc-tenant-a" in built
    assert not any(name.endswith("-runtime-orchestrator") for name in built)


def test_a_migration_needs_the_orchestrator():
    config = yaml.safe_load((REPO / "presets" / "migration.yaml").read_text())
    config["agents"] = {**config.get("agents", {}), "pattern": "none"}
    with pytest.raises(ValueError, match="pattern none builds no orchestrator"):
        PlatformConfig.model_validate(config)


def test_the_security_alert_covers_rerouting_and_rewriting_changes():
    # A rewritten Cedar permit, a repointed Gateway target or a new runtime image changes
    # what the agent may do as much as a Gateway change, so each must reach the alert.
    (rule,) = [
        r
        for r in _resources(
            CONTRACT / "production.yaml",
            "observability",
            "AWS::Events::Rule",
        )
        if r["EventPattern"]["source"] == ["aws.bedrock-agentcore"]
    ]
    names = set(rule["EventPattern"]["detail"]["eventName"])
    assert {
        "UpdatePolicy",
        "CreateGatewayTarget",
        "UpdateGatewayTarget",
        "DeleteGatewayTarget",
        "UpdateAgentRuntime",
    } <= names


def test_the_security_alert_covers_the_interceptors_code_and_configuration():
    # The interceptor runs every tenant's checks and names the role their trust rests
    # on: a code or environment change to it must reach the alert.
    (rule,) = [
        r
        for r in _resources(
            CONTRACT / "production.yaml",
            "observability",
            "AWS::Events::Rule",
        )
        if r["EventPattern"]["source"] == ["aws.lambda"]
    ]
    detail = rule["EventPattern"]["detail"]
    assert {
        "UpdateFunctionCode20150331v2",
        "UpdateFunctionConfiguration20150331v2",
    } <= set(detail["eventName"])
    names = detail["requestParameters"]["functionName"]
    assert any(isinstance(n, str) and n.endswith("-egress-interceptor") for n in names)
    assert {"wildcard"} == {k for n in names if isinstance(n, dict) for k in n}


def test_app_synthesizes_without_a_platform_yaml():
    result, out = synth_app(REPO / "no-such-platform.yaml")
    assert result.returncode == 0, result.stderr[-2000:]
    assert any(out.glob("*.template.json"))
