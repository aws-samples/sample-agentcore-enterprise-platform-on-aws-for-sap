# Changelog

All notable changes to the Agentic Business Platform Accelerator for SAP on AWS are recorded
here. It stays on 0.x versions while it is a sample in preview.

## [Unreleased]

## [0.3.0] - 2026-12-11

### Upgrade notes

- **`platform.yaml`'s `region` wins over an exported `AWS_REGION`**, which reverses v0.2.1.
  A different exported value, as AWS CloudShell sets, no longer stops `design`, `doctor`, the
  synth and the deploy: `deploy.sh` pins `AWS_REGION`, `AWS_DEFAULT_REGION` and
  `CDK_DEFAULT_REGION` to the file's Region for every call it makes and warns, naming both. A
  `platform.yaml` that names no `region` still takes the exported one, and `design --profile`
  starts the file in it.
- **`deploy.sh` and `doctor` need bash 4.4 or newer.** Bash 4.2 (Amazon Linux 2, RHEL 7) is
  refused up front.
- **`security.vpc.cidr` for a created VPC takes a private `/16` to `/20`**, where it took any
  `/16` to `/22`, and giving it and `security.vpc_cidr` with different values is refused.
- **`claude-3p-on-bedrock` without `trusted_proxies` now trusts the platform's private
  subnets**, where it trusted no proxy.
- **The production and security-focused presets allow Sonnet 4.6 only again, as upstream's.**
  A `platform.yaml` written from them for a use case that runs on Haiku adds
  `us.anthropic.claude-haiku-5-5` to `agents.allowed_models` itself; `sap_kit`'s agent stack
  names the model at synth.
- **`gateway.interceptor_extensions` and the SAP layer need a synthesizer that names its
  CloudFormation execution role**, such as CDK's `DefaultStackSynthesizer`. Synth now fails
  without one. Before, it deployed and every SAP call failed.
- **`deploy.sh usecase remove` asks before it deletes the folder.** Pass `--yes` without a
  terminal. It refuses a git clone, or a folder with uncommitted or untracked changes, unless
  you pass `--force`.
- **A use case scaffolded with `--with approvals` gets its own `<name>-approvers` group**,
  passed as `approvals_routes(approvers_group=)`. Until you add people to it, no one can
  approve that use case's writes. Before, every member of `<name>-users` other than the run's
  starter could.
- **Synth refuses a use case's Gateway target on the shared Gateway role that points at
  another owner's resource**: a knowledge layer base (`knowledgeBaseId`), another owner's tool
  Lambda or another owner's runtime. A use case that builds such a target now fails synth; a
  use case reads a knowledge base by claiming it through `knowledge_layer.access`.

### Added

