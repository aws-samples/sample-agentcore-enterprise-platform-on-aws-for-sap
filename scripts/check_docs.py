# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Fail when the published documentation has broken local navigation."""

from __future__ import annotations

import re
import subprocess
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCS_ROOT = REPO_ROOT / "docs"
# Every shipped page outside docs/ is checked too (README files, use cases, layers, kits).
# A page that never ships (export-ignore in .gitattributes, as `git archive` reads it) is
# not checked. Templates hold links that resolve only after `deploy.sh usecase new` copies
# them.
NOT_CHECKED = (
    ".claude/",
    ".agents/",
    ".kiro/",
    "sap_kit/templates/",
    "use-cases/_template/",
)
LINK_RE = re.compile(
    r"!?\[[^\]]*]\((?P<target><[^>]+>|[^)\s]+)(?:\s+['\"][^)]*['\"])?\)"
)
FENCED_CODE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
EXTERNAL_SCHEMES = {"http", "https", "mailto", "tel"}
# Use cases and layers are optional: a link into one that is not installed is skipped. Only
# a folder this checkout knows (tracked, or in the use-case catalog) counts, so a link to a
# misspelt folder still fails.
OPTIONAL_ROOTS = ("use-cases", "layers")
CATALOG_NAME_RE = re.compile(r"^\s*-\s+name:\s*(\S+)", re.MULTILINE)


class _LocalAssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.assets: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attribute = "href" if tag == "link" else "src" if tag == "script" else None
        if attribute is None:
            return
        values = dict(attrs)
        value = values.get(attribute)
        if value:
            self.assets.append(value)


def _markdown_targets(text: str) -> list[str]:
    content = HTML_COMMENT_RE.sub("", FENCED_CODE_RE.sub("", text))
    return [
        match.group("target").removeprefix("<").removesuffix(">")
        for match in LINK_RE.finditer(content)
    ]


def _is_external(target: str) -> bool:
    parsed = urlsplit(target)
    return parsed.scheme.lower() in EXTERNAL_SCHEMES or target.startswith("//")


def _resolved_target(source: Path, target: str) -> Path | None:
    if _is_external(target) or target.startswith("#"):
        return None
    path = unquote(urlsplit(target).path)
    if not path:
        return None
    resolved = (source.parent / path).resolve()
    if resolved.is_dir() and (resolved / "README.md").is_file():
        resolved /= "README.md"
    return resolved  # a directory with no README is a valid link: GitHub lists it


def _known_optional_folders() -> set[str]:
    """`use-cases/<name>` and `layers/<name>` for each folder git tracks or the catalog
    lists, present or not."""
    tracked = _git("ls-files", "--", *OPTIONAL_ROOTS).split()
    known = {"/".join(f.split("/")[:2]) for f in tracked if f.count("/") >= 2}
    catalog = REPO_ROOT / "use-cases" / "catalog.yaml"
    if catalog.is_file():
        known |= {
            f"use-cases/{name}"
            for name in CATALOG_NAME_RE.findall(catalog.read_text(encoding="utf-8"))
        }
    return known


def in_absent_optional_folder(resolved: Path, known: set[str]) -> bool:
    """True when `resolved` lies in a known use case or layer that is not installed."""
    try:
        parts = resolved.relative_to(REPO_ROOT).parts
    except ValueError:
        return False
    if len(parts) < 2 or parts[0] not in OPTIONAL_ROOTS:
        return False
    folder = "/".join(parts[:2])
    return folder in known and not (REPO_ROOT / folder).is_dir()


def _git(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(  # nosec B603 B607 — fixed argv
        ["git", *args],
        cwd=REPO_ROOT,
        input=stdin,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def _exported(paths: list[str]) -> list[str]:
    """The paths `git archive` keeps: none marked export-ignore itself or through a
    parent directory (a directory pattern does not reach its files in check-attr)."""

    def candidates(path: str) -> list[str]:
        parts = path.split("/")
        return [*("/".join(parts[:i]) + "/" for i in range(1, len(parts))), path]

    queries = sorted({c for p in paths for c in candidates(p)})
    out = _git("check-attr", "-z", "--stdin", "export-ignore", stdin="\0".join(queries))
    fields = out.split("\0")
    ignored = {
        fields[i] for i in range(0, len(fields) - 2, 3) if fields[i + 2] == "set"
    }
    return [p for p in paths if not ignored.intersection(candidates(p))]


def _shipped_pages() -> list[Path]:
    tracked = [
        f for f in _git("ls-files", "*.md").split() if not f.startswith(NOT_CHECKED)
    ]
    pages = [REPO_ROOT / f for f in _exported(tracked)]
    return [p for p in pages if p.is_file()]  # tracked but deleted in the tree: skip


def check_markdown_links() -> tuple[list[str], int, int]:
    errors: list[str] = []
    local_links = 0
    known = _known_optional_folders()
    # docs/ is published as a site, so every page under it is checked, shipped or not.
    markdown_files = sorted(set(DOCS_ROOT.rglob("*.md")) | set(_shipped_pages()))

    for source in markdown_files:
        for target in _markdown_targets(source.read_text(encoding="utf-8")):
            if "?id=" in target and source.name != "_sidebar.md":
                errors.append(
                    f"{source.relative_to(REPO_ROOT)}: Docsify-only section link "
                    f"(GitHub ignores ?id=; link to #<heading> instead): {target}"
                )
            resolved = _resolved_target(source, target)
            if resolved is None:
                continue
            local_links += 1
            try:
                resolved.relative_to(REPO_ROOT)
            except ValueError:
                errors.append(
                    f"{source.relative_to(REPO_ROOT)}: link escapes the repository: {target}"
                )
                continue
            if not resolved.exists() and not in_absent_optional_folder(resolved, known):
                errors.append(
                    f"{source.relative_to(REPO_ROOT)}: missing local target: {target}"
                )

    return errors, len(markdown_files), local_links


def check_sidebar() -> list[str]:
    """Every sidebar link resolves (check_markdown_links reads it too); none repeats."""
    sidebar = DOCS_ROOT / "_sidebar.md"
    if not sidebar.is_file():
        return ["docs/_sidebar.md: the Docsify sidebar is missing"]
    targets = [
        target
        for target in _markdown_targets(sidebar.read_text(encoding="utf-8"))
        if not _is_external(target) and not target.startswith("#")
    ]
    errors = []
    for route, count in sorted(Counter(targets).items()):
        if count > 1:
            errors.append(f"docs/_sidebar.md: route appears {count} times: {route}")
    return errors


def check_site_assets() -> list[str]:
    errors: list[str] = []
    index = DOCS_ROOT / "index.html"
    if not index.is_file():
        return ["docs/index.html: the Docsify entry page is missing"]
    parser = _LocalAssetParser()
    parser.feed(index.read_text(encoding="utf-8"))
    for target in parser.assets:
        resolved = _resolved_target(index, target)
        if resolved is not None and not resolved.is_file():
            errors.append(f"docs/index.html: missing local asset: {target}")

    if not (DOCS_ROOT / "_404.md").is_file():
        errors.append("docs/_404.md: required Docsify not-found page is missing")
    return errors


def main() -> int:
    link_errors, markdown_files, local_links = check_markdown_links()
    errors = link_errors + check_sidebar() + check_site_assets()
    if errors:
        print("Documentation integrity checks failed:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1

    print(
        "Documentation integrity checks passed "
        f"({markdown_files} Markdown files, {local_links} local links)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
