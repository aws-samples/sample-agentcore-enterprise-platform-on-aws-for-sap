# hello-sap

> Before you connect to an SAP system, review the
> [SAP API Policy](https://help.sap.com/doc/sap-api-policy/latest/en-US/API_Policy_latest.pdf) and
> your agreements with SAP.

Reference SAP use case — reads SAP through the SAP layer as its own Gateway client, and writes nothing.

The [Concepts](../../docs/start/concepts.md) page defines the terms used here.

## Resources

Two stacks on the SAP layer (`layers/sap/`). `<project>-<env>-uc-hello-sap` holds:

- Its SAP access claim, `/<project>/<env>/layers/sap/claims/hello-sap`. The `reader` client
  reads the SAP systems that its `layers.sap.access.hello-sap` row allows, and writes nothing.
  The layer's check refuses any SAP call outside the SAP access claim.
- With Cedar on, one read permit for each system, matched on the scope `uc-hello-sap/read`.

The access row is the operator's upper limit, and the SAP access claim is what the use case
says it will use. Keeping them separate means a use case cannot give itself more SAP access
than the operator allowed.

`<project>-<env>-uc-hello-sap-agent`, deployed after it, is the agent (`agent/`) on AgentCore
Runtime. It reads SAP as the reader client with the SAP layer's read tools on the systems
its claim reads, and writes nothing. Only the reader client may invoke it.

Add functions or business process agents next to the SAP access claim. They call SAP with
the reader client.

## Enable, build, verify

`./scripts/deploy.sh usecase enable hello-sap` adds this use case's entries from
`platform.example.yaml` to `platform.yaml`: `hello-sap: {}` under `use_cases:` and a read-only
`access` row in the SAP layer's block. When `platform.yaml` has no SAP layer yet, it adds the
layer's block first and lists the values left to set. `deploy.sh usecase new` adds only the
`use_cases:` entry. Each system states its `system_role`. Only a `sandbox` system may receive
test data.

```yaml
layers:
  sap:
    access:
      hello-sap: {read: [s4]}
```

Name each system the use case reads, here the sandbox `s4`. `read: "*"` would take in every
system, a production one or one added later included. The synth warns when `"*"` takes in a
production system.

```bash
./scripts/deploy.sh design      # the plan now lists uc-hello-sap and uc-hello-sap-agent
./scripts/deploy.sh build       # deploys the platform, the layer and this use case's stacks
./scripts/deploy.sh usecase run hello-sap ask "Which SAP services can you read?"
./scripts/deploy.sh verify      # runs use-cases/hello-sap/verify.py last
```

`ask` prints the agent's answer and the SAP tools it called. It prints SAP data to your
terminal and stores none of it. With `gateway.web_search: auto` (the `greenfield` preset's),
Cedar `ENFORCE` warns at synth that web search is denied; set `gateway.web_search: off`.

`verify.py` signs in as the reader. On the first system in its SAP access claim, it proves
four things:

- The agent refuses a call without a token, and answers the reader by calling a SAP read
  tool. That check makes one model call.
- An SAP read returns an answer.
- An SAP write is refused.
- Under Cedar `ENFORCE`, the tool list shows no SAP write tool.

## The agent

`agent/` is this use case's agent, and the use case owns it. `agent.py` holds its prompt, and
`stack.py` its tools (`tools=` in `build`, the SAP layer's reads on the systems the claim
reads). `deploy.sh usecase run hello-sap ask "QUESTION"` (`ops.py`) and `verify.py` call it as
the reader client through `sap_kit/agent_call.py`. The agent believes the delegated-identity
header only from the reader, so whoever holds the reader's secret may name any person to it:
an operator running `ask` or `verify.py`, and the agent itself through its own token-vault
provider while `sap_agent(client=)` is the reader (the default).

The agent keeps each conversation in the platform's Memory under `uc-hello-sap:` and streams
its answer back.
`agent/kit/` links into `sap_kit/agent/` and `sap_kit/run_events.py`, and the build copies the
files the links point to, so a fix there reaches this agent at the next deploy. The agent's
stack is `sap_kit/agent_stack.py`'s `sap_agent`.

## Identity

The Cedar permits match on the token's `scope`. This works in brokered mode (Amazon
Cognito). Under `identity.mode: direct`, pass `principals=` to `permits`: a map from each
scope to the app ids (`azp`) that hold it (`principal_condition` in `sap_kit/cedar_policies.py`).

The agent needs brokered identity: under `identity.mode: direct`, `sap_agent` stops the
synth. Delete `agent/`, the `sap_agent` call in `stack.py`, `uc-hello-sap-agent` in
`manifest.yaml` and `memory` from `requires` to run without it. Also delete the agent check in
`verify.py` and the `ask` verb in `ops.py`.

## Adding a write

A write is not a one-line change. See `sap_kit/skills/dev-add-sap-use-case/SKILL.md`.

## Tests

`tests/` holds this use case's tests, which the platform suite collects. The first one
synthesizes the stack from `platform.example.yaml` over one sandbox system, and checks the
agent's tools and its reader-only authorizer. The others check that `verify.py` fails without a
deployment and that `ops.py ask` fails cleanly without one. Add your own beside them.

## Remove

Destroy the stacks first, while `hello-sap` is still in `platform.yaml`: the agent's, then the
use case's, with `./scripts/deploy.sh destroy --stack <project>-<env>-uc-hello-sap-agent` and
`./scripts/deploy.sh destroy --stack <project>-<env>-uc-hello-sap`. A stack left behind
after the use case leaves `platform.yaml` is never deleted. Then delete `hello-sap` from
`use_cases:` and from `layers.sap.access`, and run `./scripts/deploy.sh build`, so the Gateway
drops its client. In the other order, the destroy cannot see the stack.
[Use case removal](../../docs/USE_CASE_REMOVAL.md) has every step. To remove it from the
repository as well, run `./scripts/deploy.sh usecase remove hello-sap`, which
[Removing a use case from the repository](../../CONTRIBUTING_USE_CASES.md#removing-a-use-case-from-the-repository)
describes.
