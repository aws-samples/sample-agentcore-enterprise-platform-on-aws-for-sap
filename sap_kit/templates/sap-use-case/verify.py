#!/usr/bin/env python3

# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

"""Verify {{name}} through the shared Gateway, as its own `reader` client.
# {{#console}}

First its starter console: it serves its `aws-exports.json` with the CSP, naming the
console's app client and API, and the API refuses a call without a token.
# {{/console}}

On the first SAP system its claim (`layers/sap/claims/{{name}}`) reads:

- a SAP read answers: the first page of the system's service catalog. A
  `success: false` answer (a SAP 401, say) is a failure;
- a SAP write is refused, because the claim names none;
- under Cedar ENFORCE, the reader is not offered any SAP write tool.

The reader signs in the way sap_kit/mcp_gateway_proxy.py does (Cognito
client_credentials). Exits 0 with `OK: ...`, 1 with `FAIL: ...`; `deploy.sh verify`
runs it when the use case is enabled in platform.yaml.
"""

import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

NAME = "{{name}}"
WRITE_TOOLS = ("odata_create", "odata_function_import", "odata_update")


def _text(result: dict) -> str:
    body = result.get("result") or {}
    return " ".join(c.get("text", "") for c in body.get("content") or [])


# {{#console}}
def _get(url: str) -> tuple[int, dict[str, str], bytes]:
    import urllib.error
    import urllib.request

    request = urllib.request.Request(url, headers={"Origin": "https://verify.invalid"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # nosec B310  # nosemgrep: dynamic-urllib-use-detected
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def _check_console(param) -> str:
    """The console serves its config under the CSP; the API wants a token."""
    url = param(f"use-cases/{NAME}/console-url")
    api = param(f"use-cases/{NAME}/api-url").rstrip("/")
    status, headers, body = _get(f"{url}/aws-exports.json")
    if status != 200:
        sys.exit(
            f"FAIL: {url}/aws-exports.json answered {status}; was the main stack deployed?"
        )
    config = json.loads(body)
    if config.get("apiUrl", "").rstrip("/") != api or not config.get("client_id"):
        sys.exit(f"FAIL: aws-exports.json names no client or another API: {config}")
    csp = {k.lower(): v for k, v in headers.items()}.get("content-security-policy", "")
    if "script-src 'self'" not in csp:
        sys.exit(f"FAIL: the console is served without its CSP: {csp!r}")
    status, _, _ = _get(f"{api}/systems")
    if status != 401:
        sys.exit(f"FAIL: GET {api}/systems without a token answered {status}, not 401")
    return url


# {{/console}}
def main() -> int:
    # Imported here so a missing dependency is reported as FAIL:, not a traceback.
    import boto3

    from infra_utils.platform_config import resolve_region
    from sap_kit.mcp_gateway_proxy import Gateway, ReaderToken

    project = os.environ.get("PROJECT_NAME", "agentcore-workshop")
    env = os.environ.get("ENVIRONMENT", "dev")
    region = resolve_region()
    ssm = boto3.client("ssm", region_name=region)

    def param(name: str):
        full = f"/{project}/{env}/{name}"
        try:
            return json.loads(ssm.get_parameter(Name=full)["Parameter"]["Value"])
        except ssm.exceptions.ParameterNotFound:
            sys.exit(f"FAIL: {full} not found; are the SAP layer and {NAME} deployed?")

    # {{#console}}
    console = _check_console(
        lambda name: ssm.get_parameter(Name=f"/{project}/{env}/{name}")["Parameter"][
            "Value"
        ]
    )
    # {{/console}}
    claim = param(f"layers/sap/claims/{NAME}")
    if not claim.get("read"):
        sys.exit(f"FAIL: the claim reads no SAP system; see layers.sap.access.{NAME}")
    system = claim["read"][0]
    target = param("layers/sap/systems")[system]["target"]
    enforced = param("layers/sap/check").get("cedar_enforced") is True

    token = ReaderToken(project, env, NAME, region)
    gateway = Gateway(token.gateway_url, token)

    def call(method: str, params: dict | None = None) -> dict:
        message = {"jsonrpc": "2.0", "id": method, "method": method}
        return gateway.send({**message, "params": params or {}}) or {}

    listed = {
        t["name"] for t in call("tools/list").get("result", {}).get("tools") or []
    }
    read = f"{target}___find_sap_services"
    if read not in listed:
        sys.exit(f"FAIL: tools/list for the reader lacks {read}")
    offered = sorted(
        f"{target}___{w}" for w in WRITE_TOOLS if f"{target}___{w}" in listed
    )
    if enforced and offered:
        sys.exit(
            f"FAIL: under Cedar ENFORCE the reader is offered SAP writes: {offered}"
        )

    result = call("tools/call", {"name": read, "arguments": {"top": 1}})
    try:
        answer = json.loads(_text(result))
    except ValueError:
        answer = None
    # The AWS for SAP MCP Server reports SAP's own refusal (a 401, say) as a successful call.
    if (
        "error" in result
        or (result.get("result") or {}).get("isError")
        or (isinstance(answer, dict) and answer.get("success") is False)
        or not _text(result).strip()
    ):
        sys.exit(f"FAIL: {read} did not answer: {json.dumps(result)[:300]}")

    write = {
        "name": f"{target}___odata_update",
        "arguments": {
            "service_name": "API_BUSINESS_PARTNER",
            "entity_set": "A_BusinessPartner",
            "identifier_fields": {"BusinessPartner": "verify-probe"},
            "payload": {},
        },
    }
    result = call("tools/call", write)
    # The layer's check refuses it first; under ENFORCE, Cedar may answer instead.
    if not (
        f"does not claim update on SAP system '{system}'" in _text(result)
        or (enforced and "error" in result)
    ):
        sys.exit(f"FAIL: a SAP write was not refused: {json.dumps(result)[:300]}")

    # {{#console}}
    print(f"OK: {NAME}'s console serves at {console} with its CSP and its API")
    # {{/console}}
    print(
        f"OK: {NAME}'s reader read SAP system {system} through {target}, was refused "
        "odata_update"
        + (", and is offered no SAP write" if enforced else " (Cedar not enforcing)")
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 - no creds, no network, no stack: FAIL
        sys.exit(f"FAIL: {type(e).__name__}: {e}")
