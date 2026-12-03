# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""{{name}}'s console API: what the console shows, read from SAP as the reader client.

Every route runs `console_api.admitted` first: the token was issued to this console's
client, for a member of `{{name}}-users`. Then:

- `GET /systems`: the SAP systems this use case's claim reads.
- `GET /services?system=<id>`: the first page of that system's service catalog
  (`find_sap_services`), through the shared Gateway and the SAP layer's check.

`console_api.py` and `mcp_gateway_proxy.py` are links into sap_kit/, so a fix there
reaches this function at the next deploy. Add a route: its name in stack.py's
`routes=` and its branch below.
"""

from __future__ import annotations

import json
import os

import boto3
from console_api import admitted, claims, refused, response
from mcp_gateway_proxy import Gateway, ReaderToken

NAME = os.environ["USE_CASE"]
BASE = f"/{os.environ['PROJECT_NAME']}/{os.environ['ENVIRONMENT']}"
_ssm = boto3.client("ssm")
_gateway: Gateway | None = None


def _param(name: str) -> dict:
    return json.loads(_ssm.get_parameter(Name=f"{BASE}/{name}")["Parameter"]["Value"])


def _call(method: str, params: dict) -> dict:
    global _gateway
    if _gateway is None:
        token = ReaderToken(
            os.environ["PROJECT_NAME"], os.environ["ENVIRONMENT"], NAME, None
        )
        _gateway = Gateway(token.gateway_url, token)
    message = {"jsonrpc": "2.0", "id": method, "method": method, "params": params}
    return _gateway.send(message) or {}


def handler(event, _context):
    if not admitted(claims(event)):
        return refused()

    reads = _param(f"layers/sap/claims/{NAME}").get("read") or []
    if event.get("resource") == "/systems":
        return response(200, {"systems": reads})

    system = (event.get("queryStringParameters") or {}).get("system") or (
        reads[0] if reads else ""
    )
    if system not in reads:
        return response(400, {"error": f"{NAME} does not read SAP system '{system}'"})
    target = _param("layers/sap/systems")[system]["target"]
    result = _call(
        "tools/call",
        {"name": f"{target}___find_sap_services", "arguments": {"top": 20}},
    )
    body = result.get("result") or {}
    text = " ".join(c.get("text", "") for c in body.get("content") or [])
    if "error" in result or body.get("isError"):
        return response(502, {"error": text or json.dumps(result)[:300]})
    try:
        answer = json.loads(text)
    except ValueError:
        answer = text
    return response(200, {"system": system, "answer": answer})
