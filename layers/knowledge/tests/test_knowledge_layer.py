# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""The knowledge layer: its config, names, check and stack."""

from __future__ import annotations

import base64
import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from test_layers import synth, template

REPO = Path(__file__).resolve().parents[3]
LAYER = REPO / "layers" / "knowledge"
sys.path.insert(0, str(LAYER / "lib"))
sys.path.insert(0, str(LAYER))

import knowledge_check
from knowledge_check import decide as check_decide
from knowledge_layer import names
from knowledge_layer.config import load

_spec = importlib.util.spec_from_file_location(
    "knowledge_layer_stack", LAYER / "stack.py"
)
layer_stack = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(layer_stack)

SHAREPOINT = {
    "type": "SHAREPOINT",
    "secret_name": "kb/sharepoint",
    "tenant_id": "11111111-2222-3333-4444-555555555555",
    "site_urls": ["https://contoso.sharepoint.com/sites/finance"],
}


def _base(**kw) -> dict:
    return {
        "description": "Finance policies",
        "acl": False,
        "connectors": [SHAREPOINT],
        **kw,
    }


# ── Config ──


def test_a_valid_base_loads_with_daily_sync():
    cfg = load({"bases": {"policies": _base()}})
    (connector,) = cfg.bases["policies"].connectors
    assert connector.sync == "daily"


def test_acl_is_required():
    raw = _base()
    del raw["acl"]
    with pytest.raises(ValueError, match="acl"):
        load({"bases": {"policies": raw}})


def test_acl_true_is_refused_until_the_people_path_exists():
    with pytest.raises(ValueError, match="people path"):
        load({"bases": {"policies": _base(acl=True)}})


def test_a_description_is_required():
    raw = _base()
    del raw["description"]
    with pytest.raises(ValueError, match="description"):
        load({"bases": {"policies": raw}})


def test_a_base_may_have_no_connector_yet():
    assert load({"bases": {"policies": _base(connectors=[])}}).bases["policies"]


@pytest.mark.parametrize("missing", ["secret_name", "tenant_id", "site_urls"])
def test_sharepoint_needs_its_fields(missing):
    connector = {k: v for k, v in SHAREPOINT.items() if k != missing}
    with pytest.raises(ValueError, match=missing):
        load({"bases": {"policies": _base(connectors=[connector])}})


@pytest.mark.parametrize(
    "url",
    [
        "http://contoso.sharepoint.com/sites/finance",
        "https://contoso.sharepoint.com/finance",
        "https://contoso.sharepoint.com/sites/",
    ],
)
def test_sharepoint_site_urls_must_name_a_site(url):
    connector = {**SHAREPOINT, "site_urls": [url]}
    with pytest.raises(ValueError, match="site_urls"):
        load({"bases": {"policies": _base(connectors=[connector])}})


@pytest.mark.parametrize(
    "parameters",
    [
        {"aclEnabled": True},
        {"type": "WEB"},
        {"connectionConfiguration": {"authType": "OAUTH2_APP"}},
        {"connectionConfiguration": {"secretArn": "arn:x"}},
        {"connectionConfiguration": {"certificateS3Path": {}}},
        {"connectionConfiguration": {"tenantId": "x"}},
        {"dataEntityConfiguration": {"siteUrls": ["https://x/sites/y"]}},
        {"connectionConfiguration": "x"},
        {"dataEntityConfiguration": None},
        # In any letter case: the connector may read `SecretArn` as `secretArn`.
        {"AclEnabled": True},
        {"TYPE": "WEB"},
        {"connectionConfiguration": {"SecretArn": "arn:x"}},
        {"dataEntityConfiguration": {"SiteUrls": ["https://x/sites/y"]}},
        {"DataEntityConfiguration": {"crawlSubsites": True}},
    ],
)
def test_parameters_may_not_set_what_the_layer_sets(parameters):
    connector = {**SHAREPOINT, "parameters": parameters}
    with pytest.raises(ValueError, match="layer sets"):
        load({"bases": {"policies": _base(connectors=[connector])}})


def test_parameters_may_set_other_fields():
    connector = {
        **SHAREPOINT,
        "parameters": {"dataEntityConfiguration": {"crawlSubsites": True}},
    }
    load({"bases": {"policies": _base(connectors=[connector])}})


@pytest.mark.parametrize(
    "parameters, why",
    [
        ({"dataEntityConfiguration": {"siteUrl": "https://x/sites/y"}}, "only"),
        ({"dataEntityConfiguration": {"CrawlSubsites": True}}, "only"),
        ({"filterConfiguration": {"inclusionItemPaths": ["/x"]}}, "past site_urls"),
        ({"filterConfiguration": {"InclusionItemPaths": ["/x"]}}, "past site_urls"),
    ],
)
def test_sharepoint_parameters_cannot_widen_the_crawl(parameters, why):
    connector = {**SHAREPOINT, "parameters": parameters}
    with pytest.raises(ValueError, match=why):
        load({"bases": {"policies": _base(connectors=[connector])}})


def test_another_connector_type_may_set_what_only_sharepoint_reserves():
    connector = {
        "type": "CONFLUENCE",
        "secret_name": "kb/c",
        "parameters": {"connectionConfiguration": {"authType": "OAUTH2_APP"}},
    }
    load({"bases": {"policies": _base(connectors=[connector])}})
    with pytest.raises(ValueError, match="secretArn"):
        load(
            {
                "bases": {
                    "policies": _base(
                        connectors=[
                            {
                                **connector,
                                "parameters": {
                                    "connectionConfiguration": {"secretArn": "x"}
                                },
                            }
                        ]
                    )
                }
            }
        )