- **Approvals for a SAP use case**, the `sap-use-case` template's `--with approvals` part (it
  needs `--with console`): the agent's write pauses on a Strands interrupt, the console's
  proposal card shows it, and people approve it on the card (1 to 6 options, `approvals_required`
  approvers, no ticket store). The run resumes on the same thread and the call goes through
  unchanged. The use case's own interceptor check lets a write through only inside its allowlist,
  with a live run grant whose digest is the call's, and never while its emergency stop, an SSM
  parameter, stands. Any console user may pull the stop; clearing it takes the
  `<name>-admins` group, and an alarm tells the ops topic of every write to it. A missing stop
  parameter stands as a stop ([sap_kit](sap_kit/README.md#approvals)). `usecase new` refuses a
  part without the parts it requires, and a part that would replace another part's file.
- **What a use case decides about its approvals**, in `sap_kit`'s approvals: an approvers group
  apart from the users group (`approvals_routes(approvers_group=)`), and run hooks that refuse
  an approval, a denial or a read of a proposal (`on_approve`, `on_deny`, `on_view`) and raise
  the approvals one proposal needs, never lower them (`approvals_required`). An agent may leave
  some writes inside its allowlist unattended (`ApprovalHook(unattended=)`), so the check alone
  decides them. A run grant can spend its one write and keep the run's reads
  (`run_grant.spend_write`). A proposed function import is approved like an update. An approval
  is timed from its first approver, a proposal that names no person is refused, and
  `approvals_api.answer` serves the routes behind a use case's own authorizer. The console kit's
  `ProposalCard` takes a use case's own content and a reason to keep its buttons disabled.
- **Run routes under direct identity**, in `sap_kit`: `run_routes` takes the use case's own
  token authorizer, and with `Delegating(...)` reaches the agent's runtime as a client that only
  the run functions hold, so a holder of the reader's secret can no longer name a person.
  `forward_user_token` sends the person's verified token with each run, and a run resumed after
  a decision acts as the person who decided it. `start`, `grant` and `revoke` run hooks set a
  run's props from the verified claims and mint and drop its run grant. The agent kit's Gateway
  client takes a person's bearer and a per-tool predicate. Synth refuses direct identity without
  a delegating client ([sap_kit](sap_kit/README.md#app-runs-and-the-agent)).
- **A Fiori skin for a console**, in the console kit: each person picks it under **Appearance**
  in the account menu, and the choice stays in the browser.
- **A console's shell**, in the console kit (`sap_kit/app-kit/shell/`): sign-in against
  the platform's user pool with both OIDC stores in `sessionStorage`, a sidebar, a header with
  ⌘K search, and an account menu whose Sign out clears the chat before it leaves. The
  `sap-use-case` template's `--with console` console uses it, so a new console starts with a
  sidebar in place of a header bar. The chat's ask bar and panel take a console's own badge,
  invitation, placeholder, empty state and input note, and `ChatViewProvider` its tool verbs
  and times ([console kit](sap_kit/app-kit/README.md#shell)).
- **A console's chat**, in the console kit (`sap_kit/app-kit/`): `useRunChat` runs each
  question on the use case's agent through `POST /runs` and follows the run's channel, one
  turn at a time; the ask bar and the assistant panel show it. `run/` holds the channel, the
  order by `seq` and the AG-UI reduction. The `sap-use-case` template's `--with console`
  console has the chat, shows it only when the run-events domains are in its config, and its
  vitest suite runs the kit's tests ([console kit](sap_kit/app-kit/README.md#chat)).
- **A console's chat about several subjects at once**, in the console kit: `useRunChat` follows `/runs/<prefix>/*` channels from the start, runs one turn per subject side by side, takes a turn's own prompt, body and subject, stops a subject's run from any tab, and shows a refusal in the API's own words. The run channel's subscribe check also admits a direct-mode (Entra) token ([console kit](sap_kit/app-kit/README.md#chat)).
- Every SAP use case scaffolded from `sap_kit/templates/sap-use-case/`, `hello-sap`
  included, ships a read-only agent and `deploy.sh usecase run <name> ask`; its `verify.py`
  checks the agent answers through a SAP read.
- **The backend of a console's chat**, in `sap_kit`: a use case's own run channel (an
  AppSync Events API whose every subscribe is checked), `POST /runs` and `POST /runs/stop`
  behind the console's authorizer, and an invoker that runs each turn on the agent as the
  use case's reader client. `sap_kit.agent_stack.sap_agent` builds a use case's agent on
  the platform's `RuntimeStack`, and `sap_kit/agent/` holds the agent's side. The
  `sap-use-case` template's `--with console` part adds the chat on top of the template's
  own agent, `<project>-<env>-uc-<name>-agent`, which `verify.py` checks
  ([sap_kit](sap_kit/README.md#app-runs-and-the-agent)).
- **A knowledge layer**, `layers/knowledge/`, which you turn on under `layers.knowledge`. It
  builds one managed Amazon Bedrock knowledge base per base, one data source per connector
  (SharePoint Online through a Microsoft Entra ID app certificate, or Amazon S3), and one
  Gateway target, `kb-<base>`, which exposes only `Retrieve`. Its interceptor check,
  `knowledge_check`, refuses a call from an app that no knowledge claim names, and a call for a
  base outside that app's claim or outside the operator's ceiling in `layers.knowledge.access`. A use case claims bases and adds
  its Cedar permit through `knowledge_layer.access`. The operator commands are
  `deploy.sh layer run knowledge sharepoint-cert|sync`. The certificate bucket and its access
  log bucket are kept when the layer is destroyed, and data sources have deletion protection
  on ([walkthrough](layers/knowledge/walkthrough.md)).
- `sap_kit/terminal_secret.py` reads a credential pair from a terminal only and writes it to
  AWS Secrets Manager. The layers' operator commands use it.
- `deploy.sh usecase enable NAME` adds an installed use case's entries to `platform.yaml`.
  `usecase enable` and `usecase add` now also add the block of each layer the use case requires
  that `platform.yaml` does not enable yet, from that layer's `platform.example.yaml`. The SAP
  layer ships one: its check, Cedar in `ENFORCE` mode and one sandbox system, `s4`. Neither
  command changes a value already in the file.

### Changed

- **A use case's web UI is its app, not its console.** `sap_kit/console.py`,
  `console_api.py` and `console_runs.py` are `sap_kit/webapp.py`, `webapp_api.py` and
  `webapp_runs.py`, the kit is `sap_kit/app-kit/` (`@sap-kit/app`), and the `sap-use-case`
  template's part is `--with app` (`--with console` still works). Deployed names (stack ids,
  SSM parameters, outputs, environment variables) are unchanged.
- `scripts/check-security.sh cdk-nag` with `TEMPLATE_CONFIGS` set judges only those fixtures'
  owners' `.cdk-nag.yaml` entries stale (`check_cdk_nag.py --stale-from`), so a use case's
  own CI no longer fails on another owner's suppressions.
- `deploy.sh usecase run NAME` and `usecase run NAME --help` reach the use case's `ops.py`,
  which lists its verbs; `usecase run` alone names the use cases that have commands. The
  contract for an `ops.py` verb now says `--help` runs nothing, an unknown option is refused
  before any action, and a failure is one `FAIL:` line ([CONTRIBUTING_USE_CASES.md](CONTRIBUTING_USE_CASES.md#operator-commands)).
  `deploy.sh layer run sap` keeps to it: `rewrite --help` no longer takes `--help` as a stack
  to update.
- The SAP layer's check reads SAP access claims through `sap_kit/claims.py`, the claim reader
  it shares with the knowledge layer's check. Both checks link it and `sap_kit/trusted.py`, so
  the knowledge layer works with the SAP layer removed. A malformed SAP access claim is now
  skipped with a warning, so only its own callers are refused. Before, one malformed claim made the check refuse every SAP call.
- `deploy.sh layer run sap secrets` writes the secret through `sap_kit/terminal_secret.py`.
  It behaves as before.
- `doctor` and the deploy's secret gate check each declared secret with `DescribeSecret`
  (exists, not being deleted, has a current value), so they read no runtime value and
  `doctor` runs under `ReadOnlyAccess`. Only the IdP and federated M2M secrets, which
  CloudFormation resolves at deploy, are still checked for an empty value, and an identity
  that may not read them gets a warning.
- Python 3.13 or newer is accepted, as `python3.13` or as a `python3` that is 3.13+. The CDK
  and Lambda runtimes stay on 3.13.
- `agents.allowed_models` takes Bedrock ARNs (application inference profiles, provisioned
  throughput, custom models), granted on the runtime roles as written; `doctor` only warns
  about an ARN it cannot look up. The production docs say production mode needs the account
  in AWS Organizations, for `security.org_id`.
- A use case's KMS grant on a key it does not define may go through `secretsmanager` and
  `ssm` as well (`kms:ViaService`).
- `scripts/check_cdk_nag.py` reports a suppression past its expiration as a warning and
  keeps it; `--fail-on-expired` (`CDK_NAG_FAIL_ON_EXPIRED=1` for
  `scripts/check-security.sh`) fails on it. ASH still drops an expired suppression, so
  its finding fails the ASH scans from that day.
- A SAP system name may be up to 29 characters, the shortest limit among the names built
  from it, where it was 16. Names valid before stay valid.
- `security.egress_unscanned_responses` may name a SAP tool outside production, with a synth
  warning; `deployment.mode: production` refuses it. Before, it failed every synth.
- A use case folder whose `manifest.yaml` does not load no longer breaks every command.
  Discovery skips it with a warning, `usecase list` shows it as `BROKEN` with the reason, and
  config load refuses it only when `platform.yaml` names it.
- The `sap-use-case` template ships `.cdk-nag.yaml` and `.ash.yaml` with the suppressions a
  scaffolded agent stack needs, and `usecase new` copies a template's `.cdk-nag.yaml` as it
  copies its `.ash.yaml`.
- The production cdk-nag and ASH template scans also synthesize `identity.mode: direct`, which
  the production preset uses (`tests/fixtures/contract/production-direct.yaml`).

### Fixed

- `destroy` sweeps only this deployment's stacks and log groups, matched on the `Project` and
  `Environment` tags. Before, destroying environment `dev` also offered `dev-eu`'s and
  `dev-2`'s for deletion.
- `check_docs.py` skips a link into a use case or layer that the catalog lists or git tracks
  but that is not installed, and the structure check reads only committed files for
  unregistered top-level folders, so a local scratch folder no longer fails the suite.

### Security

- Under `forward_user_token`, the kit's invoker starts a new turn only with the named person's
  unexpired token, checked as a resume's is. Before, a principal allowed to invoke the invoker
  could start a run that named any person without a token.
- `GET /proposals/{id}` and a denial ask the run hooks' `may_follow`, as an approval does, so
  a holder of a proposal's id who may not follow its subject can no longer read or deny it. A
  denial needs a token that names a person.
- An approval lands only on the starter that the self-approval check read. A proposal put over
  between the check and the update, naming the approver as its starter, no longer takes the
  approval.
- A function import's HTTP method is part of the approval digest, so an approval for one method
  is not spent by the same call with another. Digests of updates and creates are unchanged.
- A link in the console kit's chat that leaves the console's origin, `//host` and `/\host`
  included, opens in a new tab. Only a same-origin path or an anchor stays in the tab.
- Synth refuses a use case's target on the shared Gateway role whose Lambda ARN, knowledge base
  or runtime belongs to another owner, since the interceptor picks a check by target name and
  that owner's check would never run. The interceptor refuses a target name that matches an
  extension's prefix only in another letter case, and the foreign-prefix guard matches prefixes
  in any case.

### Merged from the upstream platform

Upstream changes up to 2026-12-09.

- `security.client_subnets: true` adds one `/24` "Clients" subnet per AZ to the
  platform VPC for machines people work on inside it (a test desktop, a bastion):
  internet through the NAT gateway and no public IPs, which accounts with VPC Block
  Public Access in ingress mode allow. Runtimes, endpoints and
  `networking/private-subnet-ids` stay on the Private subnets; with the setting off
  the networking stack is unchanged.
- `claude-3p-on-bedrock` accepts clients inside the platform VPC when they sit in
  its Clients subnets or a public subnet, for example a test desktop reached with
  Systems Manager, so the use case can be tried without a VPN. Ranges in the private
  subnets (the gateway's trusted proxies), ranges that contain or straddle the
  VPC, and ranges in its unused space stay refused, each with its own message.
  Use cases also get `public_subnet_cidrs` and `client_subnet_cidrs` in their build
  context.
- `security.vpc_cidr` sets the platform VPC's address range (a private `/16` to
  `/20`; default `10.0.0.0/16`, so nothing changes unless you set it). The
  `networking` stack and `VPC_CIDR` follow it. Choose it before the first deploy:
  changing it later replaces the VPC and everything in it.
- Use cases get `vpc_cidr` and `private_subnet_cidrs` in their build context. The
  `claude-3p-on-bedrock` use case now derives the gateway's `trusted_proxies` from
  the VPC range when the key is left out (an explicit value must lie inside the
  VPC), and refuses `client_cidrs` that overlap the VPC at synth with the fix named.
  Its setup wizard offers another VPC range when your networks overlap. Leaving
  `trusted_proxies` out used to mean no trusted proxies; it now means the
  platform's private subnets.
- `deploy.sh` and `deploy.sh doctor` now require bash 4.4. Bash 4.2 (Amazon
  Linux 2, RHEL 7) passed doctor, then `deploy` stopped with
  `M2M_ROTATION_CONTEXT_ARGS[@]: unbound variable`. Bash before 4.4 treats an
  empty array as unset under `set -u`. `deploy.sh` now refuses such a bash up
  front and names the fix, and doctor fails it with `version 4.4+ is required`.
- A fresh deploy of `claude-3p-on-bedrock` no longer hangs for an hour on the
  gateway image build. PR #165 renamed the build Lambda's entry points to
  `on_event` / `is_complete` and the use case kept the old `handler`, so the
  trigger failed with `Runtime.HandlerNotFound` and CloudFormation waited for its
  custom-resource timeout. The use case now uses the same Provider-based build
  waiter as the runtime stacks.
- `claude-3p-on-bedrock` no longer leaves the Container Insights log group
  `/aws/ecs/containerinsights/<cluster>/performance` behind after destroy. ECS
  creates it itself with no retention. The stack now creates it, or adopts it if
  it already exists, before the service starts. It gets `log_retention_days` and
  is deleted on destroy unless `retain` is true.
- `build` on a fresh account with a use case enabled no longer fails with
  `Unable to fetch parameters [/<project>/<env>/gateway/url]`. Each use-case
  stack now depends on the core stacks its manifest `requires`, so
  `cdk deploy --all` deploys them first. The dependency sets deploy order only
  and adds no cross-stack references.
- The fork's `security.vpc.cidr` for a created VPC now follows `security.vpc_cidr`'s rules (a
  private `/16` to `/20`, was any `/16` to `/22`) and sets it; giving both with different
  values is refused. `security.client_subnets` is refused with an imported `security.vpc.vpc_id`,
  and use cases get only `vpc_cidr` (no subnet ranges) for an imported VPC. The fork keeps its
  `stack_edges` deploy order, which already orders use-case stacks after their `requires`.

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

[0.3.0]: https://github.com/aws-samples/sample-agentcore-enterprise-platform-on-aws-for-sap/releases/tag/v0.3.0
[0.2.1]: https://github.com/aws-samples/sample-agentcore-enterprise-platform-on-aws-for-sap/releases/tag/v0.2.1
[0.2.0]: https://github.com/aws-samples/sample-agentcore-enterprise-platform-on-aws-for-sap/releases/tag/v0.2.0
[0.1.0]: https://github.com/aws-samples/sample-agentcore-enterprise-platform-on-aws-for-sap/releases/tag/v0.1.0
