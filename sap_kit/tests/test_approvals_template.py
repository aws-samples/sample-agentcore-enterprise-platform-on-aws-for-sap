# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""`usecase new --template sap_kit/templates/sap-use-case --with app --with approvals`: it
needs the web app, fills every token, links its check and its agent kit to sap_kit/, and
synthesizes with its own check after the SAP layer's (and refuses to without it).

The synth lists the committed fixture `sap_kit/tests/fixtures/approvals_probe_check` as the
check, because the Gateway bundles an extension from a repository path; the scaffold's own
`__init__.py` is kept equal to the fixture's.
"""

from __future__ import annotations

import ast
import asyncio
import importlib.util
import json
import os
import runpy
import sys
import types
from pathlib import Path

import pytest
import yaml
from test_layers import synth, template

from sap_kit import proposal, run_grant

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "sap_kit" / "templates" / "sap-use-case"
FIXTURE = REPO / "sap_kit" / "tests" / "fixtures" / "approvals_probe_check"
NAME = "approvals-probe"
MODULE = "approvals_probe"
needs_sap_layer = pytest.mark.skipif(
    not (REPO / "layers" / "sap").is_dir(), reason="layers/sap is not installed"
)
LAYER_CHECK = {
    "path": "layers/sap/sap_check",
    "target_prefixes": ["sap-"],
    "request_headers": True,
}
OWN_CHECK = {
    "path": "sap_kit/tests/fixtures/approvals_probe_check",
    "target_prefixes": ["sap-"],
    "request_headers": True,
}

_spec = importlib.util.spec_from_file_location(
    "usecase", REPO / "scripts" / "usecase.py"
)
usecase = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(usecase)


def _scaffold(tmp_path: Path, monkeypatch, *parts: str) -> Path:
    monkeypatch.setenv("PLATFORM_CONFIG", str(tmp_path / "platform.yaml"))
    (tmp_path / "sap_kit").symlink_to(REPO / "sap_kit")
    root = tmp_path / "use-cases"
    argv = ["--use-cases-dir", str(root), "new", NAME, "--summary", "Probe: approvals"]
    with_parts = [arg for part in parts for arg in ("--with", part)]
    assert usecase.main([*argv, "--template", str(TEMPLATE), *with_parts]) == 0
    return root


def _config(root: Path, extensions: list[dict]) -> dict:
    example = yaml.safe_load((root / NAME / "platform.example.yaml").read_text())
    return {
        "gateway": {"interceptor_extensions": extensions},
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
                },
                **example["layers"]["sap"],
            }
        },
        "use_cases": example["use_cases"],
    }


def test_approvals_needs_the_app(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PLATFORM_CONFIG", str(tmp_path / "platform.yaml"))
    argv = [
        "--use-cases-dir",
        str(tmp_path / "use-cases"),
        "new",
        NAME,
        "--summary",
        "s",
    ]
    assert (
        usecase.main([*argv, "--template", str(TEMPLATE), "--with", "approvals"]) != 0
    )
    assert "part approvals requires app; add --with app" in capsys.readouterr().err
    assert not (tmp_path / "use-cases" / NAME).exists()


def test_it_fills_every_token_and_links_its_check_and_kit(tmp_path, monkeypatch):
    made = _scaffold(tmp_path, monkeypatch, "app", "approvals") / NAME
    for path in made.rglob("*"):
        if path.is_file() and not path.is_symlink():
            assert "{{" not in path.read_text(), path
    assert not (made / "+approvals").exists() and not (made / "parts.yaml").exists()
    check = made / f"{MODULE}_check"
    kit = REPO / "sap_kit"
    for linked, target in (
        (check / "approvals_check.py", kit / "approvals_check.py"),
        (check / "emergency_stop.py", kit / "emergency_stop.py"),
        (check / "proposal.py", kit / "proposal.py"),
        (check / "run_grant.py", kit / "run_grant.py"),
        (check / "trusted.py", kit / "trusted.py"),
        (made / "agent" / "kit" / "approvals.py", kit / "agent" / "approvals.py"),
        (made / "agent" / "kit" / "proposal.py", kit / "proposal.py"),
        (made / "agent" / "kit" / "run_grant.py", kit / "run_grant.py"),
    ):
        assert linked.is_symlink() and not os.path.isabs(os.readlink(linked)), linked
        assert linked.resolve() == target.resolve(), linked
    assert (check / "__init__.py").read_text() == (FIXTURE / "__init__.py").read_text()
    allowed = runpy.run_path(str(check / "allowed.py"))
    assert allowed["ALLOWED"] == {} and allowed["READS"] is None
    manifest = yaml.safe_load((made / "manifest.yaml").read_text())
    assert {c["name"]: c["scopes"] for c in manifest["gateway_clients"]} == {
        "reader": ["read"],
        "writer": ["read", "write"],
    }
    example = yaml.safe_load((made / "platform.example.yaml").read_text())
    assert example["use_cases"][NAME] == {"approvals_required": 1}
    assert example["layers"]["sap"]["access"][NAME]["write"] == {
        "s4": ["create", "update"]
    }
    paths = [e["path"] for e in example["gateway"]["interceptor_extensions"]]
    assert paths == ["layers/sap/sap_check", f"use-cases/{NAME}/{MODULE}_check"]


@needs_sap_layer
def test_it_synthesizes_with_its_check_after_the_layers(tmp_path, monkeypatch):
    root = _scaffold(tmp_path, monkeypatch, "app", "approvals")
    config = _config(root, [LAYER_CHECK, OWN_CHECK])
    config["use_cases"][NAME] = {"approvals_required": 2}
    result = synth(tmp_path, config, use_cases=root)
    assert result.returncode == 0, result.stderr[-2000:]

    main = template(tmp_path, f"agentcore-workshop-dev-uc-{NAME}")
    resources = list(main["Resources"].values())
    assert len([r for r in resources if r["Type"] == "AWS::DynamoDB::Table"]) == 2
    methods = [
        r["Properties"]["HttpMethod"]
        for r in resources
        if r["Type"] == "AWS::ApiGateway::Method"
    ]
    # POST /runs, /runs/stop, /stop, /proposals/{id}/approve and /deny; DELETE /stop.
    assert methods.count("POST") == 5 and methods.count("DELETE") == 1
    # The use case's approvals_required reaches the approvals API.
    assert [
        r
        for r in resources
        if r["Type"] == "AWS::Lambda::Function"
        and (r["Properties"].get("Environment") or {})
        .get("Variables", {})
        .get("APPROVALS_REQUIRED")
        == "2"
    ]
    # Only the approvers group decides: the stack creates it and names it to the API.
    groups = [
        r["Properties"]["GroupName"]
        for r in resources
        if r["Type"] == "AWS::Cognito::UserPoolGroup"
    ]
    assert f"{NAME}-approvers" in groups and f"{NAME}-users" in groups
    deciders = [
        v["APPROVERS_GROUP"]
        for v in _values(resources, "Variables")
        if "APPROVERS_GROUP" in v
    ]
    assert deciders == [f"{NAME}-approvers"]
    claim = json.dumps([r for r in resources if r["Type"] == "AWS::SSM::Parameter"])
    assert f"{MODULE}_check" in claim and "governed_by" in claim

    agent = template(tmp_path, f"agentcore-workshop-dev-uc-{NAME}-agent")
    (runtime,) = [
        r["Properties"]
        for r in agent["Resources"].values()
        if r["Type"] == "AWS::BedrockAgentCore::Runtime"
    ]
    env = runtime["EnvironmentVariables"]
    reads = env["AGENT_TOOLS"].split(",")
    writes = env["APPROVALS_WRITE_TOOLS"].split(",")
    assert all(t.rsplit("___", 1)[1] not in proposal.WRITE_TOOLS for t in reads)
    assert sorted(writes) == ["sap-s4___odata_create", "sap-s4___odata_update"]
    # The hook reads the row before and after each write, on the write's own target.
    assert {f"{w.partition('___')[0]}___odata_read" for w in writes} <= set(reads)
    assert {"PROPOSALS_TABLE", "APPROVALS_ALLOWED"} <= set(env)
    assert json.loads(env["APPROVALS_ALLOWED"]) == {}
    # The invoker's grant reaches the agent: the runtime admits its header.
    (allowlist,) = _values(runtime, "RequestHeaderAllowlist")
    assert run_grant.RUNTIME_GRANT_HEADER in allowlist
    # The agent's Gateway client is the writer, with the read and write scopes.
    assert env["GATEWAY_SCOPES"] == f"uc-{NAME}/read uc-{NAME}/write"
    (provider,) = [
        r["Properties"]
        for r in agent["Resources"].values()
        if r["Type"] == "AWS::BedrockAgentCore::OAuth2CredentialProvider"
    ]
    (client_id,) = _values(provider, "ClientId")
    named = json.dumps(agent["Parameters"][client_id["Ref"]])
    assert f"use-case-clients/{NAME}/writer/client-id" in named
    policies = json.dumps(
        [r for r in agent["Resources"].values() if r["Type"] == "AWS::IAM::Policy"]
    )
    assert "dynamodb:PutItem" in policies and "dynamodb:LeadingKeys" in policies

    # The Gateway hands the checks the request's headers: the run's id and its grant.
    gateways = [
        r["Properties"]
        for path in (tmp_path / "cdk.out").glob("*.template.json")
        for r in json.loads(path.read_text()).get("Resources", {}).values()
        if r["Type"] == "AWS::BedrockAgentCore::Gateway"
    ]
    assert [True] in [_values(g, "PassRequestHeaders") for g in gateways]

    # The invoker resumes, supersedes and mints on both tables; the approvals API calls it.
    (invoker,) = [
        r["Properties"]["Environment"]["Variables"]
        for key, r in main["Resources"].items()
        if r["Type"] == "AWS::Lambda::Function" and "RunInvoker" in key
    ]
    assert {"PROPOSALS_TABLE", "GRANTS_TABLE"} <= set(invoker)
    assert [
        r
        for r in resources
        if r["Type"] == "AWS::Lambda::Function"
        # CDK's own custom-resource function has no environment.
        and "INVOKER_FUNCTION_NAME" in (_values(r, "Variables") or [{}])[0]
    ]
    invokes = [
        s
        for r in resources
        if r["Type"] == "AWS::IAM::Policy"
        for s in r["Properties"]["PolicyDocument"]["Statement"]
        if "lambda:InvokeFunction" in json.dumps(s["Action"])
    ]
    assert invokes


def _values(node, key: str) -> list:
    """Every value under `key`, anywhere in a template fragment."""
    if isinstance(node, dict):
        found = [node[key]] if key in node else []
        return found + [v for child in node.values() for v in _values(child, key)]
    if isinstance(node, list):
        return [v for child in node for v in _values(child, key)]
    return []


@needs_sap_layer
def test_a_synth_without_its_check_is_refused(tmp_path, monkeypatch):
    root = _scaffold(tmp_path, monkeypatch, "app", "approvals")
    result = synth(tmp_path, _config(root, [LAYER_CHECK]), use_cases=root)
    assert result.returncode != 0
    assert f"lists no {MODULE}_check" in result.stderr


def test_the_agent_imports_only_what_the_kit_defines(tmp_path, monkeypatch):
    agent = _scaffold(tmp_path, monkeypatch, "app", "approvals") / NAME / "agent"
    source = (agent / "agent.py").read_text()
    compile(source, "agent.py", "exec")
    seen = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ImportFrom) or not (node.module or "").startswith(
            "kit"
        ):
            continue
        if node.module == "kit":
            for alias in node.names:
                assert (agent / "kit" / f"{alias.name}.py").is_file(), alias.name
                seen.add(alias.name)
            continue
        module = ast.parse((agent / f"{node.module.replace('.', '/')}.py").read_text())
        defined = {
            n.name
            for n in module.body
            if isinstance(n, (ast.FunctionDef, ast.ClassDef))
        } | {
            t.id
            for n in module.body
            if isinstance(n, (ast.Assign, ast.AnnAssign))
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target])
            if isinstance(t, ast.Name)
        }
        for alias in node.names:
            assert alias.name in defined, f"{node.module}.{alias.name}"
        seen.add(node.module)
    # The approvals branch's own imports are among those checked.
    assert {"approvals", "kit.run_grant"} <= seen


def test_an_approved_resume_makes_the_write_through_the_templates_agent(
    tmp_path, monkeypatch, fake_table, runs
):
    """The scaffolded agent.py end to end over two invocations, as the invoker makes them:
    the write pauses on ApprovalHook's interrupt with one stored proposal, and the ledger's
    resume input, with the run's grant in the runtime header, makes it. The model, the
    Gateway, memory and the run channel are fakes; Strands and the AG-UI adapter are real."""
    for module in ("strands", "ag_ui_strands", "bedrock_agentcore.runtime", "jwt"):
        pytest.importorskip(module)
    import boto3
    from strands import tool
    from strands.models import Model
    from strands.session.file_session_manager import FileSessionManager
    from strands.tools import ToolProvider

    store = runs("approval_store")
    agent_dir = _scaffold(tmp_path, monkeypatch, "app", "approvals") / NAME / "agent"
    args = {
        "service_name": "API_BUSINESS_PARTNER",
        "entity_set": "A_SupplierCompany",
        "identifier_fields": {"Supplier": "10300001", "CompanyCode": "1010"},
        "payload": {"PaymentTerms": "NT30"},
    }
    allowed = {
        "API_BUSINESS_PARTNER": {
            "A_SupplierCompany": {
                "ops": ["update"],
                "key": ["Supplier", "CompanyCode"],
                "fields": ["PaymentTerms"],
            }
        }
    }
    row = {"Supplier": "10300001", "CompanyCode": "1010", "PaymentTerms": "0004"}
    made, clients, sent = [], [], []
    table = fake_table("proposal_id")

    @tool(name="sap-s4___odata_update")
    def write(
        service_name: str,
        entity_set: str,
        identifier_fields: dict,
        payload: dict,
    ) -> str:
        """A SAP write."""
        made.append(
            {
                "service_name": service_name,
                "entity_set": entity_set,
                "identifier_fields": identifier_fields,
                "payload": payload,
            }
        )
        row.update(payload)
        return json.dumps({"success": True})

    class Gateway(ToolProvider):
        """The Gateway client: the model's write tool, and the hook's reads."""

        def __init__(self, tools, headers):
            clients.append({"tools": sorted(tools), "headers": dict(headers or {})})

        async def load_tools(self, **kwargs):
            return [write]

        def add_consumer(self, consumer_id, **kwargs): ...
        def remove_consumer(self, consumer_id, **kwargs): ...

        def call_tool_sync(self, tool_use_id, name, arguments):
            assert name == "sap-s4___odata_read", name
            text = json.dumps({"success": True, "data": [dict(row)]})
            return {
                "status": "success",
                "toolUseId": tool_use_id,
                "content": [{"text": text}],
            }

    class Scripted(Model):
        failed = None

        def update_config(self, **kwargs): ...
        def get_config(self):
            return {}

        async def structured_output(self, *a, **k):
            raise NotImplementedError

        async def stream(self, messages, tool_specs=None, system_prompt=None, **kw):
            answered = any("toolResult" in b for m in messages for b in m["content"])
            yield {"messageStart": {"role": "assistant"}}
            if not answered:
                start = {
                    "toolUse": {"toolUseId": "t-1", "name": "sap-s4___odata_update"}
                }
                yield {"contentBlockStart": {"start": start}}
                yield {
                    "contentBlockDelta": {
                        "delta": {"toolUse": {"input": json.dumps(args)}}
                    }
                }
                yield {"contentBlockStop": {}}
                yield {"messageStop": {"stopReason": "tool_use"}}
            else:
                yield {"contentBlockDelta": {"delta": {"text": "done"}}}
                yield {"contentBlockStop": {}}
                yield {"messageStop": {"stopReason": "end_turn"}}

    class Publisher:
        def publish(self, body):
            sent.append(body)

        def close(self): ...

    for name in [m for m in sys.modules if m == "kit" or m.startswith("kit.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.syspath_prepend(str(agent_dir))
    monkeypatch.setitem(sys.modules, "kit.gateway", types.ModuleType("kit.gateway"))
    sys.modules["kit.gateway"].gateway_client = Gateway
    for key, value in {
        "AGENT_TOOLS": "sap-s4___odata_read",
        "APPROVALS_WRITE_TOOLS": "sap-s4___odata_update",
        "PROPOSALS_TABLE": "Proposals",
        "APPROVALS_ALLOWED": json.dumps(allowed),
        "MEMORY_ID": "memory-1",
        "MODEL_ID": "model-1",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(
        boto3, "resource", lambda *a, **k: types.SimpleNamespace(Table=lambda n: table)
    )
    spec = importlib.util.spec_from_file_location(
        "probe_approvals_agent", agent_dir / "agent.py"
    )
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    monkeypatch.setattr(probe, "_model", Scripted)
    # The resume acts as the approver; Memory is kept per actor, as AgentCore's is.
    monkeypatch.setattr(
        probe, "acting_subject", lambda headers: headers.get("as", "person-1")
    )
    monkeypatch.setattr(probe, "AgentCoreMemoryConfig", types.SimpleNamespace)
    monkeypatch.setattr(
        probe,
        "_SessionManager",
        lambda agentcore_memory_config, region_name: FileSessionManager(
            session_id=agentcore_memory_config.session_id,
            storage_dir=str(tmp_path / "m" / agentcore_memory_config.actor_id),
        ),
    )
    monkeypatch.setattr(
        probe, "run_events", types.SimpleNamespace(publisher=lambda c, r: Publisher())
    )

    def invoke(payload, headers):
        context = types.SimpleNamespace(request_headers=headers)

        async def drain():
            return [e async for e in probe.invocations(payload, context)]

        return asyncio.run(drain())

    thread = "t" * 33
    forwarded = {"run": {"channel": "/runs/x", "subject": None}}
    asked = invoke(
        {
            "threadId": thread,
            "runId": "r-1",
            "state": {},
            "messages": [{"id": "m-1", "role": "user", "content": "change the terms"}],
            "tools": [],
            "context": [],
            "forwardedProps": forwarded,
        },
        {},
    )
    outcome = asked[-1]["outcome"]
    assert outcome["type"] == "interrupt" and made == []
    (item,) = table.items.values()
    (shown,) = outcome["interrupts"]
    assert shown["metadata"]["reason"]["proposal_id"] == item["proposal_id"]

    item |= {"decision": "approved", "option_id": "apply"}
    resumed = invoke(
        {
            "threadId": thread,
            "runId": "r-2",
            "state": {},
            "messages": [],
            "tools": [],
            "context": [],
            "forwardedProps": {"run": {**forwarded["run"], "owner": "person-1"}},
            "resume": store.resume_event(item, "r-2")["resume"],
        },
        {run_grant.RUNTIME_GRANT_HEADER: "secret-1", "as": "approver-1"},
    )
    assert resumed[-1]["type"] == "RUN_FINISHED", resumed[-1]
    assert resumed[-1]["outcome"]["type"] == "success"
    assert made == [args] and row["PaymentTerms"] == "NT30"
    # Each run's Gateway client sends its run id; only the resume holds a grant.
    assert [c["headers"] for c in clients[-2:]] == [
        {run_grant.RUN_ID_HEADER: "r-1", run_grant.grant_header(NAME): ""},
        {run_grant.RUN_ID_HEADER: "r-2", run_grant.grant_header(NAME): "secret-1"},
    ]
    assert clients[-1]["tools"] == ["sap-s4___odata_read", "sap-s4___odata_update"]
    assert sent == asked + resumed
