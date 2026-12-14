# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""`deploy.sh usecase new <name>` must produce a use case that loads, is
discovered, is enabled in the manifest without destroying its comments, and
whose verify.py fails the contract way when nothing is deployed.

Every test scaffolds into tmp_path: the repo's own use-cases/ and platform.yaml
are never touched.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess  # nosec B404 — running our own scripts, no shell
import sys
from pathlib import Path

import pytest

from infra_utils.platform_config import USE_CASES_DIR, discover_use_cases

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "usecase.py"

_spec = importlib.util.spec_from_file_location("usecase", SCRIPT)
usecase = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(usecase)


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """A use-cases dir with the template, and a greenfield manifest with comments."""
    uc = tmp_path / "use-cases"
    uc.mkdir()
    shutil.copytree(USE_CASES_DIR / "_template", uc / "_template")
    manifest = tmp_path / "platform.yaml"
    manifest.write_text((REPO / "presets" / "greenfield.yaml").read_text())
    monkeypatch.setenv("PLATFORM_CONFIG", str(manifest))
    return uc, manifest


def run(uc: Path, *args: str) -> int:
    return usecase.main(["--use-cases-dir", str(uc), *args])


def test_template_is_not_a_use_case():
    assert "_template" not in discover_use_cases()
    assert (USE_CASES_DIR / "_template" / "manifest.yaml").exists()


def test_scaffold_creates_its_files_and_they_load(sandbox, capsys):
    uc, _ = sandbox
    assert run(uc, "new", "release-notes", "--summary", "Release notes from Jira") == 0
    files = ("manifest.yaml", "stack.py", "verify.py", "walkthrough.md")
    files += (
        "platform.example.yaml",
        "tests/conftest.py",
        "tests/test_release-notes.py",
    )
    for f in files:
        assert (uc / "release-notes" / f).exists(), f
        assert "{{" not in (uc / "release-notes" / f).read_text(), f
    text = (uc / "release-notes" / "manifest.yaml").read_text()
    assert "{{" not in text  # every token filled
    assert "stacks: [uc-release-notes]" in text
    found = discover_use_cases(uc)
    assert found["release-notes"].summary == "Release notes from Jira"
    assert found["release-notes"].stacks == ["uc-release-notes"]
    assert found["release-notes"].docs.entry == "walkthrough.md"  # the index lists it
    out = capsys.readouterr().out
    assert "deploy.sh design" in out and "deploy.sh verify" in out


def test_a_summary_that_is_not_plain_yaml_is_quoted(sandbox):
    uc, _ = sandbox
    summary = "SAP services: listed by the reader #1"
    assert run(uc, "new", "quoted-summary", "--summary", summary) == 0
    discover_use_cases.cache_clear()
    assert discover_use_cases(uc)["quoted-summary"].summary == summary


def test_sections_keep_or_drop_a_parts_lines():
    text = "a\n# {{#x}}\nwith\n# {{/x}}\n# {{^x}}\nwithout\n# {{/x}}\nb\n"
    assert usecase.sections(text, {"x"}) == "a\nwith\nb\n"
    assert usecase.sections(text, set()) == "a\nwithout\nb\n"
    with pytest.raises(SystemExit, match="not closed"):
        usecase.sections("# {{#x}}\n", set())


def test_an_unknown_part_is_refused(sandbox, capsys):
    uc, _ = sandbox
    assert run(uc, "new", "no-parts", "--with", "extra") == 1
    assert "offers no part extra" in capsys.readouterr().err


def test_manifest_gains_the_entry_and_keeps_its_comments(sandbox):
    uc, manifest = sandbox
    before = manifest.read_text()
    assert run(uc, "new", "release-notes") == 0
    after = manifest.read_text()
    assert after.startswith(before.rstrip("\n"))  # nothing above was touched
    assert after.rstrip().endswith("use_cases:\n  release-notes: {}")
    assert "# every control opt-in" in after  # a comment survived


