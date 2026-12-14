# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/runs/approval_store.py: decisions, supersede and consume."""

from __future__ import annotations

import copy

import pytest

from sap_kit import proposal

A = "proposal-0b6f3c1e-2a4d-4e8f-9c71-5d2e8a9b0c13"
B = "proposal-1c7e4d2f-3b5e-4f90-8d82-6e3f9bac1d24"
WRITE = {
    "op": "update",
    "service": "API_BUSINESS_PARTNER",
    "entity": "A_SupplierCompany",
    "key": {"Supplier": "10300001", "CompanyCode": "1010"},
    "fields": [{"name": "PaymentTerms", "current": "0004", "proposed": "NT30"}],
}
NOW = 1_800_000_000
APPLY = {
    "id": "apply",
    "label": "Make this change",
    "write": WRITE,
    "digest": proposal.digest(WRITE),
}


def _item(pid=A, created_at=1, subject_key="session/s-1", **extra):
    return {
        "proposal_id": pid,
        "subject_key": subject_key,
        "created_at": created_at,
        "session_id": "probe-s-1",
        "channel": "/runs/s-1",
        "person": "person-1",
        "target": "sap-s4",
        "options": [APPLY],
        **extra,
    }


@pytest.fixture
def store(runs):
    return runs("approval_store")


def test_an_approval_with_the_digest_records_the_decision(store, fake_table):
    table = fake_table("proposal_id", [_item()])
    done = store.approved(
        table, A, "apply", proposal.digest(WRITE), "console:p2", now=NOW
    )
    assert done["complete"] is True and table.items[A]["decision"] == "approved"
    assert table.items[A]["approved_by"] == ["console:p2"]
    assert table.items[A]["option_id"] == "apply"
    assert store.status(table, table.items[A]) == "approved"


def test_a_stale_digest_is_refused(store, fake_table):
    table = fake_table("proposal_id", [_item()])
    with pytest.raises(store.Refused) as refused:
        store.approved(table, A, "apply", "0" * 64, "console:p2", now=NOW)
    assert refused.value.status == 409 and "stale" in refused.value.error
    assert "decision" not in table.items[A]


def test_a_stored_write_that_no_longer_matches_its_digest_is_refused(store, fake_table):
    tampered = {**WRITE, "fields": [{"name": "PaymentTerms", "proposed": "0001"}]}
    table = fake_table("proposal_id", [_item(options=[{**APPLY, "write": tampered}])])
    with pytest.raises(store.Refused, match="digest does not match"):
        store.approved(table, A, "apply", proposal.digest(WRITE), "console:p2", now=NOW)


def test_a_decided_proposal_is_not_decided_again(store, fake_table):
    table = fake_table("proposal_id", [_item()])
    store.denied(table, A, "console:p2", now=NOW)
    assert store.status(table, table.items[A]) == "denied"
    assert table.items[A]["denied_by"] == "console:p2"
    with pytest.raises(store.Refused, match="is denied"):
        store.approved(table, A, "apply", proposal.digest(WRITE), "console:p2", now=NOW)


def test_a_newer_proposal_on_the_subject_supersedes(store, fake_table):
    table = fake_table("proposal_id", [_item(A, 1), _item(B, 2)])
    assert store.status(table, table.items[A]) == "superseded"
    assert store.status(table, table.items[B]) == "open"
    with pytest.raises(store.Refused, match="is superseded"):
        store.approved(table, A, "apply", proposal.digest(WRITE), "console:p2", now=NOW)


def test_an_approval_is_consumed_once(store, fake_table):
    table = fake_table(
        "proposal_id", [_item(decision="approved", decided_at=NOW, option_id="apply")]
    )
    consumed = store.consume(table, A, run_id="run-2", now=NOW + 5)
    assert consumed["consumed_by"] == "run-2" == table.items[A]["consumed_by"]
    with pytest.raises(store.Refused, match="already went to a run"):
        store.consume(table, A, run_id="run-3", now=NOW + 6)


@pytest.mark.parametrize(
    "extra, says",
    [
        ({}, "not approved"),
        ({"decision": "denied", "decided_at": NOW}, "not approved"),
        (
            {"decision": "approved", "decided_at": NOW - 3601, "option_id": "apply"},
            "expired",
        ),
    ],
)
def test_only_a_fresh_approval_is_consumed(store, fake_table, extra, says):
    table = fake_table("proposal_id", [_item(**extra)])
    with pytest.raises(store.Refused, match=says):
        store.consume(table, A, run_id="run-2", now=NOW)


