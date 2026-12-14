<!--
Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: Apache-2.0
-->

# Architecture

Terms are defined in [Concepts](../concepts.md). Both figures use SAP exception handling as the
example use case. Yours sits beside it and plugs in at the same points.

## Quickstart deployment

![Quickstart architecture in one AWS account. Top row: SAP exception handling, with the Business Operations app, procedures, the function that starts the agent, a work queue, cases, and the function that finds new SAP exceptions, beside your use case. Middle row: the platform on Amazon Bedrock AgentCore, with Identity, Runtime, the Gateway holding your run checks and Policy, Memory, Observability and Amazon Bedrock. Below it, the SAP layer with the SAP access check, the AWS for SAP MCP Server and the optional SAP events bus, and the optional knowledge layer with the knowledge access check and Amazon Bedrock Knowledge Bases. SAP systems and company documents sit outside the account on the right](architecture.light.drawio.png)

1. A process owner works in the Business Operations app. New SAP exceptions become cases and
   wait in the work queue. The use case finds them on a schedule, or SAP sends them as events.
2. Your agent starts on Runtime, which only your use case can start, and calls a tool through
   the Gateway.
3. The Gateway runs your run checks and Policy. A refused call stops here.
4. The SAP access check lets through only what your use case has claimed.
5. The AWS for SAP MCP Server reads or changes SAP.

Your use case plugs in at five points:

- **A.** Your agent on Runtime.
- **B.** Your tools on the Gateway.
- **C.** Your sign-in groups in Identity.
- **D.** Your Policy permits.
- **E.** Your row in the SAP access list.

## Production deployment

![Production architecture: the quickstart figure with what production adds. Your company's sign-in outside the account feeds Identity. Runtime, the AWS for SAP MCP Server, the function that reads SAP and agent knowledge run in a VPC. The Gateway also enforces Policy and holds a personal data guardrail, and Amazon Bedrock adds a guardrail. The use case adds email to people through Amazon SES, a web firewall, containment and optional agent knowledge. A new audit and alarms row holds a key, AWS CloudTrail, sensitive-call alerts, an ops alerts topic that emails operators, and alarms. Optional extras have a dashed outline: a Gateway for people, more agents, agent knowledge, SAP events and email to people](architecture-production.drawio.png)

Production is the quickstart with these added. With `deployment.mode: production`, the platform
refuses to deploy until 1 to 7 are set. Items 8 to 10 belong to the use case: its own production
check covers them. The [production readiness plan](../../PRODUCTION_READINESS_PLAN.md) lists
what else to complete.

1. People sign in through your company's identity provider: Microsoft Entra ID, Okta or Ping.
   With Entra ID connected directly, there is no Amazon Cognito user pool.
2. Everything that runs agent code or reaches SAP runs in private subnets of a VPC: every
   runtime, the AWS for SAP MCP Servers, and the use case's functions that read SAP. They reach
   Amazon Bedrock, AgentCore and the other AWS services they use through VPC endpoints. Agent
   knowledge, when it is on, has a VPC of its own with no route out. Functions that call only
   AWS services, such as the app's API, stay outside a VPC: they reach nothing private there.
3. Policy enforces: a tool with no permit is refused.
4. A guardrail masks or blocks personal data on every tool call.
5. Every model call needs a guardrail.
6. AWS CloudTrail records every API call, a key encrypts the log, and sensitive calls raise an
   alert.
7. Alarms and alerts go to an ops topic that emails the operators.
8. The use case's containment stops unattended runs when an alarm fires.
9. The use case can email people through Amazon SES. Email is optional: without it,
   notifications go to a log and people see each case in the app.
10. AWS WAF protects the use case's app API.

Anything with a dashed outline is a feature you can turn on that production does not require: a
Gateway for people's own AI tools, more agents that talk agent to agent, agent knowledge, SAP
events, email to people, company documents, and signing in to SAP as the person. A deployment across more than
one AWS account is described in [Multi-account](../../MULTI_ACCOUNT.md).

## Changing the figures

`build.py` in this folder generates both figures, and its docstring gives the commands. The
production figure is the quickstart figure with bands added, so change the shared base once and
both stay aligned.
