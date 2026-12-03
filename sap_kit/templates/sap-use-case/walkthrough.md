# {{name}}

> Before you connect to an SAP system, review the
> [SAP API Policy](https://help.sap.com/doc/sap-api-policy/latest/en-US/API_Policy_latest.pdf) and
> your agreements with SAP.

{{summary}}

The [Concepts](../../docs/start/concepts.md) page defines the terms used here.

## Resources

One stack, `<project>-<env>-uc-{{name}}`, on the SAP layer (`layers/sap/`):

- Its SAP access claim, `/<project>/<env>/layers/sap/claims/{{name}}`. The `reader` client
  reads the SAP systems that its `layers.sap.access.{{name}}` row allows, and writes nothing.
  The layer's check refuses any SAP call outside the SAP access claim.
- With Cedar on, one read permit for each system, matched on the scope `uc-{{name}}/read`.

The access row is the operator's upper limit, and the SAP access claim is what the use case
says it will use. Keeping them separate means a use case cannot give itself more SAP access
than the operator allowed.

<!-- {{^console}} -->
It builds no function and no business process agent. Add those next to the SAP access claim.
They call SAP with the reader client.
<!-- {{/console}} -->
<!-- {{#console}} -->
With its starter console, `sap_kit.console.starter_console` also builds:

- `<project>-<env>-uc-{{name}}-console`, deployed first: a private S3 bucket behind
  CloudFront that serves `frontend/` with a Content-Security-Policy (CSP);
- in the main stack: the group `{{name}}-users` on the platform's user pool (who may use
  the console), the console's app client, the console's API (`api/`) behind the pool's
  authorizer, and the console's `aws-exports.json`, which names the client and the API.

The API admits only a token issued to the console's client for a member of
`{{name}}-users`, then reads SAP as the reader client: `GET /systems` and
`GET /services?system=<id>`. So SAP's logs name the reader's service account, and the
group decides who sees what the reader may read.
<!-- {{/console}} -->

## Enable, build, verify

`use_cases:` in `platform.yaml` needs `{{name}}: {}`. `deploy.sh usecase new` adds this entry
when it creates the use case. Give the use case a read-only `access` row in the SAP layer's
block of `platform.yaml`. Each system there already states its `system_role`. Only a
`sandbox` system may receive test data. `platform.example.yaml` holds both entries, with
who sets each.

```yaml
layers:
  sap:
    access:
      {{name}}: {read: [s4]}
```

Name each system the use case reads, here the sandbox `s4`. `read: "*"` would take in every
system, a production one or one added later included. The synth warns when `"*"` takes in a
production system.

```bash
./scripts/deploy.sh design      # the plan now lists uc-{{name}}
./scripts/deploy.sh build       # deploys the platform, the layer and this stack
./scripts/deploy.sh verify      # runs use-cases/{{name}}/verify.py last
```

<!-- {{#console}} -->
The build needs Node.js and npm, or Docker as the fallback, to build the console. Add
yourself to `{{name}}-users` in the platform's user pool, then open the `ConsoleUrl` that the
deploy prints. Without the group, the console signs you in and the API answers 403.

`verify.py` first checks that the console serves its `aws-exports.json` with the CSP and that
the API refuses a call without a token.
<!-- {{/console}} -->
`verify.py` signs in as the reader. On the first system in its SAP access claim, it proves
three things:

- An SAP read returns an answer.
- An SAP write is refused.
- Under Cedar `ENFORCE`, the tool list shows no SAP write tool.

<!-- {{#console}} -->
## The console

`frontend/` is a copy of the business-operations console's shell, and this use case owns it:
change anything. It has sign-in against the platform's user pool (`src/lib/auth.ts`,
`src/components/auth/`), a header with the pages (`src/components/AppShell.tsx`), the
design tokens (`src/styles/globals.css`) and one page (`src/pages/HomePage.tsx`).
The hosting, the sign-in client and the API's plumbing are `sap_kit/console.py`, and the
API's admission check is `sap_kit/console_api.py`, so a fix to them reaches this console.

- **Add a page.** Add a route and a `NAV` entry in `src/App.tsx`.
- **Add a component.** `npx shadcn add <component>` in `frontend/` adds a stock shadcn
  component to `src/components/ui/`.
- **Add an API route.** Add its name to `routes=` in `stack.py` and its branch in
  `api/index.py`, after the `admitted` check.

```bash
cd use-cases/{{name}}/frontend
npm ci
npm test          # vitest
npm run build     # the typecheck and the bundle that the deploy uploads
```

The starter console needs brokered identity (Cognito): under `identity.mode: direct` the
synth stops.

<!-- {{/console}} -->
## Identity

The Cedar permits match on the token's `scope`. This works in brokered mode (Amazon
Cognito). Under `identity.mode: direct`, pass `principals=` to `permits`: a map from each
scope to the app ids (`azp`) that hold it (`principal_condition` in `sap_kit/cedar_policies.py`).

## Adding a write

A write is not a one-line change. See `sap_kit/skills/dev-add-sap-use-case/SKILL.md`.

## Tests

`tests/` holds this use case's tests, which the platform suite collects. The first one
synthesizes the stack from `platform.example.yaml` over one sandbox system and checks that
`verify.py` fails without a deployment. Add your own beside it.

## Remove

Destroy the stack first, while `{{name}}` is still in `platform.yaml`:
`./scripts/deploy.sh destroy --stack <project>-<env>-uc-{{name}}`. Then delete `{{name}}` from
`use_cases:` and from `layers.sap.access`, and run `./scripts/deploy.sh build`, so the Gateway
drops its client. In the other order, the destroy cannot see the stack.
[Use case removal](../../docs/USE_CASE_REMOVAL.md) has every step. To remove it from the
repository as well, run `./scripts/deploy.sh usecase remove {{name}}`, which
[Removing a use case from the repository](../../CONTRIBUTING_USE_CASES.md#removing-a-use-case-from-the-repository)
describes.
