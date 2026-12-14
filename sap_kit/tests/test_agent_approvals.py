# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/agent/approvals.py: a write paused on a Strands interrupt, resumed as approved;
and gateway.py's headers."""

from __future__ import annotations

import asyncio
import json
import sys
import types

import pytest

from sap_kit import proposal
from sap_kit.agent import approvals, gateway

ARGS = {
    "service_name": "API_BUSINESS_PARTNER",
    "entity_set": "A_SupplierCompany",
    "identifier_fields": {"Supplier": "10300001", "CompanyCode": "1010"},
    "payload": {"PaymentTerms": "NT30"},
}
ALLOWED = {
    "API_BUSINESS_PARTNER": {
        "A_SupplierCompany": {
            "ops": ["update"],
            "key": ["Supplier", "CompanyCode"],
            "fields": ["PaymentTerms"],
        }
    },
    "API_SUPPLIERINVOICE_PROCESS_SRV": {
        "Release": {
            "ops": ["function_import"],
            "key": [],
            "fields": ["SupplierInvoice", "FiscalYear"],
        }
    },
}
RUN = {
    "run_id": "run-1",
    "session_id": "probe-s-1",
    "channel": "/runs/s-1",
    "person": "person-1",
    "subject": None,
}


def test_a_subject_run_supersedes_by_subject():
    run = {**RUN, "subject": {"kind": "vendor", "id": "10300001"}}
    assert approvals.subject_key(run) == "vendor/10300001"


def test_the_gateway_client_forwards_the_runs_headers_never_its_authorization(
    monkeypatch,
):
    seen = {}

    def requires_access_token(**_kw):
        return lambda fn: lambda: fn(access_token="tok")

    def streamablehttp_client(url, headers, sse_read_timeout):
        seen.update(headers)
        return "transport"

    class MCPClient:
        def __init__(self, factory, tool_filters):
            self.factory = factory

    for name, attrs in {
        "bedrock_agentcore.identity.auth": {
            "requires_access_token": requires_access_token
        },
        "mcp.client.streamable_http": {"streamablehttp_client": streamablehttp_client},
        "strands.tools.mcp": {"MCPClient": MCPClient},
    }.items():
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**attrs))
    monkeypatch.setenv("GATEWAY_CREDENTIAL_PROVIDER_NAME", "provider")
    monkeypatch.setenv("GATEWAY_URL", "https://gateway.example")
    client = gateway.gateway_client(
        ["sap-s4___odata_read"],
        headers={
            "x-audit-correlation-id": "run-1",
            "authorization": "Bearer stolen",
            "x-probe-run-grant": "",
        },
    )
    client.factory()
    assert seen == {"x-audit-correlation-id": "run-1", "Authorization": "Bearer tok"}


def test_the_gateway_client_without_headers_sends_only_its_token(monkeypatch):
    seen = {}
    for name, attrs in {
        "bedrock_agentcore.identity.auth": {
            "requires_access_token": lambda **_kw: (
                lambda fn: lambda: fn(access_token="tok")
            )
        },
        "mcp.client.streamable_http": {
            "streamablehttp_client": lambda url, headers, sse_read_timeout: seen.update(
                headers
            )
        },
        "strands.tools.mcp": {
            "MCPClient": lambda factory, tool_filters: types.SimpleNamespace(
                factory=factory
            )
        },
    }.items():
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**attrs))
    monkeypatch.setenv("GATEWAY_CREDENTIAL_PROVIDER_NAME", "provider")
    monkeypatch.setenv("GATEWAY_URL", "https://gateway.example")
    gateway.gateway_client(["sap-s4___odata_read"]).factory()
    assert seen == {"Authorization": "Bearer tok"}


