# Knowledge layer threat model

Terms are defined in [Concepts](../../docs/start/concepts.md).

The threat register for `layers/knowledge/`. It covers:

- the managed knowledge bases, data sources and Gateway targets that the layer builds for each base
- the claim protocol
- the layer's interceptor check
- the certificate bucket and the operator commands

It covers what the layer adds, and where the layer meets the platform and the use cases that
require it. The platform's own threats are in [`docs/THREAT_MODEL.md`](../../docs/THREAT_MODEL.md).
A use case's threats are in its own register, which its own pages link
([Use cases](../../use-cases/README.md)).

Paths are relative to the repository root. `L` stands for `layers/knowledge`.

## Evidence

| Evidence | Meaning |
|---|---|
| **Unit** | Checked by a unit or synth test, never run against a deployed stack |
| **Reasoned** | Read in code and reasoned about. Not tested |

Nothing here has been observed on a deployed stack yet.

## Changes the layer introduces

Before the layer, no Gateway target returned enterprise documents. With it enabled:

- Each base adds a `kb-<base>` target. The layer's check refuses a call to it from an app that
  no knowledge claim names, in every Cedar mode. Under `ENFORCE`, a call must also pass a use
  case's permit.
- Each connector copies documents from their source into a managed knowledge base in the
  deployment's Region. A SharePoint connector signs in to Microsoft Entra ID as an app, with a
  certificate that the layer keeps in its own bucket.
- The SAP layer's check and this one share one claim reader, `sap_kit/claims.py` and
  `sap_kit/trusted.py`, linked into `L/knowledge_check/` and the SAP layer's check. A change to either file changes both
  checks. With this reader, the SAP layer's check also skips a malformed SAP access claim with a
  warning, as this check does, instead of refusing every SAP call.

## Assets

| Asset | Where | Why it matters |
|---|---|---|
| Enterprise documents | The managed knowledge bases, synced from each connector's sites | Confidential business records, returned without per-person filtering |
| Entra app certificate | The layer's certificate bucket, under `certs/<base>/` | It signs in to the document source as the app |
| Connector credentials | Secrets Manager, named in `secret_name` | The client id and the certificate's password |
| Claims | `layers/knowledge/claims/<use case>`, one SSM (AWS Systems Manager) parameter per use case | A claim gives its apps read access to named bases |
| The check's settings | `layers/knowledge/check`: targets, tools, the ceiling per use case | The check decides on these |

## Threats

