# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Names that sap_kit copies instead of imports (the Lambdas and the agent ship alone)."""

import ast
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]


def _assigned(path: str, name: str) -> str:
    for node in ast.parse((KIT / path).read_text()).body:
        if isinstance(node, ast.Assign) and node.targets[0].id == name:
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not in {path}")


def test_the_delegated_identity_header_is_one_name_in_every_copy():
    copies = {
        _assigned("agent_stack.py", "DELEGATED_IDENTITY_HEADER"),
        _assigned("runs/runtime_session.py", "DELEGATED_IDENTITY_HEADER"),
        _assigned("agent/identity.py", "_TRUSTED_IDENTITY_HEADER"),
    }
    assert len(copies) == 1


def test_the_runs_namespace_is_one_name_in_every_copy():
    default = ast.unparse(
        next(
            n
            for n in ast.walk(ast.parse((KIT / "run_events.py").read_text()))
            if isinstance(n, ast.Call) and "RUN_EVENTS_NAMESPACE" in ast.unparse(n)
        )
    )
    assert default.endswith("'runs')")
    assert _assigned("webapp_runs.py", "NAMESPACE") == "runs"
    assert _assigned("runs/run_subscribe.py", "NAMESPACE") == "runs"