def _fake_gateway_sdk(monkeypatch, seen):
    def requires_access_token(**_kw):
        def wrap(fn):
            def token():
                seen["vault"] = True
                return fn(access_token="tok")

            return token

        return wrap

    for name, attrs in {
        "bedrock_agentcore.identity.auth": {
            "requires_access_token": requires_access_token
        },
        "mcp.client.streamable_http": {
            "streamablehttp_client": lambda url, headers, sse_read_timeout: seen.update(
                headers=headers
            )
        },
        "strands.tools.mcp": {
            "MCPClient": lambda factory, tool_filters: types.SimpleNamespace(
                factory=factory, tool_filters=tool_filters
            )
        },
    }.items():
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**attrs))
    monkeypatch.setenv("GATEWAY_CREDENTIAL_PROVIDER_NAME", "provider")
    monkeypatch.setenv("GATEWAY_URL", "https://gateway.example")


def test_a_persons_bearer_replaces_the_vault_token(monkeypatch):
    seen = {}
    _fake_gateway_sdk(monkeypatch, seen)
    gateway.gateway_client(
        ["sap-s4___odata_read"],
        headers={"Authorization": "Bearer stolen"},
        bearer="person-token",
    ).factory()
    assert seen == {"headers": {"Authorization": "Bearer person-token"}}


def test_a_predicate_decides_each_tool(monkeypatch):
    seen = {}
    _fake_gateway_sdk(monkeypatch, seen)

    def permit(tool):
        return tool.mcp_tool.name.startswith("sap-s4___")

    client = gateway.gateway_client(permit)
    assert client.tool_filters == {"allowed": [permit]}
    client.factory()
    assert seen["vault"] is True


# A write the model asks for, gated by ApprovalHook, with a scripted model and session as in
# test_interrupt_resume.py.


def _strands():
    return pytest.importorskip("strands")


class _Sap:
    """The hook's `call`: reads answer the next rows; every call is recorded."""

    def __init__(self, *reads, fail_on=None):
        self.reads, self.calls, self.fail_on = list(reads), [], fail_on

    def __call__(self, name, arguments):
        self.calls.append((name, arguments))
        if name == self.fail_on:
            raise approvals.CallFailed("timed out")
        assert name.endswith("___odata_read"), name
        return json.dumps({"success": True, "data": self.reads.pop(0)})


class _Rows:
    """The hook's `call` over rows that follow the writes made: PaymentTerms is 0004 until a
    write in `made` sets it. Reads are recorded."""

    def __init__(self, made):
        self.made, self.calls = made, []

    def __call__(self, name, arguments):
        self.calls.append((name, arguments))
        supplier = arguments["filter"].split("Supplier eq '")[1].rstrip("'")
        terms = [
            m["payload"]["PaymentTerms"]
            for m in self.made
            if m["identifier_fields"]["Supplier"] == supplier
        ]
        rows = [{"PaymentTerms": (terms or ["0004"])[-1]}]
        return json.dumps({"success": True, "data": rows})


