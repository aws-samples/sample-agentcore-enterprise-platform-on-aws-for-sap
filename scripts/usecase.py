#!/usr/bin/env python3

# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

"""Use-case scaffolding and operations: `deploy.sh usecase new|add|enable|remove|list|run`.

    usecase.py new <name> [--owner X] [--summary "..."] [--requires a,b]
                          [--template DIR] [--with PART]... [--manifest platform.yaml]
                          [--dry-run]
    usecase.py add <git-url|path> [--ref REF] [--replace]
    usecase.py enable <name>
    usecase.py remove <name> [--yes] [--force]
    usecase.py list
    usecase.py run <name> <verb> [args...]
    usecase.py run --layer <name> <verb> [args...]

`new` copies use-cases/_template/ (or --template) to use-cases/<name>/ with the {{tokens}}
filled in (in file names too). A template may offer optional parts: `--with app`
adds its `+app/` folder, and keeps the lines between `{{#app}}` and
`{{/app}}` (those between `{{^app}}` and `{{/app}}` without it); `--with console`,
the part's old name, still means `app`. A template's
`parts.yaml` names what each part requires (`approvals: {requires: [app]}`); it is read,
never copied. Two parts, or a part and the base, may not write one file. Then it names the use case in platform.yaml's `use_cases:` block so the
next `deploy.sh build` deploys it and `deploy.sh verify` verifies it. The edit
to platform.yaml is textual, not a YAML round-trip: the file carries comments
worth keeping, and PyYAML would drop every one of them.

`add` copies a use case from another repository (or a folder) into
use-cases/<name>/, the name taken from its manifest, refusing one whose
platform_interface is not this platform's. It links its skills, writes the docs'
use-case blocks, and merges into platform.yaml the platform.example.yaml of each
layer it requires that the file does not enable yet, then its own: it adds the
keys the file lacks and never changes one the operator set. That merge is a
YAML round-trip, so it saves the old file as platform.yaml.<time>.bak first,
comments included. It runs no code from the use case; the next synth does.
It lists the added folder in .git/info/exclude, so git ignores it; a folder made
with `new` or by hand stays visible to git.

`enable` does that merge for a use case already under use-cases/, and fails when
the merged file does not load.

`remove` is the repository side of removing a use case: it deletes the folder,
its skill links and its docs links. It refuses while platform.yaml still names
the use case, and never touches a deployment. Without --force it also refuses a
git clone and a folder with changes git has not committed; without --yes it asks
first, and refuses when there is no terminal to ask on.

`run` hands an operator command to use-cases/<name>/ops.py, with the platform
settings exported the way deploy.sh exports them plus the use case's own
`use_cases.<name>` block as JSON in USE_CASE_CONFIG. With `--layer` (`deploy.sh
layer run`) it runs layers/<name>/ops.py instead, with `layers.<name>` in
LAYER_CONFIG.

Exit codes: 0 ok, 1 failure, 2 usage. Pure stdlib + the repo's own loader; no AWS.
"""

from __future__ import annotations

import argparse
import getpass
import importlib.util
import json
import os
import re
import shutil
import subprocess  # nosec B404 — git with a fixed argv, no shell
import sys
import tempfile
import time
from pathlib import Path

import yaml
from pydantic import ValidationError

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from infra_utils.platform_config import (
    LAYERS_DIR,
    PLATFORM_INTERFACE_VERSION,
    USE_CASES_DIR,
    PlatformConfig,
    UseCaseManifest,
    broken_use_cases,
    discover_layers,
    discover_use_cases,
    load_platform_config,
    resolve_region,
    to_env,
)

NAME_RE = re.compile(UseCaseManifest.model_fields["name"].metadata[0].pattern)
TEMPLATE = USE_CASES_DIR / "_template"
# Left out of a copied use case: version control, caches and build output.
NOT_COPIED = (
    ".git",
    ".venv",
    "__pycache__",
    "node_modules",
    "cdk.out",
    ".pytest_cache",
)


def fill(text: str, tokens: dict[str, str]) -> str:
    for key, value in tokens.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def yaml_scalar(value: str) -> str:
    """`value` as it stands after `key: ` in YAML: plain when that reads back as `value`,
    else double-quoted (JSON is YAML). A summary with ": " in it, say, needs the quotes."""
    try:
        if yaml.safe_load(f"k: {value}") == {"k": value}:
            return value
    except yaml.YAMLError:
        pass
    return json.dumps(value)


#: Old part names that still work: `--with console` is `--with app`.
PART_ALIASES = {"console": "app"}


def template_parts(template: Path) -> list[str]:
    """The optional parts a template offers: its `+<part>/` folders."""
    return sorted(p.name[1:] for p in template.glob("+*") if p.is_dir())