def test_second_use_case_joins_the_existing_block(sandbox):
    uc, manifest = sandbox
    assert run(uc, "new", "first-one") == 0
    assert run(uc, "new", "second-one") == 0
    text = manifest.read_text()
    assert text.count("use_cases:") == 1
    assert "  first-one: {}\n  second-one: {}" in text


def test_empty_use_cases_block_is_replaced(sandbox):
    uc, manifest = sandbox
    manifest.write_text(manifest.read_text() + "use_cases: {}   # none yet\n")
    assert run(uc, "new", "only-one") == 0
    text = manifest.read_text()
    assert "use_cases: {}" not in text
    assert "use_cases:  # none yet\n  only-one: {}" in text


def test_dry_run_writes_nothing(sandbox, capsys):
    uc, manifest = sandbox
    before = manifest.read_text()
    assert run(uc, "new", "ghost", "--dry-run") == 0
    assert not (uc / "ghost").exists()
    assert manifest.read_text() == before
    assert "Would create" in capsys.readouterr().out


def test_requires_override_lands_in_the_manifest(sandbox):
    uc, _ = sandbox
    assert run(uc, "new", "needs-memory", "--requires", "gateway,memory") == 0
    assert discover_use_cases(uc)["needs-memory"].requires == ["gateway", "memory"]


@pytest.mark.parametrize("bad", ["Bad_Name", "ab", "has space", "x" * 50])
def test_bad_names_are_refused(sandbox, bad, capsys):
    uc, _ = sandbox
    assert run(uc, "new", bad) == 2
    assert not (uc / bad).exists()
    assert "invalid name" in capsys.readouterr().err


def test_existing_directory_is_refused(sandbox, capsys):
    uc, _ = sandbox
    assert run(uc, "new", "twice") == 0
    assert run(uc, "new", "twice") == 1
    assert "already exists" in capsys.readouterr().err


def test_list_shows_enabled_state(sandbox, capsys):
    uc, _ = sandbox
    run(uc, "new", "shown")
    assert run(uc, "list") == 0
    out = capsys.readouterr().out
    assert "shown" in out and "yes" in out  # the manifest names it


