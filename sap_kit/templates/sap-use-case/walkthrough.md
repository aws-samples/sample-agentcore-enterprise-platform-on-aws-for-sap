# {{name}}

> Before you connect to an SAP system, review the
> [SAP API Policy](https://help.sap.com/doc/sap-api-policy/latest/en-US/API_Policy_latest.pdf) and
> your agreements with SAP.

{{summary}}

The [Concepts](../../docs/start/concepts.md) page defines the terms used here.

## Resources

Two stacks on the SAP layer (`layers/sap/`). `<project>-<env>-uc-{{name}}` holds:

- Its SAP access claim, `/<project>/<env>/layers/sap/claims/{{name}}`. The `reader` client
  reads the SAP systems that its `layers.sap.access.{{name}}` row allows, and writes nothing.
  The layer's check refuses any SAP call outside the SAP access claim.
- With Cedar on, one read permit for each system, matched on the scope `uc-{{name}}/read`.

The access row is the operator's upper limit, and the SAP access claim is what the use case
says it will use. Keeping them separate means a use case cannot give itself more SAP access
than the operator allowed.

`<project>-<env>-uc-{{name}}-agent`, deployed after it, is the agent (`agent/`) on AgentCore
Runtime. It reads SAP as the reader client with the SAP layer's read tools on the systems
its claim reads, and writes nothing. Only the reader client may invoke it.

<!-- {{^app}} -->
Add functions or business process agents next to the SAP access claim. They call SAP with
the reader client.
<!-- {{/app}} -->
<!-- {{#app}} -->
With its starter app, `sap_kit.webapp.starter_console` also builds:

- `<project>-<env>-uc-{{name}}-console`, deployed first: a private S3 bucket behind
  CloudFront that serves `frontend/` with a Content-Security-Policy (CSP);
- in the main stack: the group `{{name}}-users` on the platform's user pool (who may use
  the web app), the web app's Cognito client, the web app's API (`api/`) behind the pool's
  authorizer, the chat's backend (the run channel, an AppSync Events API, and
  `POST /runs`, `POST /runs/stop` and the invoker), and the web app's `aws-exports.json`,
  which names the client, the API and the channel.

The API admits only a token issued to the web app's client for a member of
`{{name}}-users`, then reads SAP as the reader client: `GET /systems` and
`GET /services?system=<id>`. So SAP's logs name the reader's service account, and the
group decides who sees what the reader may read.
<!-- {{/app}} -->

## Enable, build, verify

`./scripts/deploy.sh usecase enable {{name}}` adds this use case's entries from
`platform.example.yaml` to `platform.yaml`: `{{name}}: {}` under `use_cases:` and a read-only
`access` row in the SAP layer's block. When `platform.yaml` has no SAP layer yet, it adds the
layer's block first and lists the values left to set. `deploy.sh usecase new` adds only the
`use_cases:` entry. Each system states its `system_role`. Only a `sandbox` system may receive
test data.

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
./scripts/deploy.sh design      # the plan now lists uc-{{name}} and uc-{{name}}-agent
./scripts/deploy.sh build       # deploys the platform, the layer and this use case's stacks
./scripts/deploy.sh usecase run {{name}} ask "Which SAP services can you read?"
./scripts/deploy.sh verify      # runs use-cases/{{name}}/verify.py last
```

`ask` prints the agent's answer and the SAP tools it called. It prints SAP data to your
terminal and stores none of it. With `gateway.web_search: auto` (the `greenfield` preset's),
Cedar `ENFORCE` warns at synth that web search is denied; set `gateway.web_search: off`.

<!-- {{#app}} -->
The build needs Node.js and npm, or Docker as the fallback, to build the web app. Add
yourself to `{{name}}-users` in the platform's user pool, then open the `ConsoleUrl` that the
deploy prints. Without the group, the web app signs you in and the API answers 403. Ask
the agent in the bar at the foot of the page: its answer streams into the assistant
panel, which ⌘J opens and closes.

`verify.py` first checks that the web app serves its `aws-exports.json` with the CSP and that
the API refuses a call without a token. Then it checks the chat: `POST /runs` refuses a call
without a token, and the run channel takes only the web app's sign-ins (the API's and the
namespace's own) and checks every subscribe.
<!-- {{/app}} -->
`verify.py` signs in as the reader. On the first system in its SAP access claim, it proves
four things:

- The agent refuses a call without a token, and answers the reader by calling a SAP read
  tool. That check makes one model call.
- An SAP read returns an answer.
- An SAP write is refused.
- Under Cedar `ENFORCE`, the tool list shows no SAP write tool.

<!-- {{#app}} -->
## The app

`frontend/` is this use case's app, and this use case owns it: change anything. It has the
shared app kit's shell (`@sap-kit/app/shell/`): sign-in against the platform's user pool, a sidebar
with the pages, a header with ⌘K search, and the account menu with the theme and Sign out.
`src/components/AppShell.tsx` puts them together with the chat, `src/brand.ts` names the web app,
and it has one page (`src/pages/HomePage.tsx`). The chat is the shared app kit's
(`@sap-kit/app/chat/`): `useRunChat` runs each question on the agent and follows its run
channel, one turn at a time, and `AskBar` and `AssistantPanel` show it. The stock components and the
design tokens come from the shared app kit, `sap_kit/app-kit/` (`@sap-kit/app/ui/button`, say),
so a fix there reaches every app. The hosting, the sign-in client and the API's plumbing are
`sap_kit/webapp.py`, and the API's admission check is `sap_kit/webapp_api.py`.

- **Add a page.** Add a route and a `NAV` entry in `src/App.tsx`; the sidebar and ⌘K list it.
- **Add a component.** Put a component of this app's own in `src/components/`. A stock
  shadcn component that apps share belongs in the kit: see `sap_kit/app-kit/README.md`.
- **Change the kit.** Edit `sap_kit/app-kit/`, then `npm run kit` (also run before `dev`,
  `build` and `test`) refreshes this app's copy. The app's CSS includes the styles of
  every kit component, used or not.
- **Add an API route.** Add its name to `routes=` in `stack.py` and its branch in
  `api/index.py`, after the `admitted` check.

```bash
cd use-cases/{{name}}/frontend
npm ci
npm test          # vitest, the shared app kit's own tests included
npm run build     # the typecheck and the bundle that the deploy uploads
npm run check:bundle  # after a build: no chunk over 500 kB, and the panel stays lazy
```

The starter app needs brokered identity (Cognito): under `identity.mode: direct` the
synth stops.

<!-- {{/app}} -->
## The agent

`agent/` is this use case's agent, and the use case owns it. `agent.py` holds its prompt, and
`stack.py` its tools (`tools=` in `build`, the SAP layer's reads on the systems the claim
reads). `deploy.sh usecase run {{name}} ask "QUESTION"` (`ops.py`) and `verify.py` call it as
the reader client through `sap_kit/agent_call.py`. The agent believes the delegated-identity
header only from the reader, so whoever holds the reader's secret may name any person to it:
an operator running `ask` or `verify.py`, and the agent itself through its own token-vault
provider while `sap_agent(client=)` is the reader (the default).
<!-- {{#approvals}} -->
With approvals the agent reaches the Gateway as the `writer` client (read and write scopes), so
it cannot call itself through the reader.
<!-- {{/approvals}} -->
<!-- {{#app}} -->
The app's `POST /runs` hands each turn to the invoker, which calls the agent as the
reader client and names the person in the header. The app's API function, the runs
function and the invoker hold the reader's secret too.
<!-- {{/app}} -->

The agent keeps each conversation in the platform's Memory under `uc-{{name}}:` and streams
its answer back.
<!-- {{#app}} -->
It also publishes a copy on the run's channel, which the web app follows.
<!-- {{/app}} -->
`agent/kit/` links into `sap_kit/agent/` and `sap_kit/run_events.py`, and the build copies the
files the links point to, so a fix there reaches this agent at the next deploy. The agent's
stack is `sap_kit/agent_stack.py`'s `sap_agent`.
<!-- {{#app}} -->
The chat's backend is `sap_kit/webapp_runs.py`.
<!-- {{/app}} -->

## Identity

The Cedar permits match on the token's `scope`. This works in brokered mode (Amazon
Cognito). Under `identity.mode: direct`, pass `principals=` to `permits`: a map from each
scope to the app ids (`azp`) that hold it (`principal_condition` in `sap_kit/cedar_policies.py`).

The agent needs brokered identity: under `identity.mode: direct`, `sap_agent` stops the
synth. Delete `agent/`, the `sap_agent` call in `stack.py`, `uc-{{name}}-agent` in
`manifest.yaml` and `memory` from `requires` to run without it. Also delete the agent check in
`verify.py` and the `ask` verb in `ops.py`.
<!-- {{#app}} -->
The app's chat needs the agent.
<!-- {{/app}} -->

<!-- {{^approvals}} -->
## Adding a write

A write is not a one-line change. See `sap_kit/skills/dev-add-sap-use-case/SKILL.md`.

<!-- {{/approvals}} -->
<!-- {{#approvals}} -->
## Approvals

{{name}} writes SAP only through a person's approval. Its agent calls a SAP write tool, the
agent's `ApprovalHook` stores the call as a proposal and pauses the run, the proposal card shows
it, and a person approves it on the card. The run then resumes on the same thread and the paused
call goes through unchanged. For an update or a create, the hook re-reads the row first and
reads it back after; a function import goes through as approved. Its own interceptor check,
`{{module}}_check/`, runs after the SAP layer's and lets a write through only with a live grant
for exactly the approved write, once.

- **Say what it may write.** Fill `{{module}}_check/allowed.py`: each service and entity set,
  its ops (`create`, `update`, `function_import`), its key fields (none for a function import)
  and the fields it may change. Every write is refused while it is empty. `READS` lists the
  services its reads may name.
- **Give it the access.** The access row in `platform.example.yaml` reads and writes `s4`; the
  operator sets the real row. The check's entry under `gateway.interceptor_extensions` goes
  after the SAP layer's.
- **Say who approves.** Only a member of `{{name}}-approvers`, which the stack creates, approves
  or denies a proposal (`approvers_group` in stack.py). Add each approver to it and to
  `{{name}}-users`; a user outside it may start runs and see proposals, but not decide them.
- **Set how many approve.** `approvals_required` under this use case in `platform.yaml` (default
  1). Every approver must choose the same option, and one deny decides at once. The person who
  started the run may not approve unless the use case sets `SELF_APPROVAL`.
- **Stop it.** The sidebar's stop control, or `POST /stop` on the web app's API as a member of
  `{{name}}-users`, refuses every run, approval and write until it is cleared (`DELETE /stop`).
  Any user of the web app may pull it, with a reason; only a member of `{{name}}-admins` (which
  the stack creates; add yourself to it and to `{{name}}-users`) may clear it. The stop is an SSM
  parameter, not a stack resource: the deploy creates it, clear, only when it is missing, and a
  parameter that is missing or cannot be read counts as a stop. Every write to it alarms on the
  platform's ops topic, while a trail logs management events.
- **Decide elsewhere.** A ticketing system is an adapter of your own; `sap_kit/README.md`
  (Approvals) says what it writes and calls.

<!-- {{/approvals}} -->
## Tests

`tests/` holds this use case's tests, which the platform suite collects. The first one
synthesizes the stack from `platform.example.yaml` over one sandbox system, and checks the
agent's tools and its reader-only authorizer. The others check that `verify.py` fails without a
deployment and that `ops.py ask` fails cleanly without one. Add your own beside them.
<!-- {{#approvals}} -->
With approvals the first test lists the check after the SAP layer's, and checks the agent's
write tools and the approvals routes.
<!-- {{/approvals}} -->

## Remove

Destroy the stacks first, while `{{name}}` is still in `platform.yaml`: the agent's, then the
use case's, with `./scripts/deploy.sh destroy --stack <project>-<env>-uc-{{name}}-agent` and
`./scripts/deploy.sh destroy --stack <project>-<env>-uc-{{name}}`. A stack left behind
after the use case leaves `platform.yaml` is never deleted. Then delete `{{name}}` from
`use_cases:` and from `layers.sap.access`, and run `./scripts/deploy.sh build`, so the Gateway
drops its client. In the other order, the destroy cannot see the stack.
<!-- {{#app}} -->

With the web app, destroy `<project>-<env>-uc-{{name}}-console` as well, after the other two.

<!-- {{/app}} -->
[Use case removal](../../docs/USE_CASE_REMOVAL.md) has every step. To remove it from the
repository as well, run `./scripts/deploy.sh usecase remove {{name}}`, which
[Removing a use case from the repository](../../CONTRIBUTING_USE_CASES.md#removing-a-use-case-from-the-repository)
describes.
