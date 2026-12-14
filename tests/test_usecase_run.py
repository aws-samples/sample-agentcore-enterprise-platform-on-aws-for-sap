# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""`deploy.sh usecase run <name> <verb>` hands the verb to
use-cases/<name>/ops.py with the platform settings and the use case's config
block in the environment, and refuses clearly when there is nothing to run."""

from __future__ import annotations

import json
import os
import shutil
import subprocess  # nosec B404 — running our own scripts, no shell
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# A use case of the tests' own, with no ops.py, so these run with every real one removed.
FIXTURE = REPO / "tests" / "fixtures" / "platform" / "use-cases" / "tenant-a"


def _run(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(  # nosec B603 — fixed argv
        [sys.executable, str(REPO / "scripts/usecase.py"), *args],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


# usecase.py with config load finding the use cases under argv[1], not use-cases/, so a
# platform.yaml may name the fixture.
_OVER = """\
import runpy, sys
from pathlib import Path
import infra_utils.platform_config as pc
root = Path(sys.argv.pop(1))
pc.discover_use_cases = lambda r=None: pc._discover(r or root, pc.UseCaseManifest)
sys.argv[0] = "usecase.py"
runpy.run_path("scripts/usecase.py", run_name="__main__")
"""


def _run_over(uc: Path, *args: str, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(  # nosec B603 — fixed argv
        [sys.executable, "-c", _OVER, str(uc), "--use-cases-dir", str(uc), *args],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _use_cases(tmp_path: Path) -> Path:
    uc = tmp_path / "use-cases"
    shutil.copytree(FIXTURE, uc / "tenant-a")
    return uc


def test_run_refuses_an_unknown_use_case(tmp_path):
    uc = _use_cases(tmp_path)
    result = _run("--use-cases-dir", str(uc), "run", "no-such-thing", "publish")
    assert result.returncode == 1
    assert "no-such-thing" in result.stderr and "tenant-a" in result.stderr


def test_run_refuses_a_use_case_without_ops(tmp_path):
    uc = _use_cases(tmp_path)
    assert not (uc / "tenant-a" / "ops.py").exists()
    result = _run("--use-cases-dir", str(uc), "run", "tenant-a", "publish")
    assert result.returncode == 1
    assert "ops.py" in result.stderr


def test_run_hands_the_verb_and_config_to_ops(tmp_path):
    uc = _use_cases(tmp_path)
    (uc / "tenant-a" / "ops.py").write_text(
        "import json, os, sys\n"
        "print(json.dumps({'argv': sys.argv[1:],"
        " 'project': os.environ['PROJECT_NAME'],"
        " 'config': json.loads(os.environ['USE_CASE_CONFIG'])}))\n"
    )
    manifest = tmp_path / "platform.yaml"
    manifest.write_text(
        "project: ops-check\nuse_cases:\n  tenant-a:\n    greeting: hi\n"
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"PROJECT_NAME", "ENVIRONMENT", "PLATFORM_CONFIG"}
    }
    env["AWS_REGION"] = "us-west-2"
    result = _run_over(
        uc,
        "--manifest",
        str(manifest),
        "run",
        "tenant-a",
        "publish",
        "--force",
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "argv": ["publish", "--force"],
        "project": "ops-check",
        "config": {"greeting": "hi"},
    }


def test_layer_run_looks_in_layers_and_refuses_an_unknown_one(tmp_path):
    result = _run("--use-cases-dir", str(tmp_path), "run", "--layer", "nope", "x")
    assert result.returncode == 1
    assert "no layer 'nope'" in result.stderr


def test_run_hands_a_missing_verb_and_help_to_ops_and_lists_without_a_name(tmp_path):
    """`run NAME` and `run NAME --help` are ops.py's to answer, since it knows its verbs;
    `run` alone names the use cases that have one."""
    uc = _use_cases(tmp_path)
    (uc / "tenant-a" / "ops.py").write_text(
        "import json, sys\nprint(json.dumps(sys.argv[1:]))\n"
    )
    env = {**os.environ, "AWS_REGION": "us-west-2"}
    base = (
        "--manifest",
        str(tmp_path / "none.yaml"),
        "--use-cases-dir",
        str(uc),
        "run",
    )
    for args in ([], ["--help"], ["publish", "-h"]):
        result = _run(*base, "tenant-a", *args, env=env)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == args
    listed = _run(*base, "--help", env=env)
    assert listed.returncode == 0 and "tenant-a" in listed.stdout
    assert _run(*base, env=env).returncode == 2
