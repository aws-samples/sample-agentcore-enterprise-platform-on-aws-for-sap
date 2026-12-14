# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""`usecase new --template sap_kit/templates/sap-use-case` and its example, hello-sap.

use-cases/hello-sap/ has the shape the command generates (every file it writes, and the
same manifest keys), so the example is the template's proof while staying free to be
adapted or to carry files of its own, such as its contract fixture; its
synth is read-only on SAP: a claim with no write, and Cedar permits naming only the
read tools.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml
from test_layers import synth, template

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "sap_kit" / "templates" / "sap-use-case"
HELLO = REPO / "use-cases" / "hello-sap"
needs_hello_sap = pytest.mark.skipif(
    not (HELLO.is_dir() and (REPO / "layers" / "sap").is_dir()),
    reason="use-cases/hello-sap or layers/sap is not installed",
)

_spec = importlib.util.spec_from_file_location(
    "usecase", REPO / "scripts" / "usecase.py"
)
usecase = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(usecase)


@needs_hello_sap
def test_hello_sap_has_the_shape_the_template_generates(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATFORM_CONFIG", str(tmp_path / "platform.yaml"))
    manifest = yaml.safe_load((HELLO / "manifest.yaml").read_text())
    args = ["--owner", manifest["owner"], "--summary", manifest["summary"]]
    root = tmp_path / "use-cases"
    argv = ["--use-cases-dir", str(root), "new", "hello-sap", *args]
    assert usecase.main([*argv, "--template", str(TEMPLATE)]) == 0
    made = root / "hello-sap"
    assert set(_files(made)) <= set(_files(HELLO))
    generated = yaml.safe_load((made / "manifest.yaml").read_text())
    assert generated.keys() == manifest.keys()
    assert generated["name"] == manifest["name"] == "hello-sap"


@needs_hello_sap
def test_a_scaffold_carries_hello_saps_security_suppressions(tmp_path, monkeypatch):
    # hello-sap's agent stack is in the SAP layer's production fixture, which CI's
    # cdk-nag and ASH template scans read, so its suppressions are the proven set; a
    # scaffold gets the same ones, named for itself.
    monkeypatch.setenv("PLATFORM_CONFIG", str(tmp_path / "platform.yaml"))
    root = tmp_path / "use-cases"
    argv = ["--use-cases-dir", str(root), "new", "hello-sap", "--owner", "o"]
    assert usecase.main([*argv, "--summary", "s", "--template", str(TEMPLATE)]) == 0
    made = root / "hello-sap"
    nag = ".cdk-nag.yaml"
    assert (made / nag).read_text() == (HELLO / nag).read_text()
    ash = [yaml.safe_load(d.joinpath(".ash.yaml").read_text()) for d in (made, HELLO)]
    generated, example = (a["global_settings"]["suppressions"] for a in ash)
    assert generated and all(entry in example for entry in generated)
    assert {e["rule_id"] for e in example if "agent.template" in e["path"]} <= {
        e["rule_id"] for e in generated
    }


def _files(folder: Path) -> list[str]:
    return sorted(
        p.relative_to(folder).as_posix()
        for p in folder.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    )


def test_a_directory_without_a_manifest_is_not_a_template(tmp_path, capsys):
    root = tmp_path / "use-cases"
    argv = ["--use-cases-dir", str(root), "new", "some-name", "--dry-run"]
    assert usecase.main([*argv, "--template", str(tmp_path)]) == 1
    assert "is not a use-case template" in capsys.readouterr().err


@needs_hello_sap
def test_hello_sap_claims_and_permits_reads_only(tmp_path):
    sap = {
        "systems": {
            "s4": {
                "system_role": "sandbox",
                "base_url": "https://sap.example.com/sap/opu/odata/sap/",
                "secret_name": "x/sap/s4",
                "writes": ["update"],
            }
        },
        "access": {"hello-sap": {"read": "*"}},
    }
    check = {
        "path": "layers/sap/sap_check",
        "target_prefixes": ["sap-"],
        "request_headers": True,
    }
    config = {
        "security": {"cedar": {"enabled": True}},
        "gateway": {"interceptor_extensions": [check]},
        "layers": {"sap": sap},
        "use_cases": {"hello-sap": {}},
    }
    result = synth(tmp_path, config)
    assert result.returncode == 0, result.stderr[-2000:]
    resources = template(tmp_path, "agentcore-workshop-dev-uc-hello-sap")["Resources"]
    (claim,) = [
        r["Properties"]["Value"]["Fn::Join"][1]
        for r in resources.values()
        if r["Type"] == "AWS::SSM::Parameter"
    ]
    assert "hellosapreaderclientid" in claim[1]["Ref"]
    assert claim[2] == '"],"read":["s4"],"write":{}}'
    (permit,) = [
        r["Properties"]
        for r in resources.values()
        if r["Type"] == "AWS::BedrockAgentCore::Policy"
    ]
    statement = json.dumps(permit["Definition"]["Cedar"]["Statement"])
    assert '\\"uc-hello-sap/read\\"' in statement and "odata_read" in statement
    assert "odata_update" not in statement