def test_revoking_deletes_every_grant(store, fake_table):
    grants = fake_table("run_id", [{"run_id": "r1"}, {"run_id": "r2"}])
    assert store.revoke_grants(grants) == 2 and grants.items == {}


@pytest.mark.parametrize("person", [{"person": ""}, {"person": None}, "missing"])
def test_an_approval_of_a_proposal_that_names_no_person_is_not_consumed(
    store, fake_table, person
):
    # A put over the proposal that blanks `person` would make anyone, the starter
    # included, a stranger to it.
    item = _item(decision="approved", decided_at=NOW, option_id="apply")
    if person == "missing":
        del item["person"]
    else:
        item.update(person)
    table = fake_table("proposal_id", [item])
    with pytest.raises(store.Refused, match="names no person"):
        store.consume(table, A, run_id="run-2", now=NOW + 5)
    assert "consumed_by" not in table.items[A]


def test_an_id_that_is_no_proposal_is_refused(store, fake_table):
    table = fake_table("proposal_id", [_item()])
    with pytest.raises(store.Refused) as bad:
        store.get(table, "stop")
    assert bad.value.status == 400
    with pytest.raises(store.Refused) as missing:
        store.get(table, B)
    assert missing.value.status == 404


def test_the_view_is_the_stored_options_and_their_recomputed_digests(store, fake_table):
    table = fake_table(
        "proposal_id",
        [
            _item(
                ticket_ref="TKT-0A1B2C3D",
                approved_by=["console:p-2"],
                option_id="apply",
            )
        ],
    )
    view = store.view(table, table.items[A], required=2)
    (option,) = view["options"]
    assert option["write"] == proposal.narrow(WRITE)
    assert option["digest"] == proposal.digest(WRITE)
    assert view["status"] == "open" and view["ticket_ref"] == "TKT-0A1B2C3D"
    assert view["target"] == "sap-s4" and view["consumed"] is False
    assert (view["approvals"], view["required"], view["option_id"]) == (1, 2, "apply")
    assert "write" not in view and "digest" not in view


INTERRUPT_ID = "v1:before_tool_call:t-1:8c1f0b3e-4d6a-5f2b-9e7c-1a2b3c4d5e6f"


def test_a_resume_answers_the_proposals_interrupt_on_its_session(store):
    item = _item(decision="approved", option_id="apply", interrupt_id=INTERRUPT_ID)
    event = store.resume_event(item, "run-2")
    assert event == {
        "run_id": "run-2",
        "session_id": "probe-s-1",
        "channel": "/runs/s-1",
        "person": "person-1",
        "subject": None,
        "resume": [
            {
                "interruptId": INTERRUPT_ID,
                "status": "resolved",
                "payload": {
                    "decision": "approved",
                    "option_id": "apply",
                    "proposal_id": A,
                },
            }
        ],
    }


@pytest.mark.parametrize("interrupt_id", [None, "", 7])
def test_a_proposal_with_no_paused_run_has_no_resume(store, interrupt_id):
    item = _item(decision="approved", option_id="apply", interrupt_id=interrupt_id)
    with pytest.raises(store.Refused, match="no paused run") as refused:
        store.resume_event(item, "run-2")
    assert refused.value.status == 409


def test_an_agents_proposal_id_is_a_version_5_uuid(store, fake_table):
    pid = "proposal-6f1d0a52-3c1e-5b7a-9e64-1b2c3d4e5f60"
    table = fake_table("proposal_id", [_item(pid=pid)])
    assert store.get(table, pid)["proposal_id"] == pid
    with pytest.raises(store.Refused, match="not a proposal id"):
        store.get(table, pid.replace("-5b7a-", "-3b7a-"))


def test_two_approvers_decide_and_one_does_not(fake_table, store):
    table = fake_table("proposal_id", [_item()])
    d = proposal.digest(WRITE)
    first = store.approved(table, A, "apply", d, "console:p-2", now=NOW, required=2)
    assert first["complete"] is False and store.status(table, table.items[A]) == "open"
    with pytest.raises(store.Refused, match="already"):
        store.approved(table, A, "apply", d, "console:p-2", now=NOW, required=2)
    second = store.approved(table, A, "apply", d, "console:p-3", now=NOW, required=2)
    assert second["complete"] is True and table.items[A]["decision"] == "approved"
    assert table.items[A]["approved_by"] == ["console:p-2", "console:p-3"]


