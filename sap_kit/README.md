<!--
Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: Apache-2.0
-->

# sap_kit

Code that this repository's use cases share. The upstream platform has no `sap_kit/`, so a
merge from upstream never changes it. The rules for what goes here:

- Code that the platform also needs goes upstream instead.
- Code that only one use case needs stays in that use case.

`roots.txt` lists the top-level directories that this repository adds to the upstream platform.
`scripts/check_repository_structure.py` reads it.

`__init__.py` imports nothing. So a single module here can be linked into an AWS Lambda
asset on its own.

## Names and Cedar policies

- `sap_kit/names.py`: the names a use case or layer gives AWS resources. They are checked
  against service limits at synth, when the AWS Cloud Development Kit (CDK) builds the
  templates.
- `sap_kit/cedar_policies.py`: Cedar permits on the shared policy engine, each limited to its
  owner's clients. It also contains `add_policies`, which creates the permits one at a time.

## Building functions and Gateway targets

`sap_kit/functions.py` builds a use case's Lambda functions and the Gateway targets they
serve:

- `uc_function(scope, id, ctx, code, ...)`: a function on Python 3.13 and arm64, with X-Ray
  tracing, the asset excludes, and its own log group at `ctx.log_retention_days`. `code` is
  a source directory or a built `Code`. Add your grants to the function it returns.
- `code_with_wheels(src)`: the modules in `src` plus the packages in its `requirements.txt`,
  as arm64 binary wheels. The file must be a hash lock, every package pinned with its hashes,
  compiled with `uv pip compile requirements.in --generate-hashes --python-platform
  aarch64-manylinux2014 --python-version 3.13 --only-binary :all:`. pip refuses anything else.
- `log_group(scope, id, ctx)`: a log group at the platform's retention, kept on delete in
  production. Use it for a resource that is not one of these functions.
- `gateway_lambda_target(scope, id, name=, fn=, tools=, gateway_id=, gateway_role=)`: the
  target `name` on the shared Gateway, which serves `tools` from `fn`. It allows the Gateway
  role to invoke `fn` only, which is what the shared-role check allows. The synth fails if a
  tool name is over the length limit.

## Web app hosting

`sap_kit/webapp.py` hosts a use case's single-page app (SPA) on private S3 behind
CloudFront. Only the hosting is shared, so a fix to the security headers or the logging
reaches every app. The UI code stays in the use case.

- `ConsoleStack(app, id, ctx=, name=, root=, frontend="frontend", sources=(), connect=())`:
  the bucket, the distribution with its Content-Security-Policy (CSP) and security
  headers, and the SPA. `npm run build` in `root/frontend` must write `build/`. The stack
  publishes `console-url`, `console-bucket` and `console-distribution-id` under
  `use-cases/<name>/`. `connect` adds `connect-src` origins to the CSP, each formatted
  with `{region}`.
- `console_url(stack, ctx, name)`: the URL, for the Cognito client's callback URL and the API's
  CORS origin. Deploy the web app stack first.
- `console_client(stack, ctx, name=, pool=, url=)`: the web app's public Cognito client on the
  platform's user pool (brokered identity), for the authorization-code grant at `url`. It
  follows the platform's rules for a client on the shared pool, which app.py checks.
- `starter_console(app, stack, ctx, name=, root=, routes=)`: a whole app around the use
  case's `frontend/` and its API function in `api/`: the web app stack, a `<name>-users`
  group, the Cognito client, a GET per route behind the pool's authorizer, and
  `aws-exports.json`. It returns the function, for the use case's own grants.
  `sap_kit/webapp_api.py` is the request side: `admitted(claims)` and `response()`.
- `publish_config(stack, ctx, name=, config=)`: writes `config` as `aws-exports.json`, from
  a stack that deploys after the API. `sign_in(issuer_url=, client_id=, url=, api_scope=)`
  builds its sign-in settings.

The distribution serves only the static bundle. Every data call must go to the use case's
API, which carries its own WebACL in production.

