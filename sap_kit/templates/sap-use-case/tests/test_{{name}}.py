# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""{{name}}: its stack synthesizes from platform.example.yaml on the SAP layer, and
verify.py can fail.

Add this use case's own tests beside this one; pytest.ini collects use-cases/*/tests.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess  # nosec B404 — running our own scripts, no shell
import sys
from pathlib import Path

import pytest
import yaml

UC = Path(__file__).resolve().parents[1]
if UC.name.startswith("_"):
    pytest.skip("the template itself, not a use case", allow_module_level=True)

from app_synth import synth_app  # tests/, on the path through conftest.py

# What the operator sets once for the SAP layer: one sandbox system, the layer's check, Cedar.
LAYER = {
    "gateway": {
        "interceptor_extensions": [
            {
                "path": "layers/sap/sap_check",
                "target_prefixes": ["sap-"],
                "request_headers": True,
            }
        ]
    },
    "security": {"cedar": {"enabled": True}},
    "layers": {
        "sap": {
            "systems": {
                "s4": {
                    "system_role": "sandbox",
                    "base_url": "https://sap.example.com/sap/opu/odata/sap/",
                    "client": "100",
                    "secret_name": "sap/s4",
                }
            }
        }
    },
}


def test_the_stack_synthesizes_from_the_example_config():
    example = yaml.safe_load((UC / "platform.example.yaml").read_text())
    config = {**LAYER, "use_cases": example["use_cases"]}
    config["layers"] = {"sap": {**LAYER["layers"]["sap"], **example["layers"]["sap"]}}
    # {{#approvals}}
    # The layer's check, then this use case's own.
    config["gateway"] = example["gateway"]
    # {{/approvals}}
    result, out = synth_app(yaml.safe_dump(config))
    assert result.returncode == 0, result.stderr[-2000:]
    for suffix in yaml.safe_load((UC / "manifest.yaml").read_text())["stacks"]:
        assert (out / f"agentcore-workshop-dev-{suffix}.template.json").is_file()
    agent = json.loads(
        (out / "agentcore-workshop-dev-uc-{{name}}-agent.template.json").read_text()
    )
    (runtime,) = [
        r["Properties"]
        for r in agent["Resources"].values()
        if r["Type"] == "AWS::BedrockAgentCore::Runtime"
    ]
    env = runtime["EnvironmentVariables"]
    tools = env["AGENT_TOOLS"].split(",")
    assert "sap-s4___find_sap_services" in tools
    assert all(
        t.rsplit("___", 1)[1] not in ("odata_create", "odata_update") for t in tools
    )
    # {{#approvals}}
    # The model reaches the write tools here, and the agent's hook pauses each for approval.
    assert sorted(env["APPROVALS_WRITE_TOOLS"].split(",")) == [
        "sap-s4___odata_create",
        "sap-s4___odata_update",
    ]
    # {{/approvals}}
    # Only the reader may invoke it.
    (allowed,) = runtime["AuthorizerConfiguration"]["CustomJWTAuthorizer"][
        "AllowedClients"
    ]
    assert "gateway/use-case-clients/{{name}}/reader/client-id" in json.dumps(allowed)
    # {{^app}}
    assert "RUN_EVENTS_HTTP_DOMAIN" not in env
    # {{/app}}
    # {{#app}}
    assert "RUN_EVENTS_HTTP_DOMAIN" in env
    main = json.loads(
        (out / "agentcore-workshop-dev-uc-{{name}}.template.json").read_text()
    )
    resources = list(main["Resources"].values())
    (group,) = [r for r in resources if r["Type"] == "AWS::Cognito::UserPoolGroup"]
    assert group["Properties"]["GroupName"] == "{{name}}-users"
    (client,) = [r for r in resources if r["Type"] == "AWS::Cognito::UserPoolClient"]
    assert client["Properties"]["AllowedOAuthFlows"] == ["code"]
    assert client["Properties"]["GenerateSecret"] is False
    posts = [
        r["Properties"]
        for r in resources
        if r["Type"] == "AWS::ApiGateway::Method"
        and r["Properties"]["HttpMethod"] == "POST"
    ]
    # {{^approvals}}
    assert len(posts) == 2
    # {{/approvals}}
    # {{#approvals}}
    # POST /runs, /runs/stop, /stop, /proposals/{id}/approve and /deny; DELETE /stop.
    assert len(posts) == 5
    assert [
        r
        for r in resources
        if r["Type"] == "AWS::ApiGateway::Method"
        and r["Properties"]["HttpMethod"] == "DELETE"
    ]
    # {{/approvals}}
    # {{/app}}