def part_rules(template: Path) -> dict[str, list[str]]:
    """The template's `parts.yaml`: each part's `requires`. Read, never copied."""
    path = template / "parts.yaml"
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text()) or {}
    offered = set(template_parts(template))
    rules: dict[str, list[str]] = {}
    for part, spec in raw.items():
        needs = (spec or {}).get("requires") or []
        if part not in offered or not isinstance(needs, list):
            raise SystemExit(f"parts.yaml: {part} is not a part of {template}")
        unknown = sorted(set(needs) - offered)
        if unknown:
            raise SystemExit(
                f"parts.yaml: {part} requires {', '.join(unknown)}, "
                f"no part of {template}"
            )
        rules[part] = list(needs)
    return rules


_SECTION = re.compile(r"\{\{([#^/])([a-z][a-z0-9-]*)\}\}")


def sections(text: str, parts: set[str]) -> str:
    """Keep or drop the lines between a part's markers; drop the marker lines.

    `{{#part}}` keeps what follows when the part is chosen, `{{^part}}` when it is
    not, and `{{/part}}` ends either. A marker is a line of its own, in the file's
    comment syntax (`# {{#app}}`), so the template itself stays valid code.
    """
    out: list[str] = []
    dropping: list[bool] = []
    for line in text.splitlines(keepends=True):
        m = _SECTION.search(line)
        if m:
            kind, part = m.groups()
            if kind == "/":
                dropping.pop()
            else:
                dropping.append((part in parts) != (kind == "#"))
            continue
        if not any(dropping):
            out.append(line)
    if dropping:
        raise SystemExit("a template section is not closed with {{/part}}")
    return "".join(out)


def scaffold(
    name: str,
    owner: str,
    summary: str,
    requires: list[str],
    root: Path,
    dry_run: bool,
    template: Path = TEMPLATE,
    parts: list[str] | tuple = (),
) -> list[Path]:
    """Copy template/ → root/<name>/ with tokens filled. Returns the files."""
    if not (template / "manifest.yaml").is_file():
        raise SystemExit(f"{template} is not a use-case template: no manifest.yaml")
    parts = [PART_ALIASES.get(p, p) for p in parts]
    offered = template_parts(template)
    unknown = sorted(set(parts) - set(offered))
    if unknown:
        raise SystemExit(
            f"{template} offers no part {', '.join(unknown)}; "
            f"it offers: {', '.join(offered) or 'none'}"
        )
    rules = part_rules(template)
    for part in sorted(parts):
        missing = [r for r in rules.get(part, []) if r not in parts]
        if missing:
            raise SystemExit(
                f"part {part} requires {', '.join(missing)}; "
                + " ".join(f"add --with {m}" for m in missing)
            )
    dest = root / name
    if dest.exists():
        raise SystemExit(
            f"use-cases/{name}/ already exists; pick another name or remove it"
        )
    tokens = {
        "name": name,
        "module": name.replace("-", "_"),
        "owner": owner,
        "summary": summary,
        "platform_interface": str(PLATFORM_INTERFACE_VERSION),
    }
    plan: list[tuple[Path, str, Path]] = []
    for src in sorted(template.rglob("*")):
        rel = src.relative_to(template).as_posix()
        # A template's .ash.yaml, .cdk-nag.yaml and .npmrc are copied: the new use case
        # owns the suppressions for its own files and stacks, and its app's npm settings.
        if (
            src.is_dir()
            or rel == "parts.yaml"
            or any(
                (
                    p.startswith(".")
                    and p not in (".ash.yaml", ".cdk-nag.yaml", ".npmrc")
                )
                # Build output a template folder gathers when its app is built in place.
                or p in ("__pycache__", "node_modules", "build", "dist")
                or p.endswith(".tsbuildinfo")
                for p in rel.split("/")
            )
        ):
            continue
        # An optional part's files land at the use case's root, and only when chosen.
        if rel.startswith("+"):
            part, _, rel = rel[1:].partition("/")
            if part not in parts:
                continue
        plan.append((src, rel, dest / fill(rel, tokens)))
    # A part adds files; it never replaces one, so refuse before anything is written.
    seen: dict[Path, str] = {}
    for src, _rel, target in plan:
        where = src.relative_to(template).as_posix()
        if target in seen:
            raise SystemExit(
                f"{seen[target]} and {where} both write "
                f"{target.relative_to(dest).as_posix()}; "
                "a part may add a file, never replace one"
            )
        seen[target] = where
    written: list[Path] = []
    for src, rel, target in plan:
        if src.is_symlink():
            # A link to shared code stays a link, so a fix to that code reaches this
            # use case too (sap_kit/webapp_api.py, say). The asset copies its target.
            written.append(target)
            if not dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                # Both ends resolved: a destination reached through a link (/tmp on macOS
                # is /private/tmp) would otherwise get a link that climbs the wrong tree.
                target.symlink_to(
                    os.path.relpath(src.resolve(), target.parent.resolve())
                )
            continue
        if rel == "manifest.yaml":
            # The manifest is YAML: the free-text values are quoted where their plain
            # form would not read back. Other files take the text as it is.
            text = fill(
                sections(src.read_text(), set(parts)),
                {
                    **tokens,
                    "owner": yaml_scalar(owner),
                    "summary": yaml_scalar(summary),
                },
            )
        else:
            text = fill(sections(src.read_text(), set(parts)), tokens)
        if rel == "manifest.yaml" and requires:
            text = re.sub(
                r"^requires: \[.*\]$",
                f"requires: [{', '.join(requires)}]",
                text,
                flags=re.MULTILINE,
            )
        # File names take the tokens too (target above): tests/test_{{name}}.py is
        # unique per use case, since every use case's tests/ shares one pytest session.
        written.append(target)
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
            # verify.py runs as a script, and so does a file the template keeps executable.
            if rel == "verify.py" or os.access(src, os.X_OK):
                target.chmod(0o755)
    return written


