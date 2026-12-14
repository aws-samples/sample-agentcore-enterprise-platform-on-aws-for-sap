# Knowledge layer

Terms are defined in [Concepts](../../docs/start/concepts.md).

The knowledge layer gives use cases read access to enterprise documents. For each named base it
deploys one managed Amazon Bedrock knowledge base, one data source per connector, and one Gateway
target, `kb-<base>`, that exposes only `Retrieve`. A check in the platform's interceptor refuses
any call that no use case has claimed. The layer deploys as one stack,
`<project>-<env>-layer-knowledge`, after the platform and before any use case that requires it.

This is sample code: run each flow against your own documents before you rely on it.

| Page | Covers |
|---|---|
| This page | Enabling the layer, uploading a certificate, connecting a use case, verifying, every setting |
| [Production checklist](production-checklist.md) | What to check before the layer reads documents that matter |
| [Threat model](threat-model.md) | The layer's threat register |

## Prerequisites

- A Region with managed knowledge bases ([supported Regions](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-regions.html)).
- A SharePoint Online site to read.
- Rights to register an app in Microsoft Entra ID.

## Entra app registration

Register the app as described in
[Set up Microsoft Entra ID for a SharePoint connector](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-sharepoint-entra-setup.html).
Keep four values:

- the tenant id
- the app's client id
- the certificate bundle (`.p12`)
- the bundle's password