**The app kit.** `sap_kit/app-kit/` (`@sap-kit/app`) holds the parts that use cases'
apps share: the stock components, the shell (`shell/`: sign-in, the sidebar, the header, the ⌘K and account menus), the chat (`chat/`: `useRunChat`, `AskBar`,
`AssistantPanel`) and the run protocol it follows (`run/`), the write diff and the design
tokens. An app installs a copy with a `file:` dependency and `install-links=true`, and
`ConsoleStack` mounts the kit in the Docker fallback build. See `app-kit/README.md`.

## App runs and the agent

An app's chat runs the use case's agent through these parts. Each use case deploys its
own copy of each.

- `sap_kit/webapp_runs.py`: `run_events(stack, ctx, name=, console_client_id=,
  users_group=, hooks=None, subscribe_id="RunEventsSubscribe")` builds the use case's AppSync Events API, namespace `runs`,
  whose every subscribe runs `runs/run_subscribe.py`. Under direct identity the web app subscribes with an Entra token addressed to the platform app (OIDC provider), and the check reads `roles` (`GROUP_CLAIMS`). `subscribe_id` is the check function's construct id; its data source is `<subscribe_id>Source`. It publishes the API's id and domains
  under `use-cases/<name>/run-events-*`. `run_routes(stack, ctx, name=, events=, rest=,
  authorizer=, console_client_id=, users_group=, console_url=, agent=, hooks=None,
  delegating=None, forward_user_token=False)` adds `POST /runs` and `POST /runs/stop` behind
  the web app's authorizer (`runs/run_api.py`) and the invoker (`runs/run_invoker.py`), which
  runs a turn on the agent's runtime as the reader client, or as `delegating`
  (`Delegating(client_id, secret, scope, token_url="")`), a client only these two functions
  hold. The authorizer is the pool's Cognito one, or under direct identity the use case's own
  Entra TOKEN authorizer, whose context passes the verified claims (`azp`, `sub`, `roles` as
  a JSON array); direct identity also needs `delegating`. `forward_user_token` (direct
  identity only) sends the person's verified token with each new turn, and the decider's with
  each resume after an approval, for the agent to reach the Gateway as that person: give the agent `sap_agent(headers=[USER_TOKEN_HEADER],
  env={"RUNTIME_USER_TOKEN_AUDIENCE": <the platform app>})`. `Hooks(module, layers=,
  environment=)` adds a use case's own checks: `may_follow` for subject channels; `place`,
  `claim` and `release` for runs about a subject; `start`, which decides a run's props (an
  intent, say) from the verified claims and the request; and `grant` and `revoke`, which
  mint and drop a new turn's run grant in the use case's own table. The module's docstring
  gives their contract. The subscribe check admits the web app's client from `aud`, `client_id` or `azp` (`azp` alone under direct identity: `CONSOLE_CLIENT_CLAIM`, which `run_events` and `run_routes` set), and reads the groups from the claims that `GROUP_CLAIMS` names (comma-separated, `cognito:groups` by default). `run_events` sets `GROUP_CLAIMS=roles` under direct identity. The check refuses an empty `USERS_GROUP` or `CONSOLE_CLIENT_ID`, a malformed path (no leading `/`, a leading `//`, a trailing `/`) and an `identity.groups` of the wrong type. A hook that fails makes
  `POST /runs` answer a 500 with a readable message.
- `starter_console(..., agent=<name>)` builds both, allows POST, opens the CSP to the
  channel, and names the channel in `aws-exports.json` (`runEventsHttpDomain`,
  `runEventsRealtimeDomain`). `starter_console(..., delegating=Delegating(...))` passes the
  client to `run_routes`; with `sap_agent(callers=[its client id])` it is the recommended
  setting for a use case that approves writes, since any holder of the reader's secret can
  otherwise name any person to the agent, a proposal's `person` included. The template keeps the
  reader, because its `verify.py`
  and `ops.py ask` reach the agent as the reader.
