# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The claim reader every layer's interceptor check shares.

Stdlib only, apart from the sibling `trusted.py`. Each check's package links this
file, like `trusted.py`, because the interceptor bundles each check's directory alone.
`read` loads a layer's settings and the claims its ceiling names; `caller_key` names
the calling app from the bearer. Caching and the paths stay in each check.
"""

from __future__ import annotations

import base64
import json
import logging

from .trusted import Untrusted, cloudformation_wrote

logger = logging.getLogger(__name__)


def read(
    ssm, prefix: str, settings_path: str, claims_path: str
) -> tuple[dict, list[dict]]:
    """(settings, claims). Raises when the settings cannot be read or were not written
    by CloudFormation. A claim that is untrusted or malformed claims nothing."""
    settings = json.loads(cloudformation_wrote(ssm, prefix + settings_path))
    claims = []
    for uc in sorted(settings["ceilings"]):
        name = prefix + claims_path + uc
        try:
            claim = json.loads(cloudformation_wrote(ssm, name))
            malformed(claim, uc)
        except ssm.exceptions.ParameterNotFound:
            continue
        except (Untrusted, ValueError, TypeError) as e:
            # Its callers stay unclaimed, so refused; every other use case works on.
            logger.warning("ignoring a claim: %s: %s", name, e)
            continue
        except ssm.exceptions.ClientError as e:
            # The role reads a claim only through the grant claim() creates with
            # it, so a use case that never claimed is denied rather than not found:
            # it claims nothing. Any other failure refuses the call.
            if e.response["Error"]["Code"] != "AccessDeniedException":
                raise
            continue
        claims.append(claim)
    return settings, claims


#: The fields a check matches on, by kind: the SAP layer's `read`, `write` and
#: `governed_by`, the knowledge layer's `bases`, and both layers' `callers`. A check
#: reads no other field.
LISTS = ("callers", "read", "bases")
MAPPINGS = ("write",)
STRINGS = ("governed_by",)


def _strings(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) and x for x in v)


def malformed(claim, uc: str) -> None:
    """Raise ValueError or TypeError unless `claim` is a claim of use case `uc` the checks can match.

    Each list is a list of strings, so `in` is membership, never a substring match on
    a string, and a mapping maps to such lists.
    """
    if not isinstance(claim, dict):
        raise TypeError("not a JSON object")
    # A claim speaks only for the use case whose parameter holds it.
    if claim.get("use_case") != uc:
        raise ValueError("it claims for another use case")
    if not _strings(claim.get("callers")):
        raise ValueError("callers is not a list of strings")
    for key in LISTS:
        if key in claim and not _strings(claim[key]):
            raise ValueError(f"{key} is not a list of strings")
    for key in MAPPINGS:
        v = claim.get(key, {})
        if not isinstance(v, dict) or not all(_strings(x) for x in v.values()):
            raise ValueError(f"{key} does not map to lists of strings")
    for key in STRINGS:
        if not isinstance(claim.get(key), str | None):
            raise TypeError(f"{key} is not a string")


def caller_key(headers: dict | None) -> str:
    """The calling app of the bearer the Gateway's authorizer verified: `client_id`
    (Cognito) or `azp` (Entra, a person's token too)."""
    auth = next(
        (v for k, v in (headers or {}).items() if k.lower() == "authorization"), ""
    )
    token = auth.split(" ", 1)[1] if auth.lower().startswith("bearer ") else auth
    payload = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    key = claims.get("client_id") or claims.get("azp")
    if not key:
        raise ValueError("the bearer names no client_id or azp")
    return str(key)
