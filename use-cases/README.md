# Use cases

A use case is what a customer builds on top of the platform. It is one folder here and one
or more stacks. It reads what the platform publishes in AWS Systems Manager (SSM) Parameter
Store, and its entry under `use_cases` in `platform.yaml` turns it on (a use case that
calls SAP also needs its row under `layers.sap.access`). The platform never imports a use case.
A use case never imports a core stack, except `RuntimeStack`. The contract between them is
`docs/PLATFORM_INTERFACE.md`.

## Building a use case

Every use case has the same shape:

```
use-cases/<name>/
  manifest.yaml     what the platform reads: name, owner, platform_interface, requires, stacks, entry
  stack.py          build(app, ctx, config) — your CDK
  verify.py         REQUIRED: one real invocation; OK/exit 0 or FAIL/exit 1
  ops.py            optional: operator verbs, `deploy.sh usecase run <name> <verb>`
  walkthrough.md    how to enable, build, verify, remove
```

Start one without SAP:

```bash
./scripts/deploy.sh usecase new release-notes --summary "Release notes from Jira transitions"
./scripts/deploy.sh design    # the plan now lists uc-release-notes
./scripts/deploy.sh build
./scripts/deploy.sh verify    # runs use-cases/release-notes/verify.py last
./scripts/deploy.sh usecase list
```

A use case that reads SAP starts from the SAP template instead. It comes with its SAP access
claim and its Cedar permits already written, and `verify` proves that it reads SAP and that an
SAP write is refused:

```bash
./scripts/deploy.sh usecase new <name> --template sap_kit/templates/sap-use-case
```

The [`dev-add-sap-use-case`](../sap_kit/skills/dev-add-sap-use-case/SKILL.md) skill gives the
remaining steps: the access row in `platform.yaml`, the deploy, and what adding a write takes.
[`hello-sap/`](hello-sap/walkthrough.md) is this template, generated and committed. Copy the
patterns you need, such as approvals, run grants or the Business Operations app, from
[SAP exception handling](https://github.com/aws-samples/sample-business-process-agents-on-aws-for-sap).
To add a new process to SAP exception handling itself, install it and follow its
`dev-new-sap-process` skill.

Skills are written instructions for an AI coding assistant such as Claude Code or Kiro. The
assistant asks you before it changes anything. You can also follow each skill by hand.

`hello-platform/` is the reference use case. `_template/` is what `usecase new` copies.
The rules for contributing one are in `CONTRIBUTING_USE_CASES.md`.

## Catalog

Some use cases live in their own repositories. `catalog.yaml` lists each one, with its
repository and the release tested against this platform.
[Installing a sample use case](#installing-a-sample-use-case) gives the command for each one
and the steps after it. A use-case repository links to this page for the other use cases,
so adding one to the catalog is the only change a new use case needs here.

<!-- use-cases:begin catalog -->
| Use case | What it does | Repository |
|---|---|---|
| [SAP exception handling](https://github.com/aws-samples/sample-business-process-agents-on-aws-for-sap/blob/v0.3.0/README.md) | AI agents that clear SAP exceptions, such as supplier invoices blocked for payment, by following your team's written procedures. An agent posts the fix in SAP when the change is under your limit and asks a person to approve it when it is over. Includes the Business Operations app and eight procedures for supplier invoices. For finance and SAP teams that clear these exceptions by hand today. | [Business Process Agents on AWS for SAP](https://github.com/aws-samples/sample-business-process-agents-on-aws-for-sap) |
<!-- use-cases:end -->

The use cases in this checkout that list their pages (`docs:` in `manifest.yaml`):

<!-- use-cases:begin included -->
- [Claude Code and Cowork on Amazon Bedrock](claude-3p-on-bedrock/README.md) (`claude-3p-on-bedrock`): Claude Code and Claude Desktop/Cowork on Amazon Bedrock through Anthropic's Claude apps gateway, with Microsoft Entra ID sign-in and per-team model access, on the platform's private network.
- [hello-sap](hello-sap/walkthrough.md) (`hello-sap`): Reference SAP use case — reads SAP through the SAP layer as its own Gateway client, and writes nothing.
<!-- use-cases:end -->

## Installing a sample use case

Read the sample's README first. It says what the sample needs from SAP and from your identity
provider, and what it costs to run. Then run these steps from the root of your platform
checkout, after the [quick start](../README.md#quick-start) has written `platform.yaml`.

1. Add the sample to your checkout. `usecase add` copies it to `use-cases/<name>/`, adds its
   settings to `platform.yaml` without changing any value you set, and links its skills for AI
   coding assistants. It runs none of the sample's code. The next synth or deploy does, so add
   only samples whose code you trust. Each sample's command, at its tested release:

<!-- use-cases:begin install -->
```bash
# SAP exception handling
./scripts/deploy.sh usecase add https://github.com/aws-samples/sample-business-process-agents-on-aws-for-sap --ref v0.3.0
```
<!-- use-cases:end -->

2. Fill in the sample's settings. `usecase add` prints each value that is still a placeholder,
   such as an email address or a secret to create. The sample's quickstart explains each one.
3. Deploy the sample and check that it works:

   ```bash
   ./scripts/deploy.sh design    # lists the stacks the sample adds
   ./scripts/deploy.sh build     # asks before it creates anything
   ./scripts/deploy.sh verify    # runs the sample's own checks last
   ```

To manage a sample after that:

| Task | Command |
|---|---|
| List the use cases in this checkout | `./scripts/deploy.sh usecase list` |
| Move to a newer release | Read the use case's CHANGELOG upgrade notes first: a release can move a setting out of `platform.yaml`, which `--replace` does not change. Then `./scripts/deploy.sh usecase add <repository> --ref <release> --replace`, and `design`, `build` and `verify` again |
| Turn it off in a deployment | [Use case removal](../docs/USE_CASE_REMOVAL.md): destroy its stacks first, then take it out of `platform.yaml` |
| Delete it from this checkout | `./scripts/deploy.sh usecase remove <name>`, once `platform.yaml` no longer lists it |

The same commands work for any use case in another repository:

```bash
./scripts/deploy.sh usecase add https://example.com/team/invoice-match.git [--ref v1.2.0]
./scripts/deploy.sh usecase remove invoice-match
```

`usecase add` copies the use case to `use-cases/<name>/`, links its skills and pages, and
adds its `platform.example.yaml` entries to `platform.yaml` without changing any value
you set. It refuses a use case written for another version of `docs/PLATFORM_INTERFACE.md`.
git ignores the folders it adds (`.git/info/exclude`). `usecase remove` deletes the folder
and its links after asking (`--yes` skips the question), and refuses while `platform.yaml`
still names the use case, or while the folder is a git clone or holds changes git has not
committed (`--force` deletes it anyway). Neither command changes a
deployment. `CONTRIBUTING_USE_CASES.md` ("Use cases from other repositories") gives the
steps.

To list your own use case in the catalog, see
[Listing a use case in the catalog](../CONTRIBUTING_USE_CASES.md#listing-a-use-case-in-the-catalog).