def _agent(
    tmp_path,
    sap,
    table,
    *,
    tool="sap-s4___odata_update",
    args=ARGS,
    made=None,
    uses=None,
    retry=False,
    on_write=None,
    **hook_options,
):
    """An Agent on the session whose model asks for `uses` ([(toolUseId, input)], default
    one call of `tool` with `args`) on each turn that asks for a change, then says done; with
    `retry`, it asks once more after a refusal."""
    strands = _strands()
    from strands.models import Model
    from strands.session.file_session_manager import FileSessionManager

    made = [] if made is None else made

    @strands.tool(name=tool)
    def write(
        service_name: str,
        entity_set: str = "",
        identifier_fields: dict | None = None,
        payload: dict | None = None,
        function_name: str = "",
        parameters: dict | None = None,
    ) -> str:
        """A SAP write."""
        made.append({k: v for k, v in locals().items() if v})
        if on_write:
            on_write()
        return json.dumps({"success": True})

    class Scripted(Model):
        def update_config(self, **kwargs): ...
        def get_config(self):
            return {}

        async def structured_output(self, *a, **k):
            raise NotImplementedError

        async def stream(self, messages, tool_specs=None, system_prompt=None, **kw):
            # Read from the messages, not counted: each Agent gets its own model.
            last = messages[-1]["content"]
            asked = [b["text"] for b in last if "text" in b]
            turn = sum(
                1 for m in messages if m["role"] == "user" and "text" in m["content"][0]
            )
            refused = "did not approve" in json.dumps(last)
            again = retry and refused and "t-9" not in json.dumps(messages)
            calls = (uses or [("t-1", args)]) if turn == 1 else [(f"t-1-{turn}", args)]
            yield {"messageStart": {"role": "assistant"}}
            if (asked and "?" not in asked[0]) or again:
                for use_id, use_args in [("t-9", args)] if again else calls:
                    start = {"toolUse": {"toolUseId": use_id, "name": tool}}
                    yield {"contentBlockStart": {"start": start}}
                    delta = {"toolUse": {"input": json.dumps(use_args)}}
                    yield {"contentBlockDelta": {"delta": delta}}
                    yield {"contentBlockStop": {}}
                yield {"messageStop": {"stopReason": "tool_use"}}
            else:
                yield {"contentBlockDelta": {"delta": {"text": "done"}}}
                yield {"contentBlockStop": {}}
                yield {"messageStop": {"stopReason": "end_turn"}}

    hook = approvals.ApprovalHook(
        run=RUN,
        table=table,
        targets=["sap-s4"],
        allowed=ALLOWED,
        call=sap,
        **hook_options,
    )
    agent = strands.Agent(
        model=Scripted(),
        tools=[write],
        hooks=[hook],
        agent_id="probe",
        callback_handler=None,
        session_manager=FileSessionManager(session_id="s-1", storage_dir=str(tmp_path)),
    )
    agent.approval_hook = hook
    return agent


def _said(agent) -> str:
    """The text of the write tool's result, as the model read it."""
    return " ".join(
        part.get("text", "")
        for m in agent.messages
        for block in m["content"]
        if "toolResult" in block
        for part in block["toolResult"]["content"]
    )


def _resume(agent, pending, response):
    return agent(
        [{"interruptResponse": {"interruptId": pending.id, "response": response}}]
    )


PID = approvals.proposal_id_for("t-1")
APPROVED = {
    "response": {"decision": "approved", "option_id": "apply", "proposal_id": PID}
}


def test_a_write_pauses_on_one_stored_proposal(tmp_path, fake_table):
    table, sap, made = fake_table("proposal_id"), _Sap([{"PaymentTerms": "0004"}]), []
    result = _agent(tmp_path, sap, table, made=made)("change the terms")
    assert result.stop_reason == "interrupt" and made == []
    (pending,) = result.interrupts
    (item,) = table.items.values()
    assert set(item) <= set(approvals.PROPOSAL_ATTRIBUTES)
    assert item["proposal_id"] == approvals.proposal_id_for("t-1")
    assert item["tool_use_id"] == "t-1" and item["interrupt_id"] == pending.id
    (option,) = item["options"]
    assert option["digest"] == proposal.call_digest("odata_update", ARGS)
    assert option["write"]["fields"] == [
        {"name": "PaymentTerms", "proposed": "NT30", "current": "0004"}
    ]
    assert pending.name == approvals.INTERRUPT
    assert pending.reason["proposal_id"] == item["proposal_id"]
    assert [name for name, _ in sap.calls] == ["sap-s4___odata_read"]


def test_the_proposal_id_is_a_version_5_uuid_of_the_tool_use():
    pid = approvals.proposal_id_for("t-1")
    assert pid == approvals.proposal_id_for("t-1") != approvals.proposal_id_for("t-2")
    assert pid.startswith("proposal-") and pid[len("proposal-") + 14] == "5"


