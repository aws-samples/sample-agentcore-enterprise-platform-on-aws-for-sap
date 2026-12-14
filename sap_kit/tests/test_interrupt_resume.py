# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""A Strands interrupt raised before a write survives a new Agent on the same session, and the
resume runs the paused call's input unchanged: the behaviour ApprovalHook's pause and resume
rely on."""

import asyncio
import json

import pytest

pytest.importorskip("strands")
pytest.importorskip("ag_ui_strands")

from ag_ui.core import RunAgentInput, UserMessage
from ag_ui_strands import StrandsAgent
from strands import Agent, tool
from strands.hooks import BeforeToolCallEvent, HookProvider, HookRegistry
from strands.models import Model
from strands.session.file_session_manager import FileSessionManager

CALLS = []


@tool
def odata_update(
    service_name: str, entity_set: str, identifier_fields: dict, payload: dict
) -> str:
    CALLS.append(
        {
            "service_name": service_name,
            "entity_set": entity_set,
            "identifier_fields": identifier_fields,
            "payload": payload,
        }
    )
    return "updated"


ARGS = {
    "service_name": "API_BUSINESS_PARTNER",
    "entity_set": "A_SupplierCompany",
    "identifier_fields": {"Supplier": "10300001", "CompanyCode": "1010"},
    "payload": {"PaymentTerms": "NT30"},
}


class Scripted(Model):
    """Asks for odata_update until the conversation holds its result, then says done.

    Read from the messages, not counted: each Agent gets its own model, so a counter would
    start again on the resumed one."""

    def update_config(self, **kwargs): ...
    def get_config(self):
        return {}

    async def structured_output(self, *a, **k):
        raise NotImplementedError

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        answered = any(
            "toolResult" in block for m in messages for block in m["content"]
        )
        yield {"messageStart": {"role": "assistant"}}
        if not answered:
            yield {
                "contentBlockStart": {
                    "start": {"toolUse": {"toolUseId": "t-1", "name": "odata_update"}}
                }
            }
            yield {
                "contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(ARGS)}}}
            }
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            yield {"contentBlockDelta": {"delta": {"text": "done"}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}


class Gate(HookProvider):
    def register_hooks(self, registry: HookRegistry, **kwargs):
        registry.add_callback(BeforeToolCallEvent, self.gate)

    def gate(self, event):
        answer = event.interrupt(
            "sap-kit-approval", reason={"tool_use_id": event.tool_use["toolUseId"]}
        )
        # ag_ui_strands hands the paused interrupt() an envelope, {"response": payload}
        # (its README, "Human-in-the-loop"); Strands alone hands it the response itself.
        if isinstance(answer, dict) and set(answer) == {"response"}:
            answer = answer["response"]
        if answer != {"decision": "approved"}:
            event.cancel_tool = "denied"


def _agent(tmp_path):
    return Agent(
        model=Scripted(),
        tools=[odata_update],
        hooks=[Gate()],
        agent_id="probe",
        callback_handler=None,
        session_manager=FileSessionManager(session_id="s-1", storage_dir=str(tmp_path)),
    )


def test_the_interrupt_survives_a_new_agent_and_runs_the_paused_input(tmp_path):
    CALLS.clear()
    first = _agent(tmp_path)("change the terms")
    assert first.stop_reason == "interrupt" and CALLS == []
    (pending,) = first.interrupts
    resumed = _agent(tmp_path)(
        [
            {
                "interruptResponse": {
                    "interruptId": pending.id,
                    "response": {"decision": "approved"},
                }
            }
        ]
    )
    assert CALLS == [ARGS] and resumed.stop_reason == "end_turn"


def test_a_denial_runs_nothing(tmp_path):
    CALLS.clear()
    first = _agent(tmp_path)("change the terms")
    (pending,) = first.interrupts
    _agent(tmp_path)(
        [
            {
                "interruptResponse": {
                    "interruptId": pending.id,
                    "response": {"decision": "denied"},
                }
            }
        ]
    )
    assert CALLS == []


def _over_ag_ui(tmp_path, **fields):
    """One AG-UI run, built as the template's `_PerRunAgent` builds it: a new adapter whose
    thread holds a new Agent on the session. Its events, as JSON."""
    adapter = StrandsAgent(
        agent=Agent(model=Scripted(), callback_handler=None), name="probe"
    )
    adapter._agents_by_thread["s-1"] = _agent(tmp_path)
    run = RunAgentInput(**{"thread_id": "s-1", "messages": [], **fields})

    async def drain():
        return [
            e.model_dump(mode="json", by_alias=True, exclude_none=True)
            async for e in adapter.run(run)
        ]

    return asyncio.run(drain())


def test_the_ag_ui_run_finishes_on_the_interrupt_and_a_resume_runs_the_paused_input(
    tmp_path,
):
    CALLS.clear()
    events = _over_ag_ui(
        tmp_path,
        run_id="r-1",
        messages=[UserMessage(id="m-1", role="user", content="change the terms")],
    )
    finished = events[-1]
    assert finished["type"] == "RUN_FINISHED" and CALLS == []
    assert finished["outcome"]["type"] == "interrupt"
    (pending,) = finished["outcome"]["interrupts"]
    assert pending["reason"] == "sap-kit-approval"
    assert pending["metadata"]["reason"] == {"tool_use_id": "t-1"}
    resumed = _over_ag_ui(
        tmp_path,
        run_id="r-2",
        resume=[
            {
                "interruptId": pending["id"],
                "status": "resolved",
                "payload": {"decision": "approved"},
            }
        ],
    )
    assert CALLS == [ARGS]
    assert resumed[-1]["type"] == "RUN_FINISHED"
    assert resumed[-1]["outcome"]["type"] == "success"
