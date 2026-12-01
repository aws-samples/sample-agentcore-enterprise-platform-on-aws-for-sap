# Architecture

This is the agent platform as actually implemented by this repo, layer by
layer:

- governance (organization service control policies (SCPs) from the control
  library);
- identity (Cognito + AgentCore Identity Token Vault);
- platform services (gateway, memory, AWS Systems Manager (SSM) registry);
- agent workloads (runtimes + Amazon Bedrock);
- the deploy golden path (the supported route from source to a running
  runtime);
- observability;
- the opt-in network layer.

Solid arrows are the deployed request flow verified end to end by `scripts/verify.py` and `scripts/invoke.py`; dotted
arrows are opt-in features or control-plane relationships.

This mermaid block is the source of truth for the platform's request flows. The
account and trust-boundary view is
[`architecture-accounts.png`](architecture-accounts.png); how the SAP layer and the
use cases sit on top is [`layers/sap/architecture.md`](../layers/sap/architecture.md).

```mermaid
flowchart TB
    subgraph CLIENTS["Clients / Callers"]
        USER["Workshop user / App<br/>(OAuth: app, web clients)"]
        M2MC["Machine caller<br/>(M2M client_credentials)"]
    end
    subgraph GOV["Governance layer — org scope (Terraform, opt-in)"]
        SCP["Consolidated Gateway SCP (8 controls)<br/>+ Memory CMK SCP — 2 attachments/target"]
        CTLIB["control-library/<br/>single source: SCP · Cedar · IAM · VPCE · Guardrails"]
    end
    subgraph IDENTITY["Identity layer (auth + identity stacks)"]
        COG["Cognito User Pool<br/>3 clients · agentcore/invoke scope"]
        FED["Federated IdP (optional)<br/>Entra ID / Okta / Ping<br/>secret via {{resolve:secretsmanager}}"]
        M2MP["AgentCore Identity<br/>OAuth2 credential provider<br/>gateway-m2m (Token Vault)"]
    end
    subgraph PLATFORM["Platform services layer"]
        GW["AgentCore Gateway (MCP, CUSTOM_JWT)<br/>opt-in: Cedar policy engine (LOG_ONLY)<br/>opt-in: Guardrail + egress interceptor λ"]
        TOOL["Lambda tool target(s)<br/>sample-tool"]
        MEM["AgentCore Memory<br/>semantic + user-preference<br/>opt-in: KMS CMK · resource policy"]
        SSM["SSM Parameter Store<br/>/{project}/{env}/* — cross-stack registry"]
    end
    subgraph WORKLOAD["Agent workload layer (runtime stacks)"]
        RT["Runtime: orchestrator (HTTP)<br/>env: MODEL_ID · GATEWAY_URL ·<br/>GATEWAY_CREDENTIAL_PROVIDER_NAME · MEMORY_ID"]
        A2A["A2A runtimes (opt-in)<br/>code-agent · research-agent"]
        BR["Amazon Bedrock<br/>us.anthropic.claude-sonnet-4-6<br/>(env-overridable via MODEL_ID)"]
    end
    subgraph FACTORY["Golden path (deploy)"]
        DEP["deploy.sh wizard<br/>profiles · modules · teams"]
        CB["CodeBuild ARM64<br/>source-hash triggered"]
        ECR["ECR per component"]
    end
    subgraph OBS["Observability layer"]
        LOGS["Vended logs + X-Ray<br/>+ dashboard/monitor.py"]
        TRAIL["CloudTrail + KMS (opt-in)<br/>SNS alerting (opt-in)"]
    end
    subgraph NET["Network layer (opt-in)"]
        VPC["VPC + endpoints<br/>gateway VPCE policy:<br/>OAuth pass-through + SigV4 org-lock"]
    end
    USER -->|"OIDC login (opt. federated)"| COG
    FED -.-> COG
    M2MC -->|client_credentials| COG
    COG -->|"JWT bearer"| RT
    RT --> BR
    RT -->|"M2M token request"| M2MP
    M2MP -->|"client_credentials"| COG
    M2MP -->|"gateway JWT"| RT
    RT -->|"MCP + JWT"| GW
    GW --> TOOL
    RT <-->|"session + semantic recall"| MEM
    RT -.->|A2A protocol| A2A
    DEP --> CB --> ECR --> RT
    SCP -.->|constrains Create/Update| GW
    SCP -.->|CMK required| MEM
    CTLIB -.-> SCP
    VPC -.->|private path| GW
    RT --> LOGS
    GW --> LOGS
    SSM -.-> RT
```

## Request flows

The three solid-arrow flows below are verified end to end against a live
deployment:

1. **User JWT invoke** — a caller gets a JSON Web Token (JWT) from Cognito,
   by OpenID Connect (OIDC) login or by machine-to-machine (M2M)
   `client_credentials` with the `agentcore/invoke` scope. The caller POSTs the
   prompt to the orchestrator runtime's data-plane endpoint as a Bearer token
   (`scripts/verify.py`, `scripts/invoke.py`).