def test_an_approved_resume_rereads_writes_once_and_reads_back(tmp_path, fake_table):
    table, made = fake_table("proposal_id"), []
    sap = _Sap(
        [{"PaymentTerms": "0004"}],
        [{"PaymentTerms": "0004"}],
        [{"PaymentTerms": "NT30"}],
    )
    first = _agent(tmp_path, sap, table, made=made)("change the terms")
    (pending,) = first.interrupts
    resumed = _agent(tmp_path, sap, table, made=made)
    result = _resume(resumed, pending, APPROVED)
    assert result.stop_reason == "end_turn"
    assert table.calls == ["PutItem"]  # the resume stores nothing
    assert made == [ARGS]
    assert [name for name, _ in sap.calls] == ["sap-s4___odata_read"] * 3
    assert sap.calls[1][1]["filter"] == (
        "CompanyCode eq '1010' and Supplier eq '10300001'"
    )
    assert "now holds PaymentTerms = NT30" in _said(resumed)
    assert f"People approved this write on proposal {PID}." in _said(resumed)


def test_a_row_that_changed_since_the_proposal_is_stale(tmp_path, fake_table):
    table, made = fake_table("proposal_id"), []
    sap = _Sap([{"PaymentTerms": "0004"}], [{"PaymentTerms": "0001"}])
    (pending,) = _agent(tmp_path, sap, table, made=made)("change the terms").interrupts
    resumed = _agent(tmp_path, sap, table, made=made)
    _resume(resumed, pending, APPROVED)
    assert made == [] and "stale" in _said(resumed)


def test_a_write_outside_the_allowlist_is_cancelled_before_any_proposal(
    tmp_path, fake_table
):
    table, sap, made = fake_table("proposal_id"), _Sap(), []
    args = {**ARGS, "payload": {"Currency": "EUR"}}
    agent = _agent(tmp_path, sap, table, args=args, made=made)
    assert agent("change the currency").stop_reason == "end_turn"
    assert table.items == {} and made == [] and sap.calls == []
    assert "may not change Currency" in _said(agent)


def test_a_write_on_a_system_the_agent_does_not_write_is_cancelled(
    tmp_path, fake_table
):
    table, sap, made = fake_table("proposal_id"), _Sap(), []
    agent = _agent(tmp_path, sap, table, tool="sap-s9___odata_update", made=made)
    agent("change the terms")
    assert table.items == {} and made == [] and "sap-s9" in _said(agent)


@pytest.mark.parametrize(
    "response",
    [
        {"response": {"decision": "denied"}},
        {"cancelled": True},
        APPROVED["response"],  # not in the adapter's envelope
        {
            "response": {
                **APPROVED["response"],
                "proposal_id": approvals.proposal_id_for("t-2"),
            }
        },
        {
            "response": {"decision": "approved", "option_id": "apply"}
        },  # names no proposal
        {"response": {"decision": "approved", "option_id": "other"}},
        {"response": "approved"},
    ],
)
def test_anything_but_an_approval_makes_no_call(tmp_path, fake_table, response):
    table, made = fake_table("proposal_id"), []
    sap = _Sap([{"PaymentTerms": "0004"}])
    (pending,) = _agent(tmp_path, sap, table, made=made)("change the terms").interrupts
    resumed = _agent(tmp_path, sap, table, made=made)
    _resume(resumed, pending, response)
    assert made == [] and len(sap.calls) == 1
    assert "did not approve" in _said(resumed)


def test_a_first_read_that_fails_proposes_nothing(tmp_path, fake_table):
    table, made = fake_table("proposal_id"), []
    sap = _Sap(fail_on="sap-s4___odata_read")
    agent = _agent(tmp_path, sap, table, made=made)
    assert agent("change the terms").stop_reason == "end_turn"
    assert table.items == {} and made == [] and "timed out" in _said(agent)


