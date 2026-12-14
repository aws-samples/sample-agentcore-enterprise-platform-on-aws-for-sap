# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""How an agent's SAP write waits for people: a Strands interrupt, raised before the write.

The model calls a SAP write tool itself. `ApprovalHook` gates every `<target>___odata_update`,
`odata_create` and `odata_function_import` call before it runs: it refuses one outside the use
case's allowlist, reads the row for an update or a create, and `ask()` stores the write as a proposal with one option,
`apply`, and pauses the run on the INTERRUPT. The run ends with an interrupt outcome naming the
proposal, which the web app shows. People decide on the web app's card; the invoker then
resumes the run on the same thread with the decision, and, for an option with a write, the
grant for exactly that write (`sap_kit/approvals.py`). Strands runs the hook again on the
paused call: the approval comes back from the interrupt and the hook lets the one call through
unchanged; for an update or a create it first reads the row again, refusing when it changed
since the proposal, and reads it back after. A function import has no row to read. A
typed tool asks the same way with its ToolContext: `ask(tool_context, options, ...)`, then
makes its own call.

The agent's role may only put an item with PROPOSAL_ATTRIBUTES (`sap_kit/approvals.py`,
grant_agent); the decision belongs to the approvals API. IAM cannot require the item to be
new, so that put can replace a stored proposal, which drops its decision and reopens it; the
approvals API and the invoker log each decision where the agent cannot write.

Linked into the image's `kit/` beside `proposal.py`, its one import; Strands is imported
where it is used, so the CDK app imports this module for its attributes.
"""

from __future__ import annotations

import json
import re
import time
import uuid

from . import proposal

INTERRUPT = "sap-kit-approval"
NAMESPACE = uuid.UUID("6f1d0a52-3c1e-5b7a-9e64-1b2c3d4e5f60")
PROPOSAL_PREFIX = "proposal-"
PROPOSAL_ATTRIBUTES = (
    "proposal_id",
    "subject_key",
    "created_at",
    "session_id",
    "channel",
    "person",
    "subject",
    "target",
    "options",
    "tool_use_id",
    "interrupt_id",
)
_TARGET = re.compile(r"sap-[A-Za-z0-9-]+")
_KEYED = ("update", "create")


class CallFailed(Exception):
    """A Gateway call that failed or was refused; its message says why."""


def subject_key(run: dict) -> str:
    """What a newer proposal supersedes by: the run's subject, else its session."""
    subject = run.get("subject") or {}
    if subject.get("kind") and subject.get("id"):
        return f"{subject['kind']}/{subject['id']}"
    return f"session/{run['session_id']}"


def proposal_id_for(tool_use_id: str) -> str:
    """One proposal per tool call, so the hook run again on a resume names the same one."""
    return PROPOSAL_PREFIX + str(uuid.uuid5(NAMESPACE, tool_use_id))


def ask(
    interruptible,
    options,
    *,
    tool_use_id: str,
    target: str,
    table,
    run: dict,
    now_ms: int | None = None,
) -> dict | None:
    """Pause the run for people's decision on `options`; the approved option, or None.

    `interruptible` is the hook's event or a tool's ToolContext. The first time, the interrupt
    pauses the run and the proposal is stored with the interrupt's id, which the invoker's
    resume names; on the resume the interrupt returns the answer and nothing is stored. The
    answer is ag_ui_strands' envelope, `{"response": {"decision", "option_id",
    "proposal_id"}}`; one naming another proposal, a cancellation or anything else is a
    denial.
    """
    from strands.interrupt import InterruptException

    if not isinstance(target, str) or not _TARGET.fullmatch(target):
        raise ValueError("target must be a SAP target, sap-<system>")
    opts = proposal.narrow_options(options)
    pid = proposal_id_for(tool_use_id)
    try:
        answer = interruptible.interrupt(
            INTERRUPT, reason={"proposal_id": pid, "target": target, "options": opts}
        )
    except InterruptException as pause:
        item = {
            "proposal_id": pid,
            "subject_key": subject_key(run),
            "created_at": int(now_ms if now_ms is not None else time.time() * 1000),
            "session_id": run["session_id"],
            "channel": run.get("channel") or "",
            "person": run.get("person") or "",
            "target": target,
            "options": opts,
            "tool_use_id": tool_use_id,
            "interrupt_id": pause.interrupt.id,
        }
        if run.get("subject"):
            item["subject"] = run["subject"]
        try:
            table.put_item(
                Item=item, ConditionExpression="attribute_not_exists(proposal_id)"
            )
        except Exception as error:
            code = (getattr(error, "response", None) or {}).get("Error", {}).get("Code")
            if code != "ConditionalCheckFailedException":
                raise
        raise
    response = answer.get("response") if isinstance(answer, dict) else None
    if not isinstance(response, dict) or response.get("decision") != "approved":
        return None
    if response.get("proposal_id") != pid:
        return None
    try:
        return proposal.option(opts, response.get("option_id"))
    except KeyError:
        return None