def _no_aws_env() -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": os.environ.get("HOME", "/tmp"),  # nosec B108 — only a fallback HOME
        "AWS_CONFIG_FILE": os.devnull,
        "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
        "AWS_EC2_METADATA_DISABLED": "true",
        "AWS_REGION": "us-east-1",
    }


def test_verify_fails_without_a_deployment():
    env = _no_aws_env()
    result = subprocess.run(  # nosec B603 — fixed argv
        [sys.executable, str(UC / "verify.py")],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 1, result.stdout
    assert result.stderr.startswith("FAIL:"), result.stderr
    assert "Traceback" not in result.stderr


def _ops(*args: str):
    return subprocess.run(  # nosec B603 — fixed argv
        [sys.executable, str(UC / "ops.py"), *args],
        env=_no_aws_env(),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_ask_fails_without_a_deployment():
    result = _ops("ask", "Which SAP services can you read?")
    assert result.returncode == 1, result.stdout
    assert "FAIL:" in result.stderr + result.stdout
    assert "Traceback" not in result.stderr


def test_ask_needs_a_question():
    assert _ops("ask").returncode == 2


def _load(stem: str):
    spec = importlib.util.spec_from_file_location(f"uc_{stem}", UC / f"{stem}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Ssm:
    class exceptions:
        class ParameterNotFound(Exception):
            pass

    def get_parameter(self, Name):
        return {"Parameter": {"Value": "arn:aws:bedrock-agentcore:x:1:runtime/r"}}


@pytest.fixture
def ask_in_process(monkeypatch):
    """ops.ask with AWS and the reader's sign-in stubbed; returns a setter for the answer."""
    import boto3

    from sap_kit import agent_call, mcp_gateway_proxy

    monkeypatch.setattr(boto3, "client", lambda *a, **k: _Ssm())
    monkeypatch.setattr(
        mcp_gateway_proxy, "ReaderToken", lambda *a, **k: lambda: "bearer"
    )

    def given(answer):
        def fake(arn, region, bearer, question, *, session, out=None, **kw):
            out("partial")
            return answer

        monkeypatch.setattr(agent_call, "ask", fake)

    return given


def test_ops_ask_prints_the_tools_it_called(ask_in_process, capsys):
    from sap_kit.agent_call import Answer

    ask_in_process(Answer("partial", ["sap-s4___find_sap_services"], True, None))
    assert _load("ops").ask(["Which", "services?"]) == 0
    assert "Tools called: sap-s4___find_sap_services" in capsys.readouterr().out


def test_ops_ask_fails_on_a_run_error(ask_in_process, capsys):
    from sap_kit.agent_call import Answer

    ask_in_process(Answer("partial", [], False, "the run stopped"))
    assert _load("ops").ask(["Hi?"]) == 1
    assert "FAIL: the run stopped" in capsys.readouterr().err


def _agent_check(monkeypatch, *, tools, no_bearer_raises):
    from sap_kit import agent_call

    def fake(arn, region, bearer, question, *, session, **kw):
        if bearer is None:
            if no_bearer_raises:
                raise agent_call.AgentError(401, "no")
            return agent_call.Answer("ok", tools, True, None)
        return agent_call.Answer("ok", tools, True, None)

    monkeypatch.setattr(agent_call, "ask", fake)
    _load("verify")._check_agent(
        lambda name: "arn", lambda: "bearer", "us-east-1", "sap-s4"
    )


def test_the_agent_check_passes_when_it_calls_a_sap_tool(monkeypatch):
    _agent_check(
        monkeypatch, tools=["sap-s4___find_sap_services"], no_bearer_raises=True
    )


def test_the_agent_check_fails_without_a_sap_tool(monkeypatch):
    with pytest.raises(SystemExit, match="FAIL:"):
        _agent_check(monkeypatch, tools=[], no_bearer_raises=True)


def test_the_agent_check_fails_when_no_bearer_is_answered(monkeypatch):
    with pytest.raises(SystemExit, match="FAIL:"):
        _agent_check(
            monkeypatch, tools=["sap-s4___find_sap_services"], no_bearer_raises=False
        )
