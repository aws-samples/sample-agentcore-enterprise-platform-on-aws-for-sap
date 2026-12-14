# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""`deploy.sh usecase enable` and `usecase add`: merge a use case's entries into
platform.yaml, after those of each layer it requires that platform.yaml does not enable yet.

Every test works in tmp_path: the repo's own use-cases/, layers/ and platform.yaml are never
touched. The layer and the use case are the tests' own (tests/fixtures/platform/), each given
a platform.example.yaml here, so these run with every real use case and layer removed.
"""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import pytest
import yaml

import infra_utils.platform_config as pc
from infra_utils.platform_config import load_platform_config

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "usecase", REPO / "scripts" / "usecase.py"
)
usecase = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(usecase)

FIXTURES = REPO / "tests" / "fixtures" / "platform"
# The layer's block: a check, Cedar, and one system whose secret name is templated.
LAYER_EXAMPLE = """\
gateway:
  interceptor_extensions:
    - path: tests/fixtures/platform/other_check
      target_prefixes: [other-]
      request_headers: true

security:
  cedar:
    enabled: true
    mode: ENFORCE

layers:
  demo:
    systems:
      s4:
        system_role: sandbox
        base_url: https://demo.example.com/api/
        secret_name: "{{project}}-{{environment}}/demo/s4"
"""
# The use case's own entries: its access row in the layer's use_case_maps key.
USE_CASE_EXAMPLE = """\
use_cases:
  needs-demo: {}

layers:
  demo:
    grants:
      needs-demo: {read: [s4]}
"""


def _scratch(default: Path, kind):
    """pc's discovery, over `default` when no root is given, as config load asks."""

    def discover(root: Path | None = None):
        return pc._discover(root or default, kind)

    discover.cache_clear = lambda: None
    return discover


@pytest.fixture
def source(tmp_path):
    """needs-demo, with its platform.example.yaml, as a folder `usecase add` copies."""
    src = tmp_path / "source" / "needs-demo"
    shutil.copytree(FIXTURES / "use-cases" / "needs-demo", src)
    (src / "platform.example.yaml").write_text(USE_CASE_EXAMPLE)
    return src


@pytest.fixture
def checkout(tmp_path, monkeypatch, source):
    """A scratch use-cases/ holding needs-demo, a scratch layers/ holding demo, and a
    greenfield platform.yaml."""
    root = tmp_path / "use-cases"
    shutil.copytree(source, root / "needs-demo")
    layers = tmp_path / "layers"
    shutil.copytree(FIXTURES / "layers" / "demo", layers / "demo")
    (layers / "demo" / "platform.example.yaml").write_text(LAYER_EXAMPLE)
    monkeypatch.setattr(usecase, "LAYERS_DIR", layers)
    monkeypatch.setattr(pc, "discover_layers", _scratch(layers, pc.LayerManifest))
    monkeypatch.setattr(pc, "discover_use_cases", _scratch(root, pc.UseCaseManifest))
    shutil.copy(REPO / ".gitignore", tmp_path / ".gitignore")
    manifest = tmp_path / "platform.yaml"
    manifest.write_text((REPO / "presets" / "greenfield.yaml").read_text())
    monkeypatch.setenv("PLATFORM_CONFIG", str(manifest))
    return root, manifest


def run(root: Path, *args: str) -> int:
    return usecase.main(["--use-cases-dir", str(root), *args])


def test_enable_merges_the_layer_then_the_use_case_and_the_result_loads(
    checkout, capsys
):
    root, manifest = checkout
    assert run(root, "enable", "needs-demo") == 0
    config = yaml.safe_load(manifest.read_text())
    assert config["use_cases"]["needs-demo"] == {}
    s4 = config["layers"]["demo"]["systems"]["s4"]
    assert s4["system_role"] == "sandbox"
    assert s4["secret_name"] == "agentcore-workshop-dev/demo/s4"  # filled in
    assert config["layers"]["demo"]["grants"]["needs-demo"] == {"read": ["s4"]}
    assert config["security"]["cedar"] == {"enabled": True, "mode": "ENFORCE"}
    paths = [e["path"] for e in config["gateway"]["interceptor_extensions"]]
    assert paths == ["tests/fixtures/platform/other_check"]
    assert config["gateway"]["tools"] == ["sample-tool"]  # the preset's own, intact
    load_platform_config(manifest)  # the merged file is a valid deployment
    out = capsys.readouterr().out
    assert "layers.demo.systems.s4.base_url" in out  # a placeholder to set
    assert "create this secret" in out
    assert "layers/demo/platform.example.yaml and use-cases/needs-demo/" in out
    assert len(list(manifest.parent.glob("platform.yaml.*.bak"))) == 1


def test_enable_leaves_a_layer_the_operator_set_alone(checkout):
    root, manifest = checkout
    config = yaml.safe_load(manifest.read_text())
    config["layers"] = {
        "demo": {
            "systems": {
                "prd": {
                    "system_role": "production",
                    "base_url": "https://prd.example.com/api/",
                    "client": "200",
                    "secret_name": "mine/demo/prd",
                }
            }
        }
    }
    manifest.write_text(yaml.safe_dump(config, sort_keys=False))
    assert run(root, "enable", "needs-demo") == 0
    after = yaml.safe_load(manifest.read_text())
    assert set(after["layers"]["demo"]["systems"]) == {"prd"}  # no placeholder s4
    assert "cedar" not in after["security"]
    assert "interceptor_extensions" not in after["gateway"]
    assert after["layers"]["demo"]["grants"]["needs-demo"] == {"read": ["s4"]}