def test_scaffolded_verify_fails_fast_without_a_deployment(sandbox):
    uc, _ = sandbox
    run(uc, "new", "checkme")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": os.environ.get("HOME", "/tmp"),
        "AWS_CONFIG_FILE": os.devnull,
        "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
        "AWS_EC2_METADATA_DISABLED": "true",
        "AWS_REGION": "us-east-1",
    }
    r = subprocess.run(  # nosec B603
        [sys.executable, str(uc / "checkme" / "verify.py")],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert r.returncode == 1
    assert r.stderr.startswith("FAIL:"), r.stderr
    assert "Traceback" not in r.stderr


def test_flag_shaped_name_fails_closed(sandbox):
    uc, _ = sandbox
    assert run(uc, "new", "-lead") == 2  # argparse usage error; nothing written
    assert not (uc / "-lead").exists()


def test_a_templates_build_output_is_not_copied(tmp_path):
    # Building a template's app in place leaves build/ and .tsbuildinfo files, and
    # copying them into a new use case crashed the scaffold on a binary file.
    template = tmp_path / "t"
    (template / "frontend" / "build").mkdir(parents=True)
    (template / "frontend" / "build" / "x.bin").write_bytes(b"\xfc\x00")
    (template / "frontend" / "tsconfig.tsbuildinfo").write_text("{}")
    (template / "frontend" / "main.ts").write_text("// {{name}}")
    (template / "manifest.yaml").write_text("name: {{name}}\n")
    written = usecase.scaffold(
        "demo-a", "o", "s", [], tmp_path / "out", dry_run=False, template=template
    )
    names = sorted(p.name for p in written)
    assert names == ["main.ts", "manifest.yaml"], names


def _parts_template(tmp_path, files, parts_yaml=None):
    template = tmp_path / "template"
    template.mkdir()
    (template / "manifest.yaml").write_text("name: {{name}}\n")
    for rel, text in files.items():
        path = template / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    if parts_yaml is not None:
        (template / "parts.yaml").write_text(parts_yaml)
    return template


def _scaffold(template, out, parts):
    return usecase.scaffold(
        "demo-a", "o", "s", [], out, dry_run=False, template=template, parts=parts
    )


def test_the_console_part_is_the_app_part_by_its_old_name(tmp_path):
    template = _parts_template(tmp_path, {"+app/a.txt": "a"})
    _scaffold(template, tmp_path / "out", ["console"])
    assert (tmp_path / "out" / "demo-a" / "a.txt").read_text() == "a"


def test_a_part_that_requires_another_is_refused_alone(tmp_path):
    template = _parts_template(
        tmp_path,
        {"+alpha/a.txt": "a", "+beta/b.txt": "b"},
        "beta:\n  requires: [alpha]\n",
    )
    with pytest.raises(SystemExit, match="part beta requires alpha; add --with alpha"):
        _scaffold(template, tmp_path / "out", ["beta"])
    assert not (tmp_path / "out").exists()


def test_a_part_with_what_it_requires_scaffolds_and_parts_yaml_stays_behind(tmp_path):
    template = _parts_template(
        tmp_path,
        {"+alpha/a.txt": "a", "+beta/b.txt": "b"},
        "beta:\n  requires: [alpha]\n",
    )
    _scaffold(template, tmp_path / "out", ["alpha", "beta"])
    made = tmp_path / "out" / "demo-a"
    assert (made / "a.txt").read_text() == "a" and (made / "b.txt").read_text() == "b"
    assert not (made / "parts.yaml").exists()


def test_a_parts_yaml_naming_an_unknown_part_is_refused(tmp_path):
    template = _parts_template(
        tmp_path, {"+beta/b.txt": "b"}, "beta:\n  requires: [gamma]\n"
    )
    with pytest.raises(SystemExit, match="parts.yaml: beta requires gamma"):
        _scaffold(template, tmp_path / "out", ["beta"])


def test_two_parts_writing_one_file_are_refused_before_anything_is_written(tmp_path):
    template = _parts_template(
        tmp_path, {"+alpha/same.txt": "a", "+beta/same.txt": "b"}
    )
    with pytest.raises(SystemExit, match="both write same.txt"):
        _scaffold(template, tmp_path / "out", ["alpha", "beta"])
    assert not (tmp_path / "out").exists()


def test_a_part_that_would_replace_a_base_file_is_refused(tmp_path):
    template = _parts_template(tmp_path, {"same.txt": "base", "+alpha/same.txt": "a"})
    with pytest.raises(SystemExit, match="both write same.txt"):
        _scaffold(template, tmp_path / "out", ["alpha"])


def test_the_module_token_is_the_name_with_underscores(tmp_path):
    template = _parts_template(
        tmp_path, {"{{module}}_check/__init__.py": "NAME = '{{module}}'\n"}
    )
    _scaffold(template, tmp_path / "out", [])
    made = tmp_path / "out" / "demo-a" / "demo_a_check" / "__init__.py"
    assert made.read_text() == "NAME = 'demo_a'\n"


def test_a_link_still_resolves_when_the_destination_is_reached_through_a_link(tmp_path):
    shared = tmp_path / "shared.py"
    shared.write_text("X = 1\n")
    template = _parts_template(tmp_path, {})
    (template / "kit").mkdir()
    (template / "kit" / "shared.py").symlink_to(shared)
    real = tmp_path / "deep" / "real"
    real.mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(real)
    _scaffold(template, alias / "out", [])
    link = alias / "out" / "demo-a" / "kit" / "shared.py"
    assert link.is_symlink() and not os.path.isabs(os.readlink(link))
    assert link.read_text() == "X = 1\n"