| ID | STRIDE | Threat | Control | Enforced at | Evidence | Residual |
|---|---|---|---|---|---|---|
| KB-01 | E | A client of another use case reads a base | The layer's check refuses any client that no claim names, and any base outside the caller's claim and the operator's ceiling. A claim and the settings count only when CloudFormation wrote them | `L/knowledge_check/decide.py`, `L/knowledge_check/__init__.py` | Unit; `L/verify.py` checks on every deployment that the platform's M2M client is refused | Low. A use case's own target that reaches a base past this check is KB-17 |
| KB-02 | I | Documents without access control lists reach every claiming agent | `acl: false` is the only mode. `site_urls` scopes what a connector crawls, and subsites are off unless `parameters` turns them on. The `access` row caps which use cases may claim a base | `L/lib/knowledge_layer/config.py`, `L/stack.py` (`connector_parameters`) | Unit | Medium, by decision: every claiming use case's agent reads everything the base's sites hold. Use one base per audience |
| KB-03 | S, E | A caller chooses whose permissions apply, or which knowledge base it reads, through a tool argument (`userContext`, `knowledgeBaseId`, a retrieval configuration or filter) | The target fixes the knowledge base and has no `parameterOverrides`, so its schema offers only `retrievalQuery.text`. The check refuses any argument but `retrievalQuery`, a `retrievalQuery` that is not an object holding `text` only, and a `kb-` name with no tool | `L/stack.py`, `L/knowledge_check/decide.py` | Unit | Low |
| KB-04 | T | Prompt injection in document content steers an agent | Retrieved text is untrusted input. A claiming use case fences tool results and treats them as evidence. The layer cannot sanitize content | Each claiming use case | Reasoned | Medium: a person who can edit a crawled document can write instructions an agent reads |
| KB-05 | I | The Entra certificate or its password leaks | The bucket blocks public access, requires TLS, is versioned and writes server access logs to a separate private, TLS-only bucket. Each base's knowledge base role has `s3:GetObject` on its own connectors' certificate keys only, and cannot list the bucket. Noncurrent certificate versions expire after 30 days, and access logs after `observability.log_retention_days`. The password lives in Secrets Manager. `sharepoint-cert` reads it from the terminal, refuses a non-terminal stdin, takes no value as an argument, prompts before it uploads, and uploads with `ExpectedBucketOwner` set to the caller's account | `L/stack.py` (`_cert_bucket`, the per-connector grant), `L/ops.py` | Unit | Low to medium: both buckets use Amazon S3 managed encryption, not the platform's key |
| KB-06 | E | The Gateway role is over-granted | `bedrock:Retrieve` and `bedrock:GetKnowledgeBase` on this stack's knowledge base ARNs only. `AgenticRetrieveStream` is not exposed, because it can be granted only on every resource | `L/stack.py` | Unit | Low. Whether the role needs more is unknown until a live deploy |
| KB-07 | T, E | Someone with `ssm:PutParameter` rewrites a claim or the check's settings | The check reads each parameter's history and trusts only a latest version that CloudFormation's execution role wrote. A claim written by hand allows nothing, and settings written by hand refuse every call | `L/knowledge_check/__init__.py`, `sap_kit/claims.py` and `sap_kit/trusted.py` (both linked into `L/knowledge_check/`) | Unit | Medium: there is no `rewrite` command yet, so a tampered parameter is restored only by redeploying with a changed value. Unlike the SAP layer, the layer has no alert on a parameter written by hand (`alarm_topic: false` in `L/manifest.yaml`), so only the refused calls show it. A deploy made without the execution role is refused too |
| KB-08 | E | A knowledge base role is assumed for another knowledge base | The roles trust `bedrock.amazonaws.com` with `aws:SourceAccount`, and `aws:SourceArn` matching any knowledge base in the account and Region. Attaching a role to a knowledge base needs `iam:PassRole` | `L/stack.py` (`_kb_role`) | Reasoned | Low to medium: the trust is wider than one knowledge base |
| KB-09 | E | Two use cases' claims name one app | The check refuses an app that more than one claim names | `L/knowledge_check/decide.py` | Unit | Low |
| KB-10 | D | The check cannot read its inputs, and every base is lost | It fails closed for the `kb-` targets only. A claim that is malformed (not an object, another use case's, or a list field that is not a list of strings) claims nothing and is logged, so only its own callers are refused. The layer's verify runs before any use case's | `L/knowledge_check/__init__.py`, `tools/egress_interceptor/handler.py` | Unit | Low: an outage, not an exposure |
| KB-11 | D | An operator command ends in a traceback or half-finishes | Commands end in `FAIL:` lines. `sync` reports each data source and continues past one that fails | `L/ops.py` | Unit | Low |
| KB-12 | E | Under Cedar `ENFORCE` a claimed client is denied, or a permit admits another use case's client to a base | Each claiming use case adds its own permit with `KnowledgeAccess.permits`: only its claimed bases' target-prefixed `kb-<base>___Retrieve` tools, for holders of its own `uc-<name>/read` scope (under `identity.mode: direct`, its named app ids), with a deployment-unique name. `permits` refuses a base outside the ceiling, a permit with no scope, which would admit every caller, and a `scope_prefix` other than `uc-<name>`. The layer's check still refuses an unclaimed client, so Cedar is a second gate | `L/lib/knowledge_layer/access.py` (`permits`), `sap_kit/cedar_policies.py` | Unit | Low: a use case that does not call `permits` is denied under `ENFORCE`, which fails closed. Under `LOG_ONLY` Cedar refuses nothing, and the check alone decides |
| KB-13 | S, E | A use case's claim names another use case's app as its caller | `claim` requires `callers` to be a non-empty list of app ids, and the check refuses an app that more than one claim names (KB-09) | `L/lib/knowledge_layer/access.py` (`claim`), `L/knowledge_check/decide.py` | Unit | Medium: the layer cannot prove at synth that an id is the claiming use case's own app. An app that only one claim names, wrongly, gets that claim's bases. Review each claim's `callers` with the use case's stack |
| KB-14 | T, E | A parameter the check trusts is written by another CDK app | The check trusts a version only when CloudFormation's execution role wrote it (KB-07) | `sap_kit/trusted.py` | Unit | Medium: the CDK bootstrap execution role is shared by every CDK app deployed to the account and Region with the same qualifier, so any of their stacks can write a parameter under this deployment's path and be trusted. Keep the account to this platform, or bootstrap it with its own qualifier |
| KB-15 | E | A tool name in another letter case (`KB-policies___Retrieve`) reaches a `kb-` target without the check | The platform interceptor matches extension prefixes in any letter case and refuses a target name that matches one in another case, before any check runs. The synth guard on target names matches prefixes in any case too | `tools/egress_interceptor/handler.py`, `infra_utils/synth_guards.py` (`_foreign_prefix_targets`) | Unit | Low |
| KB-16 | I | Documents are stored or read in a Region that your data-residency policy does not allow | The knowledge bases, their data sources and the certificate bucket are in the deployment's Region, and the layer creates them nowhere else. Managed knowledge bases exist in a subset of Regions | `L/stack.py` | Reasoned | Medium: a sync copies every crawled document out of its source into that Region. A use case's agent may then send retrieved text to a model through a cross-Region inference profile, which can serve the request from another Region (`agents.model_id`). Choose the Region and the model's profile together |
| KB-17 | E | A use case's own Gateway target, named outside `kb-`, uses the shared Gateway role (`GATEWAY_IAM_ROLE`) to call `Retrieve` on a base's knowledge base id, so the interceptor never runs this layer's check on it | The platform's synth guard refuses a shared-role target whose Lambda ARN, or connector parameter ending in `id` or `arn`, is not its owner's own, so a use case's target cannot name a knowledge base id this layer defines | `infra_utils/synth_guards.py` (`_foreign_target_resources`) | Unit (`tests/test_layers.py::test_a_shared_role_target_may_point_only_at_what_its_owner_defines`) | Low: a platform core target (`gateway.tools`) is not checked, nor a connector parameter whose name does not end in `id` or `arn` |