def enable_in_manifest(name: str, manifest: Path, dry_run: bool) -> str:
    """Add `<name>: {}` under `use_cases:` textually. Returns what was (or would be) done."""
    entry = f"  {name}: {{}}\n"
    if not manifest.exists():
        return f"no {manifest.name} yet — add this when you create it:\n\nuse_cases:\n{entry}"
    text = manifest.read_text()
    if re.search(rf"^\s+{re.escape(name)}:", text, flags=re.MULTILINE):
        return f"{manifest.name} already names {name}"
    m = re.search(r"^use_cases:[ \t]*(\{\}|)[ \t]*(#.*)?$", text, flags=re.MULTILINE)
    following = text[m.end() :].lstrip("\n") if m else ""
    # Only an EMPTY block is rewritten here: `use_cases:` followed by an indented
    # entry is a populated block and takes the append path below.
    if m and (m.group(1) == "{}" or not following.startswith((" ", "\t"))):
        # `use_cases:` or `use_cases: {}` → the entry goes on the next line.
        head = (
            text[: m.start()]
            + "use_cases:"
            + (f"  {m.group(2)}" if m.group(2) else "")
            + "\n"
        )
        new = head + entry + text[m.end() :].lstrip("\n")
    elif re.search(r"^use_cases:", text, flags=re.MULTILINE):
        # A populated block: insert after the last indented line that follows it.
        lines = text.splitlines(keepends=True)
        start = next(i for i, l in enumerate(lines) if l.startswith("use_cases:"))
        end = start + 1
        while end < len(lines) and (
            lines[end].startswith((" ", "\t")) or not lines[end].strip()
        ):
            end += 1
        lines.insert(end, entry)
        new = "".join(lines)
    else:
        new = text.rstrip("\n") + f"\nuse_cases:\n{entry}"
    if not dry_run:
        manifest.write_text(new)
    return f"{'would add' if dry_run else 'added'} `{name}: {{}}` under use_cases: in {manifest.name}"


def cmd_new(a: argparse.Namespace) -> int:
    if not NAME_RE.match(a.name):
        print(
            f"invalid name {a.name!r}: lowercase, digits, hyphens, 3–41 chars, starts with a letter",
            file=sys.stderr,
        )
        return 2
    root = Path(a.use_cases_dir) if a.use_cases_dir else USE_CASES_DIR
    manifest = Path(os.environ.get("PLATFORM_CONFIG") or a.manifest)
    requires = (
        [r.strip() for r in a.requires.split(",") if r.strip()] if a.requires else []
    )
    files = scaffold(
        a.name,
        a.owner,
        a.summary,
        requires,
        root,
        a.dry_run,
        Path(a.template),
        a.parts,
    )
    note = enable_in_manifest(a.name, manifest, a.dry_run)
    if not a.dry_run:
        # Prove the result loads before telling the user it worked.
        discover_use_cases.cache_clear()
        found = discover_use_cases(root)
        if a.name not in found:
            return _fail(f"scaffolded but discover_use_cases() does not see {a.name}")
        # The manifest's use_cases validator resolves names against the REAL
        # use-cases/ dir, so this proof only makes sense when that is where we
        # scaffolded (tests point --use-cases-dir elsewhere and check discovery).
        if manifest.exists() and root == USE_CASES_DIR:
            try:
                load_platform_config(manifest)
            except Exception as exc:  # noqa: BLE001 — surface the validator's own message
                return _fail(
                    f"{manifest.name} no longer validates after the edit:\n{exc}"
                )
    verb = "Would create" if a.dry_run else "Created"
    print(f"{verb} use-cases/{a.name}/:")
    for f in files:
        print(f"  {f.relative_to(root.parent) if root.parent in f.parents else f}")
    print(note)
    print(f"Its other platform.yaml entries: use-cases/{a.name}/platform.example.yaml")
    print("\nNext:")
    print("  ./scripts/deploy.sh design     # the plan now lists uc-" + a.name)
    print("  ./scripts/deploy.sh build      # deploys the platform and the use case")
    print(
        "  ./scripts/deploy.sh verify     # runs use-cases/"
        + a.name
        + "/verify.py last"
    )
    return 0