def test_a_stale_first_approval_cannot_be_completed_by_a_fresh_one(fake_table, store):
    table = fake_table("proposal_id", [_item()])
    d = proposal.digest(WRITE)
    old = NOW - store.APPROVAL_TTL_SECONDS - 1
    store.approved(table, A, "apply", d, "console:p-2", now=old, required=2)
    with pytest.raises(store.Refused, match="first approval expired"):
        store.approved(table, A, "apply", d, "console:p-3", now=NOW, required=2)
    assert "decision" not in table.items[A]


def test_consume_refuses_when_the_first_approval_is_too_old(fake_table, store):
    table = fake_table("proposal_id", [_item()])
    d = proposal.digest(WRITE)
    first = NOW - store.APPROVAL_TTL_SECONDS + 10
    store.approved(table, A, "apply", d, "console:p-2", now=first, required=2)
    store.approved(table, A, "apply", d, "console:p-3", now=NOW, required=2)
    with pytest.raises(store.Refused, match="expired"):
        store.consume(table, A, run_id="run-2", now=NOW + 20)
    assert "consumed_by" not in table.items[A]


def test_a_second_approval_without_the_first_ones_time_is_refused(fake_table, store):
    table = fake_table(
        "proposal_id", [_item(approved_by=["console:p-2"], option_id="apply")]
    )
    with pytest.raises(store.Refused, match="first approval expired"):
        store.approved(
            table,
            A,
            "apply",
            proposal.digest(WRITE),
            "console:p-3",
            now=NOW,
            required=2,
        )


def test_a_second_approver_cannot_pick_another_option(fake_table, store):
    table = fake_table(
        "proposal_id",
        [
            _item(
                options=[
                    {
                        "id": "apply",
                        "label": "A",
                        "write": WRITE,
                        "digest": proposal.digest(WRITE),
                    },
                    {"id": "leave", "label": "B"},
                ]
            )
        ],
    )
    store.approved(
        table, A, "apply", proposal.digest(WRITE), "console:p-2", now=NOW, required=2
    )
    with pytest.raises(store.Refused, match="option"):
        store.approved(table, A, "leave", None, "console:p-3", now=NOW, required=2)


def test_an_option_without_a_write_resumes_with_its_id(fake_table, store):
    table = fake_table(
        "proposal_id",
        [_item(options=[{"id": "leave", "label": "B"}], interrupt_id=INTERRUPT_ID)],
    )
    store.approved(table, A, "leave", None, "console:p-2", now=NOW)
    item = store.consume(table, A, run_id="r-1", now=NOW)
    (entry,) = store.resume_event(item, "r-1")["resume"]
    assert entry["payload"] == {
        "decision": "approved",
        "option_id": "leave",
        "proposal_id": A,
    }


def test_a_digest_posted_for_an_option_without_a_write_is_refused(fake_table, store):
    table = fake_table("proposal_id", [_item(options=[{"id": "leave", "label": "B"}])])
    with pytest.raises(store.Refused, match="no write") as refused:
        store.approved(table, A, "leave", "0" * 64, "console:p-2", now=NOW)
    assert refused.value.status == 409 and "decision" not in table.items[A]


def test_a_stored_digest_on_an_option_without_a_write_is_refused(fake_table, store):
    table = fake_table(
        "proposal_id",
        [_item(options=[{"id": "leave", "label": "B", "digest": "0" * 64}])],
    )
    with pytest.raises(store.Refused, match="digest does not match"):
        store.approved(table, A, "leave", None, "console:p-2", now=NOW)


@pytest.mark.parametrize("digest", [None, 7, ["x"], "", "é" * 64])
def test_a_posted_digest_that_is_not_ascii_text_is_stale(fake_table, store, digest):
    table = fake_table("proposal_id", [_item()])
    with pytest.raises(store.Refused, match="stale") as refused:
        store.approved(table, A, "apply", digest, "console:p-2", now=NOW)
    assert refused.value.status == 409


@pytest.mark.parametrize(
    "options, says",
    [(None, "malformed"), ([{"id": "Bad", "label": "x"}], "malformed")],
)
def test_malformed_options_are_refused(fake_table, store, options, says):
    table = fake_table("proposal_id", [_item(options=options)])
    with pytest.raises(store.Refused, match=says):
        store.approved(table, A, "apply", None, "console:p-2", now=NOW)


