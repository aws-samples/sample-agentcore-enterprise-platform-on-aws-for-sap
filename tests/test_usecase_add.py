# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Drop-in use cases: the interface version check, `deploy.sh usecase add|remove`,
and the .git/info/exclude line that keeps an added use case out of git.

Every test works in tmp_path: the repo's own use-cases/ and platform.yaml are never
touched.
"""

from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess  # nosec B404 — git with a fixed argv, no shell
from pathlib import Path

import pytest
import yaml

from infra_utils.platform_config import (
    PLATFORM_INTERFACE_VERSION,
    USE_CASES_DIR,
    UseCaseManifest,
    discover_use_cases,
)

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "usecase", REPO / "scripts" / "usecase.py"
)
usecase = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(usecase)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(  # nosec B603 B607
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A git checkout's use-cases/ and .gitignore, and a greenfield platform.yaml."""
    root = tmp_path / "checkout" / "use-cases"
    root.mkdir(parents=True)
    _git(root.parent, "init", "--quiet")
    shutil.copy(REPO / ".gitignore", root.parent / ".gitignore")
    manifest = root.parent / "platform.yaml"
    manifest.write_text((REPO / "presets" / "greenfield.yaml").read_text())
    monkeypatch.setenv("PLATFORM_CONFIG", str(manifest))
    return root, manifest


@pytest.fixture
def source(tmp_path, monkeypatch):
    """A use case in its own git repository, scaffolded from the template."""
    made = tmp_path / "made"
    with monkeypatch.context() as m:
        m.setenv("PLATFORM_CONFIG", str(tmp_path / "none.yaml"))
        assert usecase.main(["--use-cases-dir", str(made), "new", "invoice-match"]) == 0
    repo = made / "invoice-match"
    _git(repo, "init", "--quiet")
    _git(repo, "add", ".")
    _git(repo, "commit", "--quiet", "-m", "first")
    return repo


def run(root: Path, *args: str) -> int:
    return usecase.main(["--use-cases-dir", str(root), *args])


def _manifest(**kw) -> dict:
    return {
        "name": "old-one",
        "owner": "o",
        "summary": "s",
        "stacks": ["uc-old-one"],
    } | kw


@pytest.mark.parametrize("declared", [PLATFORM_INTERFACE_VERSION - 1, None])
def test_a_manifest_for_another_interface_names_both_versions(declared):
    with pytest.raises(ValueError) as e:
        UseCaseManifest.model_validate(_manifest(platform_interface=declared))
    message = str(e.value)
    assert "'old-one'" in message
    assert f"interface version {PLATFORM_INTERFACE_VERSION}" in message
    want = (
        "no platform_interface"
        if declared is None
        else f"platform_interface {declared}"
    )
    assert want in message


def test_the_version_in_code_is_the_one_the_interface_page_states():
    page = (REPO / "docs" / "PLATFORM_INTERFACE.md").read_text()
    stated = re.search(r"^Interface version: \*\*(\d+)\*\*", page, re.MULTILINE)
    assert int(stated.group(1)) == PLATFORM_INTERFACE_VERSION


def test_add_copies_a_repository_at_a_ref_and_merges_its_example(
    checkout, source, capsys
):
    root, manifest = checkout
    assert run(root, "add", str(source), "--ref", "HEAD") == 0
    added = root / "invoice-match"
    assert (added / "manifest.yaml").is_file()
    assert not (added / ".git").exists()
    assert "invoice-match" in discover_use_cases(root)
    config = yaml.safe_load(manifest.read_text())
    assert config["use_cases"]["invoice-match"] == {"label": "invoice-match"}
    assert config["gateway"]["tools"] == ["sample-tool"]  # the preset's own, intact
    (backup,) = root.parent.glob("platform.yaml.*.bak")
    assert "# Greenfield" in backup.read_text()  # the comments live on in the copy
    out = capsys.readouterr().out
    assert "platform.yaml: added use_cases from" in out
    assert "git ignores use-cases/invoice-match/" in out


