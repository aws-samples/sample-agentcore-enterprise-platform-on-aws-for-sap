# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""An interceptor check no fixture owner owns: its `other-` prefix is foreign to both."""


def check(body, headers):
    return None
