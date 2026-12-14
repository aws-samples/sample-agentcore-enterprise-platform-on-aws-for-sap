# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""`usecase new --template sap_kit/templates/sap-use-case --with app`: what it
generates fills every token and synthesizes on the SAP layer, with the web app's client
on the platform's rules and its API behind the pool's authorizer; its shared code stays
linked to sap_kit/.

The app itself (`frontend/`) builds with `npm ci && npm run build`, which the deploy
runs; this synthesizes with bundling off.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import posixpath
from pathlib import Path

import pytest
import yaml
from test_layers import dependencies, synth, template

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "sap_kit" / "templates" / "sap-use-case"
NAME = "app-probe"
needs_sap_layer = pytest.mark.skipif(
    not (REPO / "layers" / "sap").is_dir(), reason="layers/sap is not installed"
)

_spec = importlib.util.spec_from_file_location(
    "usecase", REPO / "scripts" / "usecase.py"
)
usecase = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(usecase)


def _scaffold(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("PLATFORM_CONFIG", str(tmp_path / "platform.yaml"))
    # A real use case sits at use-cases/<name>/ beside sap_kit/, so the template's file: spec
    # reaches the kit; the scratch tree mirrors that.
    (tmp_path / "sap_kit").symlink_to(REPO / "sap_kit")
    root = tmp_path / "use-cases"
    argv = ["--use-cases-dir", str(root), "new", NAME, "--summary", "Probe: an app"]
    assert usecase.main([*argv, "--template", str(TEMPLATE), "--with", "app"]) == 0
    return root


def test_it_fills_every_token_and_links_the_shared_code(tmp_path, monkeypatch):
    made = _scaffold(tmp_path, monkeypatch) / NAME
    for path in made.rglob("*"):
        if path.is_file() and not path.is_symlink():
            assert "{{" not in path.read_text(), path
    assert not (made / "+app").exists()
    assert os.access(made / "verify.py", os.X_OK)
    for shared in ("webapp_api.py", "mcp_gateway_proxy.py"):
        link = made / "api" / shared
        assert link.is_symlink() and not os.path.isabs(os.readlink(link))
        assert link.resolve() == REPO / "sap_kit" / shared
    for linked, kit in (
        ("agent/kit/run_events.py", "run_events.py"),
        ("agent/kit/identity.py", "agent/identity.py"),
        ("agent/kit/gateway.py", "agent/gateway.py"),
    ):
        link = made / linked
        assert link.is_symlink() and not os.path.isabs(os.readlink(link))
        assert link.resolve() == REPO / "sap_kit" / kit
    init = made / "agent" / "kit" / "__init__.py"
    assert init.is_file() and not init.is_symlink()
    manifest = yaml.safe_load((made / "manifest.yaml").read_text())
    assert manifest["stacks"] == [
        f"uc-{NAME}-console",
        f"uc-{NAME}",
        f"uc-{NAME}-agent",
    ]
    assert "memory" in manifest["requires"]
    lock = json.loads((made / "frontend" / "package-lock.json").read_text())
    assert lock["name"] == f"{NAME}-app"


@needs_sap_layer
def test_it_synthesizes_an_app_with_its_own_client_and_api(tmp_path, monkeypatch):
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

    # The chat's backend, in the main stack.
    (events,) = [r["Properties"] for r in resources if r["Type"] == "AWS::AppSync::Api"]
    assert events["EventConfig"]["ConnectionAuthModes"] == [
        {"AuthType": "AMAZON_COGNITO_USER_POOLS"}
    ]
    posts = [m for m in methods if m["HttpMethod"] == "POST"]
    assert len(posts) == 2 and all(
        m["AuthorizationType"] == "COGNITO_USER_POOLS" for m in posts
    )

    # The agent: the SAP layer's read tools on the claimed system, called by the reader.
    stack = f"agentcore-workshop-dev-uc-{NAME}-agent"
    agent = template(tmp_path, stack)
    (runtime,) = [
        r["Properties"]
        for r in agent["Resources"].values()
        if r["Type"] == "AWS::BedrockAgentCore::Runtime"
    ]
    env = runtime["EnvironmentVariables"]
    assert env["AGENT_TOOLS"].split(",") == [
        f"sap-s4___{t}"
        for t in (
            "find_sap_services",
            "get_metadata",
            "get_service_hints",
            "odata_read",
            "odata_count",
        )
    ]
    reader = (
        "{{resolve:ssm:/agentcore-workshop/dev/gateway/use-case-clients/"
        f"{NAME}/reader/client-id}}}}"
    )
    assert runtime["AuthorizerConfiguration"]["CustomJWTAuthorizer"][
        "AllowedClients"
    ] == [reader]
    assert env["MEMORY_ACTOR_PREFIX"] == f"uc-{NAME}:"
    assert f"agentcore-workshop-dev-uc-{NAME}" in dependencies(tmp_path, stack)

    # The image's build context carries the kit's files, not links to them.
    assets = json.loads((tmp_path / "cdk.out" / f"{stack}.assets.json").read_text())
    (staged,) = [
        tmp_path / "cdk.out" / entry["source"]["path"]
        for entry in assets["files"].values()
        if (tmp_path / "cdk.out" / entry["source"]["path"] / "Dockerfile").is_file()
    ]
    for linked, kit in (
        ("kit/run_events.py", "run_events.py"),
        ("kit/identity.py", "agent/identity.py"),
        ("kit/gateway.py", "agent/gateway.py"),
    ):
        assert not (staged / linked).is_symlink()
        assert (staged / linked).read_text() == (REPO / "sap_kit" / kit).read_text()


def test_its_app_installs_the_kit_as_a_copy(tmp_path, monkeypatch):
    made = _scaffold(tmp_path, monkeypatch) / NAME / "frontend"
    npmrc = (made / ".npmrc").read_text().split()
    assert "install-links=true" in npmrc and "min-release-age=7" in npmrc
    pkg = json.loads((made / "package.json").read_text())
    spec = pkg["dependencies"]["@sap-kit/app"]
    # Scaffolded at use-cases/<name>/frontend, the spec reaches this repo's kit.
    assert (
        REPO / "use-cases" / NAME / "frontend" / spec.removeprefix("file:")
    ).resolve() == (REPO / "sap_kit" / "app-kit")
    kit = pkg["scripts"]["kit"]
    assert kit == "node ../../../sap_kit/app-kit/refresh.mjs"
    # The script runs from the kit's source: its folder is the one the file: spec names.
    assert posixpath.dirname(kit.removeprefix("node ")) == spec.removeprefix("file:")
    for hook in ("predev", "prebuild", "pretest"):
        assert pkg["scripts"][hook] == "npm run kit"
    assert not (made / "src" / "components" / "ui").exists()
    css = (made / "src" / "styles" / "globals.css").read_text()
    assert '@import "@sap-kit/app/styles/tokens.css";' in css
    assert '@source "../../node_modules/@sap-kit/app";' in css


def test_the_agent_imports_only_what_the_kit_defines(tmp_path, monkeypatch):
    agent = _scaffold(tmp_path, monkeypatch) / NAME / "agent"
    source = (agent / "agent.py").read_text()
    compile(source, "agent.py", "exec")
    for node in ast.parse(source).body:
        if not isinstance(node, ast.ImportFrom) or not node.module:
            continue
        if node.module == "kit":
            for alias in node.names:
                assert (agent / "kit" / f"{alias.name}.py").is_file(), alias.name
        elif node.module.startswith("kit."):
            module = ast.parse(
                (agent / f"{node.module.replace('.', '/')}.py").read_text()
            )
            defined = {
                n.name
                for n in module.body
                if isinstance(n, (ast.FunctionDef, ast.ClassDef))
            }
            for alias in node.names:
                assert alias.name in defined, f"{node.module}.{alias.name}"


def test_a_malformed_payload_ends_in_the_agents_run_error(tmp_path, monkeypatch):
    # The lane's venv lacks the agent's SDKs, so they are stubbed; what runs is the
    # scaffolded agent.py's own entrypoint.
    import asyncio
    import sys
    import types

    class Event:
        def __init__(self, message, code):
            self.message, self.code = message, code

        def model_dump(self, **_):
            return {"type": "RUN_ERROR", "message": self.message, "code": self.code}

    def module(name, **attrs):
        mod = types.ModuleType(name)
        mod.__dict__.update(attrs)
        return mod

    class Input:
        @staticmethod
        def model_validate(payload):
            raise ValueError("bad payload")

    class App:
        entrypoint = staticmethod(lambda fn: fn)

    stubs = {
        "ag_ui": module("ag_ui"),
        "ag_ui.core": module("ag_ui.core", RunAgentInput=Input, RunErrorEvent=Event),
        "ag_ui_strands": module("ag_ui_strands", StrandsAgent=object),
        "strands": module("strands", Agent=object),
        "strands.models": module("strands.models", BedrockModel=object),
        "bedrock_agentcore": module("bedrock_agentcore"),
        "bedrock_agentcore.memory": module("bedrock_agentcore.memory"),
        "bedrock_agentcore.memory.integrations": module("m.i"),
        "bedrock_agentcore.memory.integrations.strands": module("m.i.s"),
        "bedrock_agentcore.memory.integrations.strands.config": module(
            "c", AgentCoreMemoryConfig=object
        ),
        "bedrock_agentcore.memory.integrations.strands.session_manager": module(
            "s", AgentCoreMemorySessionManager=object
        ),
        "bedrock_agentcore.runtime": module(
            "r", BedrockAgentCoreApp=App, RequestContext=object
        ),
        "kit": module("kit", run_events=object()),
        "kit.gateway": module("kit.gateway", gateway_client=None),
        "kit.identity": module(
            "kit.identity", acting_subject=None, to_memory_actor_id=None
        ),
    }
    for name, mod in stubs.items():
        monkeypatch.setitem(sys.modules, name, mod)
    agent = _scaffold(tmp_path, monkeypatch) / NAME / "agent" / "agent.py"
    spec = importlib.util.spec_from_file_location("probe_agent", agent)
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)

    async def drain():
        return [e async for e in probe.invocations({"garbage": 1}, None)]

    (event,) = asyncio.run(drain())
    assert event["type"] == "RUN_ERROR" and event["code"] == "INTERNAL_ERROR"
    assert (
        "correlation id:" in event["message"] and "bad payload" not in event["message"]
    )


