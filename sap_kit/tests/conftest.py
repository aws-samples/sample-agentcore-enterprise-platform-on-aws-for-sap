# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit's tests, collected with the platform suite (pytest.ini testpaths)."""

import importlib
import re
import runpy
import sys
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

_REPO = Path(__file__).resolve().parents[2]
_TESTS = _REPO / "tests"

# Run on their own, these get the platform suite's setup (tests/conftest.py) and
# its helpers (app_synth, test_layers); in the full suite both are already there.
if str(_TESTS) not in sys.path:
    runpy.run_path(str(_TESTS / "conftest.py"))
    sys.path.append(str(_TESTS))


# The kit serves use cases on the SAP layer. With layers/sap/ deleted these modules,
# which import it or its check, would fail to collect; each test elsewhere that
# synthesizes it skips on its own.
collect_ignore = (
    []
    if (_REPO / "layers" / "sap").is_dir()
    else ["test_approvals.py", "test_approvals_check.py"]
)

RUNS = _REPO / "sap_kit" / "runs"
_RUNS_MODULES = (
    "approval_store",
    "approvals_api",
    "webapp_api",
    "emergency_stop",
    "mcp_gateway_proxy",
    "probe_hooks",
    "proposal",
    "run_api",
    "run_events",
    "run_grant",
    "run_invoker",
    "run_subscribe",
    "runtime_session",
)


class FakeSSM:
    """get_parameter and put_parameter, with ParameterNotFound for an unset name."""

    def __init__(self, values=None, *, broken=False):
        self.values, self.broken = dict(values or {}), broken
        self.calls = []

    def get_parameter(self, Name):
        self.calls.append(Name)
        if self.broken:
            raise _error("InternalServerError", "GetParameter")
        if Name not in self.values:
            raise _error("ParameterNotFound", "GetParameter")
        return {"Parameter": {"Name": Name, "Value": self.values[Name]}}

    def put_parameter(self, Name, Value, Type, Overwrite):
        assert (Type, Overwrite) == ("String", True)
        self.values[Name] = Value
        return {}


@pytest.fixture
def fake_ssm():
    return FakeSSM


@pytest.fixture
def runs(monkeypatch, tmp_path):
    """Import a module of sap_kit/runs/ fresh, by its flat name as its Lambda does, with
    `tmp_path` on the path for a test's hooks module."""
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.syspath_prepend(str(RUNS))

    def load(name: str):
        for module in _RUNS_MODULES:
            monkeypatch.delitem(sys.modules, module, raising=False)
        return importlib.import_module(name)

    return load


@pytest.fixture
def hooks_module(monkeypatch, tmp_path):
    """Write `probe_hooks.py` holding `text` and name it in RUN_HOOKS."""

    def write(text: str) -> None:
        (tmp_path / "probe_hooks.py").write_text(text)
        monkeypatch.setenv("RUN_HOOKS", "probe_hooks")
        monkeypatch.delitem(sys.modules, "probe_hooks", raising=False)

    return write


_CLAUSE = re.compile(
    r"^(attribute_not_exists|attribute_exists)\((\w+)\)$|^(\w+) (=|<>) (:\w+)$"
)


def _holds(expression: str, item: dict | None, values: dict) -> bool:
    item = item or {}
    for clause in expression.split(" AND "):
        m = _CLAUSE.match(clause.strip())
        assert m, f"FakeTable does not know {clause!r}"
        fn, attr, name, op, ref = m.groups()
        if fn == "attribute_not_exists":
            ok = attr not in item
        elif fn == "attribute_exists":
            ok = attr in item
        elif op == "=":
            ok = name in item and item[name] == values[ref]
        else:
            ok = name in item and item[name] != values[ref]
        if not ok:
            return False
    return True


def _error(code: str, op: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, op)


class FakeTable:
    """An in-memory DynamoDB Table for the expressions the kit writes, and only those."""

    def __init__(self, key, items=(), *, broken=False):
        self.key, self.broken, self.calls = key, broken, []
        self.items = {i[key]: dict(i) for i in items}

    def _call(self, op):
        self.calls.append(op)
        if self.broken:
            raise _error("InternalServerError", op)

    def get_item(self, Key, ConsistentRead=False):
        self._call("GetItem")
        item = self.items.get(Key[self.key])
        return {"Item": dict(item)} if item else {}

    def put_item(self, Item, ConditionExpression=None, ExpressionAttributeValues=None):
        self._call("PutItem")
        current = self.items.get(Item[self.key])
        if ConditionExpression and not _holds(
            ConditionExpression, current, ExpressionAttributeValues or {}
        ):
            raise _error("ConditionalCheckFailedException", "PutItem")
        self.items[Item[self.key]] = dict(Item)
        return {}

    def delete_item(
        self, Key, ConditionExpression=None, ExpressionAttributeValues=None
    ):
        self._call("DeleteItem")
        current = self.items.get(Key[self.key])
        if ConditionExpression and not _holds(
            ConditionExpression, current, ExpressionAttributeValues or {}
        ):
            raise _error("ConditionalCheckFailedException", "DeleteItem")
        self.items.pop(Key[self.key], None)
        return {}

    def update_item(
        self, Key, UpdateExpression, ConditionExpression, ExpressionAttributeValues
    ):
        self._call("UpdateItem")
        current = self.items.get(Key[self.key])
        if not _holds(ConditionExpression, current, ExpressionAttributeValues):
            raise _error("ConditionalCheckFailedException", "UpdateItem")
        assert UpdateExpression.startswith("SET "), UpdateExpression
        item = dict(current or {self.key: Key[self.key]})
        for part in UpdateExpression[4:].split(","):
            name, ref = (s.strip() for s in part.split("="))
            item[name] = ExpressionAttributeValues[ref]
        self.items[Key[self.key]] = item
        return {}

    def query(
        self,
        IndexName,
        KeyConditionExpression,
        ExpressionAttributeValues,
        ScanIndexForward=True,
        Limit=None,
    ):
        self._call("Query")
        assert (IndexName, KeyConditionExpression) == (
            "subject-index",
            "subject_key = :s",
        )
        rows = sorted(
            (
                i
                for i in self.items.values()
                if i.get("subject_key") == ExpressionAttributeValues[":s"]
            ),
            key=lambda i: i["created_at"],
            reverse=not ScanIndexForward,
        )
        return {"Items": [dict(i) for i in rows[:Limit]]}

    def scan(self, ProjectionExpression=None, ExclusiveStartKey=None):
        self._call("Scan")
        return {"Items": [{self.key: k} for k in self.items]}


@pytest.fixture
def fake_table():
    return FakeTable
