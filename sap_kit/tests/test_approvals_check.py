# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit/approvals_check.py through a check package: the allowlist, the stop, the grant
and its digest, and calls of other apps passing untouched."""

from __future__ import annotations

import base64
import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError

from sap_kit import emergency_stop, proposal, run_grant
from stacks.gateway_stack import GatewayStack

STOP_NAME = "/p/dev/use-cases/approvals-probe/emergency-stop"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
GRANT_HEADER = "x-approvals-probe-run-grant"
UPDATE = {
    "op": "update",
    "service": "API_BUSINESS_PARTNER",
    "entity": "A_SupplierCompany",
    "key": {"Supplier": "10300001", "CompanyCode": "1010"},
    "fields": [{"name": "PaymentTerms", "proposed": "NT30"}],
}
CREATE = {
    "op": "create",
    "service": "API_BUSINESS_PARTNER",
    "entity": "A_BusinessPartnerBank",
    "key": {"BusinessPartner": "10300001", "BankIdentification": "0002"},
    "fields": [{"name": "IBAN", "proposed": "DE89370400440532013000"}],
}
NOW = 1_800_000_000


def run_grant_error(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "DeleteItem")


def _bearer(client_id):
    claims = base64.urlsafe_b64encode(
        json.dumps({"client_id": client_id}).encode()
    ).decode()
    return f"Bearer h.{claims.rstrip('=')}.s"


@pytest.fixture
def probe(monkeypatch, fake_table, fake_ssm):
    monkeypatch.syspath_prepend(str(FIXTURES))
    for name in [m for m in sys.modules if m.startswith("approvals_probe_check")]:
        monkeypatch.delitem(sys.modules, name)
    pkg = importlib.import_module("approvals_probe_check")
    mod = pkg.approvals_check
    tables = {"proposals": fake_table("proposal_id"), "grants": fake_table("run_id")}
    ddb = SimpleNamespace(Table=lambda name: tables[name])
    ssm = fake_ssm({STOP_NAME: json.dumps({"stands": False})})
    monkeypatch.setattr(mod, "_clients", lambda: (ssm, ddb))
    read = []
    settings = {
        "proposals_table": "proposals",
        "grants_table": "grants",
        "callers": ["reader", "writer"],
        "stop_parameter": STOP_NAME,
        "stop_missing_stands": True,
    }
    monkeypatch.setattr(
        mod.trusted,
        "cloudformation_wrote",
        lambda ssm, name: read.append(name) or json.dumps(settings),
    )
    monkeypatch.setattr(mod.time, "time", lambda: NOW)
    monkeypatch.setattr(mod, "_cache", None)
    monkeypatch.setenv("SSM_PREFIX", "/p/dev")
    return SimpleNamespace(
        check=pkg.check,
        mod=mod,
        tables=tables,
        read=read,
        ssm=ssm,
        settings=settings,
    )


def _call(
    probe,
    write=UPDATE,
    *,
    client="writer",
    run_id="run-2",
    secret=None,
    tool=None,
    arguments=None,
):
    bare, args = proposal.arguments(write)
    headers = {"Authorization": _bearer(client), "x-audit-correlation-id": run_id}
    if secret:
        headers[GRANT_HEADER] = secret
    body = {
        "params": {
            "name": tool or f"sap-s4___{bare}",
            "arguments": arguments if arguments is not None else args,
        }
    }
    return probe.check(body, headers)


def _grant(probe, write=UPDATE, **kw):
    return run_grant.mint(
        probe.tables["grants"],
        run_id=kw.get("run_id", "run-2"),
        client_id=kw.get("client", "writer"),
        expires_at=kw.get("expires_at", NOW + 600),
        digest=proposal.digest(write),
        target=kw.get("target", "sap-s4"),
    )


def test_an_approved_write_with_its_live_grant_goes_through(probe):
    assert _call(probe, secret=_grant(probe)) is None
    assert probe.read == ["/p/dev/use-cases/approvals-probe/approvals-check"]


def test_a_grant_admits_its_write_once(probe):
    secret = _grant(probe)
    assert _call(probe, secret=secret) is None
    assert probe.tables["grants"].items == {}
    assert "holds no live grant" in _call(probe, secret=secret)


def test_a_grant_spent_between_its_read_and_its_delete_admits_nothing(
    probe, monkeypatch
):
    secret = _grant(probe)
    read = run_grant.read

    def raced(table, run_id):
        item = read(table, run_id)
        table.items.clear()  # another call spends it, or the stop revokes it
        return item

    monkeypatch.setattr(probe.mod.run_grant, "read", raced)
    assert "holds no live grant" in _call(probe, secret=secret)


def test_a_failed_grant_delete_refuses_by_raising(probe, monkeypatch):
    secret = _grant(probe)
    table = probe.tables["grants"]

    def broken(**kw):
        raise run_grant_error("InternalServerError")

    monkeypatch.setattr(table, "delete_item", broken)
    with pytest.raises(Exception, match="InternalServerError"):
        _call(probe, secret=secret)


def test_a_create_goes_through_with_its_key_split_out_of_the_payload(probe):
    assert _call(probe, CREATE, secret=_grant(probe, CREATE)) is None


def test_a_write_without_a_grant_is_refused(probe):
    refusal = _call(probe)
    assert "holds no live grant" in refusal and refusal.endswith(
        "retrying will not change it."
    )


@pytest.mark.parametrize(
    "kw", [{"expires_at": NOW - 1}, {"client": "reader"}, {"run_id": "run-9"}]
)
def test_an_expired_or_foreign_grant_is_no_grant(probe, kw):
    secret = _grant(probe, **kw)
    assert "holds no live grant" in _call(probe, secret=secret)


def test_a_wrong_secret_is_no_grant(probe):
    _grant(probe)
    assert "holds no live grant" in _call(probe, secret="guessed")


def test_a_grant_admits_only_its_own_digest(probe):
    secret = _grant(probe)
    other = {**UPDATE, "fields": [{"name": "PaymentTerms", "proposed": "0001"}]}
    assert "is not the one" in _call(probe, other, secret=secret)
    rekeyed = {**UPDATE, "key": {"Supplier": "10300002", "CompanyCode": "1010"}}
    assert "is not the one" in _call(probe, rekeyed, secret=secret)


def test_a_grant_pinned_to_another_target_is_refused(probe):
    refusal = _call(probe, secret=_grant(probe, target="sap-other"))
    assert "this write goes to sap-s4, not the system" in refusal


def test_a_grant_with_no_target_is_refused(probe):
    assert "this write goes to sap-s4" in _call(probe, secret=_grant(probe, target=""))


def test_an_empty_digest_grant_admits_nothing(probe):
    secret = run_grant.mint(
        probe.tables["grants"],
        run_id="run-2",
        client_id="writer",
        expires_at=NOW + 600,
        target="sap-s4",
    )
    assert "is not the one" in _call(probe, secret=secret)


def test_the_check_names_the_bare_tool_to_of_call(probe, monkeypatch):
    seen = []
    real = proposal.of_call
    monkeypatch.setattr(
        probe.mod.proposal,
        "of_call",
        lambda tool, *a, **k: seen.append(tool) or real(tool, *a, **k),
    )
    _call(probe, secret=_grant(probe))
    assert seen == ["odata_update"]


def test_the_stop_refuses_even_a_granted_write(probe):
    probe.ssm.values[STOP_NAME] = json.dumps(
        emergency_stop.pulled(by="console:p-1", reason="drill", now=1)
    )
    assert "emergency stop stands" in _call(probe, secret=_grant(probe))


def test_a_lifted_stop_refuses_nothing(probe):
    probe.ssm.values[STOP_NAME] = json.dumps({"stands": False})
    assert _call(probe, secret=_grant(probe)) is None


def test_a_write_outside_the_allowlist_is_refused_before_any_grant_is_read(probe):
    other = {**UPDATE, "entity": "A_Supplier", "key": {"Supplier": "10300001"}}
    assert "is not a write this use case makes" in _call(probe, other)
    field = {**UPDATE, "fields": [{"name": "PaymentBlockingReason", "proposed": "A"}]}
    assert "may not change PaymentBlockingReason" in _call(probe, field)
    assert probe.tables["grants"].calls == [] and probe.tables["proposals"].calls == []
    assert probe.ssm.calls == []


def test_settings_without_a_stop_parameter_refuse_a_write(probe, monkeypatch):
    monkeypatch.setenv(emergency_stop.PARAMETER_ENV, STOP_NAME)
    secret = _grant(probe)
    for value in ("", None):
        probe.settings["stop_parameter"] = value
        assert "emergency stop stands" in _call(probe, secret=secret)
        probe.mod._cache = None
    assert probe.ssm.calls == []


def test_a_create_missing_a_key_field_is_refused(probe):
    _, args = proposal.arguments(CREATE)
    del args["payload"]["BankIdentification"]
    assert "does not name every key field" in _call(probe, CREATE, arguments=args)


FI = {
    "service_name": "API_SUPPLIERINVOICE_PROCESS_SRV",
    "function_name": "Release",
    "parameters": {"SupplierInvoice": "5100000001", "FiscalYear": "2026"},
}


def _fi(probe, **kw):
    write = proposal.of_call("odata_function_import", FI)
    return _call(
        probe,
        write,
        secret=_grant(probe, write) if kw.pop("grant", True) else None,
        **kw,
    )


def test_an_allowed_function_import_with_its_grant_passes(probe):
    assert _fi(probe) is None


def test_a_function_import_without_a_grant_is_refused(probe):
    assert "holds no live grant" in _fi(probe, grant=False)


def test_a_function_import_outside_the_allowlist_is_refused(probe):
    args = {**FI, "function_name": "Reverse"}
    refusal = _fi(probe, arguments=args)
    assert "not a write this use case makes" in refusal


def test_a_function_import_with_another_parameter_is_refused(probe):
    args = {**FI, "parameters": {**FI["parameters"], "Extra": "x"}}
    assert "may not change Extra" in _fi(probe, arguments=args)


def test_reads_stay_inside_the_allowlisted_services(probe):
    read = {"service_name": "API_BUSINESS_PARTNER", "entity_set": "A_Supplier"}
    assert _call(probe, tool="sap-s4___odata_read", arguments=read) is None
    other = {"service_name": "API_SALES_ORDER_SRV", "entity_set": "A_SalesOrder"}
    assert "reads only API_BUSINESS_PARTNER" in _call(
        probe, tool="sap-s4___odata_read", arguments=other
    )


def test_a_write_services_own_read_is_admitted_beside_reads(probe):
    def read(service):
        return probe.mod.decide(
            name="p",
            tool="sap-s4___odata_read",
            arguments={"service_name": service},
            allowed={"API_BUSINESS_PARTNER": {}},
            reads=["API_SALES_ORDER_SRV"],
            callers=lambda: {"c"},
            caller=lambda: "c",
            stopped=lambda: False,
            grant=lambda: None,
            spend=lambda found: False,
            secret="",
            now=0,
        )

    assert read("API_BUSINESS_PARTNER") is None and read("API_SALES_ORDER_SRV") is None
    assert "reads only" in read("OTHER")


def test_another_apps_calls_pass_untouched(probe):
    assert _call(probe, client="someone-else") is None
    other = {"service_name": "API_SALES_ORDER_SRV", "entity_set": "A_SalesOrder"}
    assert (
        _call(probe, client="someone-else", tool="sap-s4___odata_read", arguments=other)
        is None
    )
    assert probe.tables["grants"].calls == [] and probe.tables["proposals"].calls == []


def test_a_call_to_no_sap_target_reads_nothing(probe):
    assert (
        probe.check({"params": {"name": "people___find", "arguments": {}}}, {}) is None
    )
    assert probe.read == []


def test_a_failed_grant_read_refuses_by_raising(probe):
    probe.tables["grants"].broken = True
    with pytest.raises(Exception, match="InternalServerError"):
        _call(probe, secret="any")


def test_a_failed_stop_read_stands_as_a_stop(probe):
    probe.ssm.broken = True
    assert "emergency stop stands" in _call(probe, secret=_grant(probe))


def test_a_missing_stop_parameter_stands_as_a_stop(probe):
    del probe.ssm.values[STOP_NAME]
    assert "emergency stop stands" in _call(probe, secret=_grant(probe))


def test_a_failed_settings_read_refuses_by_raising(probe, monkeypatch):
    def boom(ssm, name):
        raise RuntimeError("ssm down")

    monkeypatch.setattr(probe.mod.trusted, "cloudformation_wrote", boom)
    with pytest.raises(RuntimeError, match="ssm down"):
        _call(probe)


def test_the_settings_are_read_once_a_minute(probe):
    _call(probe)
    _call(probe)
    assert len(probe.read) == 1


def test_the_bundled_check_carries_its_linked_files_as_files():
    staged = Path(
        GatewayStack._bundle_extensions(
            "tools/egress_interceptor",
            [{"path": "sap_kit/tests/fixtures/approvals_probe_check"}],
        )
    )
    package = staged / "extensions" / "approvals_probe_check"
    for name in (
        "__init__.py",
        "allowed.py",
        "approvals_check.py",
        "emergency_stop.py",
        "proposal.py",
        "run_grant.py",
        "trusted.py",
    ):
        assert (package / name).is_file() and not (package / name).is_symlink(), name


def test_a_granted_write_with_a_non_text_value_is_refused_before_any_read(probe):
    _, args = proposal.arguments(UPDATE)
    args["payload"]["PaymentTerms"] = None
    refusal = _call(probe, arguments=args, secret="any")
    assert "writes only text values" in refusal
    assert probe.tables["grants"].calls == [] and probe.tables["proposals"].calls == []


def test_a_tool_name_with_a_further_separator_is_not_a_read(probe):
    read = {"service_name": "API_BUSINESS_PARTNER", "entity_set": "A_Supplier"}
    refusal = _call(probe, tool="sap-s4___odata_update___x", arguments=read)
    assert refusal and "does not make the call" in refusal


def test_a_write_without_a_run_id_is_refused(probe):
    secret = _grant(probe)
    bare, args = proposal.arguments(UPDATE)
    headers = {"Authorization": _bearer("writer"), GRANT_HEADER: secret}
    body = {"params": {"name": f"sap-s4___{bare}", "arguments": args}}
    assert "holds no live grant" in probe.check(body, headers)


def test_an_update_with_an_extra_identifier_key_is_refused(probe):
    _, args = proposal.arguments(UPDATE)
    args["identifier_fields"]["Extra"] = "x"
    assert "is keyed by" in _call(probe, arguments=args, secret="any")