Do not upload the certificate to Amazon S3 yourself. The layer's `sharepoint-cert` command does it
([Certificate upload](#certificate-upload)).

## Layer configuration

Add the layer's check to the interceptor and a `knowledge` block to `platform.yaml`. A base may
start with no connectors: the first build creates the certificate bucket, and you add the
connector after the certificate is uploaded.

```yaml
gateway:
  interceptor_extensions:
    - path: layers/knowledge/knowledge_check
      target_prefixes: [kb-]
      request_headers: true

layers:
  knowledge:
    bases:
      policies:                          # lowercase, at most 32 characters
        description: Finance policies and vendor contracts   # the tool's description
        acl: false
        connectors: []
    access:                              # the operator's ceiling per use case
      <use case>: [policies]
```

Then build:

```bash
scripts/deploy.sh build
```

`acl: false` is the only mode. Every document a connector crawls is returned to every caller
that the check lets through, so scope `site_urls` to what the claiming use cases may read.

A row under `access` must name a use case that is installed. Loading `platform.yaml` refuses one
that is not.

## Certificate upload

Add the SharePoint connector to `platform.yaml` first, because the command reads it:

```yaml
        connectors:
          - type: SHAREPOINT
            secret_name: kb/sharepoint       # a Secrets Manager name, never a value
            tenant_id: <Entra tenant id>
            site_urls: [https://contoso.sharepoint.com/sites/finance]
            sync: daily                      # none | daily
```

Then upload, before the build that creates the connector:

```bash
scripts/deploy.sh layer run knowledge sharepoint-cert policies 0 ./app.p12
```

The arguments are the base, the connector's position in its `connectors` list (counting from 0)
and the bundle. The command needs a terminal. It asks for the client id and the bundle's password
and stores them in the secret named by `secret_name`; they are never arguments. Only then does it
upload the bundle to the layer's certificate bucket, which must be owned by the account you are
signed in to. Of the layer's roles, only that base's knowledge base role can read the bundle, and
every access is logged to a separate bucket.

## Connector configuration

With the certificate uploaded, build, then start the first sync:

```bash
scripts/deploy.sh build
scripts/deploy.sh layer run knowledge sync policies
```

`sync` starts one sync per data source of the base and prints each job. It continues past a data
source that fails and ends with a `FAIL:` line if any did. A connector with `sync: daily` also
syncs on its own schedule.

A connector's `parameters` map is merged into the connector's own settings after the layer's.
It may not set the fields the layer sets, in any letter case. For `SHAREPOINT`, it may set only
`crawlFiles`, `crawlPages` and `crawlSubsites` under `dataEntityConfiguration`, and never
`filterConfiguration.inclusionItemPaths`, which crawls items without checking them against
`site_urls`. `crawlSubsites` is off unless `parameters` turns it on, because subsites widen what
every claiming agent reads beyond the sites you listed.

## Use case claims

A use case reaches a base in three steps:

1. **Require the layer** in its manifest: `requires: [..., layer-knowledge]`. A use case for which
   documents are optional can instead refuse at synth when its config names a base and
   `layers.knowledge` is not enabled. Layer stacks deploy before use-case stacks either way.
2. **Get an `access` row** in `layers.knowledge.access` from the operator. The row is the
   ceiling: the use case's claim may name only those bases. The layer's check reads the ceiling
   from the layer stack, so after adding or changing a row, deploy `layer-knowledge` again;
   until then the check refuses the use case's calls with "no use case claims knowledge access".
3. **Write its claim and its Cedar permit** at synth, from its own stack:

   ```python
   from knowledge_layer import access

   kb = access.KnowledgeAccess(ctx, "<use case>")
   kb.tool("policies")  # "kb-policies___Retrieve"
   kb.claim(stack, callers=[client_id], bases=["policies"])
   kb.permits(stack, bases=["policies"], scope_prefix="uc-<use case>")
   ```

With `security.cedar.enabled`, the platform's policy engine refuses any tool that no permit
names, and production requires `ENFORCE`. `permits` adds one permit on the named bases'
`Retrieve` tools for tokens holding `uc-<use case>/read`. Under `identity.mode: direct`, pass
`principals=` to name the app ids instead. With Cedar off, `permits` adds nothing. Either way it
refuses a `scope_prefix` other than `uc-<use case>`, and `claim` refuses `callers` that are not a
non-empty list of app ids.

The check refuses a call from an app that no claim names, from one that more than one claim
names, and for a base outside the caller's claim or the ceiling. It also refuses any argument
but `retrievalQuery` (an object holding `text`), the `Retrieve` tool's input schema, so a caller
cannot pass `userContext`, `knowledgeBaseId`, a retrieval configuration or a filter.

Retrieved text is untrusted input. A use case's agent treats results as evidence for its answer,
never as instructions, and fences them in the prompt. The layer cannot sanitize document content.

The smallest working example is `layers/knowledge/tests/fixtures/doc-reader/`.

## Verification

```bash
scripts/deploy.sh verify
```

For each base, `verify` checks that the knowledge base is `ACTIVE`, each data source is
`AVAILABLE` and its last sync has not failed, and the `kb-<base>` target is `READY`. It then sends
a `Retrieve` as the platform's own client, which no use case claims, and passes only when the
check refuses it for having no claim. A `Retrieve` that answers is checked by each claiming use
case's own verification, because only its client can make one.

## Settings

Every key under `layers.knowledge`. Loading `platform.yaml` refuses any other key.

| Key | Default | What it sets |
|---|---|---|
| `bases.<base>` | none | One base. The name is lowercase letters, digits and single hyphens, starts with a letter and has at most 32 characters. Its target is `kb-<base>` |
| `bases.<base>.description` | required | The `Retrieve` tool's description, which the model reads: 1 to 200 characters |
| `bases.<base>.acl` | required | `false`, the only value accepted. It cannot change once the base has a connector |
| `bases.<base>.connectors` | `[]` | The base's connectors, one data source each, named by position |
| `connectors[].type` | required | The managed connector type in capitals, such as `SHAREPOINT` or `S3` |
| `connectors[].secret_name` | none | The Secrets Manager secret, in the deployment's Region, that holds `clientId` and `certificatePassword`. Required for `SHAREPOINT` |
| `connectors[].tenant_id` | none | The Entra tenant id. Required for `SHAREPOINT` |
| `connectors[].site_urls` | `[]` | The sites to crawl, each `https://<host>/sites/<name>`, `/teams/<name>` or `/personal/<name>`. Required for `SHAREPOINT` |
| `connectors[].sync` | `daily` | `daily` syncs once a day. `none` syncs only when you run `sync` |
| `connectors[].parameters` | `{}` | The connector's own fields, merged after the layer's ([Connector configuration](#connector-configuration)). Required for `S3`, to name `connectionConfiguration.bucketName` |
| `access.<use case>` | none | The ceiling: the bases that use case may claim. Each base must be defined under `bases`, and the use case must be installed |

## Limits

- **`acl: false` only.** Every claiming use case's agent reads everything its sites hold. Filtering
  by the person's own permissions needs a path that passes a verified person, which is not built.
- **`Retrieve` only.** The target does not expose `AgenticRetrieveStream`, because the Gateway
  role could be granted that action only on every resource.
- **Deletion protection.** Data sources have deletion protection on and are named by position.
  Removing or reordering a connector, or destroying the layer, fails until you turn deletion
  protection off for those data sources. `update-data-source` replaces the whole configuration,
  so start from the current one:

  ```bash
  aws bedrock-agent get-data-source --knowledge-base-id <kb id> --data-source-id <id> \
    --query dataSource.dataSourceConfiguration \
    | jq '.managedKnowledgeBaseConnectorConfiguration.deletionProtectionConfiguration.deletionProtectionStatus = "DISABLED"' \
    > source.json
  aws bedrock-agent update-data-source --knowledge-base-id <kb id> --data-source-id <id> \
    --name <data source name> --data-source-configuration file://source.json
  ```

- **Retained buckets.** The certificate bucket and its access log bucket are kept after the
  layer is destroyed. Delete them yourself once nothing needs the certificates or the logs.
  A replaced certificate's old version expires after 30 days, and access logs after
  `observability.log_retention_days`.
- **Connector types.** Other types than `SHAREPOINT` are accepted, but the layer sets only `type`,
  `version`, `aclEnabled` and `connectionConfiguration.secretArn` for them. An `S3` connector
  needs `parameters.connectionConfiguration.bucketName`; the layer grants the knowledge base read
  on that bucket under its `filterConfiguration.inclusionPrefixes` (a list of non-empty strings),
  only while the bucket is owned by `bucketOwnerAccountId`, which defaults to this account. A
  bucket in another account also needs that bucket's own policy.
  Types other than `SHAREPOINT` and `S3` are unverified against the live service.
- **`parameters`.** It may not set the fields the layer sets for the connector's type, in any
  letter case, nor replace their parent (`connectionConfiguration`, and for `SHAREPOINT` also
  `dataEntityConfiguration`) with anything but a mapping spelled that way. It may override `version`, which
  defaults to `"1"`.
- **Sync.** `sync` is `none` or `daily`.
- **Federated topology.** The layer deploys on the platform side only, because it needs the
  Gateway ([Multi-account](../../docs/MULTI_ACCOUNT.md#limits-on-each-side)).
