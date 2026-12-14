# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""One `python app.py` synth per distinct configuration, shared by the session.

A full synth takes about 3 s, and most synth tests read the same fixture, so each
configuration is synthesized once and every later caller gets the same cloud
assembly. Callers read templates from it and never write into it.
"""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import shutil
import subprocess  # nosec B404 — running our own app, no shell
import sys
import tempfile
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
_ROOT = Path(tempfile.mkdtemp(prefix="app-synth-"))
atexit.register(shutil.rmtree, _ROOT, ignore_errors=True)
_CACHE: dict[str, tuple[subprocess.CompletedProcess, Path]] = {}

# app.py with its layers/ and use-cases/ roots swapped for a test's own.
_RUNNER = """
import runpy, sys
from pathlib import Path
import infra_utils.platform_config as pc
layers, use_cases = (Path(p) if p else None for p in sys.argv[1:3])
if layers:
    pc.LAYERS_DIR = layers
    pc.discover_layers = lambda root=layers: pc._discover(root, pc.LayerManifest)
if use_cases:
    pc.USE_CASES_DIR = use_cases
    pc.discover_use_cases = lambda root=use_cases: pc._discover(root, pc.UseCaseManifest)
sys.argv = ["app.py"]
runpy.run_path("app.py", run_name="__main__")
"""


def synth_app(
    config: Path | str,
    *,
    region: str = "us-east-1",
    layers: Path | None = None,
    use_cases: Path | None = None,
    env: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess, Path]:
    """Synthesize app.py with `config` (a file, or YAML text) and return the
    process and its cdk.out. A path that does not exist synthesizes with no
    platform.yaml. `layers` and `use_cases` replace the repository's roots, and
    `env` adds environment variables. The result is cached by all of these, so
    a failed synth is cached too."""
    if isinstance(config, Path):
        text = config.read_text() if config.exists() else ""
    else:
        text = config
    canonical = json.dumps(
        [yaml.safe_load(text), region, str(layers or ""), str(use_cases or ""), env],
        sort_keys=True,
    )
    key = hashlib.sha256(canonical.encode()).hexdigest()[:16]
    if key in _CACHE:
        return _CACHE[key]
    run_dir = _ROOT / key
    run_dir.mkdir()
    if not isinstance(config, Path):
        config = run_dir / "platform.yaml"
        config.write_text(text)
    out = run_dir / "cdk.out"
    process_env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"AWS_REGION", "AWS_DEFAULT_REGION", "PROJECT_NAME", "ENVIRONMENT"}
    }
    process_env |= (env or {}) | {
        "PLATFORM_CONFIG": str(config),
        "CDK_DEFAULT_ACCOUNT": "111111111111",
        "CDK_DEFAULT_REGION": region,
        "CDK_OUTDIR": str(out),
        "JSII_SILENCE_WARNING_UNTESTED_NODE_VERSION": "1",
    }
    result = subprocess.run(  # nosec B603 — fixed argv
        [sys.executable, "-B", "-c", _RUNNER, str(layers or ""), str(use_cases or "")],
        cwd=REPO,
        env=process_env,
        capture_output=True,
        text=True,
        check=False,
    )
    _CACHE[key] = (result, out)
    return _CACHE[key]