- `sap_kit/agent_stack.py`: `sap_agent(app, ctx, name=, source_dir=, tools=(),
  client="reader", env=None, stack_id=None)` builds `<prefix>-uc-<name>-agent` (or `stack_id`) on the platform's
  `RuntimeStack`. By default (`callers=`) only the reader may call it and name a person in the delegated-identity
  header. It reaches the Gateway as `client` through its own token-vault provider, with
  `tools` the only tools it loads, keeps conversations in the platform's Memory under
  `uc-<name>:`, and may publish only to the channel's `runs` namespace. Under direct identity `callers=` is required: the authorizer pins them as the audience, `RUNTIME_DELEGATING_ONLY` is set and the Gateway scope is the platform app's `.default`. `env=` adds
  variables to the runtime; a key that `sap_agent` sets itself is refused. It returns the
  `RuntimeStack`. `agent_channel(rt, ctx, name=, console_client_id=, users_group=, hooks=None,
  subscribe_id="RunEventsSubscribe")` builds the run channel in that stack instead, for an agent built with
  `run_events=False`: it calls `run_events`, lets the agent's role publish on the `runs` namespace only and points the runtime at the new API.
- `sap_kit/run_events.py` and `sap_kit/agent/` (`identity.py`, `gateway.py`): the agent's
  side. An agent links each file into its build context, one link per file
  (`agent/kit/`). The runtime's asset copies the files the links point to, and the image
  tag follows their content. A folder link would be missed by the tag.
