# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""A2A sub-agents must serve the A2A contract, not the HTTP one.

The defect these guard against was invisible from the outside: the sub-agents
were built on BedrockAgentCoreApp (HTTP `/invocations` on 8080) while AgentCore
routes A2A traffic to JSON-RPC on port 9000. Stacks deployed clean, container
logs were clean, and every invoke returned HTTP 424 — for as long as the A2A
runtimes had existed, because module 8's verify only read an SSM parameter.

The test environment has no strands, so the serve helper runs against stand-ins
for it and uvicorn; the images' build is read off a synth, and their Dockerfiles
and requirements are read as the artifacts they are.
"""

import asyncio
import importlib.util
import io
import json
import re
import sys
import types
from pathlib import Path

import pytest
from app_synth import synth_app

REPO = Path(__file__).resolve().parents[1]
A2A_AGENTS = ("code-agent", "research-agent")
SERVE_HELPER = REPO / "agent-code" / "shared" / "a2a_serve.py"


def _agent_src(name: str) -> str:
    return (REPO / "agent-code" / name / "agent.py").read_text()


def _dockerfile(name: str) -> str:
    return (REPO / "agent-code" / name / "Dockerfile").read_text()


@pytest.fixture
def served(monkeypatch):
    """serve_a2a run against stand-ins: the A2A server's arguments, the routes it
    added to the app, and where uvicorn was told to listen."""
    seen = {"routes": {}}

    class App:
        def get(self, path):
            def register(handler):
                seen["routes"][path] = handler
                return handler

            return register

    class A2AServer:
        def __init__(self, **kwargs):
            seen["server"] = kwargs

        def to_fastapi_app(self):
            return App()

    a2a = types.ModuleType("strands.multiagent.a2a")
    a2a.A2AServer = A2AServer
    strands = types.ModuleType("strands")
    strands.Agent = object
    uvicorn = types.ModuleType("uvicorn")
    uvicorn.run = lambda app, host, port: seen.update(listen=(host, port))
    for name, module in {
        "strands": strands,
        "strands.multiagent": types.ModuleType("strands.multiagent"),
        "strands.multiagent.a2a": a2a,
        "uvicorn": uvicorn,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location("a2a_serve_probe", SERVE_HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.serve_a2a(types.SimpleNamespace(name="probe"))
    return seen


def test_the_serve_helper_listens_on_the_contract_port_at_the_root(served):
    assert served["listen"] == ("0.0.0.0", 9000)  # nosec B104 — the contract's
    assert served["server"]["port"] == 9000
    assert served["server"]["serve_at_root"] is True


def test_ping_is_healthy_and_does_not_advance_a_timestamp(served):
    """Strands' A2AServer provides / and the agent card but NOT /ping. A ping whose
    time_of_last_update moves every call reads as a continuous status change: the
    idle timeout never fires, sessions run to MaxLifetime, and the account's
    session quota drains. The field is optional — omit it."""
    assert asyncio.run(served["routes"]["/ping"]()) == {"status": "Healthy"}


@pytest.mark.parametrize("name", A2A_AGENTS)
def test_a2a_agents_serve_a2a_not_http(name):
    src = _agent_src(name)
    assert "serve_a2a" in src, f"{name} must serve the A2A contract"
    assert "BedrockAgentCoreApp" not in src, (
        f"{name} uses BedrockAgentCoreApp — that is the HTTP contract on port "
        "8080, and AgentCore will return 424 for every A2A invoke"
    )


@pytest.mark.parametrize("name", A2A_AGENTS)
def test_a2a_dockerfiles_expose_9000_and_healthcheck_it(name):
    body = _dockerfile(name)
    assert "EXPOSE 9000" in body, f"{name}: A2A serves on 9000"
    assert "8080" not in body, f"{name}: 8080 is the HTTP contract's port"
    assert "localhost:9000/ping" in body, (
        f"{name}: healthcheck must probe the A2A ping endpoint"
    )


@pytest.mark.parametrize("name", A2A_AGENTS)
def test_a2a_dockerfiles_copy_shared(name):
    """serve_a2a lives in shared/, so the image has to contain it."""
    assert "COPY shared/ shared/" in _dockerfile(name)


@pytest.mark.parametrize("name", A2A_AGENTS)
def test_a2a_requirements_include_the_a2a_extra(name):
    reqs = (REPO / "agent-code" / name / "requirements.txt").read_text()
    assert "strands-agents[a2a]" in reqs, (
        f"{name}: A2AServer needs the a2a extra (a2a-sdk), or the import fails "
        "at container start"
    )


def test_app_builds_both_a2a_agents_from_the_shared_context():
    """Both need shared/, so their build context is agent-code/ with a pattern."""
    result, out = synth_app(REPO / "no-such-platform.yaml")
    assert result.returncode == 0, result.stderr[-2000:]
    for name in A2A_AGENTS:
        (template,) = out.glob(f"*-runtime-{name}.template.json")
        assert f"-f {name}/Dockerfile" in template.read_text(), (
            f"{name} must build from the agent-code context to get shared/"
        )


def test_module_8_verify_actually_invokes():
    """The reason this defect survived: the verify only read an SSM parameter,
    so it passed against runtimes that could not be invoked at all."""
    src = (REPO / "scripts" / "deploy.sh").read_text()
    verify = re.search(r"MODULE_VERIFY\[8\]='([^']+)'", src)
    assert verify, "MODULE_VERIFY[8] not found"
    command = verify.group(1)
    assert "invoke.py" in command and "--a2a" in command, (
        f"module 8 must prove an A2A invoke works, got: {command}"
    )


def test_invoke_sends_an_a2a_runtime_json_rpc_message_send(monkeypatch):
    """A2A runtimes speak JSON-RPC message/send, not {"prompt": ...}."""
    sys.path.insert(0, str(REPO / "scripts"))
    import invoke

    sent = {}
    reply = {
        "jsonrpc": "2.0",
        "id": "1",
        "result": {"artifacts": [{"parts": [{"kind": "text", "text": "done"}]}]},
    }

    class Client:
        def invoke_agent_runtime(self, **kwargs):
            sent.update(kwargs)
            return {"response": io.BytesIO(json.dumps(reply).encode())}

    boto3 = types.SimpleNamespace(client=lambda service, region_name: Client())
    monkeypatch.setitem(sys.modules, "boto3", boto3)
    out = invoke.invoke_a2a(
        "hi", "s" * 33, "code-agent", runtime_arn="arn:runtime", region="us-east-1"
    )
    envelope = json.loads(sent["payload"])
    assert envelope["method"] == "message/send"
    assert envelope["params"]["message"]["parts"] == [{"kind": "text", "text": "hi"}]
    assert out == "AGENT TEXT: done"