def test_an_option_the_proposal_does_not_hold_is_refused(fake_table, store):
    table = fake_table("proposal_id", [_item()])
    with pytest.raises(store.Refused, match="no such option") as refused:
        store.approved(table, A, "other", None, "console:p-2", now=NOW)
    assert refused.value.status == 409


def test_an_undecided_proposal_has_no_resume(store):
    with pytest.raises(store.Refused, match="not approved"):
        store.resume_event(_item(), "run-2")


OTHER = {**WRITE, "fields": [{"name": "PaymentTerms", "proposed": "0001"}]}
OTHER_OPTIONS = [{**APPLY, "write": OTHER, "digest": proposal.digest(OTHER)}]


class Swapped:
    """The table, with the item's options replaced (as a PutItem would) right after each
    read: the writes that follow must not land on options nobody saw."""

    def __init__(self, table, options):
        self.table, self.options = table, options

    def get_item(self, **kw):
        answer = self.table.get_item(**kw)
        self.table.items[A] = {**self.table.items[A], "options": self.options}
        return answer

    def __getattr__(self, name):
        return getattr(self.table, name)


class Stale:
    """The table, answering every read with the item as it was first read."""

    def __init__(self, table):
        self.table, self.first = table, None

    def get_item(self, **kw):
        if self.first is None:
            self.first = self.table.get_item(**kw)
        return copy.deepcopy(self.first)

    def __getattr__(self, name):
        return getattr(self.table, name)


@pytest.mark.parametrize("required", [1, 2])
def test_an_approval_does_not_land_on_options_swapped_after_the_read(
    fake_table, store, required
):
    table = fake_table("proposal_id", [_item()])
    with pytest.raises(store.Refused, match="changed") as refused:
        store.approved(
            Swapped(table, OTHER_OPTIONS),
            A,
            "apply",
            proposal.digest(WRITE),
            "console:p-2",
            now=NOW,
            required=required,
        )
    assert refused.value.status == 409
    assert "decision" not in table.items[A] and "approved_by" not in table.items[A]


def test_a_later_approval_does_not_land_on_swapped_options_either(fake_table, store):
    table = fake_table("proposal_id", [_item()])
    d = proposal.digest(WRITE)
    store.approved(table, A, "apply", d, "console:p-2", now=NOW, required=2)
    with pytest.raises(store.Refused, match="changed"):
        store.approved(
            Swapped(table, OTHER_OPTIONS),
            A,
            "apply",
            d,
            "console:p-3",
            now=NOW,
            required=2,
        )
    assert "decision" not in table.items[A]
    assert table.items[A]["approved_by"] == ["console:p-2"]


def test_a_consume_does_not_land_on_options_swapped_after_the_read(fake_table, store):
    table = fake_table(
        "proposal_id", [_item(decision="approved", decided_at=NOW, option_id="apply")]
    )
    with pytest.raises(store.Refused) as refused:
        store.consume(Swapped(table, OTHER_OPTIONS), A, run_id="run-2", now=NOW)
    assert refused.value.status == 409 and "consumed_by" not in table.items[A]


class Retargeted(Swapped):
    """The table, with the item's SAP target replaced right after each read."""

    def get_item(self, **kw):
        answer = self.table.get_item(**kw)
        self.table.items[A] = {**self.table.items[A], "target": "sap-other"}
        return answer


@pytest.mark.parametrize("required", [1, 2])
def test_an_approval_does_not_land_on_a_target_swapped_after_the_read(
    fake_table, store, required
):
    table = fake_table("proposal_id", [_item()])
    with pytest.raises(store.Refused, match="changed") as refused:
        store.approved(
            Retargeted(table, None),
            A,
            "apply",
            proposal.digest(WRITE),
            "console:p-2",
            now=NOW,
            required=required,
        )
    assert refused.value.status == 409
    assert "decision" not in table.items[A] and "approved_by" not in table.items[A]


def test_a_consume_does_not_land_on_a_target_swapped_after_the_read(fake_table, store):
    table = fake_table(
        "proposal_id", [_item(decision="approved", decided_at=NOW, option_id="apply")]
    )
    with pytest.raises(store.Refused) as refused:
        store.consume(Retargeted(table, None), A, run_id="run-2", now=NOW)
    assert refused.value.status == 409 and "consumed_by" not in table.items[A]


