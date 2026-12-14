# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
import io
import sys
from pathlib import Path

import pytest

from sap_kit import terminal_secret

SAP_OPS = Path(__file__).resolve().parents[2] / "layers" / "sap" / "ops.py"


def test_store_refuses_without_a_terminal(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("x\n"))
    assert terminal_secret.store("n", "clientId", "certificatePassword", None, "t") == 1
    assert "from a terminal" in capsys.readouterr().err


@pytest.mark.skipif(not SAP_OPS.is_file(), reason="layers/sap is not installed")
def test_sap_ops_uses_the_shared_writer():
    import importlib.util

    spec = importlib.util.spec_from_file_location("sap_ops", SAP_OPS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.store is terminal_secret.store