def cmd_list(a: argparse.Namespace) -> int:
    root = Path(a.use_cases_dir) if a.use_cases_dir else USE_CASES_DIR
    manifest = Path(os.environ.get("PLATFORM_CONFIG") or a.manifest)
    enabled = _enabled(manifest)
    found = discover_use_cases(root)
    broken = broken_use_cases(root)
    if not found and not broken:
        print("no use cases under use-cases/ (run: deploy.sh usecase new <name>)")
        return 0
    w = max(len(n) for n in [*found, *broken])
    print(f"{'NAME'.ljust(w)}  ENABLED  OWNER        STACKS")
    for n, m in found.items():
        print(
            f"{n.ljust(w)}  {'yes' if n in enabled else 'no':7}  {m.owner[:12].ljust(12)} {', '.join(m.stacks)}"
        )
        print(f"{' ' * w}  {m.summary}")
    for n, why in broken.items():
        print(
            f"{n.ljust(w)}  {'yes' if n in enabled else 'no':7}  BROKEN: its manifest does not load"
        )
        print(f"{' ' * w}  {why}")
    return 0


def _enabled(manifest: Path) -> set[str]:
    """The names under platform.yaml's use_cases:.

    Textual, not load_platform_config(): this must work on a manifest that does not
    validate yet, and must not resolve names against the real use-cases/ dir when
    tests point elsewhere."""
    if not manifest.exists():
        return set()
    block = re.search(
        r"^use_cases:\s*\n((?:[ \t]+.*\n?)*)", manifest.read_text(), flags=re.MULTILINE
    )
    if not block:
        return set()
    return set(
        re.findall(r"^[ \t]+([a-z][a-z0-9-]*):", block.group(1), flags=re.MULTILINE)
    )


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # nosec B603 B607 — git with a fixed argv
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )


def exclude_from_git(name: str, root: Path, keep: bool) -> str | None:
    """List (keep) or unlist use-cases/<name>/ in the checkout's .git/info/exclude.

    Only `add` lists its folder there: a copy of another repository's use case is not
    this one's to commit. A use case made with `new` or by hand stays visible to git.
    None outside a git checkout, or when there is nothing to change."""
    top = _git(root, "rev-parse", "--show-toplevel")
    path = _git(
        root, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude"
    )
    if top.returncode or path.returncode:
        return None
    try:
        folder = (root / name).resolve().relative_to(Path(top.stdout.strip()).resolve())
    except ValueError:
        return None
    exclude = Path(path.stdout.strip())
    line = f"/{folder.as_posix()}/"
    lines = exclude.read_text().splitlines() if exclude.is_file() else []
    if keep == (line in lines):
        return None
    lines = [*lines, line] if keep else [x for x in lines if x != line]
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text("".join(f"{x}\n" for x in lines))
    verb = "listed" if keep else "took"
    where = "in" if keep else "out of"
    return f"{verb} {line} {where} {exclude}"


def _script(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def refresh_links(root: Path) -> list[str]:
    """The steps after a use case arrives or leaves: `check_repository_structure.py
    --fix` (its skill links) and `gen_use_case_index.py` (the docs' links to it).
    Returns what --fix could not mend, such as two skills with one name."""
    checkout = root.parent
    errors = _script("check_repository_structure").check_skill_links(checkout, fix=True)
    discover_use_cases.cache_clear()
    for page, (text, new) in _script("gen_use_case_index").render(checkout).items():
        if text != new:
            page.write_text(new, encoding="utf-8")
    return errors


def merge_missing(
    base: dict, extra: dict, at: str = "", *, prefer_extra: bool = False
) -> tuple[list[str], list[str]]:
    """Add to base each key of extra it lacks, recursing into mappings both have.

    Never changes a value base already has, unless prefer_extra: then extra's value
    replaces a differing one. Returns (added, kept): the dotted paths added, and those
    where base keeps a value that differs from extra's."""
    added: list[str] = []
    kept: list[str] = []
    for key, value in extra.items():
        path = f"{at}{key}"
        if base.get(key) is None:
            base[key] = value
            added.append(path)
        elif isinstance(value, dict) and isinstance(base[key], dict):
            more, same = merge_missing(
                base[key], value, path + ".", prefer_extra=prefer_extra
            )
            added += more
            kept += same
        elif _entries(value) and _entries(base[key]):
            # A list of entries, such as interceptor_extensions: the use case's own
            # must be there too, after the operator's, or its synth fails. Matched
            # by `path`; a list of plain values (allowed_models) is kept as it is.
            have = {_entry_key(e) for e in base[key]}
            new = [e for e in value if _entry_key(e) not in have]
            base[key] += new
            added += [f"{path}[{_entry_key(e)}]" for e in new]
        elif base[key] != value:
            if prefer_extra:
                base[key] = value
            else:
                kept.append(path)
    return added, kept


def _entries(value) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(e, dict) for e in value)
    )


