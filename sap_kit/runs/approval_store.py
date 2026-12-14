# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Proposals and decisions: the table half of a use case's approvals.

Flat, as its functions import it (`sap_kit/runs/`), with each table passed in (a boto3
DynamoDB Table), so a test hands it a fake.

A proposal is one item in the Proposals table, holding 1 to `proposal.MAX_OPTIONS` options.
The agent writes it (`sap_kit/agent/approvals.py`; its put may replace a stored proposal,
which reopens it, so `log_decision` keeps each decision in the functions' logs); only the
approvals API adds `approved_by` (each approver so far), `option_id` (the option they
chose), `first_approved_at` (when the count started: an approval is good for
APPROVAL_TTL_SECONDS from then, not from the last one), `denied_by`, `decision` (approved once enough approvers agree, or denied by one) and
`decided_at`, and only the invoker adds `consumed_by`, the run the approval went to, and
`decision: superseded` when a new turn or a resume on the proposal's thread cancels the
interrupt it waits on (`supersede_open`). Its status is the decision, else `superseded` when
a newer proposal names the same subject (`subject_key` on SUBJECT_INDEX, which is eventually consistent, so a
proposal written a moment ago may not supersede yet), else `open`.
"""

from __future__ import annotations

import json
import re

import proposal

SUBJECT_INDEX = "subject-index"
#: An approval older than this resumes nothing: the agent proposes again.
APPROVAL_TTL_SECONDS = 3600
#: A UUID version 4, or version 5 as the agent names a proposal after its tool call.
PROPOSAL_ID = re.compile(
    r"proposal-[0-9a-f]{8}-[0-9a-f]{4}-[45][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)


class Refused(Exception):
    def __init__(self, status: int, error: str):
        super().__init__(error)
        self.status, self.error = status, error


def log_decision(decision: str, proposal_id: str, **ids) -> None:
    """One `[APPROVALS] <decision> {...}` line in the function's log, which the agent's role
    cannot write: the record of a decision that survives a proposal put over. Ids only (the
    proposal, the option, the person's `console:<sub>`, the run), never a secret, a token or
    a write's values."""
    fields = {"proposal_id": proposal_id, **{k: v for k, v in ids.items() if v}}
    print(f"[APPROVALS] {decision} {json.dumps(fields, sort_keys=True)}")


def _condition_failed(error: Exception) -> bool:
    code = (getattr(error, "response", None) or {}).get("Error", {}).get("Code")
    return code == "ConditionalCheckFailedException"


def revoke_grants(grants) -> int:
    """Delete every run grant, so no run in flight writes again; how many."""
    count, start = 0, None
    while True:
        page = grants.scan(
            ProjectionExpression="run_id",
            **({"ExclusiveStartKey": start} if start else {}),
        )
        for item in page.get("Items", []):
            grants.delete_item(Key={"run_id": item["run_id"]})
            count += 1
        start = page.get("LastEvaluatedKey")
        if not start:
            return count


def get(table, proposal_id) -> dict:
    if not isinstance(proposal_id, str) or not PROPOSAL_ID.fullmatch(proposal_id):
        raise Refused(400, "not a proposal id")
    item = table.get_item(Key={"proposal_id": proposal_id}, ConsistentRead=True).get(
        "Item"
    )
    if item is None:
        raise Refused(404, "no such proposal")
    return item


def _options(item: dict) -> list[dict]:
    """The stored options, narrowed, each stored digest checked against its write."""
    try:
        options = proposal.narrow_options(item.get("options"))
    except ValueError:
        raise Refused(409, "the proposal's options are malformed") from None
    for row, stored in zip(options, item["options"]):
        if not (
            proposal.same_digest(stored.get("digest"), row["digest"])
            if "digest" in row
            else stored.get("digest") is None
        ):
            raise Refused(409, "the proposal's digest does not match its write")
    return options


def _chosen(item: dict, option_id) -> dict:
    try:
        return proposal.option(_options(item), option_id)
    except KeyError:
        raise Refused(409, "no such option") from None


def chosen_write(item: dict, option_id) -> dict | None:
    """The write of the option named `option_id`, narrowed, or None for one with no write."""
    return _chosen(item, option_id).get("write")


def digest_of(item: dict, option_id) -> str | None:
    """The digest of the option named `option_id`, recomputed, or None for an option without
    a write; 409 when a stored digest disagrees with its write."""
    return _chosen(item, option_id).get("digest")


def _newest(table, subject_key: str) -> str | None:
    items = (
        table.query(
            IndexName=SUBJECT_INDEX,
            KeyConditionExpression="subject_key = :s",
            ExpressionAttributeValues={":s": subject_key},
            ScanIndexForward=False,
            Limit=1,
        ).get("Items")
        or []
    )
    return items[0]["proposal_id"] if items else None


def subject_key(subject, session_id: str) -> str:
    """What a newer proposal supersedes by, as the agent keys it
    (`sap_kit/agent/approvals.py` subject_key): the subject, else the session."""
    subject = subject or {}
    if subject.get("kind") and subject.get("id"):
        return f"{subject['kind']}/{subject['id']}"
    return f"session/{session_id}"


#: How many of a subject's newest proposals a supersede reads: the writes of one paused turn.
SUPERSEDE_SCAN = 10


def supersede_open(
    table, subject_key: str, session_id: str, *, now: int, keep: str | None = None
) -> list[str]:
    """Close the subject's open proposals from `session_id`, but `keep`, as superseded; the
    ids closed, newest first.

    A new turn on a thread cancels every interrupt the thread waits on, and a resume cancels
    every one it does not answer (`sap_kit/agent/approvals.py`), so those proposals can never
    resume. A decided proposal, or one from another session, is left as it is; each update is
    conditional, so it never lands on a proposal decided in the meantime.
    """
    # ponytail: the newest SUPERSEDE_SCAN only; older ones are superseded by status() already.
    keys = (
        table.query(
            IndexName=SUBJECT_INDEX,
            KeyConditionExpression="subject_key = :s",
            ExpressionAttributeValues={":s": subject_key},
            ScanIndexForward=False,
            Limit=SUPERSEDE_SCAN,
        ).get("Items")
        or []
    )
    closed = []
    for pid in (k["proposal_id"] for k in keys if k["proposal_id"] != keep):
        item = table.get_item(Key={"proposal_id": pid}, ConsistentRead=True).get("Item")
        if not item or item.get("session_id") != session_id or "decision" in item:
            continue
        try:
            table.update_item(
                Key={"proposal_id": pid},
                UpdateExpression="SET decision = :d, decided_at = :t",
                ConditionExpression="attribute_not_exists(decision)",
                ExpressionAttributeValues={":d": "superseded", ":t": now},
            )
        except Exception as error:
            if _condition_failed(error):
                continue
            raise
        closed.append(pid)
    return closed


def status(table, item: dict) -> str:
    if item.get("decision") in ("approved", "denied", "superseded"):
        return item["decision"]
    newest = _newest(table, item["subject_key"])
    return "superseded" if newest not in (None, item["proposal_id"]) else "open"


def view(table, item: dict, *, required: int = 1) -> dict:
    """What the web app shows: the stored options with their recomputed digests, the status
    and how many of the `required` approvers have approved."""
    out = {
        "proposal_id": item["proposal_id"],
        "target": item.get("target") or "",
        "options": _options(item),
        "status": status(table, item),
        "approvals": len(item.get("approved_by") or []),
        "required": required,
        "ticket_ref": item.get("ticket_ref") or None,
        "subject": item.get("subject") or None,
        "consumed": "consumed_by" in item,
    }
    if item.get("option_id"):
        out["option_id"] = item["option_id"]
    return out


def _same_target(item: dict, values: dict) -> str:
    """The condition that the item's SAP target is still the one read, adding its value."""
    if "target" not in item:
        return "attribute_not_exists(target)"
    values[":tg"] = item["target"]
    return "target = :tg"


def _open(table, item: dict) -> None:
    state = status(table, item)
    if state != "open":
        raise Refused(409, f"the proposal is {state}")


def approved(
    table,
    proposal_id,
    option_id,
    digest,
    approver_ref: str,
    *,
    now: int,
    required: int = 1,
    person: str | None = None,
) -> dict:
    """One approver's approval of `option_id`, recorded; the proposal is decided
    (`complete`) once `required` approvers have chosen the same option. Every update is
    conditional on the options and the SAP target as read, and on `person`, the starter the
    caller refused self-approval against (else as read here), so none lands on a proposal
    replaced since."""
    item = get(table, proposal_id)
    current = digest_of(item, option_id)
    if current is None:
        if digest is not None:
            raise Refused(409, "this option makes no write, so it takes no digest")
    elif not proposal.same_digest(digest, current):
        raise Refused(409, "stale digest: the proposal is not the write you approved")
    _open(table, item)
    before = list(item.get("approved_by") or [])
    if approver_ref in before:
        raise Refused(409, "you approved this proposal already")
    if before and item.get("option_id") != option_id:
        raise Refused(409, "the other approvers chose another option")
    # The count starts with the first approval, so an old one cannot be completed by a
    # fresh one; one without its time is as old as can be.
    if before and now - int(item.get("first_approved_at") or 0) > APPROVAL_TTL_SECONDS:
        raise Refused(409, "the first approval expired; ask the agent to propose again")
    after = [*before, approver_ref]
    complete = len(after) >= required
    sets = ["approved_by = :n", "option_id = :o"]
    values = {
        ":n": after,
        ":o": option_id,
        ":opts": item["options"],
        ":pp": item.get("person") if person is None else person,
    }
    if not before:
        sets.append("first_approved_at = :f")
        values[":f"] = now
    if complete:
        sets += ["decision = :d", "decided_at = :t"]
        values |= {":d": "approved", ":t": now}
    condition = (
        "attribute_not_exists(decision) AND options = :opts AND person = :pp AND "
        f"{_same_target(item, values)} AND "
    ) + ("approved_by = :p" if before else "attribute_not_exists(approved_by)")
    if before:
        values[":p"] = before
    try:
        table.update_item(
            Key={"proposal_id": proposal_id},
            UpdateExpression="SET " + ", ".join(sets),
            ConditionExpression=condition,
            ExpressionAttributeValues=values,
        )
    except Exception as error:
        if _condition_failed(error):
            raise Refused(409, "the proposal changed or was decided already") from None
        raise
    decided = {"decision": "approved", "decided_at": now} if complete else {}
    return {
        **item,
        **({} if before else {"first_approved_at": now}),
        "approved_by": after,
        "option_id": option_id,
        **decided,
        "complete": complete,
    }


def denied(table, proposal_id, approver_ref: str, *, now: int) -> dict:
    """One denial closes the proposal, whatever approvals it holds."""
    item = get(table, proposal_id)
    _open(table, item)
    try:
        table.update_item(
            Key={"proposal_id": proposal_id},
            UpdateExpression="SET decision = :d, denied_by = :b, decided_at = :t",
            ConditionExpression="attribute_not_exists(decision)",
            ExpressionAttributeValues={":d": "denied", ":b": approver_ref, ":t": now},
        )
    except Exception as error:
        if _condition_failed(error):
            raise Refused(409, "the proposal changed or was decided already") from None
        raise
    return {**item, "decision": "denied", "denied_by": approver_ref, "decided_at": now}


def consume(table, proposal_id, *, run_id: str, now: int) -> dict:
    """The approved proposal, marked as gone to `run_id`; once only, and only while its
    options and SAP target are the ones read here."""
    item = get(table, proposal_id)
    if item.get("decision") != "approved":
        raise Refused(409, "the proposal is not approved")
    # Self-approval is refused by `person`; a proposal put over without one is no one's.
    if not item.get("person"):
        raise Refused(409, "the proposal names no person who started its run")
    digest_of(item, item.get("option_id"))
    if "consumed_by" in item:
        raise Refused(409, "the approved write already went to a run")
    # From the first approval; an item decided before that time was kept, from its decision.
    started = item.get("first_approved_at", item.get("decided_at"))
    if now - int(started or 0) > APPROVAL_TTL_SECONDS:
        raise Refused(409, "the approval expired; ask the agent to propose again")
    if _newest(table, item["subject_key"]) not in (None, proposal_id):
        raise Refused(409, "a newer proposal supersedes this one")
    values = {":r": run_id, ":a": "approved", ":opts": item["options"]}
    condition = (
        "decision = :a AND attribute_not_exists(consumed_by) AND options = :opts AND "
        + _same_target(item, values)
    )
    try:
        table.update_item(
            Key={"proposal_id": proposal_id},
            UpdateExpression="SET consumed_by = :r",
            ConditionExpression=condition,
            ExpressionAttributeValues=values,
        )
    except Exception as error:
        if _condition_failed(error):
            raise Refused(
                409, "the proposal changed, or its approval already went to a run"
            ) from None
        raise
    return {**item, "consumed_by": run_id}


def resume_event(item: dict, run_id: str) -> dict:
    """The invoker's event for the run after a decision: the proposal's own session, channel
    and person, and the AG-UI `resume` that answers the interrupt the agent paused on
    (`sap_kit/agent/approvals.py`). An approval resolves it with the decided option, whose
    write is the paused call itself; a denial cancels it, so the agent says the write was
    refused and the thread goes on."""
    decision = item.get("decision")
    if decision == "approved":
        chosen = _chosen(item, item.get("option_id"))
        entry = {
            "status": "resolved",
            # The gate checks the proposal is its own call's.
            "payload": {
                "decision": "approved",
                "option_id": chosen["id"],
                "proposal_id": item["proposal_id"],
            },
        }
    elif decision == "denied":
        entry = {"status": "cancelled"}
    else:
        raise Refused(409, "the proposal is not approved or denied")
    interrupt_id = item.get("interrupt_id")
    if not isinstance(interrupt_id, str) or not interrupt_id:
        raise Refused(409, "the proposal names no paused run to resume")
    return {
        "run_id": run_id,
        "session_id": item["session_id"],
        "channel": item.get("channel") or "",
        "person": item.get("person") or "",
        "subject": item.get("subject") or None,
        "resume": [{"interruptId": interrupt_id, **entry}],
    }
