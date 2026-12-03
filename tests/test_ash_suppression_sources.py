# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Every ASH scan reads the same suppression files.

scripts/check-security.sh (the local and GitLab scan) merges each use case's and
layer's own .ash.yaml into the root one. GitHub's two ASH workflows build their own
config, so they must merge the same files, or a suppression that the local scan honours
fails on GitHub first. And a finding is suppressed in one file only, its folder's own,
so deleting a use case takes its suppressions with it.
"""

from __future__ import annotations

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
FOLDER_FILES = ("use-cases/*/.ash.yaml", "layers/*/.ash.yaml")
WORKFLOWS = (
    ".github/workflows/ash-full-repository-scan.yml",
    ".github/workflows/ash-security-scan.yml",
)


def test_the_local_scan_and_both_workflows_merge_the_folder_files():
    for path in ("scripts/check-security.sh", *WORKFLOWS):
        text = (REPO / path).read_text()
        for pattern in FOLDER_FILES:
            assert pattern in text, f"{path} does not merge {pattern}"


def test_a_folders_finding_is_suppressed_in_its_own_file_only():
    def entries(path: Path) -> set[tuple[str, str]]:
        doc = yaml.safe_load(path.read_text())
        return {
            (e["rule_id"], e["path"]) for e in doc["global_settings"]["suppressions"]
        }

    root = entries(REPO / ".ash.yaml")
    for pattern in FOLDER_FILES:
        for folder_file in sorted(REPO.glob(pattern)):
            twice = root & entries(folder_file)
            assert not twice, (
                f"in both .ash.yaml and {folder_file.relative_to(REPO)}: {twice}"
            )
