#!/usr/bin/env python3

# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

"""Operator commands for the knowledge layer: `deploy.sh layer run knowledge <verb>`.

    sharepoint-cert <base> <connector#> <p12-file>
                  store the Entra app's clientId and the certificate's password in the
                  secret_name of connector <connector#> (0-based) of base <base>, read
                  from the terminal, never from argv, then upload the certificate
                  bundle to the layer's certificate bucket
    sync <base>   start a sync of every data source of <base> and print each job

`deploy.sh layer run` exports PROJECT_NAME, ENVIRONMENT, AWS_REGION and the
`layers.knowledge` block of platform.yaml as JSON in LAYER_CONFIG. Exit 0 ok,
1 failure, 2 usage.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))
sys.path.insert(0, str(HERE.parents[1]))

from botocore.exceptions import BotoCoreError, ClientError
from knowledge_layer import names
from knowledge_layer.config import KnowledgeConfig, load

from sap_kit.terminal_secret import store


class UsageError(ValueError):
    """The arguments are wrong: exit 2."""


USAGE = "usage: ops.py sharepoint-cert <base> <connector#> <p12-file> | sync <base>"


def cert_spec(cfg: KnowledgeConfig, args: list[str]) -> tuple[str, int, Path, str]:
    """(base, connector index, certificate file, secret name) or ValueError."""
    if len(args) != 3 or not args[1].isdigit():
        raise UsageError(USAGE)
    base, index, path = args[0], int(args[1]), Path(args[2])
    spec = cfg.bases.get(base)
    if spec is None:
        raise ValueError(f"no knowledge base {base!r} in layers.knowledge.bases")
    if index >= len(spec.connectors):
        raise ValueError(f"base {base} has no connector {index}")
    connector = spec.connectors[index]
    if connector.type != "SHAREPOINT":
        raise ValueError(
            f"connector {index} of {base} is {connector.type}, not SHAREPOINT"
        )
    if not path.is_file():
        raise ValueError(f"no file {path}")
    return base, index, path, connector.secret_name


def _param(ssm, name: str) -> str:
    project, env = os.environ["PROJECT_NAME"], os.environ["ENVIRONMENT"]
    return ssm.get_parameter(Name=f"/{project}/{env}/layers/{names.NAME}/{name}")[
        "Parameter"
    ]["Value"]


def sharepoint_cert(cfg: KnowledgeConfig, args: list[str]) -> int:
    import boto3

    base, index, path, secret = cert_spec(cfg, args)
    if not sys.stdin.isatty():
        print(
            "FAIL: sharepoint-cert reads the credentials from a terminal",
            file=sys.stderr,
        )
        return 1
    region = os.environ.get("AWS_REGION")
    bucket = _param(boto3.client("ssm", region_name=region), "cert-bucket")
    # The layer's bucket is in the account deploying it: refuse one of that name
    # anywhere else, so a certificate never lands in a bucket someone else owns.
    owner = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
    key = names.cert_key(base, index)
    # The prompts come first: stopping at them uploads nothing.
    stored = store(secret, "clientId", "certificatePassword", region, "knowledge layer")
    if stored != 0:
        return stored
    boto3.client("s3", region_name=region).put_object(
        Bucket=bucket,
        Key=key,
        Body=path.read_bytes(),
        ServerSideEncryption="AES256",
        ExpectedBucketOwner=owner,
    )
    print(f"OK: uploaded {path.name} to s3://{bucket}/{key}")
    return 0


def sync(cfg: KnowledgeConfig, args: list[str]) -> int:
    import boto3

    if len(args) != 1:
        raise UsageError(USAGE)
    region = os.environ.get("AWS_REGION")
    bases = json.loads(_param(boto3.client("ssm", region_name=region), "bases"))
    if args[0] not in bases:
        raise ValueError(f"base {args[0]!r} is not deployed")
    kb_id = bases[args[0]]["knowledge_base_id"]
    agent = boto3.client("bedrock-agent", region_name=region)
    sources = [
        d
        for page in agent.get_paginator("list_data_sources").paginate(
            knowledgeBaseId=kb_id
        )
        for d in page["dataSourceSummaries"]
    ]
    if not sources:
        print(f"OK: base {args[0]} has no data source to sync")
        return 0
    failed = 0
    for s in sources:
        try:
            job = agent.start_ingestion_job(
                knowledgeBaseId=kb_id, dataSourceId=s["dataSourceId"]
            )["ingestionJob"]
        except ClientError as e:
            print(f"FAIL: {s['name']}: {e.response['Error']['Code']}", file=sys.stderr)
            failed = 1
            continue
        print(f"OK: {s['name']}: sync {job['ingestionJobId']} {job['status']}")
    return failed


VERBS = {"sharepoint-cert": sharepoint_cert, "sync": sync}


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in VERBS:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        cfg = load(json.loads(os.environ.get("LAYER_CONFIG") or "{}"))
        return VERBS[argv[0]](cfg, argv[1:])
    except ValueError as e:
        print(f"FAIL: {e}", file=sys.stderr)
        return 2 if isinstance(e, UsageError) else 1
    except ClientError as e:
        print(f"FAIL: AWS {e.response['Error']['Code']}", file=sys.stderr)
    except BotoCoreError as e:
        print(f"FAIL: AWS {type(e).__name__}", file=sys.stderr)
    except KeyError as e:
        print(f"FAIL: {e.args[0]} is not set or missing", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
