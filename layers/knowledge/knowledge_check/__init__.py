# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Interceptor check: the knowledge layer's claim gate.

The platform's Gateway interceptor runs `check` for the `kb-` targets only
(gateway.interceptor_extensions: `layers/knowledge/knowledge_check`, target_prefixes
[kb-], request_headers: true). `decide.decide` holds the decision; this module reads,
with the interceptor's role:

- `<SSM_PREFIX>/layers/knowledge/check`, the layer's settings.
- `<SSM_PREFIX>/layers/knowledge/claims/<use case>` for each use case the ceiling names.

Each counts only when CloudFormation wrote its latest version (`trusted.py`, through
`claims.py`). Both are kept for TTL_SECONDS; only a successful read is kept. Anything
raised refuses the call.
"""

from __future__ import annotations

import logging
import os
import time

from . import claims as _claims
from . import decide as _decide

logger = logging.getLogger(__name__)
TTL_SECONDS = 60
SETTINGS = "/layers/knowledge/check"
CLAIMS = "/layers/knowledge/claims/"

_ssm = None
_cache: tuple[float, dict, list[dict]] | None = None


def _client():
    global _ssm
    if _ssm is None:
        import boto3

        _ssm = boto3.client("ssm")
    return _ssm


def _read() -> tuple[dict, list[dict]]:
    global _cache
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < TTL_SECONDS:
        return _cache[1], _cache[2]
    settings, claims = _claims.read(
        _client(), os.environ["SSM_PREFIX"], SETTINGS, CLAIMS
    )
    _cache = (now, settings, claims)
    return settings, claims


def check(body: dict, headers: dict | None) -> str | None:
    params = body.get("params") or {}
    try:
        reason = _decide.decide(
            tool=str(params.get("name") or ""),
            arguments=params.get("arguments") or {},
            settings=lambda: _read()[0],
            claims=lambda: _read()[1],
            caller=lambda: _claims.caller_key(headers),
        )
    except Exception:  # fail closed for the kb- targets
        logger.exception("knowledge check failed")
        reason = "the knowledge layer could not read its settings or claims"
    if reason is None:
        return None
    return f"{reason}. This is an authorization decision; retrying will not change it."
