# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The generated Cognito M2M secret must not cross a stack output boundary.

deploy.sh's migration off the old export, the client rotation, its guards and the
export's allow-list run against a stub AWS CLI in scripts/check-deploy-config.sh."""

from __future__ import annotations

import json
from pathlib import Path

import aws_cdk as cdk
import pytest
import yaml
from app_synth import synth_app

from stacks.auth_stack import AuthStack
from stacks.identity_stack import IdentityStack


def _synthesized_templates(tmp_path, *, retain_legacy_export=False):
    app = cdk.App(outdir=str(tmp_path))
    env = cdk.Environment(account="111111111111", region="us-east-1")
    auth = AuthStack(
        app,
        "test-auth",
        project_name="test-platform",
        environment="test",
        retain_legacy_m2m_client=retain_legacy_export,
        publish_legacy_m2m_interface=retain_legacy_export,
        env=env,
    )
    identity = IdentityStack(
        app,
        "test-identity",
        project_name="test-platform",
        environment="test",
        gateway_m2m_client_id=auth.m2m_client_id,
        gateway_m2m_client_secret_name=auth.m2m_client_secret_name,
        gateway_m2m_client_secret=(
            auth.legacy_m2m_client_secret if retain_legacy_export else None
        ),
        cognito_discovery_url=auth.discovery_url,
        env=env,
    )
    identity.add_dependency(auth)

    assembly = app.synth()
    return (
        assembly.get_stack_by_name("test-auth").template,
        assembly.get_stack_by_name("test-identity").template,
    )


def test_generated_m2m_secret_is_stored_in_secrets_manager(tmp_path):
    auth_template, _ = _synthesized_templates(tmp_path)

    secrets = [
        resource
        for resource in auth_template["Resources"].values()
        if resource["Type"] == "AWS::SecretsManager::Secret"
    ]
    assert len(secrets) == 1
    assert "UserPoolClient.ClientSecret" in json.dumps(secrets[0]["Properties"])


def test_secret_value_is_not_exported_or_imported(tmp_path):
    auth_template, identity_template = _synthesized_templates(tmp_path)

    exported_values = json.dumps(
        [output["Value"] for output in auth_template.get("Outputs", {}).values()]
    )
    assert "UserPoolClient.ClientSecret" not in exported_values

    identity_json = json.dumps(identity_template)
    assert "resolve:secretsmanager" in identity_json
    assert "UserPoolClient.ClientSecret" not in identity_json


def test_upgrade_compatibility_synthesis_retains_old_export_temporarily(tmp_path):
    auth_template, identity_template = _synthesized_templates(
        tmp_path, retain_legacy_export=True
    )

    exported_values = json.dumps(
        [output["Value"] for output in auth_template.get("Outputs", {}).values()]
    )
    assert "UserPoolClient.ClientSecret" in exported_values
    assert any("M2MClientSecret" in key for key in auth_template.get("Outputs", {}))
    provider = next(
        resource
        for resource in identity_template["Resources"].values()
        if resource["Type"] == "AWS::BedrockAgentCore::OAuth2CredentialProvider"
    )
    client_secret = provider["Properties"]["Oauth2ProviderConfigInput"][
        "CustomOauth2ProviderConfig"
    ]["ClientSecret"]
    assert "UserPoolClientClientSecret" in client_secret["Fn::ImportValue"]


def test_normal_synthesis_contains_only_the_rotated_m2m_client(tmp_path):
    auth_template, _ = _synthesized_templates(tmp_path)
    clients = {
        resource["Properties"]["ClientName"]: resource["Properties"]
        for resource in auth_template["Resources"].values()
        if resource["Type"] == "AWS::Cognito::UserPoolClient"
    }

    assert "test-platform-test-m2m-client-v2" in clients
    assert "test-platform-test-m2m-client" not in clients
    replacement = clients["test-platform-test-m2m-client-v2"]
    assert replacement["AccessTokenValidity"] == 60
    assert replacement["TokenValidityUnits"]["AccessToken"] == "minutes"


def test_compatibility_synthesis_keeps_old_and_new_m2m_clients(tmp_path):
    auth_template, _ = _synthesized_templates(tmp_path, retain_legacy_export=True)
    client_names = {
        resource["Properties"]["ClientName"]
        for resource in auth_template["Resources"].values()
        if resource["Type"] == "AWS::Cognito::UserPoolClient"
    }

    assert "test-platform-test-m2m-client-v2" in client_names
    assert "test-platform-test-m2m-client" in client_names


# A brokered federation whose workload side is the synth's account (111111111111).
FEDERATED_WORKLOAD = {
    "deployment": {
        "strategy": "federated",
        "platform_account": "000000000000",
        "workload_accounts": ["111111111111"],
        "federation": {
            "gateway_url": "https://gw.gateway.bedrock-agentcore.us-east-1.amazonaws.com/mcp",
            "issuer_url": "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_pool",
            "m2m_client_id": "current-client",
            "m2m_client_secret_name": "agentcore/platform-m2m",
        },
    }
}


def _allowed_clients(config: dict, context: dict) -> dict[str, list]:
    """Each authorizer's AllowedClients, by stack, synthesized with `context`."""
    result, out = synth_app(
        yaml.safe_dump(config),
        env={
            "CDK_CONTEXT_JSON": json.dumps({"aws:cdk:bundling-stacks": [], **context})
        },
    )
    assert result.returncode == 0, result.stderr[-2000:]
    found = {}
    for path in out.glob("*.template.json"):
        for r in json.loads(path.read_text())["Resources"].values():
            jwt = (
                r.get("Properties", {})
                .get("AuthorizerConfiguration", {})
                .get("CustomJWTAuthorizer", {})
            )
            if "AllowedClients" in jwt:
                found[path.name] = jwt["AllowedClients"]
    return found


@pytest.mark.parametrize(
    "config", [FEDERATED_WORKLOAD, {}], ids=["workload", "centralized"]
)
def test_a_retired_client_id_stays_allowed_while_it_drains(config):
    draining = _allowed_clients(config, {"retired_m2m_client_id": "previous-client"})
    assert draining
    for clients in draining.values():
        assert "previous-client" in clients
    for clients in _allowed_clients(config, {}).values():
        assert "previous-client" not in clients


def test_docs_never_deploy_a_platform_stack_with_cdk_directly():
    # A bare `cdk deploy <stack>` skips deploy.sh's upgrade guards (the M2M secret
    # migration and rotation), so no page may tell an operator to run one.
    root = Path(__file__).parents[1]
    for page in sorted((root / "docs").rglob("*.md")):
        assert "cdk deploy agentcore-" not in page.read_text(), page.name