def _entry_key(entry: dict) -> str:
    return str(entry.get("path") or entry.get("name") or sorted(entry.items()))


def _leaves(value, at: str):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield from _leaves(inner, f"{at}.{key}")
    else:
        yield at, value


PLACEHOLDER = re.compile(r"example\.(com|org|net)|<[^>]+>|123456789012")


def to_fill_in(config: dict, added: list[str]) -> list[str]:
    """The added values an operator must replace: placeholders, and secrets to create."""
    todo = []
    for path in added:
        if "[" in path:  # an appended list entry: a check's path, never a secret
            continue
        value = config
        for key in path.split("."):
            value = value[key]
        for leaf, v in _leaves(value, path):
            if leaf.rsplit(".", 1)[-1].endswith("secret_name"):
                todo.append(f"{leaf}: {v} (create this secret in Secrets Manager)")
            elif isinstance(v, str) and PLACEHOLDER.search(v):
                todo.append(f"{leaf}: {v} (a placeholder: set your own)")
    return todo


def _examples(
    name: str, requires: list[str], root: Path, config: dict
) -> list[tuple[Path, str]]:
    """The example files to merge, each with its label: first the example of each layer
    the use case requires that `config` does not enable yet, then the use case's own."""
    enabled = config.get("layers") or {}
    layers = [r.removeprefix("layer-") for r in requires if r.startswith("layer-")]
    found = [
        (LAYERS_DIR / x / "platform.example.yaml", f"layers/{x}/platform.example.yaml")
        for x in layers
        if x not in enabled
    ]
    found.append(
        (
            root / name / "platform.example.yaml",
            f"use-cases/{name}/platform.example.yaml",
        )
    )
    return [(path, label) for path, label in found if path.is_file()]


def merge_entries(
    name: str, requires: list[str], root: Path, manifest: Path
) -> tuple[list[str], Path | None]:
    """Merge into platform.yaml the use case's platform.example.yaml and, before it, the
    example of each layer it requires that platform.yaml does not enable yet. An
    example's `{{project}}` and `{{environment}}` become platform.yaml's own. Returns the
    lines to print, and the backup it saved before writing, if it wrote."""
    config = (yaml.safe_load(manifest.read_text()) or {}) if manifest.exists() else {}
    examples = _examples(name, requires, root, config)
    if not examples:
        return [enable_in_manifest(name, manifest, dry_run=False)], None
    shown = " and ".join(label for _, label in examples)
    if not manifest.exists():
        return [
            f"no {manifest.name} yet: run `deploy.sh design`, then merge {shown} into it"
        ], None
    tokens = {
        key: str(config.get(key) or PlatformConfig.model_fields[key].default)
        for key in ("project", "environment")
    }
    # The examples first merge with each other, the use case's own last and winning
    # over a layer's placeholder, so "kept" below names only the operator's values.
    merged: dict = {}
    for path, _ in examples:
        extra = yaml.safe_load(fill(path.read_text(), tokens)) or {}
        merge_missing(merged, extra, prefer_extra=path.parent == root / name)
    added, kept = merge_missing(config, merged)
    # After the examples, so an example's own entry is the one reported as added.
    added += merge_missing(config, {"use_cases": {name: {}}})[0]
    out = []
    saved = None
    if added:
        saved = backup(manifest)
        manifest.write_text(
            yaml.safe_dump(config, sort_keys=False, default_flow_style=False)
        )
        out.append(f"{manifest.name}: added {', '.join(added)} from {shown}.")
        out.append(
            f"  Its comments are not kept; {saved.name} is the file as it was, with them."
        )
    else:
        out.append(f"{manifest.name} already has every entry of {shown}.")
    if kept:
        out.append(
            f"  Kept your value at {', '.join(kept)}; the example has another. Compare them."
        )
    todo = to_fill_in(config, added)
    if todo:
        out.append("Still to fill in, in " + manifest.name + ":")
        out += [f"  {line}" for line in todo]
    out.append(f"What each entry means: {shown}.")
    return out, saved