def _open_interrupts(agent) -> list[str]:
    """The ids of the interrupts `agent`'s session waits on. Strands has no public accessor
    for them; this reads `_interrupt_state`, as ag_ui_strands does (agent.py l.5458)."""
    state = getattr(agent, "_interrupt_state", None)
    if not getattr(state, "activated", False):
        return []
    return [i for i, x in state.interrupts.items() if x.response is None]


def _with_resume(input_data, resume: list):
    return type(input_data).model_validate(
        {**input_data.model_dump(mode="json", by_alias=True), "resume": resume}
    )


def completing_resume(agent, input_data):
    """A resume input with every other interrupt the session waits on cancelled; any other
    input as it is.

    The invoker's resume answers one interrupt, but one turn can pause on several writes,
    and ag_ui_strands refuses a resume that leaves one open (PARTIAL_RESUME, agent.py
    l.1591-1640). The invoker closes their proposals as superseded (`run_invoker.py`).
    """
    if not input_data.resume:
        return input_data
    named = {entry.interrupt_id for entry in input_data.resume}
    rest = [i for i in _open_interrupts(agent) if i not in named]
    if not rest:
        return input_data
    dumped = input_data.model_dump(mode="json", by_alias=True)["resume"]
    return _with_resume(
        input_data,
        [*dumped, *({"interruptId": i, "status": "cancelled"} for i in rest)],
    )


def cancelling_input(agent, input_data):
    """The AG-UI input that cancels every interrupt `agent`'s session is paused on before a
    new turn, or None for a resume or a thread with nothing paused.

    ag_ui_strands refuses a new turn on a paused thread (PENDING_INTERRUPTS), and on a resume
    it hands Strands only the interrupt responses, never the turn's message
    (ag_ui_strands/agent.py l.6215-6217), so the cancel runs first and the turn after it. The
    gate takes a cancellation as a denial, so nothing is written. Strands has no public
    accessor for the paused interrupts (`_open_interrupts`).
    """
    ids = [] if input_data.resume else _open_interrupts(agent)
    if not ids:
        return None
    cancel = _with_resume(
        input_data, [{"interruptId": i, "status": "cancelled"} for i in ids]
    )
    return cancel.model_copy(update={"messages": []})


def mcp_call(client):
    """ApprovalHook's `call` over a Strands MCPClient: the answer's text; CallFailed when the
    call fails or the Gateway refuses it."""

    def call(name: str, arguments: dict) -> str:
        try:
            result = client.call_tool_sync(f"approval-{uuid.uuid4()}", name, arguments)
        except Exception as error:  # noqa: BLE001 - every failure is the same refusal
            raise CallFailed(f"{name} failed: {type(error).__name__}") from None
        text = " ".join(
            c.get("text", "")
            for c in result.get("content") or []
            if isinstance(c, dict)
        )
        if result.get("status") != "success":
            raise CallFailed(text[:300] or f"{name} failed")
        return text

    return call


def _where(write: dict) -> str:
    keys = ", ".join(f"{k} {v}" for k, v in write["key"].items())
    return f"{write['service']}/{write['entity']}" + (f" {keys}" if keys else "")


