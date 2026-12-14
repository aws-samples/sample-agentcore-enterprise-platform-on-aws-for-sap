# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/proposal.py: one digest for ask(), approved() and the check."""

from __future__ import annotations

import hashlib
import json

import pytest

from sap_kit import proposal

UPDATE = {
    "op": "update",
    "service": "API_BUSINESS_PARTNER",
    "entity": "A_SupplierCompany",
    "key": {"Supplier": "10300001", "CompanyCode": "1010"},
    "fields": [{"name": "PaymentTerms", "current": "0004", "proposed": "NT30"}],
}
CREATE = {
    "op": "create",
    "service": "API_BUSINESS_PARTNER",
    "entity": "A_BusinessPartnerBank",
    "key": {"BusinessPartner": "10300001", "BankIdentification": "0002"},
    "fields": [
        {"name": "BankCountryKey", "proposed": "DE"},
        {"name": "IBAN", "proposed": "DE89370400440532013000"},
    ],
}
ALLOWED = {
    "API_BUSINESS_PARTNER": {
        "A_SupplierCompany": {
            "ops": ["update"],
            "key": ["Supplier", "CompanyCode"],
            "fields": ["PaymentTerms"],
        },
        "A_BusinessPartnerBank": {
            "ops": ["create", "update"],
            "key": ["BusinessPartner", "BankIdentification"],
            "fields": ["BankCountryKey", "IBAN"],
        },
    }
}
BANK_KEY = ALLOWED["API_BUSINESS_PARTNER"]["A_BusinessPartnerBank"]["key"]


