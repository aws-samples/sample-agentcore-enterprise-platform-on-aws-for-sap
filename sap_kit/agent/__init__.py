# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The parts every SAP agent repeats. An agent's image links each module into `agent/kit/`.

Each module stands alone (no import of `sap_kit`); a relative import names only a sibling
linked beside it in the image (`approvals.py` imports `proposal.py`), so a link to it works
inside the image, where there is no `sap_kit`.
"""
