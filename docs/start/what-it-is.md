# Overview

The Agentic Business Platform Accelerator for SAP on AWS is sample code. It gives an AI agent SAP
work that your team already does by hand. It deploys into your own AWS account.

## Included use cases

Each included use case is an example of that work. All of them are optional:

<!-- use-cases:begin -->
- [SAP exception handling](https://github.com/aws-samples/sample-business-process-agents-on-aws-for-sap/blob/v0.3.0/README.md) (`business-operations`): Business process agents for SAP exception handling, on the shared platform's Gateway, Cedar engine and interceptor.
- [Claude Code and Cowork on Amazon Bedrock](../../use-cases/claude-3p-on-bedrock/README.md) (`claude-3p-on-bedrock`): Claude Code and Claude Desktop/Cowork on Amazon Bedrock through Anthropic's Claude apps gateway, with Microsoft Entra ID sign-in and per-team model access, on the platform's private network.
- [hello-sap](../../use-cases/hello-sap/walkthrough.md) (`hello-sap`): Reference SAP use case — reads SAP through the SAP layer as its own Gateway client, and writes nothing.
<!-- use-cases:end -->

## The three parts

![The three parts in your AWS account, top to bottom. Use cases: a starter example that reads SAP and changes nothing, your use case, and SAP exception handling, the complete example. The platform on Amazon Bedrock AgentCore: Runtime, Identity, Memory, the Gateway that checks every call, Policy, Observability and Amazon Bedrock. The SAP layer: the SAP access check and the AWS for SAP MCP Server, connected to your SAP systems. The optional knowledge layer: the knowledge access check and Amazon Bedrock Knowledge Bases, synced from company documents. People work in a use case's app; AI assistants such as Kiro and Claude Code call tools on the Gateway directly](three-parts.drawio.png)

1. Someone asks your use case to do a task.
2. Its agent calls a tool. Every call goes to the Gateway.
3. The Gateway checks who is asking, for which use case, with which tool. A refused call stops
   here.
4. The SAP access check lets through only what your use case has claimed.
5. The AWS for SAP MCP Server reads or changes SAP.

Dashed lines and boxes are optional: the examples, AI assistants calling tools directly, and the
knowledge layer.

| Part | What it is | Who usually owns it |
|---|---|---|
| **The platform** | An enterprise agent platform on Amazon Bedrock AgentCore: Runtime, Gateway, Identity, Memory, observability and the security controls you turn on. It is deployed with the AWS Cloud Development Kit (AWS CDK) from one `platform.yaml` file. It is the [Enterprise Agentic AI Platform Accelerator](https://github.com/aws-samples/sample-agentcore-enterprise-platform) | Your cloud or platform team |
| **The SAP layer** | One AWS for SAP Model Context Protocol (MCP) Server per SAP system, connected to the Gateway. The `sap-events` bus that SAP sends its events to. A check that refuses any SAP call that no use case has claimed | Your cloud team with your SAP Basis team |
| **The use cases** | One business process each. The [included use cases](#included-use-cases) are examples, and all of them are optional | Your process owner, with a developer for new processes |

The optional knowledge layer sits beside the SAP layer. It gives use cases read access to
company documents in SharePoint Online or Amazon S3, through managed Amazon Bedrock knowledge
bases ([knowledge layer](../../layers/knowledge/walkthrough.md)).

[Architecture](architecture/README.md) shows what each part deploys, for the quickstart and for
production. Its figures use the included use cases as their example.

## Scope and limitations

- **Not an AWS product, and not supported by AWS Support.** AWS supports the AWS services that
  it uses. You or your partner run and maintain the code in your account.
- **Not ready for production as it ships.** It is a baseline that you adapt and review with
  your security and legal teams. The
  [production readiness checklist](../PRODUCTION_READINESS_PLAN.md) lists what to complete.
- **Not a replacement for your SAP system's own controls.** SAP still checks the
  authorizations of the user the agent signs in as.

## Cost

You pay for the AWS services it uses, at their normal prices. Two kinds of cost matter, and
a third if you turn on the knowledge layer:

- **Cost per run:** each agent run calls an Amazon Bedrock model. This is usually the
  largest cost. Each use case says when its runs start and what limits their cost.
- **Running cost while idle:** most parts are serverless and bill per request. The parts that
  bill while idle are optional:
  - the NAT gateway and the Amazon Virtual Private Cloud (VPC) endpoints, when networking is on
  - Amazon CloudWatch logs
- **Knowledge layer, when it is on:** Amazon Bedrock bills its managed knowledge bases and each
  sync of their documents ([Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)).

Measure both on your own workload before you size it.
[Track costs per component](../PLATFORM_GUIDE.md#track-costs-per-component) shows how. Each
use case lists the parts of its own bill.

## Next steps

- [Concepts](concepts.md): terminology.
- [Quickstart](quickstart.md): deploy the platform, the SAP layer and a use case.
- [Next steps](next-steps.md): documentation by role.
- [FAQ](faq.md): support, cost, SAP and data handling.
