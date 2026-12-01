# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""manage-workshop-stack.sh maps Workshop Studio's request types to deploy.sh."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "manage-workshop-stack.sh"


def _stub(path: Path, body: str) -> None:
    path.write_text(f"#!/usr/bin/env bash\n{body}\n")
    path.chmod(0o755)


@pytest.fixture
def repo(tmp_path):
    shutil.copy(SCRIPT, tmp_path / SCRIPT.name)
    (tmp_path / "scripts").mkdir()
    log = tmp_path / "calls.log"
    _stub(
        tmp_path / "scripts/deploy.sh",
        f'echo "deploy.sh $* NI=$NON_INTERACTIVE" >> {log}',
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _stub(bin_dir / "python3.13", "echo Python 3.13.0")
    _stub(bin_dir / "node", "echo v22.0.0")
    # The fake s3 cp writes the destination file, as the real one would.
    _stub(bin_dir / "aws", f'echo "aws $*" >> {log}; touch "${{@: -1}}"')
    return tmp_path


def _run(repo: Path, arg: str, **env):
    env = {"PATH": f"{repo / 'bin'}:/usr/bin:/bin", **env}
    proc = subprocess.run(
        ["bash", str(repo / SCRIPT.name), arg],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    log = repo / "calls.log"
    return proc, log.read_text() if log.exists() else ""


@pytest.mark.parametrize(
    ("request_type", "verb"),
    [("Create", "deploy"), ("Update", "deploy"), ("Delete", "destroy")],
)
def test_request_type_routes_to_dispatcher(repo, request_type, verb):
    proc, calls = _run(
        repo, request_type, ASSETS_BUCKET_NAME="bucket", ASSETS_BUCKET_PREFIX="p/"
    )
    assert proc.returncode == 0, proc.stderr
    assert "aws s3 cp s3://bucket/p/platform.yaml platform.yaml" in calls
    assert f"deploy.sh {verb} --yes NI=1" in calls


def test_invalid_request_type_deploys_nothing(repo):
    (repo / "platform.yaml").touch()
    proc, calls = _run(repo, "Bogus")
    assert proc.returncode == 1
    assert "deploy.sh" not in calls


def test_missing_config_fails_before_deploy(repo):
    proc, calls = _run(repo, "Create")
    assert proc.returncode == 1
    assert "no platform.yaml" in proc.stderr
    assert "deploy.sh" not in calls


def test_local_platform_yaml_used_without_assets_bucket(repo):
    (repo / "platform.yaml").touch()
    proc, calls = _run(repo, "Delete")
    assert proc.returncode == 0, proc.stderr
    assert "aws" not in calls.replace("deploy.sh", "")
    assert "deploy.sh destroy --yes NI=1" in calls


@pytest.mark.parametrize(
    ("request_type", "verb"), [("Create", "deploy"), ("Delete", "destroy")]
)
def test_catalogued_use_cases_are_added_before_the_verb(repo, request_type, verb):
    (repo / "platform.yaml").touch()
    (repo / "use-cases").mkdir()
    (repo / "use-cases/catalog.yaml").touch()
    # Stands in for the venv's python running the catalog lookup.
    (repo / ".venv/bin").mkdir(parents=True)
    _stub(repo / ".venv/bin/python", "echo https://example.com/uc v1.2.3")
    proc, calls = _run(repo, request_type)
    assert proc.returncode == 0, proc.stderr
    lines = calls.splitlines()
    add = "deploy.sh usecase add https://example.com/uc --ref v1.2.3 NI=1"
    assert lines.index(add) < lines.index(f"deploy.sh {verb} --yes NI=1")


def test_nothing_is_added_when_every_use_case_is_installed(repo):
    (repo / "platform.yaml").touch()
    (repo / "use-cases").mkdir()
    (repo / "use-cases/catalog.yaml").touch()
    (repo / ".venv/bin").mkdir(parents=True)
    _stub(repo / ".venv/bin/python", "true")
    proc, calls = _run(repo, "Create")
    assert proc.returncode == 0, proc.stderr
    assert "usecase add" not in calls


def test_script_is_executable():
    assert os.access(SCRIPT, os.X_OK)