def test_a_wrong_read_back_is_reported(tmp_path, fake_table):
    table, made = fake_table("proposal_id"), []
    sap = _Sap(
        [{"PaymentTerms": "0004"}],
        [{"PaymentTerms": "0004"}],
        [{"PaymentTerms": "0004"}],
    )
    (pending,) = _agent(tmp_path, sap, table, made=made)("change the terms").interrupts
    resumed = _agent(tmp_path, sap, table, made=made)
    _resume(resumed, pending, APPROVED)
    assert made == [ARGS]
    assert "reads back differently for PaymentTerms" in _said(resumed)


FI = {
    "service_name": "API_SUPPLIERINVOICE_PROCESS_SRV",
    "function_name": "Release",
    "parameters": {"SupplierInvoice": "5100000001", "FiscalYear": "2026"},
}


def test_a_function_import_pauses_and_runs_with_no_row_to_read(tmp_path, fake_table):
    table, sap, made = fake_table("proposal_id"), _Sap(), []
    tool = "sap-s4___odata_function_import"
    first = _agent(tmp_path, sap, table, tool=tool, args=FI, made=made)("release it")
    (pending,) = first.interrupts
    (item,) = table.items.values()
    assert item["options"][0]["digest"] == proposal.call_digest(
        "odata_function_import", FI
    )
    resumed = _agent(tmp_path, sap, table, tool=tool, args=FI, made=made)
    _resume(resumed, pending, APPROVED)
    assert made == [FI] and sap.calls == []


def _over_ag_ui(tmp_path, sap, table, made, uses=None, retry=False, **fields):
    """One AG-UI run as the template's `_PerRunAgent` makes it: a new adapter whose thread
    holds a new Agent on the session, the input completed by `completing_resume`, and any
    `cancelling_input` run first. Its events, as JSON."""
    pytest.importorskip("ag_ui_strands")
    from ag_ui.core import RunAgentInput
    from ag_ui_strands import StrandsAgent

    template = _strands().Agent(model=_agent(tmp_path, sap, table).model)
    adapter = StrandsAgent(agent=template, name="probe")
    agent = _agent(tmp_path, sap, table, made=made, uses=uses, retry=retry)
    adapter._agents_by_thread["s-1"] = agent
    given = RunAgentInput(**{"thread_id": "s-1", "messages": [], **fields})
    given = approvals.completing_resume(agent, given)

    async def drain(run_input):
        return [
            e.model_dump(mode="json", by_alias=True, exclude_none=True)
            async for e in adapter.run(run_input)
        ]

    cancel = approvals.cancelling_input(agent, given)
    if cancel is not None:
        asyncio.run(drain(cancel))
    return asyncio.run(drain(given))


def _ask(tmp_path, sap, table, made, **extra):
    from ag_ui.core import UserMessage

    pytest.importorskip("ag_ui_strands")
    message = UserMessage(id="m-1", role="user", content="change the terms")
    return _over_ag_ui(
        tmp_path, sap, table, made, run_id="r-1", messages=[message], **extra
    )


def test_the_ledgers_resume_input_resumes_the_write_over_ag_ui(
    tmp_path, fake_table, runs
):
    """The run as the invoker starts it: the ledger's resume input on the same thread."""
    pytest.importorskip("ag_ui_strands")
    store = runs("approval_store")
    table, made = fake_table("proposal_id"), []
    sap = _Sap(
        [{"PaymentTerms": "0004"}],
        [{"PaymentTerms": "0004"}],
        [{"PaymentTerms": "NT30"}],
    )
    outcome = _ask(tmp_path, sap, table, made)[-1]["outcome"]
    assert outcome["type"] == "interrupt" and made == []
    (shown,) = outcome["interrupts"]
    (item,) = table.items.values()
    assert shown["reason"] == approvals.INTERRUPT
    assert shown["metadata"]["reason"]["proposal_id"] == item["proposal_id"]
    item |= {"decision": "approved", "option_id": "apply"}
    resume = store.resume_event(item, "r-2")["resume"]
    resumed = _over_ag_ui(tmp_path, sap, table, made, run_id="r-2", resume=resume)
    assert made == [ARGS] and resumed[-1]["outcome"]["type"] == "success"