- `sap_kit/app-kit/chat/` and `run/`: the web app's side. `useRunChat` subscribes to the
  run's channel before the first question, ends a turn on the run's `RUN_FINISHED` or
  `RUN_ERROR` whatever its `seq`, and takes one turn at a time
  ([app kit](app-kit/README.md#chat)).

A run without a subject is a conversation on `/runs/<session_id>`, a UUID the browser
mints. It claims nothing. A run about a subject is on `/runs/<prefix>/<subject_id>`, held
for one run at a time by the use case's hooks. Each event on a channel is
`{key, runId, seq, event}`, `event` an AG-UI event. The starter app is brokered
identity (Cognito) only; `run_routes` takes either.

`POST /runs/stop` ends the run's runtime session and releases nothing. The invoker releases
a subject's claim with its own run id after every run about a subject, a stopped run
included. The invoker also stops the runtime session of a run that overruns its budget and
of one that times out before the agent answers.

Whoever holds the reader client's secret may name any person to the agent: the web app's API function, the runs function, the invoker, an operator running `verify.py`, and the agent itself through its own token-vault provider while `sap_agent(client=)` is the reader (the default). A `Delegating` client, with `sap_agent(callers=[its client id])`, narrows that to the runs function and the invoker.

`runs/runtime_session.py` is the invoke core, one file on the standard library and a lazy
boto3: `invoke(body, session_id=, deadline=, person=, grant=, user_token=)` runs an AG-UI
`RunAgentInput` on the runtime as `caller_token()`, drains the stream and returns an
`Outcome(terminal, events, code)`, stopping the session itself when the run times out. A use
case's own invoker, such as a queue consumer, links it and calls it with a body of its own.

## Asking an agent

`sap_kit/agent_call.py`: `ask(arn, region, bearer, question, session=...)` sends one question
to a use case's agent runtime over HTTPS and reads its server-sent event stream into an
`Answer` (the text, the tools it called and the run's error). A failed call raises
`AgentError`, whose `status` is the runtime's HTTP status, or 0 when it was not reached. A
use case's `ops.py ask` and its `verify.py` both use it. It needs only the standard library.

## The MCP Gateway proxy

`sap_kit/mcp_gateway_proxy.py --use-case <name> --tool <read> ...` makes a use case's read
tools available in a desktop Model Context Protocol (MCP) host, such as Kiro or Claude Code,
over stdio. The proxy signs in as that use case's `reader` client
(`gateway/use-case-clients/<name>/reader`). It offers only the named tools on `<name>-*` and
`sap-*` targets. A use case's `mcp-config` verb, if it has one, prints the host configuration.

## Claim reader

`sap_kit/claims.py` and `sap_kit/trusted.py` are the claim reader that every layer's
interceptor check shares: `trusted.py` trusts a parameter only when CloudFormation wrote its
latest version, and `claims.py` reads a layer's settings and the claims they name. They live
here so that no layer owns them and each layer works alone. The SAP layer's
`layers/sap/sap_check/` and the knowledge layer's `layers/knowledge/knowledge_check/` link
both files, and a use case's check links `trusted.py`, the same way as `run_grant.py` below.
A change to either file changes every check that links it, so run each layer's tests.

## Run grants

`sap_kit/run_grant.py` is the generic part of a use case's Gateway run checks. It uses the
Python standard library only. A run grant exists so that only a real run, started by the
use case's run starter, can call the tools the run checks protect.

The interceptor bundles each check's directory alone, and copies the file that a link points
to. So a check links `run_grant.py` into its own package with a relative symlink, and imports
it with `from . import run_grant`.

**The grant item.** There is one item per run in the use case's own table. Only the use
case's run starter writes it, before the run starts. Its attributes:

- `run_id`: the key.
- `client_id`: the caller key that `caller_key(claims)` returns. This is `client_id` for an
  Amazon Cognito token, `user:<oid>` for a person's Entra ID token, and `azp` for an app's
  Entra ID token.
- `secret_sha256`: the hex SHA-256 hash of a secret that only the starter and the run know.
  Only the hash is stored.
- `expires_at`: the expiry, in epoch seconds. It is also the table's time to live (TTL).
- `rehearsal`: true only for a rehearsal.

Any other attribute belongs to the use case.

**Headers.** The run id goes in `x-audit-correlation-id` (`RUN_ID_HEADER`). The secret goes in
`x-<use case>-run-grant` (`grant_header(name)`). The extension entry needs
`request_headers: true`, and no Gateway target may forward the grant header.

**API.**

- `header`, `bearer_claims`, `caller_key`.
- `read`: a consistent `GetItem`.
- `Grant.of(item)`.
- `holds_secret`: compares the secret in constant time.
- `live(grant, caller, secret, now)`: true only when the grant names the caller, has not
  expired, and the secret matches.

**What stays in the use case.** The use case decides:

- which tools require a run grant;
- which tools change data (a rehearsal refuses those);
- every check specific to the use case;
- the text of each refusal.

When a read fails, a check raises an error. It never falls back to a default. The
interceptor then refuses calls to that check's own targets.

## Approvals

`sap_kit/approvals.py` and the modules it names let a use case's agent propose a SAP write
that people approve, and let exactly that write through. A use case gets them with
`usecase new <name> --template sap_kit/templates/sap-use-case --with app --with approvals`.
There is no ticket store: Approve and Deny on the web app's proposal card decide.

- **The proposal.** A proposal is one item in the use case's Proposals table, holding 1 to 6
  options. An option is `{id, label}` and, when choosing it makes a SAP write, that write
  (`{op, service, entity, key, fields[{name, current, proposed}]}`) with its digest
  (`sap_kit/proposal.py`: the SHA-256 of the canonical write, key included). `ticket_ref` is an
  optional attribute that a future ticketing adapter writes; nothing here does. A proposal's
  status is its decision (approved, denied, or superseded when a new turn or a resume closes
  it), else superseded by a newer proposal on the same subject or in the same session, else
  open. A write names 1 to 40 fields, so a function
  import that takes no parameters cannot be proposed.
- **The pause.** The agent's `ApprovalHook` (`sap_kit/agent/approvals.py`) gates its SAP write
  tools: an update, a create or a function import. It refuses a call outside the use case's
  allowlist, reads the row for an update or a create, stores the proposal and pauses the run on
  a Strands interrupt (`sap-kit-approval`). The run ends with an interrupt outcome whose
  `metadata.reason` is the proposal, which the web app shows. A use case whose check admits
  some writes without people passes `unattended(target, write)`: a call it leaves alone goes to
  the Gateway with no proposal, and a call asked once is always asked again. `aliases` names
  the Gateway tool behind a bare tool name the model sees.
- **The decision.** The approvals API (`sap_kit/runs/approvals_api.py`) records approve or deny.
  `approvals_required` approvers (a use case's setting, default 1) must choose the same option,
  and a deny by one person decides at once. Approve refuses a stale digest, a write outside the
  allowlist, a standing stop, a proposal that names no person (consume refuses one too), an
  approver outside `approvals_routes(approvers_group=)` (a `<name>-` group the use case
  creates; the users group by default; a deny needs it too), an approver whom the run hooks'
  `may_follow` does not let follow the proposal's subject (when the hooks have `place` and
  `may_follow`, as subject runs need; without them `on_approve` decides who may approve), and
  an approver who approved already. It refuses the person who
  started the run unless the use case sets `SELF_APPROVAL`. An `on_approve(proposal, approver)`
  in the use case's run hooks module may refuse as well (`on_deny` and `on_view` do the same
  for a denial and a read), and an `approvals_required(proposal)`
  there may ask for more approvers for one proposal (an amount over a limit), never fewer. A use
  case behind its own authorizer serves the same routes with `answer(...)`, after admitting the
  caller itself. The card shows the SAP system the
  write goes to, and approving and consuming a proposal are conditional on its options and
  that system as read, so a replaced proposal cannot be approved. Each approval, denial and
  consumption is logged as one `[APPROVALS]` line of ids, in a log the agent cannot write: the
  agent's role may put a proposal over a stored one, which drops its decision and reopens it.
- **The resume.** When the last approval lands, the invoker takes it once, mints a run grant
  that carries the option's digest (`sap_kit/run_grant.py`) and resumes the agent on the same
  thread with an AG-UI `resume` entry that answers the interrupt. The resumed run acts as the
  person whose decision completed it (the delegated identity, the grant and the `consumed`
  line name them) on its starter's thread and Memory; when the run routes forward tokens, a
  resume without that person's own token runs nothing. The paused call runs again.
  For an update or a create, the hook re-reads the row, lets the one call through when nothing
  changed since the proposal and reads the row back; a function import goes through as
  approved. A model turn makes no write. A deny resumes the run as cancelled. A
  new message from the person cancels any pending interrupt and supersedes its proposal. The
  invoker deletes the grant when the run ends, and an approval older than an hour resumes
  nothing.
- **The check.** `sap_kit/approvals_check.py`, linked into the use case's `<module>_check/`,
  runs after the SAP layer's check; `require_check` refuses a synth that lists it otherwise. It
  refuses a call outside `<module>_check/allowed.py`, then every write while the emergency stop
  stands, then a write without a live grant whose digest and target are the call's. It spends
  the grant as it lets the write through, so a grant admits one write, once: a second call
  with it holds no live grant. A failed read or delete refuses.
  A use case whose grant also admits the run's reads marks the write spent instead
  (`run_grant.spend_write`, a conditional `spent_at`), so the reads go on and the write does not.
- **The emergency stop.** One SSM parameter, `<ssm_prefix>/use-cases/<name>/emergency-stop`,
  not a CloudFormation resource: the deploy creates it, clear, only when it is missing, and never
  overwrites or deletes it. `GET /stop` reads it, `POST /stop` on the web app's API pulls
  it with a reason of 1 to 500 characters and revokes every live grant, and `DELETE /stop`
  clears it with a reason. Any of the web app's users may pull it; only a member of
  `approvals_routes(admins_group=)` clears it (by default `<name>-admins`, which it creates).
  While it stands, `POST /runs`, an approval, the resume and every write refuse. A parameter that
  is missing or cannot be read stands, and the approvals function and the invoker refuse when
  the parameter is not configured. An EventBridge rule on CloudTrail queues every write to it,
  by anyone, and an alarm on that queue tells the platform's ops topic (it needs a trail logging
  management events). The
  template's sidebar has the control.

A real ticketing system plugs in as an adapter of the use case's own: it writes `ticket_ref` on
the proposal and decides through the functions of `sap_kit/runs/approval_store.py` (`approved`,
`denied`), then starts the invoker as the approvals API does. The Proposals table's resource
policy lets only the approvals function and the invoker update a proposal, so the adapter's role
must be added to that policy's exception (`sap_kit/approvals.py`). Such a webhook is a public
endpoint and needs its own security review. The kit ships none.

The agent's pins matter for the pause: the template's `requirements.txt` holds `strands-agents`
1.69 and `ag-ui-strands` 1.2, and its agent clears the request's context and drops RAW events.

## Operator secrets

- `sap_kit/terminal_secret.py`: `store(name, id_key, secret_key, region, owner)` creates an
  AWS Secrets Manager secret that holds an id and a secret value, or puts a new version merged
  over the old one. It reads the value from a terminal only, never from an argument or a pipe,
  so the value is not in `ps`, shell history or a CI log. The layers' `layer run sap secrets`
  and `layer run knowledge sharepoint-cert` commands use it.

## Building an SAP use case

> Before you connect to an SAP system, review the
> [SAP API Policy](https://help.sap.com/doc/sap-api-policy/latest/en-US/API_Policy_latest.pdf) and
> your agreements with SAP.

`sap_kit/templates/sap-use-case/` is a use-case template for reading SAP through the SAP
layer. It contains:

- a `reader` Gateway client;
- a read-only SAP access claim and Cedar read permits, made through `sap_layer.access`;
- a read-only `agent/` (its prompt in `agent.py`, its stack in `stack.py` as
  `uc-<name>-agent`), which reads SAP as that client through the layer's read tools;
- an `ops.py` whose `ask QUESTION` verb asks that agent one question
  (`deploy.sh usecase run <name> ask`);
- a `verify.py` that reads SAP as that client, checks that a write is refused and checks that
  the agent answers through a SAP read.

```bash
./scripts/deploy.sh usecase new <name> --template sap_kit/templates/sap-use-case
```

`use-cases/hello-sap/` is that template, generated and committed. The skill
`sap_kit/skills/dev-add-sap-use-case/SKILL.md` (linked from `.claude/skills/`) walks a coding
agent through the rest: the `layers.sap.access` row, deploy, verify, and what adding a write
takes.

### With a starter app

`--with app` adds a web app to the same template (`--with console`, its old name, still
works):

```bash
./scripts/deploy.sh usecase new <name> --template sap_kit/templates/sap-use-case --with app
```

The use case then owns `frontend/` (sign-in, a header with the pages and one page that lists
each system's SAP services, and the chat with the agent, on the shared app kit's components) and `api/index.py` (the route
handlers, which read SAP as the `reader` client). It adds the chat on top of the agent every
use case has: the run channel, `POST /runs` and the invoker, which run each turn on that
agent. `starter_console` in `sap_kit/webapp.py` builds the rest: the web app stack, the `<name>-users` group, the Cognito client, the API behind
the pool's authorizer, and `aws-exports.json`. Every route runs `sap_kit/webapp_api.py`'s
`admitted` first, which the API links to rather than copies, so a fix to the hosting, the
sign-in or the admission check reaches every app. With the web app,
`verify.py` also checks the web app's configuration, its CSP and the API's 401, and the run
channel's sign-in modes (the API's and the namespace's own) and subscribe check. The agent
check, which every use case has, runs last: the agent refuses a call without a bearer,
finishes a run for its reader and calls a SAP read tool.

`--with approvals`, beside the web app, adds the approvals part: see [Approvals](#approvals).

## Skills

The skills here belong to no single use case. Each one is linked from `.claude/skills/`,
`.agents/skills/` and `.kiro/skills/`:

- `sap_kit/skills/start-here/SKILL.md`: the repository's entry skill. It explains the parts,
  finds out the person's role, and hands them to a page or skill of the platform, the SAP layer
  or an installed use case. It reads each use case's folder, so it names only what is there.
- `sap_kit/skills/dev-add-sap-use-case/SKILL.md`: start a new SAP use case (above).
