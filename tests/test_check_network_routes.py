# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""check_network.py calls a subnet public when its default route, IPv4 or IPv6, goes to
an internet gateway."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
_spec = importlib.util.spec_from_file_location(
    "check_network", REPO / "scripts" / "check_network.py"
)
check_network = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_network)

VPC = "vpc-0abc1234def56789a"
SUBNETS = [
    {"SubnetId": "subnet-a", "VpcId": VPC, "AvailabilityZoneId": "use1-az1"},
    {"SubnetId": "subnet-b", "VpcId": VPC, "AvailabilityZoneId": "use1-az2"},
]


class FakeEc2:
    def __init__(self, route: dict):
        self.route = route

    def describe_route_tables(self, **_):
        return {
            "RouteTables": [
                {"Associations": [{"Main": True}], "Routes": [self.route]},
            ]
        }

    def describe_vpc_endpoints(self, **_):
        return {"VpcEndpoints": [{"ServiceName": "com.amazonaws.us-east-1.s3"}]}


@pytest.mark.parametrize(
    "route",
    [
        {"DestinationCidrBlock": "0.0.0.0/0", "GatewayId": "igw-1"},
        {"DestinationIpv6CidrBlock": "::/0", "GatewayId": "igw-1"},
    ],
)
def test_a_default_route_to_an_internet_gateway_is_public(route):
    with pytest.raises(SystemExit):
        check_network.check_subnets_are_private(FakeEc2(route), VPC, SUBNETS)


@pytest.mark.parametrize(
    "route",
    [
        {"DestinationCidrBlock": "0.0.0.0/0", "NatGatewayId": "nat-1"},
        {"DestinationIpv6CidrBlock": "::/0", "EgressOnlyInternetGatewayId": "eigw-1"},
    ],
)
def test_nat_and_egress_only_routes_are_private(route, capsys):
    check_network.check_subnets_are_private(FakeEc2(route), VPC, SUBNETS)
    assert "PASS" in capsys.readouterr().out
