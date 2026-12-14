# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""approvals-probe's interceptor check: its SAP calls stay inside `allowed.py`, and a write goes
through only with a live grant for exactly the write a person approved
(sap_kit/approvals_check.py, linked beside this file with what it imports).

platform.yaml lists it under gateway.interceptor_extensions after the SAP layer's check, with
request_headers: true; `sap_kit.approvals.require_check` refuses a synth that does not.
"""

from . import approvals_check
from .allowed import ALLOWED, READS

check = approvals_check.checker(
    "approvals-probe",
    allowed=ALLOWED,
    reads=READS,
)