def test_add_never_overwrites_what_the_operator_set(checkout, source, capsys):
    root, manifest = checkout
    manifest.write_text(
        manifest.read_text() + "use_cases:\n  invoice-match:\n    label: mine\n"
    )
    assert run(root, "add", str(source)) == 0
    config = yaml.safe_load(manifest.read_text())
    assert config["use_cases"]["invoice-match"] == {"label": "mine"}
    out = capsys.readouterr().out
    assert "already has every entry" in out
    assert "Kept your value at use_cases.invoice-match.label" in out
    assert not list(root.parent.glob("platform.yaml.*.bak"))  # nothing rewritten


def test_merge_adds_missing_keys_only():
    base = {"security": {}, "gateway": {"tools": ["a"]}, "use_cases": None}
    extra = {
        "security": {"cedar": {"enabled": True}},
        "gateway": {"tools": ["b"], "interceptor_extensions": [{"path": "p"}]},
        "use_cases": {"x": {}},
    }
    added, kept = usecase.merge_missing(base, extra)
    assert added == [
        "security.cedar",
        "gateway.interceptor_extensions",
        "use_cases",
    ]
    assert kept == ["gateway.tools"]
    assert base["gateway"]["tools"] == ["a"]


def test_merge_appends_the_use_cases_own_interceptor_check():
    # The platform quickstart adds the SAP layer's check first; keeping only that list
    # dropped the use case's check, and its synth failed after design had passed.
    sap = {"path": "layers/sap/sap_check", "target_prefixes": ["sap-"]}
    own = {"path": "use-cases/x/x_check", "target_prefixes": ["x-", "sap-"]}
    base = {"gateway": {"interceptor_extensions": [dict(sap)]}}
    extra = {"gateway": {"interceptor_extensions": [dict(sap), own]}}
    added, kept = usecase.merge_missing(base, extra)
    assert base["gateway"]["interceptor_extensions"] == [sap, own]
    assert added == ["gateway.interceptor_extensions[use-cases/x/x_check]"]
    assert kept == []
    assert usecase.to_fill_in(base, added) == []


def test_placeholders_and_secrets_are_left_to_fill_in():
    config = {
        "layers": {"l": {"systems": {"s": {"base_url": "https://x.example.com/"}}}},
        "use_cases": {"x": {"secret_name": "x/s", "label": "fine"}},
    }
    todo = usecase.to_fill_in(config, ["layers", "use_cases.x"])
    assert todo == [
        "layers.l.systems.s.base_url: https://x.example.com/ (a placeholder: set your own)",
        "use_cases.x.secret_name: x/s (create this secret in Secrets Manager)",
    ]


def test_add_refuses_another_interface_version_and_copies_nothing(
    checkout, source, capsys
):
    root, _ = checkout
    text = (source / "manifest.yaml").read_text()
    (source / "manifest.yaml").write_text(
        text.replace(
            f"platform_interface: {PLATFORM_INTERFACE_VERSION}",
            "platform_interface: 2",
        )
    )
    _git(source, "commit", "--quiet", "-am", "older")
    assert run(root, "add", str(source)) == 1
    err = capsys.readouterr().err
    assert "'invoice-match' declares platform_interface 2" in err
    assert f"implements interface version {PLATFORM_INTERFACE_VERSION}" in err
    assert not (root / "invoice-match").exists()


def test_add_refuses_a_use_case_already_there(checkout, source, capsys):
    root, _ = checkout
    assert run(root, "add", str(source)) == 0
    assert run(root, "add", str(source)) == 1
    assert "already exists" in capsys.readouterr().err


def test_remove_refuses_while_platform_yaml_names_it_then_removes(
    checkout, source, capsys
):
    root, manifest = checkout
    assert run(root, "add", str(source)) == 0
    assert run(root, "remove", "invoice-match") == 1
    assert "still names invoice-match at use_cases.invoice-match" in (
        capsys.readouterr().err
    )
    config = yaml.safe_load(manifest.read_text())
    del config["use_cases"]["invoice-match"]
    manifest.write_text(yaml.safe_dump(config))
    assert run(root, "remove", "invoice-match", "--yes") == 0
    assert not (root / "invoice-match").exists()


def _status(checkout_dir: Path) -> str:
    return _git(checkout_dir, "status", "--porcelain", "--untracked-files=all")


