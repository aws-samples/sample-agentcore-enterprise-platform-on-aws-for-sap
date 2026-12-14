# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""scripts/check_docs.py skips a link into a use case or layer that is not installed, and
fails every other broken link."""

from __future__ import annotations

import pytest

from scripts import check_docs

KNOWN = {"use-cases/gone", "layers/gone", "use-cases/here"}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "use-cases" / "here").mkdir(parents=True)
    (tmp_path / "docs").mkdir()
    monkeypatch.setattr(check_docs, "REPO_ROOT", tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    "target",
    ["use-cases/gone/walkthrough.md", "layers/gone/sap-setup.md", "layers/gone"],
)
def test_a_link_into_a_removed_use_case_or_layer_is_skipped(repo, target):
    assert check_docs.in_absent_optional_folder(repo / target, KNOWN)


@pytest.mark.parametrize(
    "target",
    [
        "use-cases/here/missing.md",  # installed: its pages must exist
        "layers/spa/walkthrough.md",  # no such folder known: a typo
        "docs/missing.md",  # not a use case or a layer
        "use-cases/README-missing.md",  # the folder's own pages
    ],
)
def test_any_other_broken_link_still_fails(repo, target):
    assert not check_docs.in_absent_optional_folder(repo / target, KNOWN)


def test_the_folders_it_knows_are_tracked_or_in_the_catalog():
    known = check_docs._known_optional_folders()
    assert "use-cases/_template" in known  # tracked
    catalog = (check_docs.REPO_ROOT / "use-cases" / "catalog.yaml").read_text()
    for name in check_docs.CATALOG_NAME_RE.findall(catalog):
        assert f"use-cases/{name}" in known
    assert check_docs.CATALOG_NAME_RE.findall(catalog)  # the pattern still matches
