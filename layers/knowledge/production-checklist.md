<!--
Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: Apache-2.0
-->

# Knowledge layer production checklist

Terms are defined in [Concepts](../../docs/start/concepts.md).

The knowledge layer is sample code. It is a starting point for your own deployment, not a
finished product, and passing this checklist does not change that. **The list is not
exhaustive.** It names the checks this repository knows about. Your documents, your data and
your regulators will add others.

Under the [AWS shared responsibility model](https://aws.amazon.com/compliance/shared-responsibility-model/),
you own your security, compliance and data-protection decisions:

- which documents each use case's agents may read
- where those documents may be stored and processed
- how long certificates and access logs are kept
- which controls your organization requires

This page covers the knowledge layer only. The platform's own checklist, with the evidence a
launch review asks for, is
[docs/PRODUCTION_READINESS_PLAN.md](../../docs/PRODUCTION_READINESS_PLAN.md). Each use case
that claims a base has its own checklist ([Use cases](../../use-cases/README.md)). The risks
behind each item are in the [threat model](threat-model.md).

**Owners.**

- *You*: the team that deploys and runs the platform and the layer.
- *IdP admin*: whoever administers Microsoft Entra ID, where the connector's app is registered.
- *Site owners*: whoever owns the SharePoint sites or the S3 buckets that the connectors read.
- *Security team*: whoever owns your AWS account baseline.

## Automated checks

- [ ] **`deploy.sh verify` passes after every deploy.** Why: it checks that each knowledge base
      is `ACTIVE`, each data source is `AVAILABLE` and its last sync has not failed, each
      `kb-<base>` target is `READY`, and the layer's check refuses a client that no use case
      claims ([Verification](walkthrough.md#verification)). Check: `./scripts/deploy.sh verify`.
      Owner: you.
- [ ] **Cedar is in `ENFORCE`.** Why: under `LOG_ONLY`, or with Cedar off, the layer's check
      alone decides who reads a base. `deployment.mode: production` requires `ENFORCE`, and
      then each claiming use case needs its own permit from `KnowledgeAccess.permits`
      ([threat model](threat-model.md), KB-12). Check: `security.cedar.enabled: true` and
      `security.cedar.mode: ENFORCE`. Owner: you.

## Documents and scope

- [ ] **Each base holds only what every claiming use case may read.** Why: `acl: false` is the
      only mode, so every claiming use case's agent reads every document the base's connectors
      crawl ([threat model](threat-model.md), KB-02). Check: a SharePoint connector's
      `site_urls`, and an S3 connector's `parameters.filterConfiguration.inclusionPrefixes`.
      Leave `crawlSubsites` off unless every claiming use case may read
      the subsites. Use one base per audience.
      Owner: you and the site owners.
- [ ] **You accept `acl: false`.** Why: a base's `acl` cannot change once a connector exists.
      Filtering by each person's own permissions later needs a new base. Check:
      `layers.knowledge.bases.<base>.acl` is `false`, the only accepted value. Owner: you and the security team.
- [ ] **Each ceiling names only the bases its use case needs, and each claim names only that
      use case's apps.** Why: the ceiling caps what a use case may claim, and the layer cannot
      prove at synth that a claim's `callers` are the use case's own apps
      ([threat model](threat-model.md), KB-13). Check: `layers.knowledge.access.<use case>`,
      and the `callers` of each `KnowledgeAccess.claim` in the use case's stack. Owner: you.
- [ ] **Each claiming use case treats retrieved text as untrusted input.** Why: anyone who can
      edit a crawled document can write instructions that an agent reads
      ([threat model](threat-model.md), KB-04). Check: the use case fences tool results in its
      prompts and its own threat model covers it. Owner: each use case's team.

## Identity

- [ ] **The Entra app has only the permissions it needs.** Why: the connector reads whatever
      the app's Microsoft Graph permissions allow. `Sites.Selected` limits the app to the sites
      an administrator grants it, where `Sites.Read.All` reads every site in the tenant. Check:
      the app registration's API permissions, and that the app is granted only the sites in
      `site_urls`. Run `sync` after you narrow the permissions. Owner: IdP admin and the site owners.
- [ ] **You rotate the certificate at an interval your policy sets.** Why: anyone who holds the
      certificate and its password can sign in as the app. Check:
      add a new certificate to the app registration, run
      `./scripts/deploy.sh layer run knowledge sharepoint-cert <base> <index> <bundle>` and
      `sync`, then remove the old certificate from the app registration. The replaced object
      version expires from the bucket after 30 days. Owner: you and the IdP admin.

## Encryption, Region and retention

- [ ] **The Region serves managed knowledge bases and meets your data-residency
      requirements.** Why: a sync copies every crawled document into a managed knowledge base in
      the deployment's Region. A cross-Region inference profile can then send retrieved text to
      a model in another Region of its geography ([threat model](threat-model.md), KB-16).
      Check: the [supported Regions](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-regions.html),
      and `agents.model_id` and `agents.allowed_models`. Owner: you and the security team.
- [ ] **The certificate bucket uses a key your policy allows.** Why: both of the layer's
      buckets use Amazon S3 managed keys, not the platform's key ([threat model](threat-model.md),
      KB-05). Check: `aws s3api get-bucket-encryption --bucket <bucket>`. Fix, for your
      customer managed key (CMK): change `_cert_bucket` in `stack.py`, grant each knowledge base
      role `kms:Decrypt` through Amazon S3, and change the upload's `ServerSideEncryption` in
      `ops.py`. The access log bucket keeps Amazon S3 managed keys,
      because Amazon S3 server access logs cannot be written to a bucket encrypted with a customer managed key.
      If your policy needs that, log the certificate bucket's object reads with AWS CloudTrail
      data events to a trail on your key instead. Owner: you and the security team.
- [ ] **Each connector's secret uses the key your policy allows.** Why: when the secret does not
      exist yet, `sharepoint-cert` creates it on the AWS managed key `aws/secretsmanager`. A secret
      on your key also needs a `kms:Decrypt` grant for the base's knowledge base role. Check:
      `aws secretsmanager describe-secret --secret-id <secret_name>`. No `KmsKeyId` in the
      output means the AWS managed key. Owner: you.
- [ ] **Access logs are kept as long as your policy requires.** Why: they record every read of
      a certificate. `observability.log_retention_days` sets how long the access log bucket
      keeps them. Check: `observability.log_retention_days` meets your retention requirement. Owner: you and the security team.
- [ ] **Someone owns the retained buckets and secrets.** Why: the certificate bucket, its access
      log bucket and each connector's secret are kept when the layer is destroyed
      ([Limits](walkthrough.md#limits)). Check: a named person on your team deletes them once nothing needs
      the certificates or the logs. Owner: you.

## Operations

- [ ] **Deletion protection stays on.** Why: it stops a removed or reordered connector, or a
      destroy, from deleting a data source. Turn it off only for the data source you mean to
      delete ([Limits](walkthrough.md#limits)). Check: each data source's
      `deletionProtectionStatus` is `ENABLED`. Owner: you.
- [ ] **An alert fires when someone writes a claim or setting by hand.** Why: the layer's check
      refuses the claim or setting, but the layer sends no alert, so only the refused calls show it
      ([threat model](threat-model.md), KB-07). Check: an AWS CloudTrail trail that logs
      management events in this Region, and an alert of your own on `ssm:PutParameter` under
      `/<project>/<env>/layers/knowledge/`. Owner: Security team.
