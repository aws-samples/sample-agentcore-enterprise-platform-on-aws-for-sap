# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The knowledge layer: one managed knowledge base and Gateway target per base.

Its own stack, `<prefix>-layer-knowledge`, deployed after the Gateway and before any
use case. Per base: a managed Amazon Bedrock knowledge base, a data source per
connector, and a Gateway connector target `kb-<base>` whose `Retrieve` tool has the
knowledge base fixed, so the model sets only the query. The Gateway reaches it with
its IAM role, granted this stack's knowledge bases only. No Lambda of ours sits on
the call path; the layer's interceptor check refuses a call no use case claimed.

Published under `layers/knowledge/`: `bases`, `check` (the check's settings) and
`cert-bucket`, the bucket an operator uploads Entra app-only certificates to
(`ops.py sharepoint-cert`).
"""

from __future__ import annotations

import copy
import json

import aws_cdk as cdk
from aws_cdk import aws_bedrock as bedrock
from aws_cdk import aws_bedrockagentcore as agentcore
from aws_cdk import aws_iam as iam
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_ssm as ssm
from constructs import Construct
from knowledge_layer import access, names
from knowledge_layer.config import Connector, KnowledgeConfig
from knowledge_layer.config import load as load_config

from infra_utils.use_case_context import UseCaseContext

CONNECTOR_ID = "bedrock-knowledge-bases"
NONCURRENT_CERT_DAYS = 30


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in extra.items():
        out[k] = (
            _merge(out[k], v)
            if isinstance(v, dict) and isinstance(out.get(k), dict)
            else v
        )
    return out


def connector_parameters(
    connector: Connector, *, acl: bool, secret_arn: str | None, bucket: str, key: str
) -> dict:
    """The data source's connectorParameters: what the layer sets, then `parameters`.

    Config validation keeps `parameters` off the paths set here
    (`config.RESERVED`), so the merge only adds or overrides the connector's own options.
    """
    params: dict = {"type": connector.type, "version": "1", "aclEnabled": acl}
    if secret_arn:
        params["connectionConfiguration"] = {"secretArn": secret_arn}
    if connector.type == "SHAREPOINT":
        params["connectionConfiguration"] |= {
            "tenantId": connector.tenant_id,
            "authType": "ENTRA_ID_APP_ONLY",
            "certificateS3Path": {"s3BucketName": bucket, "s3KeyName": key},
        }
        # Subsites widen what every claiming agent reads past the sites the operator
        # listed, so they are off unless `parameters` turns them on.
        params["dataEntityConfiguration"] = {
            "siteUrls": connector.site_urls,
            "crawlSubsites": False,
        }
    return _merge(params, connector.parameters)


class KnowledgeLayerStack(cdk.Stack):
    def __init__(
        self,
        scope: Construct,
        id: str,
        *,
        ctx: UseCaseContext,
        cfg: KnowledgeConfig,
        **kw,
    ):
        super().__init__(scope, id, **kw)
        root = f"{ctx.ssm_prefix}/layers/{names.NAME}"
        bases_out: dict[str, dict] = {}
        bucket = None
        if cfg.bases:
            gateway_id = ctx.ssm_value(self, "gateway/id")
            # The policy CDK attaches is named after this id, and every owner's
            # policy on the shared role must have its own name: "GatewayRole" and
            # "KnowledgeGatewayRole" are already taken by other owners' stacks.
            gateway_role = iam.Role.from_role_arn(
                self,
                "KnowledgeLayerGatewayRole",
                ctx.ssm_value(self, "gateway/role-arn"),
            )
            bucket = self._cert_bucket(ctx.log_retention_days)
            ssm.StringParameter(
                self,
                "Out-cert-bucket",
                parameter_name=f"{root}/cert-bucket",
                string_value=bucket.bucket_name,
            )
        for base, spec in cfg.bases.items():
            assert bucket is not None  # set above whenever there are bases
            role = self._kb_role(base)
            kb = bedrock.CfnKnowledgeBase(
                self,
                f"Kb-{base}",
                name=names.kb_name(ctx.prefix, base),
                description=spec.description,
                role_arn=role.role_arn,
                knowledge_base_configuration={
                    "type": "MANAGED",
                    "managedKnowledgeBaseConfiguration": {
                        "embeddingModelType": "MANAGED"
                    },
                },
            )
            for i, connector in enumerate(spec.connectors):
                secret_arn = None
                if connector.secret_name:
                    secret_arn = self.format_arn(
                        service="secretsmanager",
                        resource="secret",
                        resource_name=connector.secret_name,
                        arn_format=cdk.ArnFormat.COLON_RESOURCE_NAME,
                    )
                    role.add_to_policy(
                        iam.PolicyStatement(
                            actions=["secretsmanager:GetSecretValue"],
                            resources=[f"{secret_arn}-??????"],
                        )
                    )
                if connector.type == "SHAREPOINT":
                    # Its own certificate only: grant_read would add List* and
                    # GetBucket*, letting each role list every base's key names.
                    role.add_to_policy(
                        iam.PolicyStatement(
                            actions=["s3:GetObject"],
                            resources=[bucket.arn_for_objects(names.cert_key(base, i))],
                        )
                    )
                if connector.type == "S3":
                    # The documents it crawls: the bucket, under its inclusion
                    # prefixes when set, and only while the account the data source
                    # names owns it, so a bucket of that name elsewhere is never
                    # read. A cross-account bucket also needs its own policy.
                    params = connector.parameters
                    connection = params["connectionConfiguration"]
                    docs = s3.Bucket.from_bucket_name(
                        self, f"Docs-{base}-{i}", connection["bucketName"]
                    )
                    prefixes = (params.get("filterConfiguration") or {}).get(
                        "inclusionPrefixes"
                    ) or [""]
                    owner = {
                        "StringEquals": {
                            "s3:ResourceAccount": connection.get(
                                "bucketOwnerAccountId", self.account
                            )
                        }
                    }
                    role.add_to_policy(
                        iam.PolicyStatement(
                            actions=["s3:ListBucket"],
                            resources=[docs.bucket_arn],
                            conditions=owner,
                        )
                    )
                    role.add_to_policy(
                        iam.PolicyStatement(
                            actions=["s3:GetObject"],
                            resources=[docs.arn_for_objects(f"{p}*") for p in prefixes],
                            conditions=owner,
                        )
                    )
                parameters = connector_parameters(
                    connector,
                    acl=spec.acl,
                    secret_arn=secret_arn,
                    bucket=bucket.bucket_name,
                    key=names.cert_key(base, i),
                )
                if connector.type == "S3":
                    # The managed S3 connector refuses a data source without it,
                    # though its docs call it conditional; the grant above is
                    # same-account, so default to this account.
                    parameters["connectionConfiguration"].setdefault(
                        "bucketOwnerAccountId", self.account
                    )
                managed: dict = {
                    "connectorParameters": parameters,
                    "deletionProtectionConfiguration": {
                        "deletionProtectionStatus": "ENABLED"
                    },
                }
                if connector.sync == "daily":
                    managed["syncSchedule"] = {"daily": {}}
                bedrock.CfnDataSource(
                    self,
                    f"Source-{base}-{i}",
                    knowledge_base_id=kb.attr_knowledge_base_id,
                    name=f"{base}-{i}-{connector.type.lower()}",
                    data_source_configuration={
                        "type": "MANAGED_KNOWLEDGE_BASE_CONNECTOR",
                        "managedKnowledgeBaseConnectorConfiguration": managed,
                    },
                )
            grant = iam.PolicyStatement(
                actions=["bedrock:GetKnowledgeBase", "bedrock:Retrieve"],
                resources=[kb.attr_knowledge_base_arn],
            )
            gateway_role.add_to_principal_policy(grant)
            target = agentcore.CfnGatewayTarget(
                self,
                f"Target-{base}",
                name=names.target(base),
                description=f"Knowledge layer: {spec.description}"[:200],
                gateway_identifier=gateway_id,
                credential_provider_configurations=[
                    {"credentialProviderType": "GATEWAY_IAM_ROLE"}
                ],
                target_configuration={
                    "mcp": {
                        "connector": {
                            "source": {"connectorId": CONNECTOR_ID},
                            "configurations": [
                                {
                                    "name": "Retrieve",
                                    "description": spec.description,
                                    "parameterValues": {
                                        "knowledgeBaseId": kb.attr_knowledge_base_id
                                    },
                                }
                            ],
                        }
                    }
                },
            )
            # The Gateway validates the knowledge base with its role when the target
            # is created, so the grant must exist first.
            target.node.add_dependency(gateway_role)
            bases_out[base] = {
                "target": names.target(base),
                "tools": [f"{names.target(base)}___{t}" for t in names.TOOLS],
                "acl": spec.acl,
                "knowledge_base_id": kb.attr_knowledge_base_id,
            }
        # Always present, so the stack is never empty.
        ssm.StringParameter(
            self,
            "Out-bases",
            parameter_name=f"{root}/bases",
            string_value=self.to_json_string(bases_out),
        )
        if cfg.bases:
            settings = ssm.StringParameter(
                self,
                "Out-check",
                parameter_name=f"{root}/check",
                description=access.TRUSTED,
                string_value=json.dumps(
                    {
                        "targets": {names.target(b): b for b in cfg.bases},
                        "tools": list(names.TOOLS),
                        "ceilings": {
                            uc: sorted(bs) for uc, bs in sorted(cfg.access.items())
                        },
                    },
                    sort_keys=True,
                ),
            )
            settings.grant_read(access.interceptor_role(self, ctx))

    def _cert_bucket(self, log_retention_days: int) -> s3.Bucket:
        # Who read or wrote a certificate, kept apart from it for the platform's
        # observability.log_retention_days. S3 server access logs cannot be written
        # with a customer managed key, so SSE-S3.
        access_logs = s3.Bucket(
            self,
            "CertAccessLogs",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            removal_policy=cdk.RemovalPolicy.RETAIN,
            lifecycle_rules=[
                s3.LifecycleRule(expiration=cdk.Duration.days(log_retention_days))
            ],
        )
        # ponytail: S3 managed encryption; move to the platform CMK (security/kms-key-arn,
        # with a kms:ViaService s3 grant to each knowledge base role) for production.
        return s3.Bucket(
            self,
            "CertBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            versioned=True,
            # A replaced certificate stays recoverable for a while, not for ever.
            lifecycle_rules=[
                s3.LifecycleRule(
                    noncurrent_version_expiration=cdk.Duration.days(
                        NONCURRENT_CERT_DAYS
                    )
                )
            ],
            removal_policy=cdk.RemovalPolicy.RETAIN,
            server_access_logs_bucket=access_logs,
        )

    def _kb_role(self, base: str) -> iam.Role:
        role = iam.Role(
            self,
            f"KbRole-{base}",
            assumed_by=iam.ServicePrincipal(
                "bedrock.amazonaws.com",
                conditions={
                    "StringEquals": {"aws:SourceAccount": self.account},
                    "ArnLike": {
                        "aws:SourceArn": self.format_arn(
                            service="bedrock",
                            resource="knowledge-base",
                            resource_name="*",
                        )
                    },
                },
            ),
        )
        return role


def build(app, ctx: UseCaseContext, config: dict) -> KnowledgeLayerStack:
    cfg = load_config(config)
    access.require_check(ctx.platform, cfg)
    return KnowledgeLayerStack(
        app, f"{ctx.prefix}-layer-{names.NAME}", ctx=ctx, cfg=cfg, env=ctx.cdk_env
    )
