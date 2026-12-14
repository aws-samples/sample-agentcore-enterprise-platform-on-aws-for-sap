# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""hello-sap's agent: it answers from the SAP systems its claim reads, and writes nothing.

`deploy.sh usecase run hello-sap ask "QUESTION"` (ops.py) and verify.py call this runtime as
the use case's reader client. Memory keeps each conversation under `uc-hello-sap:`, for the
person a trusted client names in the delegated-identity header (`kit/identity.py`), else for
the reader itself. The agent streams AG-UI events back on the response. Its tools are the SAP
layer's reads on those systems (`AGENT_TOOLS`, from stack.py), through the shared Gateway as
the reader.

`kit/` links into sap_kit/; see the Dockerfile. Change the prompt or the tools here and in
stack.py; a fix to the kit belongs in sap_kit/agent/.
"""

import logging
import os
import uuid

from ag_ui.core import RunAgentInput, RunErrorEvent
from ag_ui_strands import StrandsAgent
from bedrock_agentcore.memory.integrations.strands.config import AgentCoreMemoryConfig
from bedrock_agentcore.memory.integrations.strands.session_manager import (
    AgentCoreMemorySessionManager,
)
from bedrock_agentcore.runtime import BedrockAgentCoreApp, RequestContext
from botocore.exceptions import ClientError
from kit import run_events
from kit.gateway import gateway_client
from kit.identity import acting_subject, to_memory_actor_id
from strands import Agent
from strands.models import BedrockModel

logger = logging.getLogger(__name__)
app = BedrockAgentCoreApp()

SYSTEM_PROMPT = (
    "You are the assistant of hello-sap, an SAP use case. Answer from the SAP systems your "
    "tools read, and name the service and the entity each answer comes from. You can read "
    "SAP and cannot change it: when asked to change something, say so."
)


class _SessionManager(AgentCoreMemorySessionManager):
    """The SDK's session and agent reads fall back to the legacy actor ids `session_<id>`
    and `agent_<id>` when the runtime's own actor has none, which is every new session.
    The runtime role may touch only actor ids under `uc-<name>:`, so that lookup is denied
    and the run would fail before its first turn. Nothing of this agent's is under a
    legacy id, so a denied lookup means "not found". The SDK logs the denial at ERROR.
    """

    def read_session(self, *args, **kwargs):
        return _absent_if_denied(super().read_session, *args, **kwargs)

    def read_agent(self, *args, **kwargs):
        return _absent_if_denied(super().read_agent, *args, **kwargs)


def _absent_if_denied(read, *args, **kwargs):
    try:
        return read(*args, **kwargs)
    except ClientError as err:
        if err.response.get("Error", {}).get("Code") != "AccessDeniedException":
            raise
        return None


class _Model(BedrockModel):
    """An Amazon Bedrock model that logs a failed call and remembers it. Strands stops the run on
    such a failure, and ag_ui_strands then ends it in a RUN_ERROR carrying the exception's text,
    or, in releases before 0.4, as a success with no answer."""

    failed: str | None = None

    async def stream(self, *args, **kwargs):
        try:
            async for event in super().stream(*args, **kwargs):
                yield event
        except Exception as err:
            self.failed = type(err).__name__
            logger.exception("The model call failed")
            raise


def _model() -> _Model:
    # The runtime injects a published guardrail version when the platform requires one,
    # and IAM refuses inference without it.
    guardrail = (
        {
            "guardrail_id": os.environ["GUARDRAIL_ID"],
            "guardrail_version": os.environ["GUARDRAIL_VERSION"],
        }
        if os.environ.get("GUARDRAIL_ID")
        else {}
    )
    # No temperature: current Claude models refuse the parameter.
    return _Model(model_id=os.environ["MODEL_ID"], **guardrail)


def _agent(subject: str, session_id: str) -> Agent:
    return Agent(
        name="sap_agent",
        system_prompt=SYSTEM_PROMPT,
        tools=[gateway_client(os.environ["AGENT_TOOLS"].split(","))],
        model=_model(),
        session_manager=_SessionManager(
            agentcore_memory_config=AgentCoreMemoryConfig(
                memory_id=os.environ["MEMORY_ID"],
                session_id=session_id,
                actor_id=to_memory_actor_id(subject),
            ),
            region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
        ),
    )


class _PerRunAgent(StrandsAgent):
    """A Strands agent built per run, for this person and this session."""

    def __init__(self, subject: str, session_id: str):
        self._subject = subject
        self._session_id = session_id
        super().__init__(
            agent=Agent(model=_model(), system_prompt=SYSTEM_PROMPT),
            name="sap_agent",
            description="hello-sap: reads SAP",
        )

    async def run(self, input_data: RunAgentInput):
        thread_id = input_data.thread_id or "default"
        agent = _agent(self._subject, self._session_id)
        self._agents_by_thread[thread_id] = agent
        # The adapter hands RunAgentInput.context to the model as a user message, and a
        # client's context is not the person's turn.
        input_data = input_data.model_copy(update={"context": []})
        async for event in super().run(input_data):
            kind = getattr(event, "type", None)
            if kind == "RAW":
                # Untranslated Strands events, each model call's metadata and guardrail
                # trace among them: they reach neither the client nor the run's channel.
                continue
            if kind == "RUN_ERROR":
                # The adapter's message is the exception's own text; invocations() logs it
                # and gives the person a correlation id instead.
                raise RuntimeError(f"the run failed ({getattr(event, 'message', '')})")
            if kind == "RUN_FINISHED" and agent.model.failed:
                # Logged by _Model; invocations() turns this into a RUN_ERROR.
                raise RuntimeError(f"the model call failed ({agent.model.failed})")
            yield event


@app.entrypoint
async def invocations(payload: dict, context: RequestContext):
    publisher = None

    def out(event) -> dict:
        body = event.model_dump(mode="json", by_alias=True, exclude_none=True)
        if publisher is not None:
            publisher.publish(body)
        return body

    try:
        input_data = RunAgentInput.model_validate(payload)
        run = (input_data.forwarded_props or {}).get("run") or {}
        publisher = run_events.publisher(
            str(run.get("channel") or ""), input_data.run_id
        )
        subject = acting_subject(context.request_headers or {})
        agent = _PerRunAgent(subject, input_data.thread_id)
        async for event in agent.run(input_data):
            if event is not None:
                yield out(event)
    except Exception:
        # Details stay in the runtime's log; the person gets a correlation id.
        correlation_id = uuid.uuid4().hex
        logger.exception("Agent run failed (correlation_id=%s)", correlation_id)
        yield out(
            RunErrorEvent(
                message=f"The agent stopped (correlation id: {correlation_id})",
                code="INTERNAL_ERROR",
            )
        )
    finally:
        if publisher is not None:
            publisher.close()


if __name__ == "__main__":
    app.run()
