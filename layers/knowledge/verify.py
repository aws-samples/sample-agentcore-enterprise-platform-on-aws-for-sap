#!/usr/bin/env python3
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Verify the knowledge layer with real calls, and with no client of its own.

From `layers/knowledge/bases`: each knowledge base is ACTIVE, each data source
AVAILABLE and its last sync not FAILED, each `kb-<base>` target READY, and the
platform's own M2M client, which no use case claims, is refused a Retrieve by the
layer's check. The positive proof, a Retrieve that answers, belongs to each claiming
use case's own verify. Exits 0 with `OK: ...`, 1 with `FAIL: ...`.

Usage: python layers/knowledge/verify.py
"""

import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))


def unhealthy(kb: dict, sources: list[dict], jobs: dict) -> str | None:
    """Why a base is not serving, or None. `jobs` maps a data source id to its newest job."""
    if kb["status"] != "ACTIVE":
        return f"knowledge base {kb['name']} is {kb['status']}, not ACTIVE"
    for s in sources:
        if s["status"] != "AVAILABLE":
            return f"data source {s['name']} is {s['status']}, not AVAILABLE"
        job = jobs.get(s["dataSourceId"])
        if job and job["status"] == "FAILED":
            return f"data source {s['name']}'s last sync FAILED"
    return None


def refused_by_check(text: str) -> bool:
    """True only for the unclaimed-client refusal, not for the check's fail-closed one."""
    return "no use case claims knowledge access for client" in text


def main() -> int:
    # Imported here so a missing dependency is reported as FAIL:, not a traceback.
    import boto3
    import requests
    from utils import get_m2m_token

    from infra_utils.platform_config import resolve_region

    project = os.environ.get("PROJECT_NAME", "agentcore-workshop")
    env = os.environ.get("ENVIRONMENT", "dev")
    region = resolve_region()
    ssm = boto3.client("ssm", region_name=region)

    def param(name: str) -> str:
        return ssm.get_parameter(Name=f"/{project}/{env}/{name}")["Parameter"]["Value"]

    bases = json.loads(param("layers/knowledge/bases"))
    if not bases:
        print("OK: the knowledge layer serves no base yet")
        return 0
    agent = boto3.client("bedrock-agent", region_name=region)
    for base, spec in bases.items():
        kb_id = spec["knowledge_base_id"]
        kb = agent.get_knowledge_base(knowledgeBaseId=kb_id)["knowledgeBase"]
        sources = [
            d
            for page in agent.get_paginator("list_data_sources").paginate(
                knowledgeBaseId=kb_id
            )
            for d in page["dataSourceSummaries"]
        ]
        jobs = {}
        for s in sources:
            page = agent.list_ingestion_jobs(
                knowledgeBaseId=kb_id,
                dataSourceId=s["dataSourceId"],
                sortBy={"attribute": "STARTED_AT", "order": "DESCENDING"},
                maxResults=1,
            )["ingestionJobSummaries"]
            jobs[s["dataSourceId"]] = page[0] if page else None
        reason = unhealthy(kb, sources, jobs)
        if reason:
            print(f"FAIL: {base}: {reason}", file=sys.stderr)
            return 1
    control = boto3.client("bedrock-agentcore-control", region_name=region)
    gateway_id = param("gateway/id")
    status = {
        t["name"]: t["status"]
        for page in control.get_paginator("list_gateway_targets").paginate(
            gatewayIdentifier=gateway_id
        )
        for t in page["items"]
    }
    for base, spec in bases.items():
        if status.get(spec["target"]) != "READY":
            print(
                f"FAIL: target {spec['target']} is {status.get(spec['target'], 'missing')}",
                file=sys.stderr,
            )
            return 1
    first = next(iter(bases.values()))
    resp = requests.post(
        param("gateway/url"),
        json={
            "jsonrpc": "2.0",
            "id": "refuse",
            "method": "tools/call",
            "params": {
                "name": first["tools"][0],
                "arguments": {"retrievalQuery": {"text": "verify"}},
            },
        },
        headers={
            "Authorization": f"Bearer {get_m2m_token(project, env, region)}",
            "Accept": "application/json, text/event-stream",
        },
        timeout=30,
    )
    if not refused_by_check(resp.text):
        print(
            f"FAIL: an unclaimed client's {first['tools'][0]} was not refused for "
            f"having no claim: {resp.text[:300]}",
            file=sys.stderr,
        )
        return 1
    print(f"OK: {len(bases)} knowledge base(s) serving; an unclaimed client is refused")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 - the contract: FAIL:, never a traceback
        sys.exit(f"FAIL: {type(e).__name__}: {e}")