def backup(manifest: Path) -> Path:
    """Copy manifest to platform.yaml.<time>.bak, numbered if that name is taken."""
    stem = f"{manifest.name}.{time.strftime('%Y%m%d-%H%M%S')}"
    path, n = manifest.with_name(f"{stem}.bak"), 0
    while path.exists():
        n += 1
        path = manifest.with_name(f"{stem}.{n}.bak")
    shutil.copy2(manifest, path)
    return path


def _fetch(source: str, ref: str, into: Path) -> Path:
    """The use case's folder: a plain local folder as it is; a repository, local or
    not, cloned, so only what is committed arrives."""
    folder = Path(source)
    if folder.is_dir() and not ref and not (folder / ".git").exists():
        return folder
    if source.startswith("-") or ref.startswith("-"):
        raise SystemExit(f"not a repository or ref: {source!r} {ref!r}")
    clone = into / "clone"
    steps = [["clone", "--quiet", "--", source, str(clone)]]
    if ref:
        steps.append(["-C", str(clone), "checkout", "--quiet", ref])
    for step in steps:
        argv = ["git", "-c", "advice.detachedHead=false", *step]
        if subprocess.run(argv, check=False).returncode:  # nosec B603 B607
            raise SystemExit(f"git could not fetch {source} {ref}".strip())
    return clone


def _first_errors(exc: ValidationError) -> str:
    return "\n".join(
        ".".join(map(str, e["loc"]))
        + ": " * bool(e["loc"])
        + e["msg"].removeprefix("Value error, ")
        for e in exc.errors()
    )


def _replace_refusal(dest: Path) -> str:
    """Why --replace must not delete dest, or "" when it may: only a copy that an earlier
    `add` made, never a folder this checkout ships or a clone someone works in."""
    if (dest / ".git").exists():
        return "it is a git clone, so update it with git instead"
    tracked = subprocess.run(  # nosec B603 B607 — git with a fixed argv
        ["git", "-C", str(dest.parent.parent), "ls-files", "--", str(dest)],
        capture_output=True,
        text=True,
        check=False,
    )
    if tracked.stdout.strip():
        return "this checkout ships it, so --replace leaves it alone"
    return ""


def cmd_add(a: argparse.Namespace) -> int:
    root = Path(a.use_cases_dir) if a.use_cases_dir else USE_CASES_DIR
    manifest = Path(os.environ.get("PLATFORM_CONFIG") or a.manifest)
    with tempfile.TemporaryDirectory() as tmp:
        src = _fetch(a.source, a.ref, Path(tmp))
        if not (src / "manifest.yaml").is_file():
            return _fail(
                f"{a.source} has no manifest.yaml at its root, so it is not a use case"
            )
        try:
            uc = UseCaseManifest.model_validate(
                yaml.safe_load((src / "manifest.yaml").read_text())
            )
        except ValidationError as exc:
            return _fail(
                f"{a.source}: its manifest.yaml does not load:\n{_first_errors(exc)}"
            )
        dest = root / uc.name
        if dest.exists():
            refusal = _replace_refusal(dest) if a.replace else "remove it first"
            if refusal:
                return _fail(f"use-cases/{uc.name}/ already exists; {refusal}")
            shutil.rmtree(dest)
        shutil.copytree(
            src, dest, symlinks=True, ignore=shutil.ignore_patterns(*NOT_COPIED)
        )
    problems = refresh_links(root)
    if uc.name not in discover_use_cases(root):
        return _fail(f"copied, but discover_use_cases() does not see {uc.name}")
    print(
        f"Added use-cases/{uc.name}/ from {a.source}{' at ' + a.ref if a.ref else ''}."
    )
    print("Linked its skills and listed it in the docs' use-case blocks.")
    for problem in problems:
        print(f"  WARNING: {problem}")
    for line in merge_entries(uc.name, uc.requires, root, manifest)[0]:
        print(line)
    if manifest.exists() and root == USE_CASES_DIR:
        try:
            load_platform_config(manifest)
        except Exception as exc:  # noqa: BLE001 — show the validator's own message
            print(
                f"\n{manifest.name} does not load yet; fix this before a build:\n{exc}"
            )
    entry = (
        f"use-cases/{uc.name}/{uc.docs.entry}" if uc.docs else f"use-cases/{uc.name}/"
    )
    print(f"\nRead {entry}, then:")
    print("  ./scripts/deploy.sh design     # the plan now lists its stacks")
    print("  ./scripts/deploy.sh build      # deploys the platform and the use case")
    print("  ./scripts/deploy.sh verify     # runs its verify.py last")
    if exclude_from_git(uc.name, root, keep=True):
        print(
            f"git ignores use-cases/{uc.name}/ (.git/info/exclude). To commit it to "
            "this repository, delete that line."
        )
    return 0


