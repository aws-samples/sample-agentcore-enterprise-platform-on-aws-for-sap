#!/usr/bin/env python3

# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

"""Operator commands for hello-sap: `deploy.sh usecase run hello-sap <verb>`.

    ask QUESTION   ask the agent one question as the reader client, and print its answer
                   and the SAP tools it called. It prints SAP data to this terminal and
                   stores none of it

`deploy.sh usecase run` exports PROJECT_NAME, ENVIRONMENT and AWS_REGION. Exit 0 ok,
1 failure, 2 usage.
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

NAME = "hello-sap"


def _fail(cause: str) -> int:
    print(f"FAIL: {cause}", file=sys.stderr)
    return 1


def ask(args: list[str]) -> int:
    question = " ".join(args).strip()
    if not question:
        print('usage: ops.py ask "QUESTION"', file=sys.stderr)
        return 2
    streamed = []

    def show(text: str) -> None:
        streamed.append(text)
        print(text, end="", flush=True)

    try:
        import boto3

        from infra_utils.platform_config import resolve_region
        from sap_kit.agent_call import AgentError
        from sap_kit.agent_call import ask as call
        from sap_kit.mcp_gateway_proxy import ReaderToken

        project = os.environ.get("PROJECT_NAME", "agentcore-workshop")
        env = os.environ.get("ENVIRONMENT", "dev")
        region = resolve_region()
        ssm = boto3.client("ssm", region_name=region)
        name = f"/{project}/{env}/runtimes/{NAME}/arn"
        try:
            arn = ssm.get_parameter(Name=name)["Parameter"]["Value"]
        except ssm.exceptions.ParameterNotFound:
            return _fail(f"{name} not found; is uc-{NAME}-agent deployed?")
        token = ReaderToken(project, env, NAME, region)
        try:
            answer = call(
                arn,
                region,
                token(),
                question,
                session=f"{NAME}-ask-{uuid.uuid4()}",
                out=show,
            )
        except AgentError as e:
            if streamed:
                print()
            return _fail(f"the agent call failed: {e}")
    except Exception as e:  # noqa: BLE001 - an operator command ends in FAIL:, no traceback
        if streamed:
            print()
        return _fail(f"{type(e).__name__}: {e}")
    print()
    if answer.error:
        return _fail(answer.error)
    if not answer.finished:
        return _fail("the agent's stream ended before its run finished")
    if not answer.text.strip():
        return _fail("the agent finished without an answer")
    print(f"\nTools called: {', '.join(answer.tools) or 'none'}")
    return 0


VERBS = {"ask": ask}


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in VERBS:
        print("usage: ops.py {" + ",".join(VERBS) + "}", file=sys.stderr)
        return 2
    return VERBS[argv[0]](argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
