# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The names the knowledge layer gives AWS resources, checked at synth.

Target and tool names are pure functions of the base name, so a use case computes
them at synth from platform.yaml.
"""

from __future__ import annotations

import re

from sap_kit.names import KB_NAME, checked, tool_name

NAME = "knowledge"
TARGET_PREFIX = "kb-"
#: The connector target's tools this layer exposes. AgenticRetrieveStream is left out:
#: the Gateway role could only be granted it on every resource.
TOOLS = ("Retrieve",)
#: A base name: lowercase, starts with a letter, at most 32 characters, so
#: `kb-<base>___Retrieve` stays well inside Converse's 64-character tool names.
BASE = re.compile(r"[a-z][a-z0-9-]{0,31}")


def target(base: str) -> str:
    """The Gateway target of one base, `kb-<base>`."""
    if not BASE.fullmatch(base) or base.endswith("-") or "--" in base:
        raise ValueError(
            f"knowledge base name {base!r}: lowercase letters, digits and single "
            "hyphens, starting with a letter, at most 32 characters"
        )
    name = f"{TARGET_PREFIX}{base}"
    for tool in TOOLS:
        tool_name(name, tool)
    return name


def kb_name(prefix: str, base: str) -> str:
    """The knowledge base's name, `<prefix>-kb-<base>`."""
    target(base)
    return checked(f"{prefix}-kb-{base}", KB_NAME, 100, "knowledge base name")


def cert_key(base: str, index: int) -> str:
    """Where the certificate of a base's connector sits in the certificate bucket."""
    return f"certs/{base}/{index}.p12"
