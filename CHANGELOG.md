# Changelog

All notable changes to the Agentic Business Platform Accelerator for SAP on AWS are recorded
here. It stays on 0.x versions while it is a sample in preview.

## [Unreleased]

## [0.2.0] - 2026-11-30

### Changed

- **SAP exception handling moved to its own repository**,
  [Business Process Agents on AWS for SAP](https://github.com/aws-samples/sample-business-process-agents-on-aws-for-sap). Install it into a checkout with
  `./scripts/deploy.sh usecase add https://github.com/aws-samples/sample-business-process-agents-on-aws-for-sap --ref <tag>`. Its name in `platform.yaml`
  (`business-operations`), its stacks and its SSM parameters are unchanged, so an existing
  deployment updates in place.

### Added

- **The use case catalog** (`use-cases/catalog.yaml`): the use cases that live in their own
  repositories, with the release of each tested against this platform. The docs link to each
  one whether or not it is installed, `start-here` offers them, and loading a `platform.yaml`
  that names one that is not installed prints its install command.
- A production contract fixture for the SAP layer on its own
  (`layers/sap/fixtures/contract/sap-layer-production.yaml`), so the security scans of the
  synthesized templates cover the layer without any use case.
- `manage-workshop-stack.sh` installs the catalogued use cases a workshop's `platform.yaml`
  enables before it deploys or destroys the stack.

### Merged from the upstream platform

Upstream changes up to 2026-11-26, merged into this release.

- **Identity.** `identity.mode` now defaults per IdP when omitted: `direct` for `entra_id`,
  `brokered` for `cognito`, `okta` and `ping`. Okta can be a direct issuer, as an opt-in;
  Ping has no direct mode. An explicit `mode` is always honoured. `presets/production.yaml`
  and `presets/federated.yaml` pin `identity.mode: direct`. Agents accept only the asymmetric
  JWT algorithms RS256, RS384, RS512, ES256 and ES384, and require `exp`.
- **Deployment mode.** `deployment.mode` in `platform.yaml` is authoritative. A differing
  `DEPLOYMENT_MODE` or `-c deployment_mode` stops the synth unless
  `-c allow_mode_override=true` is passed.
- **Region.** The synth Region follows `-c region`, then `platform.yaml` `region`;
  `CDK_DEFAULT_REGION` only fills a missing value.
- **Gateway targets from `platform.yaml`**, including OpenAPI targets that authenticate with
  an AgentCore Identity credential provider (API key or OAuth).
- **Cedar.** Synthesis refuses `security.cedar.mode: ENFORCE` with
  `security.cedar.enabled: false`, an empty `gateway.tools` list, and unknown bare tool names.
  ENFORCE with tools the deployed permit does not cover warns in workshop mode and is refused
  in production. The shipped permit is scoped to the deployment's Gateway.
- **Guardrails.** Every guardrail is published and pinned as a `CfnGuardrailVersion`. Agents
  and the egress interceptor refuse `DRAFT` unless `GUARDRAIL_ALLOW_DRAFT=true` (workshop
  only). The `PROMPT_ATTACK` filter runs at `MEDIUM`, and
  `scripts/check_guardrail_enforcement.py` fails if a benign prompt is blocked.
- **Memory.** Long-term memory namespaces are per actor (`/users/{actorId}/...`), and the
  Strands patterns retrieve only the caller's records. Records under the old shared
  namespaces are no longer read; [Memory module](docs/modules/memory.md) gives the cleanup.
- **Runtime IAM.** HTTP, MCP and AG-UI runtime roles no longer hold
  `GetWorkloadAccessTokenForUserId`. A2A runtime roles hold it only on SDK-created
  `workload-*` identities. Gateway and runtime ARNs use the stack partition.
- **Production hardening.** One NAT gateway per AZ and VPC flow logs, a CMK for the alarm
  topics and log groups, runtime log retention, and a stricter org id check.
- **Agents.** The model call runs off the event loop, error responses hide exception text,
  Code Interpreter sessions are stopped, and the default orchestrator is documented as a
  single agent with no tools.
- **Posture tiers.** `docs/POSTURE_TIERS.md` documents the `dev`, `hardened` and `production`
  posture layers, generated from `POSTURES`.
- **CI.** The full test suite runs on every push, the repository is linted with a pinned
  ruff, GitHub Actions must be pinned by SHA, and ASH scans block on HIGH findings.

#### Upgrade note

- An `entra_id` deployment whose `platform.yaml` omits `identity.mode` was brokered and
  switches to direct on the next build. Loading the config prints a `[WARN]` when this
  happens. To keep it brokered, pin it:

  ```yaml
  identity:
    idp: entra_id
    mode: brokered
  ```

## [0.1.0] - 2026-11-25

Initial release. The Accelerator is ported from the predecessor sample,
[sample-agentic-ai-process-automation-for-sap](https://github.com/aws-samples/sample-agentic-ai-process-automation-for-sap),
and rebuilt on the
[Enterprise Agentic AI Platform Accelerator](https://github.com/aws-samples/sample-agentcore-enterprise-platform).

Built on the platform's version 0.1.0 at commit [`83d1bdc2`](https://github.com/aws-samples/sample-agentcore-enterprise-platform/commit/83d1bdc25a697c9633cdc9de12bd4b571d8aa4f9) (2026-11-24).

### Added

- **The SAP layer** (`layers/sap/`). For each SAP system it deploys an AWS for SAP MCP Server
  and a Gateway target for it, with a choice of sign-in flows: one service account, or the
  signed-in user's own SAP identity (`obo`).
- **The SAP access claim check.** Each use case declares the SAP services and operations it
  calls, and the Gateway refuses any SAP call that no use case has claimed.
- **Use cases as drop-in folders.** A use case is one folder under `use-cases/` that deploys
  while `platform.yaml` lists it. `deploy.sh usecase new` scaffolds one, `usecase add` copies
  one in from a Git URL or a path and merges its configuration, and `usecase remove` deletes
  it again.
- **The SAP exception handling use case** (`use-cases/business-operations/`). A business
  process agent clears SAP exceptions, such as supplier invoices blocked for payment, by
  following written procedures. It posts the fix in SAP when the change is under your limit,
  and asks a person to approve the exact change when it is not.
- **The operator console**, the web app where people work cases, approve changes, and edit,
  rehearse and publish procedures without a redeploy.
- **Packs and procedures.** A pack holds the procedures, tools, checks and limits for one SAP
  process. The `finance_ops` pack ships eight procedures for supplier invoices.
- **The platform's Claude Code and Cowork on Amazon Bedrock use case** (`claude-3p-on-bedrock`),
  as it ships in the platform: Claude Code and Claude Desktop with Cowork, with every request
  served by Amazon Bedrock in your own account and sign-in through Microsoft Entra ID.
- **The hello-sap reference use case**, which reads SAP through the SAP layer as its own
  Gateway client and writes nothing.
- **Skills for coding agents**, starting at `start-here`: deploying, authoring a pack, adding
  an SAP process or a use case, running a case, tuning cost and checking a production
  deployment.
- **Operator commands**, run as `deploy.sh usecase run business-operations <command>`: among
  them `status`, `add-user`, `trigger-mode`, `emergency-stop`, `cost-report` and
  `production-check`.

[0.2.0]: https://github.com/aws-samples/sample-agentcore-enterprise-platform-on-aws-for-sap/releases/tag/v0.2.0
[0.1.0]: https://github.com/aws-samples/sample-agentcore-enterprise-platform-on-aws-for-sap/releases/tag/v0.1.0