def test_the_digest_is_sha256_of_sorted_compact_json_without_current():
    expected = json.dumps(
        {
            "entity": "A_SupplierCompany",
            "fields": {"PaymentTerms": "NT30"},
            "key": {"CompanyCode": "1010", "Supplier": "10300001"},
            "op": "update",
            "service": "API_BUSINESS_PARTNER",
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    assert proposal.canonical(UPDATE) == expected
    assert proposal.digest(UPDATE) == hashlib.sha256(expected.encode()).hexdigest()
    other = {
        **UPDATE,
        "fields": [{"name": "PaymentTerms", "current": "XXXX", "proposed": "NT30"}],
    }
    assert proposal.digest(other) == proposal.digest(UPDATE)


def test_the_key_is_part_of_the_digest():
    other = {**UPDATE, "key": {"Supplier": "10300002", "CompanyCode": "1010"}}
    assert proposal.digest(other) != proposal.digest(UPDATE)


@pytest.mark.parametrize(
    "bad, says",
    [
        ({**UPDATE, "op": "delete"}, "op must be update, create or function_import"),
        ({**UPDATE, "key": {}}, "names the entity's key"),
        ({**CREATE, "key": {}}, "names the entity's key"),
        ({**UPDATE, "fields": []}, "fields must list 1 to 40"),
        (
            {
                **UPDATE,
                "fields": [
                    {"name": "A", "proposed": "1"},
                    {"name": "A", "proposed": "2"},
                ],
            },
            "named twice",
        ),
        (
            {**UPDATE, "fields": [{"name": "Supplier", "proposed": "1"}]},
            "a key field cannot also be a field",
        ),
        (
            {**UPDATE, "fields": [{"name": "A", "proposed": {"x": 1}}]},
            "string, number, boolean or null",
        ),
        ({**UPDATE, "service": ""}, "service must be"),
    ],
)
def test_a_malformed_write_is_refused(bad, says):
    with pytest.raises(ValueError, match=says):
        proposal.narrow(bad)


def test_an_update_call_has_the_proposals_digest():
    tool, args = proposal.arguments(UPDATE)
    assert tool == "odata_update"
    assert args == {
        "service_name": "API_BUSINESS_PARTNER",
        "entity_set": "A_SupplierCompany",
        "identifier_fields": {"Supplier": "10300001", "CompanyCode": "1010"},
        "payload": {"PaymentTerms": "NT30"},
    }
    assert proposal.call_digest(tool, args) == proposal.digest(UPDATE)


def test_a_create_call_carries_its_key_in_the_payload_and_splits_back():
    tool, args = proposal.arguments(CREATE)
    assert tool == "odata_create" and "identifier_fields" not in args
    assert args["payload"]["BankIdentification"] == "0002"
    assert proposal.call_digest(tool, args, key_names=BANK_KEY) == proposal.digest(
        CREATE
    )


def test_a_create_without_its_key_names_or_a_key_field_has_no_digest():
    tool, args = proposal.arguments(CREATE)
    assert proposal.call_digest(tool, args) is None
    del args["payload"]["BankIdentification"]
    assert proposal.call_digest(tool, args, key_names=BANK_KEY) is None


FI = {
    "service_name": "API_SUPPLIERINVOICE_PROCESS_SRV",
    "function_name": "Release",
    "parameters": {"SupplierInvoice": "5100000001", "FiscalYear": "2026"},
}


def test_a_function_import_round_trips_with_no_key():
    write = proposal.of_call("odata_function_import", FI)
    assert write["op"] == "function_import" and write["key"] == {}
    assert write["entity"] == "Release"
    assert proposal.arguments(write) == ("odata_function_import", FI)


def test_a_function_import_approved_for_get_does_not_admit_post():
    get = proposal.call_digest("odata_function_import", {**FI, "method": "GET"})
    assert get == proposal.call_digest("odata_function_import", {**FI, "method": "get"})
    assert get != proposal.call_digest(
        "odata_function_import", {**FI, "method": "POST"}
    )
    # A call that names no method is not the one approved for a named method.
    assert get != proposal.call_digest("odata_function_import", FI)
    write = proposal.of_call("odata_function_import", {**FI, "method": "GET"})
    assert proposal.arguments(write) == (
        "odata_function_import",
        {**FI, "method": "GET"},
    )


def test_a_write_without_a_method_keeps_its_digest():
    """Digests stored before the method was bound stay valid."""
    write = proposal.of_call("odata_function_import", FI)
    assert "method" not in json.loads(proposal.canonical(write))
    assert "method" not in json.loads(proposal.canonical({**UPDATE, "method": "GET"}))


def test_a_function_import_method_that_is_not_a_word_has_no_digest():
    assert proposal.call_digest("odata_function_import", {**FI, "method": 1}) is None
    assert (
        proposal.call_digest("odata_function_import", {**FI, "method": "G T"}) is None
    )


def test_a_function_import_with_a_non_text_parameter_is_refused():
    bad = {**FI, "parameters": {"X": 1}}
    assert proposal.of_call("odata_function_import", bad) is None


def test_a_function_import_with_a_key_is_not_a_write():
    write = proposal.of_call("odata_function_import", FI)
    with pytest.raises(ValueError, match="key"):
        proposal.narrow({**write, "key": {"A": "1"}})


def test_a_function_import_without_parameters_has_no_digest():
    assert proposal.call_digest("odata_function_import", {"service_name": "S"}) is None


def test_a_nested_value_has_no_digest():
    _, args = proposal.arguments(UPDATE)
    args["payload"] = {"PaymentTerms": ["NT30"]}
    assert proposal.call_digest("odata_update", args) is None


def test_the_allowlist_admits_its_entities_ops_keys_and_fields_only():
    assert proposal.outside(proposal.narrow(UPDATE), ALLOWED) is None
    assert proposal.outside(proposal.narrow(CREATE), ALLOWED) is None
    for write, says in (
        ({**UPDATE, "entity": "A_Supplier", "key": {"Supplier": "1"}}, "not a write"),
        ({**UPDATE, "op": "create"}, "does not create"),
        ({**UPDATE, "key": {"Supplier": "10300001"}}, "is keyed by"),
        (
            {**UPDATE, "fields": [{"name": "PaymentBlockingReason", "proposed": "A"}]},
            "may not change",
        ),
    ):
        assert says in proposal.outside(proposal.narrow(write), ALLOWED)


@pytest.mark.parametrize("value", [None, 1, True, 1.5])
def test_a_call_with_a_non_string_value_has_no_digest(value):
    _, args = proposal.arguments(
        {
            "op": "update",
            "service": "S",
            "entity": "E",
            "key": {"K": "1"},
            "fields": [{"name": "F", "proposed": "x"}],
        }
    )
    for part in ("payload", "identifier_fields"):
        bad = {**args, part: {**args[part], next(iter(args[part])): value}}
        assert proposal.of_call("odata_update", bad) is None
        assert not proposal.text_only(bad)


WRITE = UPDATE


def test_options_narrow_and_carry_their_digest():
    opts = proposal.narrow_options(
        [
            {"id": "apply", "label": "Make this change", "write": WRITE},
            {"id": "leave", "label": "Change nothing"},
        ]
    )
    assert opts[0]["digest"] == proposal.digest(WRITE)
    assert "digest" not in opts[1] and "write" not in opts[1]
    assert proposal.option(opts, "leave")["label"] == "Change nothing"
    with pytest.raises(KeyError):
        proposal.option(opts, "other")


def test_an_option_recomputes_a_posted_digest():
    (opt,) = proposal.narrow_options(
        [{"id": "apply", "label": "x", "write": WRITE, "digest": "0" * 64}]
    )
    assert opt["digest"] == proposal.digest(WRITE)


@pytest.mark.parametrize(
    "bad",
    [
        [],
        None,
        [{"id": "Apply", "label": "x"}],
        [{"id": "a", "label": "x"}, {"id": "a", "label": "y"}],
        [{"id": f"o{i}", "label": "x"} for i in range(7)],
        [{"id": "a", "label": " "}],
        [{"id": "a", "label": "x" * 81}],
        [{"id": "a", "label": "x", "effect": "y" * 241}],
        [{"id": "a", "label": "x", "write": {"op": "delete"}}],
        ["a"],
    ],
)
def test_bad_options_are_refused(bad):
    with pytest.raises(ValueError):
        proposal.narrow_options(bad)