def test_a_denial_resumes_the_run_and_nothing_is_called(tmp_path, fake_table, runs):
    pytest.importorskip("ag_ui_strands")
    store = runs("approval_store")
    table, made = fake_table("proposal_id"), []
    sap = _Sap([{"PaymentTerms": "0004"}])
    _ask(tmp_path, sap, table, made)
    (item,) = table.items.values()
    resume = store.resume_event(item | {"decision": "denied"}, "r-2")["resume"]
    resumed = _over_ag_ui(tmp_path, sap, table, made, run_id="r-2", resume=resume)
    assert resumed[-1]["outcome"]["type"] == "success"
    assert made == [] and len(sap.calls) == 1
    said = json.dumps(resumed)
    assert "did not approve" in said


def test_a_new_message_on_a_paused_thread_cancels_the_write_and_runs(
    tmp_path, fake_table
):
    pytest.importorskip("ag_ui_strands")
    from ag_ui.core import UserMessage

    table, made = fake_table("proposal_id"), []
    sap = _Sap([{"PaymentTerms": "0004"}])
    _ask(tmp_path, sap, table, made)
    other = UserMessage(id="m-2", role="user", content="never mind; who is 10300001?")
    events = _over_ag_ui(
        tmp_path, sap, table, made, retry=True, run_id="r-2", messages=[other]
    )
    assert events[-1]["type"] == "RUN_FINISHED"
    assert events[-1]["outcome"]["type"] == "success"
    assert made == [] and len(sap.calls) == 1 and len(table.items) == 1


def test_a_thread_with_nothing_paused_needs_no_cancel(tmp_path, fake_table):
    pytest.importorskip("ag_ui_strands")
    from ag_ui.core import RunAgentInput

    agent = _agent(tmp_path, _Sap(), fake_table("proposal_id"))
    given = RunAgentInput(
        thread_id="s-1",
        run_id="r-1",
        messages=[],
        tools=[],
        context=[],
        state=None,
        forwarded_props=None,
    )
    assert approvals.cancelling_input(agent, given) is None


def test_a_resume_is_never_cancelled(tmp_path, fake_table):
    pytest.importorskip("ag_ui_strands")
    from ag_ui.core import RunAgentInput

    table, sap, made = fake_table("proposal_id"), _Sap([{"PaymentTerms": "0004"}]), []
    (pending,) = _agent(tmp_path, sap, table, made=made)("change the terms").interrupts
    agent = _agent(tmp_path, sap, table, made=made)
    resume = [{"interruptId": pending.id, "status": "resolved", "payload": {}}]
    given = RunAgentInput.model_validate(
        {
            "threadId": "s-1",
            "runId": "r-2",
            "messages": [],
            "tools": [],
            "context": [],
            "state": None,
            "resume": resume,
        }
    )
    assert approvals.cancelling_input(agent, given) is None
    cancel = approvals.cancelling_input(
        agent, given.model_copy(update={"resume": None})
    )
    assert [(e.interrupt_id, e.status) for e in cancel.resume] == [
        (pending.id, "cancelled")
    ]
    assert cancel.messages == [] and cancel.run_id == "r-2"


def test_the_mcp_call_returns_the_answers_text_and_raises_on_an_error():
    class Client:
        def __init__(self, status):
            self.status, self.seen = status, []

        def call_tool_sync(self, tool_use_id, name, arguments):
            self.seen.append((name, arguments))
            return {"status": self.status, "content": [{"text": "rows"}]}

    ok = Client("success")
    assert approvals.mcp_call(ok)("sap-s4___odata_read", {"top": 2}) == "rows"
    assert ok.seen == [("sap-s4___odata_read", {"top": 2})]
    with pytest.raises(approvals.CallFailed, match="rows"):
        approvals.mcp_call(Client("error"))("sap-s4___odata_read", {})


