# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Every SAP tool a published page names, as `sap-<system>___<tool>`, is a real one."""

from __future__ import annotations

import re
import subprocess  # nosec B404 — git ls-files with a fixed argv, no shell
from pathlib import Path

from sap_layer import names

REPO = Path(__file__).resolve().parents[3]
TOOL = re.compile(r"\bsap-[a-z0-9-]*___([a-z_]+)")


def test_the_docs_name_only_tools_the_sap_layer_offers():
    pages = subprocess.run(  # nosec B603 B607 — fixed argv
        ["git", "ls-files", "*.md"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    unknown = {
        f"{page}: {tool}"
        for page in pages
        # A removed use case is still in the index (the without-use-cases CI job).
        if not page.startswith("internal/") and (REPO / page).exists()
        for tool in TOOL.findall((REPO / page).read_text())
        if tool not in names.SAP_TOOLS and tool != "odata_delete"
    }
    assert not unknown, sorted(unknown)