def test_a_kit_link_changes_the_image_tag_when_its_target_changes(tmp_path):
    # RuntimeStack tags the image by this hash: an edit in sap_kit must rebuild it.
    from infra_utils.source_hash import compute_source_hash

    shared = tmp_path / "shared.py"
    shared.write_text("A = 1\n")
    (tmp_path / "agent" / "kit").mkdir(parents=True)
    (tmp_path / "agent" / "kit" / "shared.py").symlink_to("../../shared.py")
    before = compute_source_hash(str(tmp_path / "agent"))
    shared.write_text("A = 2\n")
    assert compute_source_hash(str(tmp_path / "agent")) != before


def test_its_app_runs_the_kits_tests_and_has_the_chats_peers(tmp_path, monkeypatch):
    made = _scaffold(tmp_path, monkeypatch) / NAME / "frontend"
    pkg = json.loads((made / "package.json").read_text())
    kit = json.loads((REPO / "sap_kit" / "app-kit" / "package.json").read_text())
    optional = set(kit["peerDependenciesMeta"])
    # The chat renders Markdown, so the web app carries those two optional peers as well.
    needed = (set(kit["peerDependencies"]) - optional) | {
        "react-markdown",
        "remark-gfm",
    }
    assert needed <= set(pkg["dependencies"])
    for dev in ("jsdom", "@testing-library/react", "@testing-library/jest-dom"):
        assert dev in pkg["devDependencies"], dev
    config = (made / "vite.config.ts").read_text()
    assert 'environment: "jsdom"' in config
    assert '"node_modules/@sap-kit/app/**/*.test.{ts,tsx}"' in config
    # The kit is excluded from the dev server's pre-bundling, so its CommonJS deps are named.
    assert '"use-sync-external-store/shim"' in config
    assert (made / "src" / "test" / "setup.ts").is_file()


def test_its_app_has_the_kits_shell(tmp_path, monkeypatch):
    made = _scaffold(tmp_path, monkeypatch) / NAME / "frontend"
    pkg = json.loads((made / "package.json").read_text())
    # The shell's optional peers, and cmdk for the ⌘K menu.
    assert {"cmdk", "react-router", "react-oidc-context", "oidc-client-ts"} <= set(
        pkg["dependencies"]
    )
    assert pkg["scripts"]["check:bundle"].endswith(
        "bundle-check.mjs AssistantPanel CommandMenu"
    )
    app = (made / "src" / "App.tsx").read_text()
    assert '"@sap-kit/app/shell/AuthProvider"' in app
    # One sign-in, the kit's: no copy of it left in the web app.
    assert not (made / "src" / "lib" / "auth.ts").exists()
    assert not (made / "src" / "components" / "auth").exists()
    brand = (made / "src" / "brand.ts").read_text()
    assert f'"{NAME}"' in brand and "{{" not in brand
