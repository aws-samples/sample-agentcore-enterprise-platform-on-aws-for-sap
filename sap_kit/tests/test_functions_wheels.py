# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""code_with_wheels installs only a hash-locked requirements.txt, by local pip or Docker."""

from sap_kit import functions


def test_both_installs_require_hashes():
    assert "--require-hashes" in functions._LAMBDA_WHEELS
    assert "--require-hashes" in functions._DOCKER_INSTALL