def _names_of(value, name: str, at: str = "") -> list[str]:
    """Where a parsed platform.yaml names a use case: keys equal to its name, and
    paths into its folder, such as an interceptor extension's."""
    found = []
    if isinstance(value, dict):
        items = [(f"{at}{key}", key, inner) for key, inner in value.items()]
    elif isinstance(value, list):
        items = [(f"{at.removesuffix('.')}[{i}]", None, v) for i, v in enumerate(value)]
    else:
        folder = f"use-cases/{name}"
        if isinstance(value, str) and (
            value == folder or value.startswith(folder + "/")
        ):
            found.append(f"{at.removesuffix('.')} ({value})")
        return found
    for path, key, inner in items:
        if key == name:
            found.append(path)
        found += _names_of(inner, name, path + ".")
    return found


def cmd_enable(a: argparse.Namespace) -> int:
    root = Path(a.use_cases_dir) if a.use_cases_dir else USE_CASES_DIR
    manifest = Path(os.environ.get("PLATFORM_CONFIG") or a.manifest)
    found = discover_use_cases(root)
    if a.name not in found:
        return _fail(f"no use case {a.name!r} in {root}: `usecase list` shows them")
    if not manifest.exists():
        return _fail(f"no {manifest.name} yet: run `deploy.sh design` first")
    lines, saved = merge_entries(a.name, found[a.name].requires, root, manifest)
    for line in lines:
        print(line)
    try:
        load_platform_config(manifest)
    except ValidationError as exc:
        was = f"; {saved.name} is the file as it was" if saved else ""
        return _fail(f"{manifest.name} does not load{was}:\n{_first_errors(exc)}")
    return 0


def _remove_refusal(folder: Path) -> str:
    """Why remove must not delete folder without --force, or "" when it may: work that
    exists nowhere else. A copy that `add` made is ignored by git, so it shows no
    changes; it can be added again."""
    if (folder / ".git").exists():
        return "it is a git clone, which may hold work that is not pushed"
    changed = _git(folder, "status", "--porcelain", "--untracked-files=all", "--", ".")
    if changed.returncode == 0 and changed.stdout.strip():
        return (
            "git shows changes in it that are not committed:\n"
            + changed.stdout.rstrip()
        )
    return ""


def cmd_remove(a: argparse.Namespace) -> int:
    root = Path(a.use_cases_dir) if a.use_cases_dir else USE_CASES_DIR
    manifest = Path(os.environ.get("PLATFORM_CONFIG") or a.manifest)
    # A folder whose manifest does not load is still removable: it is often why.
    if a.name not in discover_use_cases(root) and a.name not in broken_use_cases(root):
        return _fail(f"no use case {a.name!r} under use-cases/")
    named = (
        _names_of(yaml.safe_load(manifest.read_text()) or {}, a.name)
        if manifest.exists()
        else []
    )
    if named:
        return _fail(
            f"{manifest.name} still names {a.name} at {', '.join(named)}. If it is "
            "deployed, destroy its stacks first; then delete those entries and run this "
            "again (docs/USE_CASE_REMOVAL.md)"
        )
    refusal = "" if a.force else _remove_refusal(root / a.name)
    if refusal:
        return _fail(
            f"use-cases/{a.name}/ is not removed: {refusal}\nPass --force to delete it anyway."
        )
    if not a.yes:
        if not sys.stdin.isatty():
            return _fail(
                f"no terminal to confirm on: pass --yes to delete use-cases/{a.name}/"
            )
        if input(f"Delete use-cases/{a.name}/? [y/N]: ").strip().lower() not in (
            "y",
            "yes",
        ):
            return _fail("aborted; nothing was deleted")
    shutil.rmtree(root / a.name)
    note = exclude_from_git(a.name, root, keep=False)
    refresh_links(root)
    print(f"Removed use-cases/{a.name}/, its skill links and its links in the docs.")
    if note:
        print(note)
    return 0


