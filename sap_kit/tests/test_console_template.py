# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""`usecase new --template sap_kit/templates/sap-use-case --with console`: what it
generates fills every token and synthesizes on the SAP layer, with the console's client
on the platform's rules and its API behind the pool's authorizer; its shared code stays
linked to sap_kit/.

The console itself (`frontend/`) builds with `npm ci && npm run build`, which the deploy
runs; this synthesizes with bundling off.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import yaml
from test_layers import synth, template

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "sap_kit" / "templates" / "sap-use-case"
NAME = "console-probe"

_spec = importlib.util.spec_from_file_location(
    "usecase", REPO / "scripts" / "usecase.py"
)
usecase = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(usecase)


def _scaffold(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("PLATFORM_CONFIG", str(tmp_path / "platform.yaml"))
    root = tmp_path / "use-cases"
    argv = ["--use-cases-dir", str(root), "new", NAME, "--summary", "Probe: a console"]
    assert usecase.main([*argv, "--template", str(TEMPLATE), "--with", "console"]) == 0
    return root


def test_it_fills_every_token_and_links_the_shared_code(tmp_path, monkeypatch):
    made = _scaffold(tmp_path, monkeypatch) / NAME
    for path in made.rglob("*"):
        if path.is_file() and not path.is_symlink():
            assert "{{" not in path.read_text(), path
    assert not (made / "+console").exists()
    assert os.access(made / "verify.py", os.X_OK)
    for shared in ("console_api.py", "mcp_gateway_proxy.py"):
        link = made / "api" / shared
        assert link.is_symlink() and not os.path.isabs(os.readlink(link))
        assert link.resolve() == REPO / "sap_kit" / shared
    lock = json.loads((made / "frontend" / "package-lock.json").read_text())
    assert lock["name"] == f"{NAME}-console"


def test_it_synthesizes_a_console_with_its_own_client_and_api(tmp_path, monkeypatch):
    root = _scaffold(tmp_path, monkeypatch)
    example = yaml.safe_load((root / NAME / "platform.example.yaml").read_text())
    config = {
        "gateway": {
            "interceptor_extensions": [
                {
                    "path": "layers/sap/sap_check",
                    "target_prefixes": ["sap-"],
                    "request_headers": True,
                }
            ]
        },
        "layers": {
            "sap": {
                "systems": {
                    "s4": {
                        "system_role": "sandbox",
                        "base_url": "https://sap.example.com/sap/opu/odata/sap/",
                        "client": "100",
                        "secret_name": "sap/s4",
                    }
                },
                **example["layers"]["sap"],
            }
        },
        "use_cases": example["use_cases"],
    }
    result = synth(tmp_path, config, use_cases=root)
    assert result.returncode == 0, result.stderr[-2000:]

    main = template(tmp_path, f"agentcore-workshop-dev-uc-{NAME}")
    resources = list(main["Resources"].values())
    (client,) = [r for r in resources if r["Type"] == "AWS::Cognito::UserPoolClient"]
    assert client["Properties"]["AllowedOAuthFlows"] == ["code"]
    assert client["Properties"]["GenerateSecret"] is False
    (group,) = [r for r in resources if r["Type"] == "AWS::Cognito::UserPoolGroup"]
    assert group["Properties"]["GroupName"] == f"{NAME}-users"
    methods = [
        r["Properties"] for r in resources if r["Type"] == "AWS::ApiGateway::Method"
    ]
    gets = [m for m in methods if m["HttpMethod"] == "GET"]
    assert len(gets) == 2 and all(
        m["AuthorizationType"] == "COGNITO_USER_POOLS" for m in gets
    )

    web = template(tmp_path, f"agentcore-workshop-dev-uc-{NAME}-console")
    (headers,) = [
        r["Properties"]
        for r in web["Resources"].values()
        if r["Type"] == "AWS::CloudFront::ResponseHeadersPolicy"
    ]
    config_ = headers["ResponseHeadersPolicyConfig"]["SecurityHeadersConfig"]
    assert config_["ContentSecurityPolicy"]["Override"] is True