@pytest.mark.parametrize("required", [1, 2])
def test_two_approvers_who_both_read_no_approvals_cannot_both_land(
    fake_table, store, required
):
    table = fake_table("proposal_id", [_item()])
    stale, d = Stale(table), proposal.digest(WRITE)
    store.approved(stale, A, "apply", d, "console:p-2", now=NOW, required=required)
    with pytest.raises(store.Refused, match="changed") as refused:
        store.approved(stale, A, "apply", d, "console:p-3", now=NOW, required=required)
    assert refused.value.status == 409
    assert table.items[A]["approved_by"] == ["console:p-2"]
    assert ("decision" in table.items[A]) is (required == 1)


def test_a_denial_resumes_its_interrupt_as_cancelled(store):
    item = _item(decision="denied", interrupt_id=INTERRUPT_ID)
    (entry,) = store.resume_event(item, "run-2")["resume"]
    assert entry == {"interruptId": INTERRUPT_ID, "status": "cancelled"}


def test_a_new_turn_supersedes_its_sessions_open_proposal(store, fake_table):
    table = fake_table("proposal_id", [_item()])
    assert store.supersede_open(table, "session/s-1", "probe-s-1", now=NOW) == [A]
    assert store.status(table, table.items[A]) == "superseded"
    assert table.items[A]["decided_at"] == NOW
    with pytest.raises(store.Refused, match="superseded"):
        store.approved(table, A, "apply", proposal.digest(WRITE), "console:p", now=NOW)
    with pytest.raises(store.Refused, match="not approved"):
        store.consume(table, A, run_id="r-1", now=NOW)


@pytest.mark.parametrize(
    "item",
    [
        _item(decision="approved", option_id="apply", decided_at=1),
        _item(decision="denied", decided_at=1),
        _item(session_id="probe-s-2"),
    ],
)
def test_a_new_turn_leaves_a_decided_or_another_sessions_proposal(
    store, fake_table, item
):
    table = fake_table("proposal_id", [item])
    before = dict(table.items[A])
    assert store.supersede_open(table, "session/s-1", "probe-s-1", now=NOW) == []
    assert table.items[A] == before


def test_a_turn_with_no_proposal_supersedes_nothing(store, fake_table):
    assert store.supersede_open(fake_table("proposal_id"), "x/1", "s", now=NOW) == []


def test_the_store_keys_a_subject_as_the_agent_does(store):
    from sap_kit.agent import approvals

    for subject in (None, {"kind": "vendor", "id": "10300001"}):
        run = {"session_id": "probe-s-1", "subject": subject}
        assert store.subject_key(subject, "probe-s-1") == approvals.subject_key(run)


def test_a_resume_supersedes_every_other_open_proposal_of_its_session(
    store, fake_table
):
    table = fake_table(
        "proposal_id",
        [
            _item(created_at=1),
            _item(pid=B, created_at=2, decision="approved", option_id="apply"),
            _item(pid="proposal-2d8f5e30-4c6f-4a01-9e93-7f4a0cbd2e35", created_at=3),
        ],
    )
    newest = "proposal-2d8f5e30-4c6f-4a01-9e93-7f4a0cbd2e35"
    done = store.supersede_open(table, "session/s-1", "probe-s-1", now=NOW, keep=B)
    assert done == [newest, A]
    assert table.items[A]["decision"] == table.items[newest]["decision"] == "superseded"
    assert table.items[B]["decision"] == "approved"


class Renamed(Swapped):
    """The table, its item's `person` put over right after the read."""

    def get_item(self, **kw):
        answer = self.table.get_item(**kw)
        self.table.items[A] = {**self.table.items[A], "person": self.options}
        return answer


def test_an_approval_does_not_land_on_a_person_renamed_after_the_read(
    fake_table, store
):
    # The API refused self-approval against the person it read; a put-over naming the
    # approver as the starter must not then take that approval.
    table = fake_table("proposal_id", [_item()])
    with pytest.raises(store.Refused, match="changed"):
        store.approved(
            Renamed(table, "p-2"),
            A,
            "apply",
            proposal.digest(WRITE),
            "console:p-2",
            now=NOW,
        )
    assert "approved_by" not in table.items[A]


def test_an_approval_lands_only_on_the_person_its_caller_checked(fake_table, store):
    table = fake_table("proposal_id", [_item()])
    with pytest.raises(store.Refused, match="changed"):
        store.approved(
            table,
            A,
            "apply",
            proposal.digest(WRITE),
            "console:p-2",
            now=NOW,
            person="p-2",
        )
    assert "approved_by" not in table.items[A]