def test_add_excludes_its_folder_and_remove_takes_the_line_out(checkout, source):
    root, manifest = checkout
    exclude = root.parent / ".git" / "info" / "exclude"
    assert run(root, "add", str(source)) == 0
    assert "/use-cases/invoice-match/" in exclude.read_text().splitlines()
    assert "invoice-match" not in _status(root.parent)
    manifest.write_text((REPO / "presets" / "greenfield.yaml").read_text())
    assert run(root, "remove", "invoice-match", "--yes") == 0
    assert "invoice-match" not in exclude.read_text()


def test_a_new_or_hand_made_use_case_is_visible_to_git(checkout):
    root, _ = checkout
    assert run(root, "new", "release-notes") == 0
    shutil.copytree(root / "release-notes", root / "hand-made")
    status = _status(root.parent)
    assert "use-cases/release-notes/manifest.yaml" in status
    assert "use-cases/hand-made/manifest.yaml" in status


def test_remove_refuses_uncommitted_work_unless_forced(checkout, capsys):
    root, manifest = checkout
    assert run(root, "new", "release-notes") == 0
    manifest.write_text((REPO / "presets" / "greenfield.yaml").read_text())
    assert run(root, "remove", "release-notes", "--yes") == 1
    assert "changes in it that are not committed" in capsys.readouterr().err
    assert (root / "release-notes").is_dir()
    assert run(root, "remove", "release-notes", "--yes", "--force") == 0
    assert not (root / "release-notes").exists()


def test_remove_refuses_a_git_clone_unless_forced(checkout, source, capsys):
    root, _ = checkout
    _git(root, "clone", "--quiet", str(source), "invoice-match")
    assert run(root, "remove", "invoice-match", "--yes") == 1
    assert "it is a git clone" in capsys.readouterr().err
    assert (root / "invoice-match" / ".git").is_dir()


def test_remove_asks_first_and_needs_yes_without_a_terminal(
    checkout, source, monkeypatch, capsys
):
    root, _ = checkout
    assert run(root, "add", str(source)) == 0
    config = yaml.safe_load(checkout[1].read_text())
    del config["use_cases"]["invoice-match"]
    checkout[1].write_text(yaml.safe_dump(config))
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert run(root, "remove", "invoice-match") == 1
    assert "pass --yes" in capsys.readouterr().err
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert run(root, "remove", "invoice-match") == 1
    assert (root / "invoice-match").is_dir()
    monkeypatch.setattr("builtins.input", lambda _: "y")
    assert run(root, "remove", "invoice-match") == 0
    assert not (root / "invoice-match").exists()


def test_a_stale_use_case_is_listed_and_removable_and_blocks_nothing(checkout, capsys):
    root, _ = checkout
    stale = root / "old-one"
    stale.mkdir()
    (stale / "manifest.yaml").write_text(
        yaml.safe_dump(_manifest(platform_interface=PLATFORM_INTERFACE_VERSION - 1))
    )
    _git(root.parent, "add", "use-cases/old-one")
    _git(root.parent, "commit", "--quiet", "-m", "stale")
    discover_use_cases.cache_clear()
    assert discover_use_cases(root) == {}
    assert run(root, "list") == 0
    out = capsys.readouterr().out
    assert "old-one" in out and "BROKEN" in out
    assert f"declares platform_interface {PLATFORM_INTERFACE_VERSION - 1}" in out
    assert run(root, "remove", "old-one", "--yes") == 0
    assert not stale.exists()


def test_config_load_refuses_a_stale_use_case_only_when_it_is_enabled(monkeypatch):
    from infra_utils import platform_config as pc

    monkeypatch.setattr(pc, "broken_use_cases", lambda: {"old-one": "old-one: why"})
    pc.PlatformConfig.model_validate({})  # not named: loads
    with pytest.raises(ValueError, match="does not load:\n  - old-one: why"):
        pc.PlatformConfig.model_validate({"use_cases": {"old-one": {}}})


def test_a_config_error_is_a_message_not_a_traceback(checkout, monkeypatch, capsys):
    root, _ = checkout

    def broken(*_):
        raise ValueError("use case(s) not installed: x")

    monkeypatch.setattr(usecase, "discover_use_cases", broken)
    assert run(root, "list") == 1
    assert "FAIL: use case(s) not installed: x" in capsys.readouterr().err