def test_enable_twice_changes_nothing_the_second_time(checkout, capsys):
    root, manifest = checkout
    assert run(root, "enable", "needs-demo") == 0
    first = manifest.read_text()
    capsys.readouterr()
    assert run(root, "enable", "needs-demo") == 0
    assert manifest.read_text() == first
    assert "already has every entry" in capsys.readouterr().out
    assert len(list(manifest.parent.glob("platform.yaml.*.bak"))) == 1


def test_enable_refuses_a_use_case_that_is_not_installed(checkout, capsys):
    root, manifest = checkout
    before = manifest.read_text()
    assert run(root, "enable", "nope") == 1
    assert "FAIL: no use case 'nope'" in capsys.readouterr().err
    assert manifest.read_text() == before


def test_enable_needs_a_platform_yaml(checkout, capsys):
    root, manifest = checkout
    manifest.unlink()
    assert run(root, "enable", "needs-demo") == 1
    assert "run `deploy.sh design` first" in capsys.readouterr().err
    assert not manifest.exists()


def test_add_also_merges_the_layers_the_use_case_requires(checkout, source):
    root, manifest = checkout
    shutil.rmtree(root / "needs-demo")
    assert run(root, "add", str(source)) == 0
    config = yaml.safe_load(manifest.read_text())
    assert set(config["layers"]["demo"]["systems"]) == {"s4"}
    assert config["layers"]["demo"]["grants"]["needs-demo"] == {"read": ["s4"]}


def _example(root: Path, text: str) -> None:
    """Append text to the scratch needs-demo's own platform.example.yaml."""
    path = root / "needs-demo" / "platform.example.yaml"
    path.write_text(path.read_text() + text)


def test_the_use_cases_value_beats_the_layers_placeholder(checkout, capsys):
    root, manifest = checkout
    _example(root, "    systems:\n      s4:\n        secret_name: needs-demo/demo/s4\n")
    assert run(root, "enable", "needs-demo") == 0
    config = yaml.safe_load(manifest.read_text())
    assert (
        config["layers"]["demo"]["systems"]["s4"]["secret_name"] == "needs-demo/demo/s4"
    )
    assert config["layers"]["demo"]["systems"]["s4"]["system_role"] == "sandbox"
    assert "Kept your value" not in capsys.readouterr().out


def test_the_operators_own_value_is_still_kept_and_reported(checkout, capsys):
    root, manifest = checkout
    _example(root, "    systems:\n      s4:\n        secret_name: needs-demo/demo/s4\n")
    config = yaml.safe_load(manifest.read_text())
    config["layers"] = {
        "demo": {
            "systems": {
                "s4": {
                    "system_role": "sandbox",
                    "base_url": "https://s4.example.com/api/",
                    "client": "100",
                    "secret_name": "mine/demo/s4",
                }
            }
        }
    }
    manifest.write_text(yaml.safe_dump(config, sort_keys=False))
    assert run(root, "enable", "needs-demo") == 0
    after = yaml.safe_load(manifest.read_text())
    assert after["layers"]["demo"]["systems"]["s4"]["secret_name"] == "mine/demo/s4"
    out = capsys.readouterr().out
    assert "Kept your value at layers.demo.systems.s4.secret_name" in out


def test_enable_fails_when_the_merged_file_does_not_load(checkout, capsys):
    root, manifest = checkout
    before = manifest.read_text()
    _example(root, "identity:\n  mode: direct\n")
    assert run(root, "enable", "needs-demo") == 1
    err = capsys.readouterr().err
    assert err.startswith("FAIL: ") and "identity" in err
    (backup,) = manifest.parent.glob("platform.yaml.*.bak")
    assert backup.name in err
    assert backup.read_text() == before


def test_an_unset_project_and_environment_fill_in_as_the_defaults(checkout):
    root, manifest = checkout
    lines = manifest.read_text().splitlines(keepends=True)
    manifest.write_text(
        "".join(x for x in lines if not x.startswith(("project:", "environment:")))
    )
    assert run(root, "enable", "needs-demo") == 0
    s4 = yaml.safe_load(manifest.read_text())["layers"]["demo"]["systems"]["s4"]
    assert s4["secret_name"] == "agentcore-workshop-dev/demo/s4"


def test_a_second_backup_in_the_same_second_keeps_the_first(tmp_path, monkeypatch):
    monkeypatch.setattr(usecase.time, "strftime", lambda _fmt: "20260101-000000")
    manifest = tmp_path / "platform.yaml"
    manifest.write_text("first\n")
    one = usecase.backup(manifest)
    manifest.write_text("second\n")
    two = usecase.backup(manifest)
    assert one != two
    assert one.read_text() == "first\n" and two.read_text() == "second\n"
    assert len(list(tmp_path.glob("platform.yaml.*.bak"))) == 2
