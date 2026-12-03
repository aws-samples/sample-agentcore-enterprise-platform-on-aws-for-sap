# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""sap_kit.console on its own, for a use case other than the one that first used it."""

from types import SimpleNamespace

import aws_cdk as cdk
from aws_cdk.assertions import Template

from infra_utils.use_case_context import UseCaseContext
from sap_kit import console


def _ctx(mode: str = "cognito") -> UseCaseContext:
    return UseCaseContext(
        project="p",
        environment="dev",
        platform=SimpleNamespace(identity=SimpleNamespace(mode=mode)),
    )


def test_the_csp_names_only_what_the_use_case_adds():
    plain = console.csp("eu-west-1", "https://auth.example")
    assert "appsync" not in plain and "script-src 'self';" in plain
    extra = console.csp("eu-west-1", "https://auth.example", ["wss://*.x.{region}.y"])
    assert "connect-src" in extra and "wss://*.x.eu-west-1.y" in extra


def test_sign_in_asks_for_the_api_scope_only_in_direct_mode():
    base = {"issuer_url": "https://i", "client_id": "c", "url": "https://u"}
    assert console.sign_in(**base)["scope"] == "openid email profile"
    assert "apiToken" not in console.sign_in(**base)
    direct = console.sign_in(**base, api_scope="api://app/s")
    assert direct["scope"].endswith("offline_access api://app/s")
    assert direct["apiToken"] == "access"


def test_a_console_stack_publishes_under_its_own_use_case(tmp_path):
    (tmp_path / "web").mkdir()
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    stack = console.ConsoleStack(
        app, "C", ctx=_ctx(), name="hello", root=tmp_path, frontend="web"
    )
    t = Template.from_stack(stack).to_json()
    params = {
        r["Properties"]["Name"]
        for r in t["Resources"].values()
        if r["Type"] == "AWS::SSM::Parameter"
    }
    assert params == {
        f"/p/dev/use-cases/hello/{k}"
        for k in ("console-url", "console-bucket", "console-distribution-id")
    }
    (policy,) = [
        r["Properties"]
        for r in t["Resources"].values()
        if r["Type"] == "AWS::CloudFront::ResponseHeadersPolicy"
    ]
    config = policy["ResponseHeadersPolicyConfig"]
    assert config["Comment"] == "hello console: CSP and security headers"


def test_the_api_admits_only_the_consoles_own_users(monkeypatch):
    from sap_kit import console_api

    monkeypatch.setenv("CONSOLE_CLIENT_ID", "console-client")
    monkeypatch.setenv("USERS_GROUP", "demo-users")

    def ok(aud: str, groups: str) -> bool:
        return console_api.admitted({"aud": aud, "cognito:groups": groups})

    # Another client of the shared pool, or a user outside the group, is refused.
    assert not ok("another-client", "demo-users")
    assert not ok("console-client", "other-users")
    assert not ok("console-client", "[demo-users-admins]")
    assert not ok("console-client", "")
    assert not console_api.admitted({})
    assert ok("console-client", "[a demo-users]") and ok(
        "console-client", "a,demo-users"
    )
    event = {"requestContext": {"authorizer": {"claims": {"aud": "x"}}}}
    assert console_api.claims(event) == {"aud": "x"} and console_api.claims({}) == {}


def test_a_console_in_an_opt_in_region_stops_at_synth(tmp_path):
    # CloudFront's legacy logging cannot deliver to a bucket there: the deploy fails.
    import dataclasses

    import pytest

    (tmp_path / "web").mkdir()
    ctx = dataclasses.replace(_ctx(), region="eu-south-2")
    with pytest.raises(ValueError, match="opt-in Region"):
        console.ConsoleStack(
            cdk.App(), "C", ctx=ctx, name="hello", root=tmp_path, frontend="web"
        )