def test_gitignore_keeps_every_shipped_use_case_tracked_and_a_new_one_visible():
    # Only what is on disk: CI's without-use-cases job deletes shipped folders.
    def on_disk(*args: str) -> list[str]:
        return [
            p
            for p in _git(REPO, "ls-files", *args, "use-cases").split()
            if (REPO / p).exists() or (REPO / p).is_symlink()
        ]

    tracked = on_disk()
    shipped = {Path(p).parts[1] for p in tracked if len(Path(p).parts) > 2}
    assert shipped and shipped <= {p.name for p in USE_CASES_DIR.iterdir()}
    # No tracked file matches an ignore rule, so a new file beside it is not ignored.
    assert on_disk("-ci", "--exclude-standard") == []
    probes = [f"use-cases/{name}/new-file.py" for name in sorted(shipped)]
    ignored = subprocess.run(  # nosec B603 B607
        [
            "git",
            "check-ignore",
            "--no-index",
            *probes,
            "use-cases/hand-made/x.py",
            "use-cases/business-operations/x.py",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,  # exits 1 when nothing is ignored
    ).stdout.split()
    # Only the catalog's use case, which lives in its own repository.
    assert ignored == ["use-cases/business-operations/x.py"]


def test_structure_check_reads_a_dropped_in_use_cases_imports(tmp_path):
    structure = usecase._script("check_repository_structure")
    folder = tmp_path / "use-cases" / "dropped" / "lib"
    folder.mkdir(parents=True)
    (folder / "bad.py").write_text("import stacks.gateway_stack\n")
    (tmp_path / "use-cases" / "dropped" / "node_modules").mkdir()
    (tmp_path / "use-cases" / "dropped" / "node_modules" / "x.py").write_text("")
    found = structure.dropped_in_paths([], tmp_path)
    assert [p.as_posix() for p in found] == ["use-cases/dropped/lib/bad.py"]
    errors = structure.check_dependency_boundaries(found, tmp_path)
    assert errors and "stacks" in errors[0]


def test_remove_finds_every_place_platform_yaml_names_the_use_case():
    config = {
        "use_cases": {"x-uc": {}, "other": {}},
        "layers": {"l": {"access": {"x-uc": {"read": "*"}}}},
        "gateway": {"interceptor_extensions": [{"path": "use-cases/x-uc/check"}]},
    }
    assert usecase._names_of(config, "x-uc") == [
        "use_cases.x-uc",
        "layers.l.access.x-uc",
        "gateway.interceptor_extensions[0].path (use-cases/x-uc/check)",
    ]


def test_add_replace_moves_an_earlier_copy_to_a_newer_release(checkout, source):
    root, _ = checkout
    first = _git(source, "rev-parse", "HEAD").strip()
    (source / "walkthrough.md").write_text("# Release two\n")
    _git(source, "commit", "--quiet", "-am", "second")
    assert run(root, "add", str(source), "--ref", first) == 0
    assert "Release two" not in (root / "invoice-match" / "walkthrough.md").read_text()
    assert run(root, "add", str(source), "--ref", "HEAD", "--replace") == 0
    assert (root / "invoice-match" / "walkthrough.md").read_text() == "# Release two\n"


def test_add_replace_refuses_a_git_clone(checkout, source, capsys):
    root, _ = checkout
    _git(root, "clone", "--quiet", str(source), "invoice-match")
    assert run(root, "add", str(source), "--replace") == 1
    assert "it is a git clone" in capsys.readouterr().err
    assert (root / "invoice-match" / ".git").is_dir()


def test_add_replace_refuses_a_use_case_the_checkout_ships(checkout, source, capsys):
    root, _ = checkout
    assert run(root, "add", str(source)) == 0
    _git(root.parent, "init", "--quiet")
    _git(root.parent, "add", "-f", "use-cases/invoice-match")
    _git(root.parent, "commit", "--quiet", "-m", "ship it")
    assert run(root, "add", str(source), "--replace") == 1
    assert "this checkout ships it" in capsys.readouterr().err
