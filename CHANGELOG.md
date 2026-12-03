# Changelog

All notable changes to the Agentic Business Platform Accelerator for SAP on AWS are recorded
here. It stays on 0.x versions while it is a sample in preview.

## [Unreleased]

## [0.2.1] - 2026-12-03

### Upgrade notes

- **An exported `AWS_REGION` that differs from `platform.yaml`'s `region` now stops**
  `design`, `doctor`, the synth and the deploy. Before, it silently moved the deployment to
  the exported Region. Unset it, or make the two agree.
- **`vpc.egress: nat_per_az` now builds one NAT gateway per Availability Zone**, as its name
  says. Before, it built fewer, so an existing deployment with that setting gains NAT
  gateways, and their hourly cost, on its next deploy.
- **`doctor` checks an imported VPC** (`vpc.mode: import`): its CIDR must be private (or in
  100.64.0.0/10) and inside the VPC's own ranges, and the VPC must not already have private-DNS
  endpoints for Bedrock Runtime, ECR or CloudWatch Logs, which the platform creates.
- **The SAP layer refuses VPC mode in a federated platform account** at synth, when
  `security.networking` is on, `layers.sap.systems` is set and the platform has no network.

### Added

- **A starter console for a new SAP use case**:
  `usecase new <name> --template sap_kit/templates/sap-use-case --with console`. The hosting
  (private S3 behind CloudFront, the CSP and security headers), sign-in and the API's
  plumbing come from `sap_kit/console.py` and `sap_kit/console_api.py`; the use case owns its
  `frontend/` and `api/`. `--with <part>` adds a template's optional parts.

### Fixed

- `destroy` reports, and with `--yes` deletes, the SSM parameters left under the deployment's
  own `/<project>/<env>/` path, which an operator command wrote outside CloudFormation. A use
  case's trigger mode stayed behind, so a new deployment with the same project and
  environment started in `auto`, not its default `manual`.
- The production and security-focused presets allow `us.anthropic.claude-haiku-5-5` beside
  Sonnet 4.6, still as a pinned list. A use case whose packs run on the Haiku tier, as SAP
  exception handling's do, failed its synth on them. `design`'s static model table knows the
  Claude 5.5 profiles, so it no longer warns that they are unknown.
- **With `security.cloudtrail_alerting` on** (the hardened and production postures), every
  runtime role may use the Memory's key, through AgentCore only. The Memory is encrypted with
  the security stack's key on the caller's identity, and no runtime role could use it, so
  every Memory write failed: the orchestrator ran without memory, and a use case's runs
  hung. The synth guard on use-case key grants accepts `bedrock-agentcore` for the same reason.
- `verify`'s code-interpreter prompt is worded as a request. The old one read as a prompt
  attack to the guardrail every runtime carries when guardrails are required, so `verify`
  failed on those deployments. `check_guardrail_enforcement` now holds it among its benign
  prompts.
- `usecase new` leaves out a template's build output (`build/`, `dist/`, `*.tsbuildinfo`). Building
  a template's console in place made the next scaffold copy it, and fail on a binary file.
- The SAP template's console waits for the sign-in callback to leave the URL before it renders
  its routes, so a root redirect a use case adds cannot override the return to a deep link.
- `design --profile` writes an exported `AWS_REGION` into the new `platform.yaml`, so the
  first design no longer fails on the Region check. `destroy` also offers to delete the
  AgentCore runtimes' own log groups, and the quickstart says `doctor`'s SAP secret check
  passes only after step 4.
- `doctor` lists the inference profiles the Region serves for a model it cannot find, instead
  of guessing a prefix (it suggested `apac.` in Sydney, which serves `au.` and `global.`), and
  fails when the account has fewer free IAM roles than a deployment creates (about 70; the
  quota is account-wide). A deployment that ran out failed 23 minutes in.
- With `agents.allowed_models` set, the runtime role's model grant uses the stack's partition
  and reads `us-gov.` ids as inference profiles. In GovCloud it was an `arn:aws:` grant on a
  foundation model, which matches nothing, so every model call would have been denied.
- A `sap_kit` console in an opt-in Region (eu-south-2, ap-southeast-5 and others) stops at
  synth with the reason. CloudFront's standard logging (legacy) cannot deliver to a bucket
  there, so the deploy failed.
- Every platform runtime gets `AWS_DEFAULT_REGION`. The agent patterns read it and fall back
  to us-east-1, so outside us-east-1 they could call AWS in the wrong Region.
- The X-Ray spans resource policy uses the stack's partition, not `aws`.
- `doctor` checks `jp.`, `au.`, `ca.` and `us-gov.` model ids as inference profiles.
- `deploy.sh deploy` no longer shows the Region, agent pattern and IdP menus when
  `platform.yaml` exists or `--yes` is given. Without a terminal it exited 1 with no message,
  and a Region answer other than 1 to 6 picked us-east-1; the menu now asks again.
- `doctor` names the inference profile to set when the model is another geography's, such as
  `eu.anthropic.claude-sonnet-4-6` for a `us.` model in eu-central-1, and no longer warns
  that the AWS profile's default Region differs from `platform.yaml`'s.
- The SAP layer's `verify` reads the certificate banner from the runtime version's build
  log. It only looked after the version's update, where no session logs it, so it always
  reported the check UNVERIFIED, and would fail in production mode.
- `usecase add` appends the use case's own interceptor check to an existing
  `gateway.interceptor_extensions` list. It kept only the list already there, so a
  `platform.yaml` that followed the quickstart passed `design` and then failed its synth.
- The SAP template's console uses `react-router` 8.5.3, which fixes six advisories against
  8.3.0.
- `sap_kit.functions.code_with_wheels` installs a function's dependencies with
  `--require-hashes`, locally and in Docker, so a requirements file must be hash-locked.
- The synth warns when an SAP access row's `read: "*"` reaches a production system; the SAP
  template and `hello-sap` name the system they read (`read: [s4]`).
- The SAP layer's grant on a custom catalog bucket holds only for a bucket in this account.
- `check_network.py` counts a `::/0` route to an internet gateway as public.
- `usecase new` quotes an `owner` or `summary` that YAML would misread, such as one with
  `: ` in it, and keeps a template file's executable bit.
- GitHub's ASH workflows merge each use case's and layer's own `.ash.yaml`, as the local scan
  does.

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

[0.2.1]: https://github.com/aws-samples/sample-agentcore-enterprise-platform-on-aws-for-sap/releases/tag/v0.2.1
[0.2.0]: https://github.com/aws-samples/sample-agentcore-enterprise-platform-on-aws-for-sap/releases/tag/v0.2.0
[0.1.0]: https://github.com/aws-samples/sample-agentcore-enterprise-platform-on-aws-for-sap/releases/tag/v0.1.0