ARGS_2 = {**ARGS, "identifier_fields": {"Supplier": "10300002", "CompanyCode": "1010"}}


def test_two_writes_in_one_turn_resume_with_the_one_approved(
    tmp_path, fake_table, runs, monkeypatch
):
    pytest.importorskip("ag_ui_strands")
    store = runs("approval_store")
    ticks = iter(range(1, 1000))
    real = approvals.time.time
    monkeypatch.setattr(approvals.time, "time", lambda: real() + next(ticks))
    table, made = fake_table("proposal_id"), []
    sap = _Rows(made)
    uses = [("t-1", ARGS), ("t-2", ARGS_2)]
    outcome = _ask(tmp_path, sap, table, made, uses=uses)[-1]["outcome"]
    assert outcome["type"] == "interrupt" and len(outcome["interrupts"]) == 2
    newest, older = sorted(table.items.values(), key=lambda i: -i["created_at"])
    assert store.status(table, older) == "superseded"
    item = newest | {"decision": "approved", "option_id": "apply"}
    resume = store.resume_event(item, "r-2")["resume"]
    events = _over_ag_ui(
        tmp_path, sap, table, made, uses=uses, run_id="r-2", resume=resume
    )
    assert "RUN_ERROR" not in json.dumps(events)
    assert events[-1]["outcome"]["type"] == "success"
    wanted = ARGS if newest["tool_use_id"] == "t-1" else ARGS_2
    assert made == [wanted] and len(table.items) == 2


def test_a_resume_cancels_every_other_open_interrupt(tmp_path, fake_table):
    pytest.importorskip("ag_ui_strands")
    from ag_ui.core import RunAgentInput

    table, made = fake_table("proposal_id"), []
    uses = [("t-1", ARGS), ("t-2", ARGS_2)]
    first = _agent(tmp_path, _Rows(made), table, made=made, uses=uses)("change both")
    one, other = first.interrupts
    agent = _agent(tmp_path, _Rows(made), table, made=made, uses=uses)
    given = RunAgentInput.model_validate(
        {
            "threadId": "s-1",
            "runId": "r-2",
            "messages": [],
            "tools": [],
            "context": [],
            "state": None,
            "resume": [{"interruptId": one.id, "status": "resolved", "payload": {}}],
        }
    )
    done = approvals.completing_resume(agent, given)
    assert [(e.interrupt_id, e.status) for e in done.resume] == [
        (one.id, "resolved"),
        (other.id, "cancelled"),
    ]
    assert approvals.completing_resume(agent, done) is done


def test_a_resume_whose_first_read_was_lost_is_stale(tmp_path, fake_table):
    table, made = fake_table("proposal_id"), []
    sap = _Rows(made)
    (pending,) = _agent(tmp_path, sap, table, made=made)("change the terms").interrupts
    resumed = _agent(tmp_path, sap, table, made=made)
    resumed.state.delete(f"{approvals.INTERRUPT}:t-1")
    _resume(resumed, pending, APPROVED)
    assert made == [] and "stale" in _said(resumed)


def test_a_run_that_answers_a_refusal_proposes_nothing_new(tmp_path, fake_table):
    table, made = fake_table("proposal_id"), []
    sap = _Rows(made)
    (pending,) = _agent(tmp_path, sap, table, made=made)("change the terms").interrupts
    resumed = _agent(tmp_path, sap, table, made=made, retry=True)
    result = _resume(resumed, pending, {"cancelled": True})
    assert result.stop_reason == "end_turn" and not result.interrupts
    assert made == [] and len(table.items) == 1
    assert "No new SAP write" in _said(resumed)
    # The next turn on the same agent proposes again.
    again = resumed("change the terms again")
    assert again.stop_reason == "interrupt" and len(table.items) == 2


