#!/usr/bin/env bash
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
# Workshop Studio bootstrap entry point. Do not rename or move this file.
#
# Workshop Studio's CodeBuild bootstrap template (WorkshopStack.yaml) clones this
# repository and runs `./manage-workshop-stack.sh $EVENT_REQUEST_TYPE` from its
# root, where the argument is the CloudFormation custom-resource RequestType:
# Create, Update or Delete. This file only maps that to the one dispatcher,
# scripts/deploy.sh; it adds no deployment logic of its own. Before either verb it
# adds the catalogued use cases platform.yaml enables (`deploy.sh usecase add`).
#
# The deployment configuration is the event's platform.yaml, read from
# s3://$ASSETS_BUCKET_NAME/${ASSETS_BUCKET_PREFIX}platform.yaml (upload it with
# the workshop's assets). Create and Delete each run in a fresh clone, so both
# must read the same file: a Delete against a different config destroys the
# wrong stack names and leaves the real ones running. Outside Workshop Studio
# (ASSETS_BUCKET_NAME unset), a platform.yaml already in the checkout is used.
#
# The build image (aws/codebuild/amazonlinux2-x86_64-standard:5.0) does not
# default to Python 3.13 or a current Node.js, so they are selected here.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

ensure_runtimes() {
    # The image's pyenv shims answer `command -v` for versions that are not
    # installed, so probe by running the interpreter.
    if ! python3.13 --version >/dev/null 2>&1; then
        command -v pyenv >/dev/null 2>&1 || { echo "ERROR: python3.13 not found and no pyenv to install it" >&2; exit 1; }
        eval "$(pyenv init -)"
        local v
        v="$(pyenv install --list | sed -n 's/^ *\(3\.13\.[0-9]*\)$/\1/p' | tail -1)"
        pyenv install -s "$v"
        pyenv global "$v"
        hash -r
    fi
    echo "==> $(python3.13 --version)"

    local major=0
    major="$(node --version 2>/dev/null | sed -E 's/^v([0-9]+).*/\1/')" || major=0
    if (( ${major:-0} < 22 )); then
        command -v n >/dev/null 2>&1 || npm install -g n
        n 22
        hash -r
    fi
    echo "==> node $(node --version)"
}

fetch_config() {
    if [[ -n "${ASSETS_BUCKET_NAME:-}" ]]; then
        local uri="s3://${ASSETS_BUCKET_NAME}/${ASSETS_BUCKET_PREFIX:-}platform.yaml"
        echo "==> Reading the deployment configuration from $uri"
        aws s3 cp "$uri" platform.yaml
    elif [[ ! -f platform.yaml ]]; then
        echo "ERROR: no platform.yaml: set ASSETS_BUCKET_NAME or put one in $REPO_ROOT" >&2
        exit 1
    fi
}

install_use_cases() {
    # A use case in use-cases/catalog.yaml lives in its own repository, so a fresh
    # clone does not have it. Add each one platform.yaml enables, at the ref the
    # catalog says was tested with this platform. Delete needs this too: config
    # load refuses a platform.yaml that names a use case that is not installed.
    [[ -f use-cases/catalog.yaml ]] || return 0
    [[ -x .venv/bin/python ]] || {
        python3.13 -m venv .venv
        .venv/bin/python -m pip install -q -r requirements.txt
    }
    local missing
    missing="$(.venv/bin/python - <<'PY'
import sys
from pathlib import Path

sys.path[:0] = [".", "scripts"]
from infra_utils.platform_config import USE_CASES_DIR, load_use_case_catalog
from usecase import _enabled

catalog = load_use_case_catalog()
for name in sorted(_enabled(Path("platform.yaml"))):
    if name in catalog and not (USE_CASES_DIR / name / "manifest.yaml").is_file():
        print(catalog[name].repo, catalog[name].ref)
PY
)"
    local repo ref
    while read -r repo ref; do
        [[ -n "$repo" ]] || continue
        echo "==> Adding the use case at $repo ($ref)"
        NON_INTERACTIVE=1 bash scripts/deploy.sh usecase add "$repo" --ref "$ref"
    done <<< "$missing"
}

case "$(echo "${1:-}" | tr '[:upper:]' '[:lower:]')" in
    create|update) verb=deploy ;;
    delete)        verb=destroy ;;
    *) echo "ERROR: invalid request type '${1:-}' (expected Create, Update or Delete)" >&2; exit 1 ;;
esac

fetch_config
ensure_runtimes
install_use_cases
NON_INTERACTIVE=1 bash scripts/deploy.sh "$verb" --yes