def test_sync_is_none_or_daily():
    connector = {**SHAREPOINT, "sync": "hourly"}
    with pytest.raises(ValueError, match="sync"):
        load({"bases": {"policies": _base(connectors=[connector])}})


def test_access_names_only_defined_bases():
    with pytest.raises(ValueError, match="no-such"):
        load({"bases": {"policies": _base()}, "access": {"uc-a": ["no-such"]}})


def test_unknown_keys_are_refused():
    with pytest.raises(ValueError, match="agentic"):
        load({"bases": {"policies": _base(agentic=True)}})


# ── Names ──


def test_target_and_tool_names():
    assert names.target("policies") == "kb-policies"


@pytest.mark.parametrize("base", ["Policies", "1x", "a_b", "x" * 33, ""])
def test_base_names_are_short_lowercase_words(base):
    with pytest.raises(ValueError):
        names.target(base)


def test_kb_name_derives_from_the_prefix():
    assert names.kb_name("agentcore-workshop-dev", "policies") == (
        "agentcore-workshop-dev-kb-policies"
    )


def test_cert_key():
    assert names.cert_key("policies", 0) == "certs/policies/0.p12"


# ── Check ──

SETTINGS = {
    "targets": {"kb-policies": "policies", "kb-hr": "hr"},
    "tools": ["Retrieve"],
    "ceilings": {"uc-a": ["policies"], "uc-b": ["policies", "hr"]},
}
CLAIMS = [
    {"use_case": "uc-a", "callers": ["app-a"], "bases": ["policies"]},
    {"use_case": "uc-b", "callers": ["app-b"], "bases": ["hr"]},
]


QUERY = {"retrievalQuery": {"text": "q"}}


def _decide(tool, caller="app-a", arguments=None, claims=CLAIMS, settings=SETTINGS):
    return check_decide.decide(
        tool=tool,
        arguments=QUERY if arguments is None else arguments,
        settings=lambda: settings,
        claims=lambda: claims,
        caller=lambda: caller,
    )


def test_a_claimed_caller_retrieves_its_base():
    assert _decide("kb-policies___Retrieve") is None


def test_another_target_is_not_this_checks_business():
    assert _decide("sap-s4___odata_read", caller="nobody") is None


def test_an_unknown_kb_target_is_refused():
    assert "not a knowledge layer target" in _decide("kb-other___Retrieve")


def test_an_unknown_tool_is_refused():
    assert "not a tool" in _decide("kb-policies___AgenticRetrieveStream")


def test_user_context_is_refused():
    reason = _decide(
        "kb-policies___Retrieve", arguments={**QUERY, "userContext": {"userId": "x"}}
    )
    assert "userContext" in reason


@pytest.mark.parametrize(
    "arguments",
    [
        # The base is fixed on the target: a caller naming one is choosing another.
        {**QUERY, "knowledgeBaseId": "OTHERKB"},
        {**QUERY, "retrievalConfiguration": {"vectorSearchConfiguration": {}}},
        {**QUERY, "filter": {"equals": {"key": "k", "value": "v"}}},
        {"retrievalQuery": "q"},
        {"retrievalQuery": {"text": "q", "image": {}}},
        {},
        ["retrievalQuery"],
    ],
)
def test_an_argument_outside_the_retrieve_schema_is_refused(arguments):
    reason = _decide("kb-policies___Retrieve", arguments=arguments)
    assert reason and ("arguments" in reason or "retrievalQuery" in reason)


@pytest.mark.parametrize("tool", ["kb-policies", "kb-policies___"])
def test_a_kb_target_with_no_tool_is_refused(tool):
    # The interceptor picks this check from the part before `___`, or the whole name.
    assert "names no tool" in _decide(tool)


def test_an_unclaimed_caller_is_refused():
    assert "no use case claims" in _decide("kb-policies___Retrieve", caller="stranger")


def test_a_caller_two_claims_name_is_refused():
    claims = [
        *CLAIMS,
        {"use_case": "uc-b", "callers": ["app-a"], "bases": ["policies"]},
    ]
    assert "more than one" in _decide("kb-policies___Retrieve", claims=claims)


def test_a_base_outside_the_claim_is_refused():
    assert "has not claimed" in _decide("kb-hr___Retrieve")


def test_a_claim_beyond_the_ceiling_is_refused():
    claims = [{"use_case": "uc-a", "callers": ["app-a"], "bases": ["policies", "hr"]}]
    assert "has not claimed" in _decide("kb-hr___Retrieve", claims=claims)


def test_unreadable_settings_refuse_through_check(monkeypatch):
    def boom():
        raise RuntimeError("no settings")

    monkeypatch.setattr(knowledge_check, "_read", boom)
    reason = knowledge_check.check(
        {"params": {"name": "kb-policies___Retrieve", "arguments": {}}}, {}
    )
    assert reason and "authorization decision" in reason


def _bearer(claims: dict) -> dict:
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return {"Authorization": f"Bearer h.{payload}.s"}