def cmd_run(a: argparse.Namespace) -> int:
    kind, default, discover = (
        ("layer", LAYERS_DIR, discover_layers)
        if a.layer
        else ("use case", USE_CASES_DIR, discover_use_cases)
    )
    root = Path(a.use_cases_dir) if a.use_cases_dir else default
    found = discover(root)
    if a.show_help or not a.name:
        word = "layer run" if a.layer else "usecase run"
        offer = [n for n in found if (root / n / "ops.py").is_file()]
        print(
            f"usage: deploy.sh {word} NAME VERB [ARGS]; NAME --help lists its verbs\n"
            f"{kind}s with commands: {', '.join(offer) or 'none'}",
            file=sys.stdout if a.show_help else sys.stderr,
        )
        return 0 if a.show_help else 2
    if a.name not in found:
        return _fail(f"no {kind} {a.name!r}; available: {', '.join(found) or 'none'}")
    ops = root / a.name / "ops.py"
    if not ops.is_file():
        return _fail(f"{root.name}/{a.name}/ has no ops.py, so it offers no commands")
    manifest = Path(os.environ.get("PLATFORM_CONFIG") or a.manifest)
    config = load_platform_config(manifest) if manifest.exists() else PlatformConfig()
    # Env wins, as in deploy.sh; resolve the region first so the schema
    # default never overrides the profile's.
    os.environ.setdefault("AWS_REGION", resolve_region())
    for key, value in to_env(config).items():
        os.environ.setdefault(key, value)
    if a.layer:
        os.environ["LAYER_CONFIG"] = json.dumps(config.layers.get(a.name) or {})
    else:
        os.environ["USE_CASE_CONFIG"] = json.dumps(config.use_cases.get(a.name) or {})
    venv = REPO / ".venv" / "bin" / "python"
    python = str(venv) if venv.exists() else sys.executable
    os.execv(python, [python, str(ops), *a.args])  # nosec B606 — our own file


def _fail(msg: str) -> int:
    print(f"FAIL: {msg}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="usecase", description=__doc__.split("\n\n")[0])
    p.add_argument(
        "--manifest",
        default=str(REPO / "platform.yaml"),
        help="platform.yaml to edit/read",
    )
    p.add_argument("--use-cases-dir", default="", help=argparse.SUPPRESS)  # tests
    sub = p.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new", help="scaffold a use case and enable it")
    n.add_argument("name")
    n.add_argument("--owner", default=getpass.getuser())
    n.add_argument("--summary", default="")
    n.add_argument(
        "--requires", default="", help="comma-separated core suffixes, default gateway"
    )
    n.add_argument(
        "--template",
        default=str(TEMPLATE),
        help="directory to copy, default use-cases/_template",
    )
    n.add_argument(
        "--with",
        dest="parts",
        action="append",
        default=[],
        metavar="PART",
        help="add an optional part the template offers (its +PART/ folder), e.g. app",
    )
    n.add_argument("--dry-run", action="store_true")
    n.set_defaults(fn=cmd_new)
    ad = sub.add_parser(
        "add", help="copy a use case from a repository or folder and merge its config"
    )
    ad.add_argument("source", help="git URL, or a path to a repository or a folder")
    ad.add_argument("--ref", default="", help="branch, tag or commit to check out")
    ad.add_argument(
        "--replace",
        action="store_true",
        help="replace a copy an earlier add made, e.g. to move to a newer release",
    )
    ad.set_defaults(fn=cmd_add)
    en = sub.add_parser(
        "enable",
        help="add an installed use case's entries, and those of the layers it requires, "
        "to platform.yaml",
    )
    en.add_argument("name")
    en.set_defaults(fn=cmd_enable)
    rm = sub.add_parser(
        "remove", help="delete use-cases/<name>/ and its links; not its deployment"
    )
    rm.add_argument("name")
    rm.add_argument("--yes", action="store_true", help="delete without asking")
    rm.add_argument(
        "--force",
        action="store_true",
        help="delete a git clone, or changes git has not committed, too",
    )
    rm.set_defaults(fn=cmd_remove)
    ls = sub.add_parser(
        "list", help="discovered use cases and whether the manifest enables them"
    )
    ls.set_defaults(fn=cmd_list)
    # No argparse help on `run`: `run NAME --help` belongs to ops.py, which lists its verbs.
    r = sub.add_parser(
        "run",
        help="run an operator command from use-cases/<name>/ops.py",
        add_help=False,
    )
    r.add_argument("-h", "--help", dest="show_help", action="store_true")
    r.add_argument("--layer", action="store_true", help="a layer's ops.py")
    r.add_argument("name", nargs="?")
    r.add_argument("args", nargs=argparse.REMAINDER, help="VERB [ARGS]")
    r.set_defaults(fn=cmd_run)
    try:
        a = p.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if a.cmd == "new" and not a.summary:
        a.summary = f"{a.name} use case"
    try:
        return a.fn(a)
    except SystemExit as e:  # scaffold() raises with a message
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
            return 1
        return int(e.code or 0)
    # A manifest or platform.yaml that does not load: its message, not a traceback.
    except (ValueError, yaml.YAMLError) as e:
        return _fail(str(e))


if __name__ == "__main__":
    sys.exit(main())
