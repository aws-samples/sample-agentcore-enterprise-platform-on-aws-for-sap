# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The knowledge layer's interceptor check, as a pure decision.

`__init__.py` does the reads and hands them in. The platform interceptor runs it for
the `kb-` targets only, before Cedar, for every caller. It refuses:

1. A `kb-` target the layer does not serve, or a tool it does not offer.
2. An argument outside the `Retrieve` input schema the target publishes, which is
   `{"retrievalQuery": {"text": ...}}` only: the knowledge base and every retrieval
   setting are fixed on the target. A `userContext` or `knowledgeBaseId` arriving
   means a caller is trying to choose whose permissions apply, or which base it reads.
3. A caller no claim names, or one that more than one claim names.
4. A base outside the caller's claim, as capped by the operator's ceiling.

Anything the reads raise refuses the call (`__init__.py`).
"""

from __future__ import annotations

from collections.abc import Callable

TARGET_PREFIX = "kb-"
#: The Retrieve tool's input schema with no parameterOverrides on the target.
ARGUMENTS = frozenset({"retrievalQuery"})
QUERY_FIELDS = frozenset({"text"})


def _bad_arguments(arguments) -> str | None:
    if not isinstance(arguments, dict):
        return "the arguments must be an object"
    extra = sorted(set(arguments) - ARGUMENTS)
    if extra:
        return f"arguments {extra} are not accepted: Retrieve takes retrievalQuery only"
    query = arguments.get("retrievalQuery")
    if not isinstance(query, dict) or set(query) - QUERY_FIELDS:
        return "retrievalQuery must be an object holding text only"
    return None


def decide(
    *,
    tool: str,
    arguments: dict,
    settings: Callable[[], dict],
    claims: Callable[[], list[dict]],
    caller: Callable[[], str],
) -> str | None:
    """The refusal reason for this call, or None to let it through."""
    # The target as the platform interceptor derives it to choose this check.
    target, sep, name = tool.partition("___")
    if not target.startswith(TARGET_PREFIX):
        return None
    if not sep or not name:
        return f"{tool} names no tool of a knowledge layer target"
    s = settings()
    base = s["targets"].get(target)
    if base is None:
        return f"{target} is not a knowledge layer target"
    if name not in s["tools"]:
        return f"{tool} is not a tool the knowledge layer offers"
    bad = _bad_arguments(arguments)
    if bad:
        return bad
    key = caller()
    owners = [c for c in claims() if key in c.get("callers", [])]
    if not owners:
        return f"no use case claims knowledge access for client {key}"
    if len(owners) > 1:
        return f"client {key} is claimed by more than one use case"
    (claim,) = owners
    uc = claim["use_case"]
    if base not in claim.get("bases", []) or base not in s["ceilings"].get(uc, []):
        return f"use case {uc} has not claimed knowledge base {base}"
    return None
