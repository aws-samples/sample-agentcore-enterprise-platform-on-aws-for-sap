# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The SAP calls approvals-probe makes: its check refuses any other, before any grant."""

#: service -> entity -> the operations, the key fields and the fields a write may change.
ALLOWED = {
    "API_BUSINESS_PARTNER": {
        "A_BusinessPartnerBank": {
            "ops": ["create", "update"],
            "key": ["BusinessPartner", "BankIdentification"],
            "fields": ["BankCountryKey", "IBAN"],
        },
        "A_SupplierCompany": {
            "ops": ["update"],
            "key": ["Supplier", "CompanyCode"],
            "fields": ["PaymentTerms"],
        },
    },
    "API_SUPPLIERINVOICE_PROCESS_SRV": {
        "Release": {
            "ops": ["function_import"],
            "key": [],
            "fields": ["SupplierInvoice", "FiscalYear"],
        },
    },
}
#: The services a read may name; None reads every service the claim reads.
READS = ["API_BUSINESS_PARTNER"]