class ApprovalHook:
    """Gates the agent's SAP writes on people's approval (the module docstring). A Strands
    HookProvider, by its protocol: subclassing it would import Strands with this module.

    `unattended(target, write) -> bool`, when given, lets a write call inside the allowlist
    that was never asked go to the Gateway without a proposal, for a use case whose check
    admits some writes without people; the check still decides it. A call asked before (its
    first read kept on the session) is never unattended, so a resume always reads the
    interrupt's answer, and a predicate that raises asks. `aliases` maps a tool name the model
    sees to the Gateway's `<target>___<tool>`, for a use case that offers bare names; a write
    tool the hook cannot name goes to the Gateway, whose check decides it alone.
    """

    def __init__(
        self,
        *,
        run: dict,
        table,
        targets,
        allowed: dict,
        call,
        unattended=None,
        aliases=None,
    ):
        self._run, self._table, self._call = run, table, call
        self._targets, self._allowed = set(targets), allowed
        self._unattended, self._aliases = unattended, dict(aliases or {})
        self._approved: dict[str, tuple[str, dict]] = {}
        # Set once this invocation answers a wait with anything but an approval: the run
        # that cancels a wait (a denial, a new turn) proposes no new write.
        self._quiet = False

    def register_hooks(self, registry, **_kwargs) -> None:
        from strands.hooks import (
            AfterToolCallEvent,
            BeforeInvocationEvent,
            BeforeToolCallEvent,
        )

        registry.add_callback(BeforeInvocationEvent, self._start)
        registry.add_callback(BeforeToolCallEvent, self.gate)
        registry.add_callback(AfterToolCallEvent, self.after)

    def _start(self, _event) -> None:
        self._quiet = False

    def approved(self, tool_use_id: str) -> bool:
        """Whether this call goes through on people's approval: true from the gate that let it
        through until its result, for a wrapper tool's own checks."""
        return tool_use_id in self._approved

    def _alone(self, target: str, write: dict) -> bool:
        try:
            return bool(self._unattended and self._unattended(target, write))
        except Exception:  # noqa: BLE001 - a predicate that fails asks people
            return False

    def _now(self, target: str, write: dict) -> dict | str:
        """The row's values of the write's fields now, or why the write cannot be made."""
        if write["op"] not in _KEYED:
            return {}
        where = _where(write)
        try:
            rows = _read(self._call, target, write)
        except CallFailed as error:
            return f"{where} could not be read; nothing was written: {error}"
        if write["op"] == "create":
            return f"{where} exists already; nothing was written." if rows else {}
        if len(rows) != 1:
            return f"{where}: found {len(rows)} rows, not one; nothing was written."
        return {f["name"]: _value(rows[0], f["name"]) for f in write["fields"]}

    def gate(self, event) -> None:
        use = event.tool_use
        name = self._aliases.get(use["name"], use["name"])
        target, _, bare = name.partition("___")
        if bare not in proposal.WRITE_TOOLS:
            return
        if target not in self._targets:
            event.cancel_tool = f"{target} is not a SAP system this agent writes."
            return
        args = use.get("input") if isinstance(use.get("input"), dict) else {}
        entity = args.get(
            "function_name" if bare == "odata_function_import" else "entity_set"
        )
        rule = (self._allowed.get(args.get("service_name")) or {}).get(entity) or {}
        write = proposal.of_call(bare, args, key_names=rule.get("key"))
        reason = (
            "no proposal can describe this call"
            if write is None
            else proposal.outside(write, self._allowed)
        )
        if reason:
            event.cancel_tool = f"Refused: {reason}."
            return
        # The row as first read, kept on the agent's own session for the resume to compare.
        saved = f"{INTERRUPT}:{use['toolUseId']}"
        kept = event.agent.state.get(saved)
        before = kept
        if before is None:
            if self._quiet:
                event.cancel_tool = (
                    "No new SAP write in a run that answers a refusal; ask for it again "
                    "in a new turn."
                )
                return
            if self._alone(target, write):
                return
            before = self._now(target, write)
            if isinstance(before, str):
                event.cancel_tool = before
                return
            event.agent.state.set(saved, before)
        for field in write["fields"]:
            if field["name"] in before:
                field["current"] = before[field["name"]]
        chosen = ask(
            event,
            [{"id": "apply", "label": "Make this change", "write": write}],
            tool_use_id=use["toolUseId"],
            target=target,
            table=self._table,
            run=self._run,
        )
        event.agent.state.delete(saved)
        if chosen is None:
            self._quiet = True
            event.cancel_tool = "The person did not approve this write."
            return
        if kept is None:
            # Approved, but the row as first read is gone: comparing it with a read made
            # now would compare the row with itself.
            event.cancel_tool = (
                f"{_where(write)} is stale: its first read was lost; nothing was written. "
                "Ask for a new proposal."
            )
            return
        if chosen.get("write") is None:
            event.cancel_tool = (
                f"The approvers chose {chosen['label']}, which makes no SAP write."
            )
            return
        now = self._now(target, write)
        if isinstance(now, str):
            event.cancel_tool = now
            return
        changed = [n for n, v in before.items() if now.get(n) != v]
        if changed:
            event.cancel_tool = (
                f"{_where(write)} is stale: {', '.join(changed)} changed since the "
                "proposal; nothing was written. Ask for a new proposal."
            )
            return
        self._approved[use["toolUseId"]] = (target, write)

    def after(self, event) -> None:
        approved = self._approved.pop(event.tool_use["toolUseId"], None)
        if approved is None:
            return
        # The resumed model never saw the pause or the decision, only an earlier refusal:
        # without this it reads a write it was refused as made without approval.
        pid = proposal_id_for(event.tool_use["toolUseId"])
        result = event.result
        result["content"] = [
            *(result.get("content") or []),
            {
                "text": f"People approved this write on proposal {pid}. "
                + self._outcome(*approved, event)
            },
        ]

    def _outcome(self, target: str, write: dict, event) -> str:
        where = _where(write)
        if event.exception is not None or event.result.get("status") != "success":
            return (
                f"The write to {where} may or may not have gone through; read {where} "
                "before proposing it again."
            )
        text = " ".join(c.get("text", "") for c in event.result.get("content") or [])
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, dict) and parsed.get("success") is False:
            return f"SAP refused the write: {parsed.get('message')}"
        if write["op"] not in _KEYED:
            return f"{where} ran."
        try:
            after = _read(self._call, target, write)
        except CallFailed as error:
            return f"{where} was written, but could not be read back: {error}"
        wrong = [
            f["name"]
            for f in write["fields"]
            if len(after) != 1 or _value(after[0], f["name"]) != f["proposed"]
        ]
        if wrong:
            return f"{where} was written, but reads back differently for {', '.join(wrong)}."
        done = ", ".join(f"{f['name']} = {f['proposed']}" for f in write["fields"])
        return f"{where} now holds {done}."


def _records(text) -> list[dict]:
    """The rows of an `odata_read` answer, through either envelope it arrives in."""
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        raise CallFailed(f"unreadable SAP answer: {str(text)[:160]}") from None
    if isinstance(payload, dict) and payload.get("success") is False:
        raise CallFailed(f"SAP refused the read: {payload.get('message')}")
    for _ in range(3):
        if not isinstance(payload, dict):
            break
        key = next((k for k in ("data", "d", "results", "value") if k in payload), None)
        if key is None:
            break
        payload = payload[key]
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list):
        raise CallFailed(f"no rows in SAP's answer: {str(text)[:160]}")
    return [row for row in payload if isinstance(row, dict)]


def _value(row: dict, name: str) -> str:
    value = row.get(name)
    return (
        "" if value is None else value if isinstance(value, str) else json.dumps(value)
    )


def _read(call, target: str, write: dict) -> list[dict]:
    quoted = (
        f"{k} eq '{v.replace(chr(39), chr(39) * 2)}'"
        for k, v in sorted(write["key"].items())
    )
    return _records(
        call(
            f"{target}___odata_read",
            {
                "service_name": write["service"],
                "entity_set": write["entity"],
                "filter": " and ".join(quoted),
                "top": 2,
            },
        )
    )
