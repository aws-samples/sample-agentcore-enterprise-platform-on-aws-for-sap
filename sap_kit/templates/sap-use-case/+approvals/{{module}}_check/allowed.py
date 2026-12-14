# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""What {{name}} may write and read in SAP. The agent proposes nothing outside it, the
approvals API approves nothing outside it, and the check (`__init__.py`) refuses the rest.
stack.py hands the same table to the agent and the API (`sap_kit.approvals.allowed`).

ALLOWED is service -> entity set (or function import) -> what may change:

    ALLOWED = {
        "API_BUSINESS_PARTNER": {
            "A_BusinessPartnerBank": {
                "ops": ["create", "update"],
                "key": ["BusinessPartner", "BankIdentification"],
                "fields": ["BankCountryKey", "IBAN"],
            },
        },
    }

Every write is refused while it is empty. READS lists the OData services {{name}}'s callers may
read; None leaves reads to the claim.
"""

ALLOWED: dict = {}
READS: list[str] | None = None
