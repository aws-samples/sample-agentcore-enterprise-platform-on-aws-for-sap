# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Trust a parameter only when CloudFormation wrote its latest version.

Stdlib only, and no package-relative import, so a use case's interceptor check can
link this file into its own package (the interceptor bundles each check's directory
alone) and read its settings the way the layer's check reads its own.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)


class Untrusted(ValueError):
    """A parameter's latest version was not written by a stack deploy."""


def writer(role: str) -> str:
    """The session CloudFormation writes as under execution role `role`
    (arn:<partition>:iam::<account>:role/<name>)."""
    return (
        role.replace(":iam::", ":sts::", 1).replace(":role/", ":assumed-role/", 1)
        + "/AWSCloudFormation"
    )


# Who CloudFormation is when a CDK stack deploy writes a parameter: this app's bootstrap
# execution role (the platform hands its ARN to every extension as CFN_EXEC_ROLE_ARN, so
# its account, qualifier and Region are all pinned), in its own session.
def cloudformation() -> str:
    role = os.environ.get("CFN_EXEC_ROLE_ARN")
    if not role:
        # Synth refuses this; a hand-edited function gets here. Nothing is trusted.
        logger.error(
            "CFN_EXEC_ROLE_ARN is unset on the interceptor, so no parameter counts "
            "as written by a stack deploy and every call this check governs is "
            "refused: deploy the gateway stack again"
        )
        raise Untrusted("CFN_EXEC_ROLE_ARN is unset")
    return writer(role)


def cloudformation_wrote(ssm, name: str, role: str | None = None) -> str:
    """The parameter's value, if CloudFormation wrote its latest version; else raises.

    `role` is the execution role to trust, CFN_EXEC_ROLE_ARN when None.

    Anyone with ssm:PutParameter in the account could rewrite a parameter a check
    trusts. Only a stack deploy is trusted: CloudFormation writes as the CDK
    bootstrap execution role in session `AWSCloudFormation`, which GetParameterHistory
    records as the version's LastModifiedUser. A hand-written version has the
    writer's own identity there.
    """
    entries, token = [], None
    while True:
        page = ssm.get_parameter_history(
            Name=name, MaxResults=50, **({"NextToken": token} if token else {})
        )
        entries += page["Parameters"]
        token = page.get("NextToken")
        if not token:
            break
    latest = max(entries, key=lambda e: e["Version"])
    last = latest.get("LastModifiedUser") or ""
    if last != (writer(role) if role else cloudformation()):
        raise Untrusted(f"{name} was last written by {last or 'nobody known'}")
    return latest["Value"]