def test_check_reads_the_caller_from_the_bearer(monkeypatch):
    monkeypatch.setattr(knowledge_check, "_read", lambda: (SETTINGS, CLAIMS))
    body = {"params": {"name": "kb-policies___Retrieve", "arguments": QUERY}}
    assert knowledge_check.check(body, _bearer({"client_id": "app-a"})) is None
    assert "no use case claims" in knowledge_check.check(body, _bearer({"azp": "x"}))


# ── Connector parameters ──

from knowledge_layer.config import Connector


def test_sharepoint_parameters_are_entra_app_only_without_acls_or_subsites():
    p = layer_stack.connector_parameters(
        Connector(**SHAREPOINT), acl=False, secret_arn="arn:s", bucket="b", key="k"
    )
    assert p["type"] == "SHAREPOINT" and p["version"] == "1"
    assert p["aclEnabled"] is False
    assert p["connectionConfiguration"] == {
        "secretArn": "arn:s",
        "tenantId": SHAREPOINT["tenant_id"],
        "authType": "ENTRA_ID_APP_ONLY",
        "certificateS3Path": {"s3BucketName": "b", "s3KeyName": "k"},
    }
    assert p["dataEntityConfiguration"] == {
        "siteUrls": SHAREPOINT["site_urls"],
        "crawlSubsites": False,
    }


def test_parameters_merge_under_what_the_layer_sets():
    c = Connector(
        **SHAREPOINT,
        parameters={
            "dataEntityConfiguration": {"crawlSubsites": True},
            "filterConfiguration": {"inclusionMimeTypes": ["application/pdf"]},
        },
    )
    p = layer_stack.connector_parameters(
        c, acl=False, secret_arn="a", bucket="b", key="k"
    )
    assert p["dataEntityConfiguration"]["crawlSubsites"] is True
    assert p["filterConfiguration"] == {"inclusionMimeTypes": ["application/pdf"]}


def test_another_connector_type_gets_type_acl_and_secret_only():
    c = Connector(type="CONFLUENCE", secret_name="kb/c", parameters={"x": {"y": 1}})
    p = layer_stack.connector_parameters(
        c, acl=False, secret_arn="a", bucket="b", key="k"
    )
    assert p == {
        "type": "CONFLUENCE",
        "version": "1",
        "aclEnabled": False,
        "connectionConfiguration": {"secretArn": "a"},
        "x": {"y": 1},
    }


# ── Synth ──

PREFIX = "agentcore-workshop-dev"
LAYER_STACK = f"{PREFIX}-layer-knowledge"
CHECK = {
    "path": "layers/knowledge/knowledge_check",
    "target_prefixes": ["kb-"],
    "request_headers": True,
}


def _config(knowledge: dict, **extra) -> dict:
    return {
        "gateway": {
            "interceptor_extensions": [dict(CHECK), *extra.pop("extensions", [])]
        },
        "layers": {"knowledge": knowledge},
        **extra,
    }


