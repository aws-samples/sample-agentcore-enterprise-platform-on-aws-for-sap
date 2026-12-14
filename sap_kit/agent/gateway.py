# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""How an agent reaches its tools: the shared Gateway, with a token from its own provider.

The runtime draws the token from its own token-vault provider
(`GATEWAY_CREDENTIAL_PROVIDER_NAME`), which holds the use case's Gateway client, with that
client's scopes (`GATEWAY_SCOPES`, named rather than omitted: with no scope Cognito grants
every scope the client holds). The caller's bearer does not ride along.

The Gateway is shared and lists every use case's tools, so the agent loads only the full
names it was built with (`AGENT_TOOLS`, `sap_kit.agent_stack.sap_agent(tools=)`).

`gateway_client` imports Strands, MCP and the AgentCore SDK when it is called, so this
module imports anywhere and a container without its provider fails on its first run, not
at start.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Mapping


def tool_filters(tools: Iterable[str]) -> dict:
    """Strands `tool_filters` loading only `tools`, matched by their exact full names."""
    return {"allowed": sorted({t for t in tools if t})}


def gateway_client(
    tools: Iterable[str] | Callable[[object], bool],
    headers: Mapping[str, str] | None = None,
    *,
    bearer: str | None = None,
):
    """An MCP client for the Gateway offering `tools`, its token fetched per connection.

    `tools` is the exact full names, or a predicate over each Gateway tool (Strands passes
    it the `MCPAgentTool`) for an agent whose tools are not known until it lists them.
    `headers` ride on every request (a run's id and grant, `sap_kit/run_grant.py`); one named
    Authorization, or empty, is dropped, so the client's own token is the only bearer.
    `bearer`, a person's verified token (`identity.forwarded_user_token`), is sent in place
    of the vault's token, and the vault is not asked.
    """
    from bedrock_agentcore.identity.auth import requires_access_token
    from mcp.client.streamable_http import streamablehttp_client
    from strands.tools.mcp import MCPClient

    @requires_access_token(
        provider_name=os.environ["GATEWAY_CREDENTIAL_PROVIDER_NAME"],
        auth_flow="M2M",
        scopes=os.environ.get("GATEWAY_SCOPES", "").split(),
    )
    def _token(access_token: str) -> str:
        return access_token

    url = os.environ["GATEWAY_URL"]
    extra = {
        k: v for k, v in (headers or {}).items() if v and k.lower() != "authorization"
    }
    return MCPClient(
        # 120 s per response: a hung SAP call ends a turn sooner than the SDK's 300.
        lambda: streamablehttp_client(
            url=url,
            headers={**extra, "Authorization": f"Bearer {bearer or _token()}"},
            sse_read_timeout=120,
        ),
        tool_filters={"allowed": [tools]} if callable(tools) else tool_filters(tools),
    )
