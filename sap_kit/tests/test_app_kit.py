# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/app-kit: what every app's copy of it relies on.

An app installs the kit as a copy (`install-links=true`), so the kit's imports
resolve from the web app's node_modules. That works only while the kit declares what
it imports as peers, never as dependencies, and never imports through an app's `@/`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

KIT = Path(__file__).resolve().parents[1] / "app-kit"
SOURCES = sorted(
    p for p in KIT.rglob("*") if p.suffix in (".ts", ".tsx", ".css") and p.is_file()
)
# Test files run in an app's vitest, which provides these.
TEST_ONLY = {"vitest", "@testing-library/react", "@testing-library/jest-dom"}
_IMPORT = re.compile(
    r'^\s*(?:import|export)\b[^"\']*?from\s+["\']([^"\']+)["\']', re.MULTILINE
)
_SIDE_EFFECT = re.compile(r'^\s*import\s+["\']([^"\']+)["\']', re.MULTILINE)


def _package() -> dict:
    return json.loads((KIT / "package.json").read_text())


def _root(spec: str) -> str:
    parts = spec.split("/")
    return "/".join(parts[:2]) if spec.startswith("@") else parts[0]


def test_the_kit_has_sources():
    assert any(p.parent.name == "ui" for p in SOURCES)


def test_the_kit_declares_peers_only():
    pkg = _package()
    assert pkg["name"] == "@sap-kit/app"
    assert pkg.get("private") is True
    assert "dependencies" not in pkg and "devDependencies" not in pkg
    assert pkg["peerDependencies"]


def test_no_kit_file_imports_through_an_apps_alias():
    offenders = [
        str(p.relative_to(KIT)) for p in SOURCES if re.search(r'["\']@/', p.read_text())
    ]
    assert offenders == []


def test_every_bare_import_is_a_declared_peer():
    peers = set(_package()["peerDependencies"])
    missing = set()
    for path in SOURCES:
        if path.suffix == ".css":
            continue
        text = path.read_text()
        test_file = ".test." in path.name
        for spec in _IMPORT.findall(text) + _SIDE_EFFECT.findall(text):
            if spec.startswith("."):
                continue
            root = _root(spec)
            if root in peers or (test_file and root in TEST_ONLY):
                continue
            missing.add(f"{path.relative_to(KIT)}: {spec}")
    assert sorted(missing) == []


def test_every_source_carries_the_license_header():
    unheaded = [
        str(p.relative_to(KIT))
        for p in SOURCES
        if "SPDX-License-Identifier: Apache-2.0"
        not in "\n".join(p.read_text().splitlines()[:3])
    ]
    assert unheaded == []
