# Agentic Business Platform Accelerator for SAP on AWS

A governed foundation for AI agents that work in and around SAP S/4HANA and SAP ECC, on Amazon
Bedrock AgentCore. Most of the work in taking an agent past a demo is sign-in, access control,
approvals, audit, monitoring and a safe connection to SAP. The Accelerator deploys all of it
into your AWS account from one settings file, so your team builds the business process instead
of the infrastructure around it.

![People and AI assistants use the use cases on top. The use cases run on the platform on Amazon Bedrock AgentCore: sign-in, a Gateway that checks every tool call, memory, audit and monitoring. Below it, the SAP layer connects to your SAP systems and the optional knowledge layer to company documents. Each refuses any call that no use case has claimed](docs/start/overview/overview.png)

This is sample code that you deploy into your own AWS account and adapt.
[Read the overview](docs/start/what-it-is.md) for what it includes, what it costs and what it
leaves out.

## Features

- **An agent platform on Amazon Bedrock AgentCore.** Runtime, Gateway, Identity, Memory and
  observability, deployed with the AWS CDK. It works without SAP, and without any use case.
- **Your choice of agent framework.** Strands Agents, LangGraph or the Claude Agent SDK, for
  one agent or several working together, on the same infrastructure.
- **Enterprise sign-in.** People sign in through your corporate identity provider, such as
  Microsoft Entra ID or Okta, and each agent may call only the tools you allow it.
- **Governed SAP access.** The SAP layer runs one AWS for SAP MCP Server per SAP system. One
  Gateway checks every tool call outside the model, so nothing the model writes can turn the
  checks off. The SAP layer refuses any SAP call that no use case has claimed, and each SAP
  system has its own write switch.
- **Company documents, optional.** The knowledge layer connects SharePoint Online sites or
  Amazon S3 buckets to managed Amazon Bedrock knowledge bases, and gives use cases a read-only
  `Retrieve` tool per base, refused to any app that no use case has claimed.
- **Security controls you turn on.** VPC isolation, AWS KMS encryption, AWS CloudTrail, service
  control policies, Cedar policies, Amazon Bedrock Guardrails and alerting. Production mode
  refuses to deploy until enterprise identity, networking, audit, guardrails, enforced Cedar,
  a model allow list, tracing and alarms are configured.
- **One set of tools for every client.** MCP clients such as Kiro and Claude Code use the same
  tools as the agents, under the same checks. Remote clients such as AWS Quick and Copilot
  Studio connect through a second Gateway where each person signs in as themselves.
- **Design, build, verify.** Start from a profile (greenfield, migration, multi-agent, platform
  team, security-focused or production), in one AWS account or across many. `doctor` checks
  your setup before anything is created, and `verify` proves after the deploy that the
  controls refuse what they should.

## Prerequisites

- An AWS account in a Region where Amazon Bedrock AgentCore is available, with access to
  Anthropic Claude Sonnet and Haiku and to Amazon Titan Text Embeddings V2.
- A sandbox SAP S/4HANA system with SAP's sample data, reachable over HTTPS from AWS. The
  quick start posts test data that creates real SAP documents.
- Someone in your SAP team to activate four OData services and create a service user
  ([SAP setup](layers/sap/sap-setup.md)).
- Python 3.13 or newer, Node.js, the AWS CLI v2, bash 4.4 or newer, and git.

The [quickstart](docs/start/quickstart.md#prerequisites) gives the versions.

## Quick start

```bash
git clone <this repository's URL> && cd <its folder>
python3.13 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
./scripts/deploy.sh design --profile greenfield  # writes platform.yaml; then add the SAP layer and a use case
./scripts/deploy.sh layer run sap secrets s4     # stores the SAP user and password from the terminal
./scripts/deploy.sh doctor                       # checks tools, account, Region, secrets and models
./scripts/deploy.sh deploy                       # asks before it creates anything
./scripts/deploy.sh verify                       # proves the controls refuse what they should
```

The [platform quickstart](docs/start/quickstart.md) explains each step, including what to add to
`platform.yaml` for the SAP layer and for a use case.

You can also ask an AI coding assistant such as Claude Code or Kiro to "deploy this and connect
it to SAP". It follows the same steps and asks you before anything is deployed.
[Next steps](docs/start/next-steps.md) lists the other ways in, by role.

> [!WARNING]
> This is sample code, not for production use as is. Work with your security and legal teams
> before you deploy it, and complete the
> [production readiness checklist](docs/PRODUCTION_READINESS_PLAN.md) first.

## Use cases

A use case is one business process on the platform. Start from a sample: **SAP exception
handling** clears supplier invoices blocked for payment by following your team's written
procedures, and asks a person to approve any change over your limit.
[See the sample](https://github.com/aws-samples/sample-business-process-agents-on-aws-for-sap),
or browse [all use cases](use-cases/README.md#catalog).

To create your own, with or without SAP, see
[Building a use case](use-cases/README.md#building-a-use-case).

## Architecture

1. A trigger starts a run: a schedule, an event from SAP, or a person in the Business Operations app.
2. The agent runs on the platform, follows the use case's procedures, and makes a tool call
   each time it needs data or wants to change something.
3. The Gateway checks who is calling and what they may call. The SAP layer refuses any SAP call
   that no use case has claimed.
4. Allowed calls reach SAP through the
   [AWS for SAP MCP Server](https://docs.aws.amazon.com/mcp-sap/latest/awsforsapmcp/introduction.html).

The platform comes from the
[Enterprise Agentic AI Platform Accelerator](https://github.com/aws-samples/sample-agentcore-enterprise-platform)
and works without SAP or any use case. [Concepts](docs/start/concepts.md) defines every term.

## Documentation

| Goal | Start here |
|---|---|
| Understand it before you deploy | [Overview](docs/start/what-it-is.md), then the [FAQ](docs/start/faq.md) |
| Find the pages for your role | [Next steps](docs/start/next-steps.md) and [Roles](docs/start/roles.md) |
| Run the platform without SAP | [Platform guide](docs/PLATFORM_GUIDE.md) |
| Review the security controls | [Security controls](docs/SECURITY_CONTROLS.md) and [Posture tiers](docs/POSTURE_TIERS.md) |
| Use an AI coding assistant | The [`start-here`](sap_kit/skills/start-here/SKILL.md) skill |
| See every page | [Documentation index](docs/start/README.md) |
| See what changed | [Changelog](CHANGELOG.md) for Accelerator v0.3.0 |

## Security and license

See [CONTRIBUTING.md](CONTRIBUTING.md). To report a security issue, follow
[SECURITY.md](SECURITY.md) and do not open a public issue.

AWS supports the AWS services that this sample uses, but AWS Support does not cover the sample
code. You or your partner run it in your own account under the
[AWS shared responsibility model](https://aws.amazon.com/compliance/shared-responsibility-model/).
Use of SAP APIs is subject to the
[SAP API Policy](https://help.sap.com/doc/sap-api-policy/latest/en-US/API_Policy_latest.pdf) and
your agreements with SAP.

Licensed under Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

SAP, SAP S/4HANA, SAP NetWeaver, SAP Business Technology Platform (SAP BTP), ABAP and other
SAP products and services mentioned in this repository are the trademarks or registered
trademarks of SAP SE or its affiliates in Germany and in other countries. This project is not
affiliated with, sponsored by or endorsed by SAP SE.