2. **Agent M2M token via Token Vault → gateway MCP** — the runtime requests an
   M2M token from the AgentCore Identity `gateway-m2m` credential provider
   (Token Vault). The provider runs `client_credentials` against Cognito and
   returns the gateway JWT. The runtime then calls the gateway over Model Context
   Protocol (MCP) with that JWT, and the gateway invokes its Lambda tool targets
   (`scripts/invoke.py --tools`, `scripts/test_gateway.py`).
3. **Deploy golden path** — `scripts/deploy.sh` drives the AWS Cloud Development
   Kit (CDK); each runtime stack owns an Amazon Elastic Container Registry (ECR) repo and a source-hash-triggered ARM64 CodeBuild that produces
   the container the runtime runs.

## Reading the diagram, layer by layer

- **Governance (org scope, opt-in):** `control-library/terraform/org-guardrails/` attaches two SCPs
  per target — the consolidated Gateway SCP (8 controls) and the Memory CMK SCP.
  Both are generated from `control-library/`, the single source of truth for SCP,
  Cedar, AWS Identity and Access Management (IAM), VPC endpoint (VPCE), and
  Guardrail policy documents.
- **Identity:** the `auth` stack creates one Cognito User Pool with 3 app clients
  and the `agentcore/invoke` resource-server scope; a federated IdP (Entra ID,
  Okta, Ping) is optional and connected via `{{resolve:secretsmanager}}`. The
  `identity` stack registers the `gateway-m2m` OAuth2 credential provider in the
  AgentCore Identity Token Vault so the runtime can fetch M2M tokens itself.
- **Platform services:** the `gateway` stack exposes Lambda tool targets over MCP
  with CUSTOM_JWT auth. Opt-in: a Cedar policy engine in LOG_ONLY mode, and a
  Guardrail + egress interceptor Lambda. The `memory` stack provisions semantic
  and user-preference strategies (opt-in AWS Key Management Service (KMS)
  customer managed key (CMK) + resource policy). Every stack
  publishes its outputs to the SSM `/{project}/{env}/*` registry.
- **Agent workload:** the orchestrator runtime (HTTP protocol) reads its connection
  settings from environment variables set by the runtime stack. It calls Amazon
  Bedrock (`us.anthropic.claude-sonnet-4-6` by default, env-overridable via
  `MODEL_ID`), and talks to the gateway with an M2M JWT it obtains through the credential
  provider. Agent2Agent (A2A) sub-agent runtimes (code-agent, research-agent) are opt-in.
- **Golden path:** `scripts/deploy.sh` (profiles, modules, teams) drives CDK;
  each runtime stack owns an ECR repo and a source-hash-triggered ARM64 CodeBuild
  that produces the container the runtime runs.
- **Observability:** runtimes and the gateway emit vended logs and X-Ray traces;
  `dashboard/monitor.py` polls status for the local dashboard. CloudTrail with a
  KMS key and SNS alerting are opt-in via the `security` stack.
- **Network (opt-in):** the `networking` stack adds a virtual private cloud (VPC)
  and endpoints; the gateway VPC endpoint policy allows OAuth pass-through and
  restricts SigV4 calls to the organization.

## Memory isolation model

- **Per-actor namespaces.** Every long-term strategy in `stacks/memory_stack.py`
  writes to a namespace templated on AgentCore Memory's `{actorId}`
  placeholder: `/users/{actorId}/preferences` (user preference) and
  `/users/{actorId}/facts` (semantic, only with `use_long_term_memory`). An
  explicit `agents.memory.strategies` list uses the same templates, plus
  `/users/{actorId}/sessions/{sessionId}/summary` for `summary`. No namespace
  is shared between users.
- **IAM holds each runtime to its actors.** The runtime role allows
  `RetrieveMemoryRecords` only on this deployment's Memory and only on
  namespaces under `/users/<actor>/`: a use-case runtime under its own
  `uc-<name>:` actors, every other runtime under any actor but the `uc-` ones.
  The event actions are held to the same partition on `bedrock-agentcore:actorId`.
- **The actor is the verified JWT `sub`.** The agents take the actor id from
  `extract_user_id_from_context` (signature, issuer, and client verified),
  never from the request body. Actor ids that are not namespace-safe (for
  example containing `/` or braces) are rejected.
- **Retrieval is scoped to the caller.** The Strands session manager is built
  with a retrieval config keyed only by `/users/{sub}/...`, with `top_k` and
  `relevance_score` from the `LTM_TOP_K` / `LTM_RELEVANCE_SCORE` runtime env
  (defaults 10 and 0.3), so user B cannot recall user A's records.
- **Scope.** Retrieval wiring currently covers the `strands-agent` and
  `agui-strands-agent` patterns. The other patterns are tracked under the
  separate memory feature. Short-term events are already partitioned by
  `actor_id` + `session_id`.