def _layer(tmp_path: Path, knowledge: dict, **extra) -> dict:
    result = synth(
        tmp_path, _config(knowledge, **extra), use_cases=LAYER / "tests" / "fixtures"
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return template(tmp_path, LAYER_STACK)["Resources"]


def _of(resources: dict, kind: str) -> list[dict]:
    return [r["Properties"] for r in resources.values() if r["Type"] == kind]


def test_one_kb_data_source_and_target_per_base(tmp_path):
    res = _layer(
        tmp_path,
        {
            "bases": {"policies": _base(), "hr": _base(connectors=[])},
            "access": {"uc-a": ["policies"]},
        },
    )
    kbs = _of(res, "AWS::Bedrock::KnowledgeBase")
    assert len(kbs) == 2
    assert {k["KnowledgeBaseConfiguration"]["Type"] for k in kbs} == {"MANAGED"}
    (ds,) = _of(res, "AWS::Bedrock::DataSource")
    managed = ds["DataSourceConfiguration"][
        "ManagedKnowledgeBaseConnectorConfiguration"
    ]
    assert ds["DataSourceConfiguration"]["Type"] == "MANAGED_KNOWLEDGE_BASE_CONNECTOR"
    assert (
        managed["DeletionProtectionConfiguration"]["DeletionProtectionStatus"]
        == "ENABLED"
    )
    assert "Daily" in managed["SyncSchedule"]
    targets = {t["Name"]: t for t in _of(res, "AWS::BedrockAgentCore::GatewayTarget")}
    assert set(targets) == {"kb-policies", "kb-hr"}
    connector = targets["kb-policies"]["TargetConfiguration"]["Mcp"]["Connector"]
    assert connector["Source"]["ConnectorId"] == "bedrock-knowledge-bases"
    (only,) = connector["Configurations"]
    assert only["Name"] == "Retrieve"
    assert "ParameterOverrides" not in only  # the model cannot set userContext


def test_sync_none_omits_the_schedule(tmp_path):
    connector = {**SHAREPOINT, "sync": "none"}
    res = _layer(tmp_path, {"bases": {"policies": _base(connectors=[connector])}})
    (ds,) = _of(res, "AWS::Bedrock::DataSource")
    managed = ds["DataSourceConfiguration"][
        "ManagedKnowledgeBaseConnectorConfiguration"
    ]
    assert "SyncSchedule" not in managed


def test_gateway_role_grants_name_only_this_stacks_kbs(tmp_path):
    res = _layer(tmp_path, {"bases": {"policies": _base(), "hr": _base()}})
    kbs = {k for k, r in res.items() if r["Type"] == "AWS::Bedrock::KnowledgeBase"}
    statements = [
        s
        for p in _of(res, "AWS::IAM::Policy")
        for s in p["PolicyDocument"]["Statement"]
        if any(a.startswith("bedrock:") for a in _list(s["Action"]))
    ]
    granted = set()
    for s in statements:
        assert set(_list(s["Action"])) <= {
            "bedrock:Retrieve",
            "bedrock:GetKnowledgeBase",
        }
        # Each resource is this template's own knowledge base: `knowledge-base/*` fails.
        for r in _list(s["Resource"]):
            (kb, attr) = r["Fn::GetAtt"]
            assert kb in kbs and attr == "KnowledgeBaseArn"
            granted.add(kb)
    assert granted == kbs


def test_each_target_retrieves_from_its_own_kb(tmp_path):
    res = _layer(tmp_path, {"bases": {"policies": _base(), "hr": _base()}})
    targets = _of(res, "AWS::BedrockAgentCore::GatewayTarget")
    assert len(targets) == 2
    for t in targets:
        base = t["Name"].removeprefix(names.TARGET_PREFIX)
        (only,) = t["TargetConfiguration"]["Mcp"]["Connector"]["Configurations"]
        kb, attr = only["ParameterValues"]["knowledgeBaseId"]["Fn::GetAtt"]
        assert attr == "KnowledgeBaseId"
        assert res[kb]["Type"] == "AWS::Bedrock::KnowledgeBase"
        assert res[kb]["Properties"]["Name"] == names.kb_name(PREFIX, base)


def test_the_check_settings_are_what_knowledge_check_reads(tmp_path):
    res = _layer(
        tmp_path,
        {
            "bases": {"policies": _base(), "hr": _base()},
            "access": {"uc-a": ["policies"]},
        },
    )
    ((param_id, param),) = [
        (k, r["Properties"])
        for k, r in res.items()
        if r["Type"] == "AWS::SSM::Parameter"
        and r["Properties"]["Name"].endswith("/layers/knowledge/check")
    ]
    assert param["Description"] == "Written by CloudFormation only"
    assert json.loads(param["Value"]) == {
        "ceilings": {"uc-a": ["policies"]},
        "targets": {"kb-hr": "hr", "kb-policies": "policies"},
        "tools": ["Retrieve"],
    }
    # The interceptor's role reads it, history included (trusted.py).
    grants = [
        s
        for p in _of(res, "AWS::IAM::Policy")
        if "gatewayinterceptorrolearn" in json.dumps(p["Roles"])
        for s in p["PolicyDocument"]["Statement"]
        if s["Effect"] == "Allow" and param_id in json.dumps(s["Resource"])
    ]
    assert any("ssm:GetParameterHistory" in _list(s["Action"]) for s in grants)


def _list(v) -> list:
    return v if isinstance(v, list) else [v]


def test_cert_bucket_is_private_ssl_only_and_logged(tmp_path):
    res = _layer(
        tmp_path,
        {"bases": {"policies": _base()}},
        observability={"log_retention_days": 90},
    )
    buckets = {
        k: r["Properties"] for k, r in res.items() if r["Type"] == "AWS::S3::Bucket"
    }
    assert len(buckets) == 2  # the certificates and their access logs
    for bucket in buckets.values():
        assert bucket["PublicAccessBlockConfiguration"] == {
            "BlockPublicAcls": True,
            "BlockPublicPolicy": True,
            "IgnorePublicAcls": True,
            "RestrictPublicBuckets": True,
        }
        (rule,) = bucket["BucketEncryption"]["ServerSideEncryptionConfiguration"]
        assert rule["ServerSideEncryptionByDefault"]["SSEAlgorithm"] == "AES256"
    (certs,) = [b for b in buckets.values() if "LoggingConfiguration" in b]
    logs = certs["LoggingConfiguration"]["DestinationBucketName"]["Ref"]
    assert logs in buckets and "LoggingConfiguration" not in buckets[logs]
    # Replaced certificates expire, and the access logs keep the platform's retention.
    (rule,) = certs["LifecycleConfiguration"]["Rules"]
    assert rule["NoncurrentVersionExpiration"]["NoncurrentDays"] == 30
    (rule,) = buckets[logs]["LifecycleConfiguration"]["Rules"]
    assert rule["ExpirationInDays"] == 90
    policies = _of(res, "AWS::S3::BucketPolicy")
    assert len(policies) == 2
    for policy in policies:
        assert any(
            s["Effect"] == "Deny"
            and s.get("Condition", {}).get("Bool", {}).get("aws:SecureTransport")
            == "false"
            for s in policy["PolicyDocument"]["Statement"]
        )


def test_each_kb_role_reads_only_its_own_certificates(tmp_path):
    two = _base(connectors=[SHAREPOINT, {"type": "WEB"}, SHAREPOINT])
    res = _layer(tmp_path, {"bases": {"policies": two, "hr": _base()}})
    (bucket,) = [
        k
        for k, r in res.items()
        if r["Type"] == "AWS::S3::Bucket" and "LoggingConfiguration" in r["Properties"]
    ]
    roles = {
        k
        for k, r in res.items()
        if r["Type"] == "AWS::IAM::Role"
        and "bedrock.amazonaws.com"
        in json.dumps(r["Properties"]["AssumeRolePolicyDocument"])
    }
    assert len(roles) == 2
    keys = {}
    for p in _of(res, "AWS::IAM::Policy"):
        (role,) = p["Roles"]
        if not isinstance(role, dict) or role.get("Ref") not in roles:
            continue
        for s in p["PolicyDocument"]["Statement"]:
            if not any(a.startswith("s3:") for a in _list(s["Action"])):
                continue
            assert s["Effect"] == "Allow" and s["Action"] == "s3:GetObject"
            for r in _list(s["Resource"]):
                arn, key = r["Fn::Join"][1]
                assert arn == {"Fn::GetAtt": [bucket, "Arn"]}
                keys.setdefault(role["Ref"], set()).add(key)
    # The SHAREPOINT connectors' own certificate keys, no prefix wildcard.
    assert sorted(keys.values(), key=len) == [
        {"/certs/hr/0.p12"},
        {"/certs/policies/0.p12", "/certs/policies/2.p12"},
    ]


def test_a_base_without_the_check_fails_synth(tmp_path):
    config = {"layers": {"knowledge": {"bases": {"policies": _base()}}}}
    result = synth(tmp_path, config, use_cases=LAYER / "tests" / "fixtures")
    assert result.returncode != 0
    assert "layers/knowledge/knowledge_check" in result.stderr


def test_a_check_prefix_wider_than_kb_fails_synth(tmp_path):
    config = _config({"bases": {"policies": _base()}})
    config["gateway"]["interceptor_extensions"][0]["target_prefixes"] = ["k"]
    result = synth(tmp_path, config, use_cases=LAYER / "tests" / "fixtures")
    assert result.returncode != 0
    assert "kb-" in result.stderr


def test_a_check_prefix_narrower_than_kb_fails_synth(tmp_path):
    # kb-policies alone would leave kb-hr unchecked: the check would fail open.
    config = _config({"bases": {"policies": _base(), "hr": _base()}})
    config["gateway"]["interceptor_extensions"][0]["target_prefixes"] = ["kb-policies"]
    result = synth(tmp_path, config, use_cases=LAYER / "tests" / "fixtures")
    assert result.returncode != 0
    assert "target_prefixes: [kb-]" in result.stderr


def test_no_bases_synthesizes_an_empty_layer(tmp_path):
    result = synth(tmp_path, {"layers": {"knowledge": {}}})
    assert result.returncode == 0, result.stderr[-2000:]


# ── Claims ──

UC_STACK = f"{PREFIX}-uc-doc-reader"


def _with_reader(tmp_path: Path, uc: dict | None = None, access=("policies",), **extra):
    config = _config(
        {
            "bases": {"policies": _base(), "hr": _base()},
            "access": {"doc-reader": list(access)},
        },
        use_cases={"doc-reader": uc or {}},
        **extra,
    )
    return synth(tmp_path, config, use_cases=LAYER / "tests" / "fixtures")


def test_a_claim_is_published_for_the_check(tmp_path):
    result = _with_reader(tmp_path)
    assert result.returncode == 0, result.stderr[-2000:]
    res = template(tmp_path, UC_STACK)["Resources"]
    ((claim_id, claim),) = [
        (k, r)
        for k, r in res.items()
        if r["Type"] == "AWS::SSM::Parameter"
        and "claims/doc-reader" in json.dumps(r["Properties"]["Name"])
    ]
    param = claim["Properties"]
    assert "Written by CloudFormation only" in param["Description"]
    name = param["Name"]
    if not isinstance(name, str):  # an intrinsic: keep its literal parts
        name = "".join(
            p if isinstance(p, str) else "<token>" for p in name["Fn::Join"][1]
        )
    assert name.endswith("/layers/knowledge/claims/doc-reader")
    # The caller is a token, so the value is a Fn::Join; swap each token for a placeholder.
    parts = param["Value"]["Fn::Join"][1]
    text = "".join(p if isinstance(p, str) else "<token>" for p in parts)
    assert json.loads(text) == {
        "use_case": "doc-reader",
        "callers": ["<token>"],
        "bases": ["policies"],
    }
    # The shared interceptor role may read the claim: dropping grant_read fails here.
    grants = [
        st
        for r in res.values()
        if r["Type"] == "AWS::IAM::Policy"
        for st in r["Properties"]["PolicyDocument"]["Statement"]
        if st["Effect"] == "Allow"
        and "ssm:GetParameter" in json.dumps(st["Action"])
        and claim_id in json.dumps(st["Resource"])
    ]
    assert grants


def _reader_access():
    from knowledge_layer import access

    kb = access.KnowledgeAccess.__new__(access.KnowledgeAccess)
    kb.use_case = "doc-reader"
    kb.config = load(
        {"bases": {"policies": _base()}, "access": {"doc-reader": ["policies"]}}
    )
    return kb


@pytest.mark.parametrize("callers", [[], "app-a", [""], [None], None])
def test_a_claim_names_its_callers_as_a_list_of_app_ids(callers):
    with pytest.raises(ValueError, match="non-empty list of app ids"):
        _reader_access().claim(None, callers=callers, bases=["policies"])


@pytest.mark.parametrize(
    "kw, why",
    [
        ({"scope": None}, "names the scope"),
        ({"scope": ""}, "names the scope"),
        # Another use case's scope, or one ending in this one's name.
        ({"scope_prefix": "uc-other"}, "its own scopes only"),
        ({"scope_prefix": "uc-x-doc-reader"}, "its own scopes only"),
        ({"scope_prefix": "agentcore"}, "its own scopes only"),
    ],
)
def test_a_permit_needs_a_scope_under_the_use_cases_own_prefix(kw, why):
    args = {"bases": ["policies"], "scope_prefix": "uc-doc-reader", **kw}
    with pytest.raises(ValueError, match=why):
        _reader_access().permits(None, **args)


def test_a_claim_with_no_bases_fails_synth(tmp_path):
    result = _with_reader(tmp_path, uc={"bases": []})
    assert result.returncode != 0
    assert "at least one knowledge base" in result.stderr


def test_a_claim_beyond_the_ceiling_fails_synth(tmp_path):
    result = _with_reader(tmp_path, uc={"bases": ["hr"]})
    assert result.returncode != 0
    assert "layers.knowledge.access.doc-reader" in result.stderr


def test_a_use_case_with_no_access_row_fails_synth(tmp_path):
    config = _config({"bases": {"policies": _base()}}, use_cases={"doc-reader": {}})
    result = synth(tmp_path, config, use_cases=LAYER / "tests" / "fixtures")
    assert result.returncode != 0
    assert "layers.knowledge.access.doc-reader" in result.stderr


def test_the_tool_name_is_target_prefixed(tmp_path):
    result = _with_reader(tmp_path)
    assert result.returncode == 0, result.stderr[-2000:]
    outputs = template(tmp_path, UC_STACK)["Outputs"]
    assert {o["Value"] for o in outputs.values()} >= {"kb-policies___Retrieve"}


def test_with_cedar_on_a_claim_is_permitted_its_bases_only(tmp_path):
    result = _with_reader(tmp_path, security={"cedar": {"enabled": True}})
    assert result.returncode == 0, result.stderr[-2000:]
    res = template(tmp_path, UC_STACK)["Resources"]
    (permit,) = _of(res, "AWS::BedrockAgentCore::Policy")
    assert permit["Name"].startswith("knowledge_read_")
    statement = json.dumps(permit["Definition"]["Cedar"]["Statement"])
    assert '\\"kb-policies___Retrieve\\"' in statement
    assert "kb-hr" not in statement
    assert '\\"uc-doc-reader/read\\"' in statement
    deps = json.loads((tmp_path / "cdk.out" / "manifest.json").read_text())[
        "artifacts"
    ][UC_STACK]["dependencies"]
    assert LAYER_STACK in deps


def test_with_cedar_off_a_claim_adds_no_permit(tmp_path):
    result = _with_reader(tmp_path)
    assert result.returncode == 0, result.stderr[-2000:]
    res = template(tmp_path, UC_STACK)["Resources"]
    assert not _of(res, "AWS::BedrockAgentCore::Policy")


PRODUCTION = LAYER / "fixtures" / "contract" / "knowledge-layer-production.yaml"


def test_production_with_cedar_enforce_synthesizes_layer_and_use_case(tmp_path):
    import yaml

    config = yaml.safe_load(PRODUCTION.read_text())
    assert config["security"]["cedar"]["mode"] == "ENFORCE"
    # The fixture's permit keys on a Cognito scope.
    assert config["identity"]["mode"] == "brokered"
    config["layers"]["knowledge"]["access"] = {"doc-reader": ["policies"]}
    config["use_cases"] = {"doc-reader": {}}
    result = synth(tmp_path, config, use_cases=LAYER / "tests" / "fixtures")
    assert result.returncode == 0, result.stderr[-2000:]
    uc = f"{config['project']}-{config['environment']}-uc-doc-reader"
    (permit,) = _of(
        template(tmp_path, uc)["Resources"], "AWS::BedrockAgentCore::Policy"
    )
    assert "kb-policies___Retrieve" in json.dumps(permit)


def test_the_platform_synthesizes_with_the_layer_off(tmp_path):
    result = synth(tmp_path, {})
    assert result.returncode == 0, result.stderr[-2000:]


@pytest.mark.parametrize("name", ["claims.py", "trusted.py"])
def test_the_check_links_its_shared_modules(name):
    # Linked, not copied, and the interceptor bundle carries the file, not the link.
    import shutil

    from stacks.gateway_stack import GatewayStack

    link = LAYER / "knowledge_check" / name
    target = REPO / "sap_kit" / name
    assert link.is_symlink() and not Path(link.readlink()).is_absolute()
    assert link.resolve() == target.resolve()
    staged = Path(
        GatewayStack._bundle_extensions(
            "tools/egress_interceptor", [{"path": "layers/knowledge/knowledge_check"}]
        )
    )
    try:
        bundled = staged / "extensions" / "knowledge_check" / name
        assert not bundled.is_symlink()
        assert bundled.read_text() == target.read_text()
    finally:
        shutil.rmtree(staged)


# ── Verify ──

_vspec = importlib.util.spec_from_file_location("knowledge_verify", LAYER / "verify.py")
layer_verify = importlib.util.module_from_spec(_vspec)
_vspec.loader.exec_module(layer_verify)


def test_verify_reports_an_unready_kb_source_or_failed_sync():
    ok_kb = {"name": "kb", "status": "ACTIVE"}
    ok = [{"dataSourceId": "d1", "name": "s", "status": "AVAILABLE"}]
    assert layer_verify.unhealthy(ok_kb, ok, {"d1": {"status": "COMPLETE"}}) is None
    assert layer_verify.unhealthy(ok_kb, ok, {"d1": None}) is None  # never synced yet
    assert "CREATING" in layer_verify.unhealthy(
        {"name": "kb", "status": "CREATING"}, ok, {}
    )
    bad = [{"dataSourceId": "d1", "name": "s", "status": "DELETE_UNSUCCESSFUL"}]
    assert "DELETE_UNSUCCESSFUL" in layer_verify.unhealthy(ok_kb, bad, {})
    assert "FAILED" in layer_verify.unhealthy(ok_kb, ok, {"d1": {"status": "FAILED"}})


def test_verify_accepts_only_the_unclaimed_client_refusal():
    unclaimed = "no use case claims knowledge access for client abc. This is an authorization decision; retrying will not change it."
    closed = "the knowledge layer could not read its settings or claims. This is an authorization decision; retrying will not change it."
    assert layer_verify.refused_by_check(unclaimed)
    assert not layer_verify.refused_by_check(closed)
    assert not layer_verify.refused_by_check('{"message": "Internal Server Error"}')


# ── Ops ──

_ospec = importlib.util.spec_from_file_location("knowledge_ops", LAYER / "ops.py")
layer_ops = importlib.util.module_from_spec(_ospec)
_ospec.loader.exec_module(layer_ops)


def test_cert_spec_names_the_base_connector_file_and_secret(tmp_path):
    p12 = tmp_path / "c.p12"
    p12.write_bytes(b"x")
    cfg = load({"bases": {"policies": _base()}})
    assert layer_ops.cert_spec(cfg, ["policies", "0", str(p12)]) == (
        "policies",
        0,
        p12,
        "kb/sharepoint",
    )


@pytest.mark.parametrize(
    "args, why",
    [
        (["policies"], "usage"),
        (["nope", "0", "f"], "no knowledge base"),
        (["policies", "1", "f"], "no connector 1"),
        (["policies", "x", "f"], "usage"),
        (["policies", "0", "/no/such.p12"], "no file"),
    ],
)
def test_cert_spec_refuses(args, why):
    cfg = load({"bases": {"policies": _base()}})
    with pytest.raises(ValueError, match=why):
        layer_ops.cert_spec(cfg, args)


def test_cert_spec_refuses_a_connector_that_is_not_sharepoint(tmp_path):
    p12 = tmp_path / "c.p12"
    p12.write_bytes(b"x")
    cfg = load({"bases": {"policies": _base(connectors=[{"type": "WEB"}])}})
    with pytest.raises(ValueError, match="SHAREPOINT"):
        layer_ops.cert_spec(cfg, ["policies", "0", str(p12)])


def test_an_unknown_verb_is_a_usage_error(capsys):
    assert layer_ops.main(["nope"]) == 2


class _Fake:
    def __init__(self, **kw):
        self.calls = []
        self.__dict__.update(kw)

    def get_parameter(self, Name):
        return {"Parameter": {"Value": self.value[Name.rsplit("/", 1)[1]]}}

    def put_object(self, **kw):
        self.calls.append(kw)


def _env(monkeypatch):
    monkeypatch.setenv("PROJECT_NAME", "p")
    monkeypatch.setenv("ENVIRONMENT", "e")
    monkeypatch.setenv("AWS_REGION", "us-east-1")


def test_sharepoint_cert_refuses_a_non_terminal_before_any_upload(
    monkeypatch, tmp_path, capsys
):
    import boto3

    _env(monkeypatch)
    p12 = tmp_path / "c.p12"
    p12.write_bytes(b"x")
    s3 = _Fake()
    monkeypatch.setattr(boto3, "client", lambda svc, **kw: s3)
    monkeypatch.setattr(layer_ops.sys.stdin, "isatty", lambda: False, raising=False)
    cfg = load({"bases": {"policies": _base()}})
    assert layer_ops.sharepoint_cert(cfg, ["policies", "0", str(p12)]) == 1
    assert "terminal" in capsys.readouterr().err
    assert s3.calls == []


@pytest.mark.parametrize("stored", [0, 1])
def test_sharepoint_cert_prompts_first_and_uploads_to_its_own_account(
    monkeypatch, tmp_path, stored
):
    import boto3

    _env(monkeypatch)
    p12 = tmp_path / "c.p12"
    p12.write_bytes(b"x")
    events = []

    class Sts:
        def get_caller_identity(self):
            return {"Account": "111111111111"}

    s3 = _Fake()
    s3.put_object = lambda **kw: events.append(("upload", kw))
    clients = {"ssm": _Fake(value={"cert-bucket": "certs"}), "sts": Sts(), "s3": s3}
    monkeypatch.setattr(boto3, "client", lambda svc, **kw: clients[svc])
    monkeypatch.setattr(layer_ops.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(
        layer_ops, "store", lambda *a: events.append(("store", a[0])) or stored
    )
    cfg = load({"bases": {"policies": _base()}})
    assert layer_ops.sharepoint_cert(cfg, ["policies", "0", str(p12)]) == stored
    if stored:  # the prompts failed or were left: nothing is uploaded
        assert events == [("store", "kb/sharepoint")]
        return
    assert [e[0] for e in events] == ["store", "upload"]
    upload = events[1][1]
    assert upload["Bucket"] == "certs" and upload["Key"] == "certs/policies/0.p12"
    assert upload["ExpectedBucketOwner"] == "111111111111"


def test_sync_reports_a_failed_source_and_continues(monkeypatch, capsys):
    import boto3
    from botocore.exceptions import ClientError

    _env(monkeypatch)

    class Agent:
        def get_paginator(self, op):
            assert op == "list_data_sources"
            return self

        def paginate(self, knowledgeBaseId):
            yield {"dataSourceSummaries": [{"dataSourceId": "a", "name": "one"}]}
            yield {"dataSourceSummaries": [{"dataSourceId": "b", "name": "two"}]}

        def start_ingestion_job(self, knowledgeBaseId, dataSourceId):
            if dataSourceId == "b":
                raise ClientError(
                    {"Error": {"Code": "ConflictException", "Message": "m"}}, "op"
                )
            return {"ingestionJob": {"ingestionJobId": "j1", "status": "STARTING"}}

    ssm = _Fake(value={"bases": json.dumps({"policies": {"knowledge_base_id": "kb"}})})
    monkeypatch.setattr(
        boto3, "client", lambda svc, **kw: Agent() if svc == "bedrock-agent" else ssm
    )
    cfg = load({"bases": {"policies": _base()}})
    assert layer_ops.sync(cfg, ["policies"]) == 1
    io = capsys.readouterr()
    assert "OK: one: sync j1" in io.out
    assert "FAIL: two: ConflictException" in io.err


def test_main_maps_usage_to_2_and_missing_env_to_1(monkeypatch, capsys):
    monkeypatch.delenv("PROJECT_NAME", raising=False)
    monkeypatch.setenv("LAYER_CONFIG", json.dumps({"bases": {"policies": _base()}}))
    assert layer_ops.main(["sync"]) == 2
    assert layer_ops.main(["sync", "policies"]) == 1
    assert "FAIL:" in capsys.readouterr().err


# ── S3 connector ──

S3_DOCS = {
    "type": "S3",
    "sync": "none",
    "parameters": {
        "connectionConfiguration": {"bucketName": "docs-bucket"},
        "filterConfiguration": {"inclusionPrefixes": ["policies/"]},
    },
}


def test_an_s3_connector_needs_its_bucket():
    with pytest.raises(ValueError, match="bucketName"):
        load({"bases": {"policies": _base(connectors=[{"type": "S3"}])}})


@pytest.mark.parametrize(
    "filters",
    [
        # A string would be granted one character at a time: p*, o*, l*, ...
        {"inclusionPrefixes": "policies/"},
        {"inclusionPrefixes": [""]},
        {"inclusionPrefixes": []},
        {"inclusionPrefixes": [1]},
        "policies/",
    ],
)
def test_s3_inclusion_prefixes_are_non_empty_strings(filters):
    connector = {
        **S3_DOCS,
        "parameters": {**S3_DOCS["parameters"], "filterConfiguration": filters},
    }
    with pytest.raises(ValueError, match="inclusionPrefixes"):
        load({"bases": {"policies": _base(connectors=[connector])}})


def test_an_s3_connectors_role_reads_only_its_bucket_and_prefixes(tmp_path):
    res = _layer(tmp_path, {"bases": {"policies": _base(connectors=[S3_DOCS])}})
    statements = [
        s
        for p in _of(res, "AWS::IAM::Policy")
        for s in p["PolicyDocument"]["Statement"]
        if any(a.startswith("s3:") for a in _list(s["Action"]))
    ]
    text = json.dumps(statements)
    assert "docs-bucket" in text
    listing = [s for s in statements if "s3:ListBucket" in _list(s["Action"])]
    assert listing and all("docs-bucket" in json.dumps(s["Resource"]) for s in listing)
    reads = [
        s
        for s in statements
        if "docs-bucket" in json.dumps(s["Resource"])
        and "s3:GetObject" in _list(s["Action"])
    ]
    assert reads and all(
        "docs-bucket/policies/*" in json.dumps(s["Resource"]) for s in reads
    )
    # Only while this account owns a bucket of that name.
    for s in listing + reads:
        assert s["Condition"] == {
            "StringEquals": {"s3:ResourceAccount": "111111111111"}
        }


def test_an_s3_connectors_grants_follow_a_named_bucket_owner(tmp_path):
    connector = copy.deepcopy(S3_DOCS)
    connector["parameters"]["connectionConfiguration"]["bucketOwnerAccountId"] = (
        "222222222222"
    )
    res = _layer(tmp_path, {"bases": {"policies": _base(connectors=[connector])}})
    owners = {
        json.dumps(s.get("Condition"))
        for p in _of(res, "AWS::IAM::Policy")
        for s in p["PolicyDocument"]["Statement"]
        if "docs-bucket" in json.dumps(s["Resource"])
    }
    assert owners == {
        json.dumps({"StringEquals": {"s3:ResourceAccount": "222222222222"}})
    }


def test_an_s3_connector_names_its_bucket_owner(tmp_path):
    res = _layer(tmp_path, {"bases": {"policies": _base(connectors=[S3_DOCS])}})
    (ds,) = _of(res, "AWS::Bedrock::DataSource")
    managed = ds["DataSourceConfiguration"][
        "ManagedKnowledgeBaseConnectorConfiguration"
    ]
    connection = managed["ConnectorParameters"]["connectionConfiguration"]
    assert connection["bucketName"] == "docs-bucket"
    assert connection["bucketOwnerAccountId"] == "111111111111"
