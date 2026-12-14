#!/usr/bin/env python3

# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

"""Verify {{name}} through the shared Gateway, as its own `reader` client.
# {{#app}}

First its starter app: it serves its `aws-exports.json` with the CSP, naming the
web app's Cognito client and API, and the API refuses a call without a token. Then its chat:
`POST /runs` refuses a call without a token, and the run channel takes only the web app's
sign-ins and checks every subscribe.
# {{/app}}
# {{#approvals}}

Then its approvals: reading a proposal and setting the emergency stop refuse a call without a
token, and the reader's probe write below is refused by {{name}}'s own check, which lets
through only the write a person approved.
# {{/approvals}}

On the first SAP system its claim (`layers/sap/claims/{{name}}`) reads:

- a SAP read answers: the first page of the system's service catalog. A
  `success: false` answer (a SAP 401, say) is a failure;
# {{^approvals}}
- a SAP write is refused, because the claim names none;
# {{/approvals}}
# {{#approvals}}
- a SAP write without an approved proposal is refused by {{name}}'s check;
# {{/approvals}}
- under Cedar ENFORCE, the reader is not offered any SAP write tool;
- last, the agent refuses a call without a bearer, and answers the reader by calling a SAP
  read tool on that system.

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


QUESTION = "Using your tools, name one service in the SAP service catalog."


def _check_agent(raw, token, region: str, target: str) -> None:
    """The agent refuses a call without a bearer, and answers its reader through a SAP read."""
    import uuid

    from sap_kit.agent_call import AgentError, ask

    arn = raw(f"runtimes/{NAME}/arn")
    session = f"{NAME}-verify-{uuid.uuid4()}"
    try:
        ask(arn, region, None, QUESTION, session=session, timeout=15)
    except AgentError as e:
        if e.status == 0:
            sys.exit(f"FAIL: the agent runtime could not be reached: {e}")
        if e.status not in (401, 403):
            sys.exit(
                f"FAIL: the agent runtime answered a call without a bearer with {e.status}"
            )
    else:
        sys.exit("FAIL: the agent runtime answered a call without a bearer")
    # {{^app}}
    channel = None
    # {{/app}}
    # {{#app}}
    # A channel nobody watches: the agent's publish is exercised all the same.
    channel = f"/runs/{uuid.uuid4()}"
    # {{/app}}
    try:
        answer = ask(arn, region, token(), QUESTION, session=session, channel=channel)
    except AgentError as e:
        cause = "could not be reached" if e.status == 0 else "refused its reader"
        sys.exit(f"FAIL: the agent {cause}: {e}")
    if answer.error or not answer.finished:
        sys.exit(
            f"FAIL: the agent did not finish a run: {answer.error or 'stream ended'}"
        )
    if not answer.text.strip():
        sys.exit("FAIL: the agent finished with an empty answer")
    if not any(t.startswith(f"{target}___") for t in answer.tools):
        sys.exit(
            f"FAIL: the agent answered without a {target}___ tool; it called {answer.tools}"
        )


# {{#app}}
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
    """The app serves its config under the CSP; the API wants a token."""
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
        sys.exit(f"FAIL: the web app is served without its CSP: {csp!r}")
    status, _, _ = _get(f"{api}/systems")
    if status != 401:
        sys.exit(f"FAIL: GET {api}/systems without a token answered {status}, not 401")
    return url


def _post(url: str, body: bytes, headers: dict | None = None, timeout: int = 15):
    import urllib.error
    import urllib.request

    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Origin": "https://verify.invalid",
            "Content-Type": "application/json",
            **(headers or {}),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310  # nosemgrep: dynamic-urllib-use-detected
            return response.status, response.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _check_runs(param, region: str) -> None:
    """POST /runs wants a token; the channel takes only the web app's sign-ins and checks each
    subscribe. Read from the channel's configuration: the standard library opens no
    WebSocket."""
    import boto3

    api = param(f"use-cases/{NAME}/api-url").rstrip("/")
    status, _ = _post(f"{api}/runs", b"{}")
    if status != 401:
        sys.exit(f"FAIL: POST {api}/runs without a token answered {status}, not 401")
    appsync = boto3.client("appsync", region_name=region)
    api_id = param(f"use-cases/{NAME}/run-events-api-id")
    config = appsync.get_api(apiId=api_id)["api"]["eventConfig"]
    for key, want in (
        ("connectionAuthModes", ["AMAZON_COGNITO_USER_POOLS"]),
        ("defaultSubscribeAuthModes", ["AMAZON_COGNITO_USER_POOLS"]),
        ("defaultPublishAuthModes", ["AWS_IAM"]),
    ):
        modes = sorted(m["authType"] for m in config[key])
        if modes != want:
            sys.exit(f"FAIL: the run channel's {key} are {modes}, not {want}")
    namespace = appsync.get_channel_namespace(apiId=api_id, name="runs")
    own = namespace["channelNamespace"]
    for key, want in (
        ("subscribeAuthModes", ["AMAZON_COGNITO_USER_POOLS"]),
        ("publishAuthModes", ["AWS_IAM"]),
    ):
        modes = sorted(m["authType"] for m in own.get(key) or [])
        if modes and modes != want:
            sys.exit(f"FAIL: the runs channel's own {key} are {modes}, not {want}")
    handlers = own.get("handlerConfigs") or {}
    if (handlers.get("onSubscribe") or {}).get("behavior") != "DIRECT":
        sys.exit("FAIL: the run channel admits a subscribe it never checks")


# {{#approvals}}
#: How every refusal of {{name}}'s check ends (sap_kit/approvals_check.py SUFFIX), whatever
#: its reason: outside the allowlist, no live grant, or the emergency stop.
APPROVALS_REFUSAL = "This is an authorization decision; retrying will not change it."


def _check_approvals(param) -> None:
    """Reading a proposal and setting the stop want a token."""
    api = param(f"use-cases/{NAME}/api-url").rstrip("/")
    probe = f"{api}/proposals/proposal-00000000-0000-4000-8000-000000000000"
    status, _, _ = _get(probe)
    if status != 401:
        sys.exit(f"FAIL: GET {probe} without a token answered {status}, not 401")
    status, _ = _post(f"{api}/stop", b"{}")
    if status != 401:
        sys.exit(f"FAIL: POST {api}/stop without a token answered {status}, not 401")


# {{/approvals}}
# {{/app}}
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

    def raw(name: str) -> str:
        full = f"/{project}/{env}/{name}"
        try:
            return ssm.get_parameter(Name=full)["Parameter"]["Value"]
        except ssm.exceptions.ParameterNotFound:
            sys.exit(f"FAIL: {full} not found; is the use case deployed?")

    # {{#app}}
    console = _check_console(raw)
    _check_runs(raw, region)
    # {{#approvals}}
    _check_approvals(raw)
    # {{/approvals}}
    # {{/app}}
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
    # {{^approvals}}
    # The layer's check refuses it first; under ENFORCE, Cedar may answer instead.
    if not (
        f"does not claim update on SAP system '{system}'" in _text(result)
        or (enforced and "error" in result)
    ):
        sys.exit(f"FAIL: a SAP write was not refused: {json.dumps(result)[:300]}")
    # {{/approvals}}
    # {{#approvals}}
    # The layer passes a governed write; {{name}}'s check refuses it, or Cedar under ENFORCE.
    if not (APPROVALS_REFUSAL in _text(result) or (enforced and "error" in result)):
        sys.exit(
            f"FAIL: a SAP write without a grant was not refused: {json.dumps(result)[:300]}"
        )
    # {{/approvals}}

    # {{#app}}
    print(f"OK: {NAME}'s app serves at {console} with its CSP, its API and its channel")
    # {{/app}}
    _check_agent(raw, token, region, target)

    print(
        f"OK: {NAME}'s reader read SAP system {system} through {target}, was refused "
        "odata_update"
        + (", and is offered no SAP write" if enforced else " (Cedar not enforcing)")
    )
    print(
        f"OK: {NAME}'s agent refuses a call without a bearer and answered its reader "
        f"through {target}"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 - no creds, no network, no stack: FAIL
        sys.exit(f"FAIL: {type(e).__name__}: {e}")
