# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""A use case's stacks depend on the core stacks its manifest `requires`.

It reads the platform through SSM dynamic references, which give CDK no edge,
so without these deploy --all and destroy --all would order by definition
alone. Synthesized: the dependency must be in the cloud assembly.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from app_synth import synth_app

REPO = Path(__file__).resolve().parents[1]
PREFIX = "agentcore-workshop-dev"


def test_use_case_stack_depends_on_the_core_stacks_it_requires():
    # tests/fixtures/platform/use-cases/tenant-a reads nothing, so its edges are its
    # `requires: [auth, gateway]`; memory is in the footprint but not required.
    result, out = synth_app(
        yaml.safe_dump({"use_cases": {"tenant-a": {}}}),
        use_cases=REPO / "tests" / "fixtures" / "platform" / "use-cases",
    )
    assert result.returncode == 0, result.stderr[-2000:]
    artifacts = json.loads((out / "manifest.json").read_text())["artifacts"]
    deps = artifacts[f"{PREFIX}-uc-tenant-a"]["dependencies"]
    assert {f"{PREFIX}-auth", f"{PREFIX}-gateway"} <= set(deps)
    assert f"{PREFIX}-memory" in artifacts
    assert f"{PREFIX}-memory" not in deps
