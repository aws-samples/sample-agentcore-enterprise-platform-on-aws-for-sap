# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Cost attribution rests on the Component tag actually being applied.

app.py tags every stack with Component = its contract suffix (the same
vocabulary as expected_stacks). If the tagging loop disappears, Cost Explorer
silently loses the per-component split and nothing else fails, so the tags are
read off a synthesized cloud assembly here.
"""

import json
from pathlib import Path

import yaml
from app_synth import synth_app

REPO = Path(__file__).resolve().parents[1]
# The platform tests' own layer and use case, so their stacks are tagged too.
FIXTURES = REPO / "tests" / "fixtures" / "platform"
PREFIX = "agentcore-workshop-dev-"


def test_every_stack_gets_a_component_tag():
    result, out = synth_app(
        yaml.safe_dump({"layers": {"demo": {}}, "use_cases": {"needs-demo": {}}}),
        layers=FIXTURES / "layers",
        use_cases=FIXTURES / "use-cases",
    )
    assert result.returncode == 0, result.stderr[-2000:]
    artifacts = json.loads((out / "manifest.json").read_text())["artifacts"]
    tags = {
        name: artifact.get("properties", {}).get("tags", {}).get("Component")
        for name, artifact in artifacts.items()
        if artifact["type"] == "aws:cloudformation:stack"
    }
    assert {"layer-demo", "uc-needs-demo"} <= set(tags.values())
    assert tags == {name: name.removeprefix(PREFIX) for name in tags}