def test_an_unattended_write_goes_to_the_gateway_with_no_proposal(tmp_path, fake_table):
    table, sap, made, seen = fake_table("proposal_id"), _Sap(), [], []

    def alone(target, write):
        seen.append((target, write["op"], write["key"]))
        return True

    agent = _agent(tmp_path, sap, table, made=made, unattended=alone)
    assert agent("change the terms").stop_reason == "end_turn"
    assert made == [ARGS] and table.items == {} and sap.calls == []
    assert seen == [("sap-s4", "update", ARGS["identifier_fields"])]


@pytest.mark.parametrize(
    "alone", [lambda t, w: False, lambda t, w: 1 / 0], ids=["no", "raises"]
)
def test_a_write_the_predicate_does_not_leave_alone_pauses(tmp_path, fake_table, alone):
    table, made = fake_table("proposal_id"), []
    sap = _Sap([{"PaymentTerms": "0004"}])
    agent = _agent(tmp_path, sap, table, made=made, unattended=alone)
    assert agent("change the terms").stop_reason == "interrupt"
    assert made == [] and len(table.items) == 1


def test_a_call_asked_once_is_never_unattended(tmp_path, fake_table):
    table, made = fake_table("proposal_id"), []
    sap = _Sap([{"PaymentTerms": "0004"}])
    no = _agent(tmp_path, sap, table, made=made, unattended=lambda t, w: False)
    (pending,) = no("change the terms").interrupts
    resumed = _agent(tmp_path, sap, table, made=made, unattended=lambda t, w: True)
    _resume(resumed, pending, {"response": {"decision": "denied"}})
    assert made == [] and "did not approve" in _said(resumed)


def test_an_unattended_predicate_never_admits_a_write_outside_the_allowlist(
    tmp_path, fake_table
):
    table, sap, made = fake_table("proposal_id"), _Sap(), []
    args = {**ARGS, "payload": {"Currency": "EUR"}}
    agent = _agent(
        tmp_path, sap, table, args=args, made=made, unattended=lambda t, w: True
    )
    agent("change the currency")
    assert (
        made == [] and table.items == {} and "may not change Currency" in _said(agent)
    )


def test_an_aliased_bare_tool_is_gated_as_its_gateway_name(tmp_path, fake_table):
    table, made = fake_table("proposal_id"), []
    sap = _Sap([{"PaymentTerms": "0004"}])
    agent = _agent(
        tmp_path,
        sap,
        table,
        tool="odata_update",
        made=made,
        aliases={"odata_update": "sap-s4___odata_update"},
    )
    assert agent("change the terms").stop_reason == "interrupt" and made == []
    (item,) = table.items.values()
    assert item["target"] == "sap-s4"


def test_the_hook_says_which_call_goes_through_on_an_approval(tmp_path, fake_table):
    table, made, during = fake_table("proposal_id"), [], []
    sap = _Sap(
        [{"PaymentTerms": "0004"}],
        [{"PaymentTerms": "0004"}],
        [{"PaymentTerms": "NT30"}],
    )
    (pending,) = _agent(tmp_path, sap, table, made=made)("change the terms").interrupts
    resumed = None

    def check():
        during.append(resumed.approval_hook.approved("t-1"))

    resumed = _agent(tmp_path, sap, table, made=made, on_write=check)
    assert not resumed.approval_hook.approved("t-1")
    _resume(resumed, pending, APPROVED)
    assert during == [True] and not resumed.approval_hook.approved("t-1")


def test_an_unattended_call_is_not_one_people_approved(tmp_path, fake_table):
    table, made, during = fake_table("proposal_id"), [], []
    agent = None

    def check():
        during.append(agent.approval_hook.approved("t-1"))

    agent = _agent(
        tmp_path,
        _Sap(),
        table,
        made=made,
        on_write=check,
        unattended=lambda t, w: True,
    )
    agent("change the terms")
    assert during == [False]
