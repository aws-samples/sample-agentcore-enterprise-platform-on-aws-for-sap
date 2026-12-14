# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""`layers.knowledge` in platform.yaml: the bases, and which use case may read each.

```yaml
layers:
  knowledge:
    bases:
      policies:
        description: Finance policies and vendor contracts   # the tool's description
        acl: false                    # required; permanent once a connector exists
        connectors:
          - type: SHAREPOINT
            secret_name: kb/sharepoint   # {"clientId", "certificatePassword"}
            tenant_id: <Entra tenant id>
            site_urls: [https://contoso.sharepoint.com/sites/finance]
            sync: daily               # none | daily
            parameters: {}            # merged into the connector's parameters
    access:                           # the operator's ceiling per use case
      <use case>: [policies]
```

Each base is one managed knowledge base and one Gateway target, `kb-<base>`.
`acl: false` means every document the connector crawls is returned to every caller
the layer's check lets through: scope `site_urls` to what each claiming use case may
read. `acl: true`, filtering by the person's own permissions, needs the people path,
which is not built yet.

Any managed connector type is accepted. The layer sets `type`, `aclEnabled` and, given
`secret_name`, `connectionConfiguration.secretArn` (`RESERVED`); for SHAREPOINT also
`connectionConfiguration.tenantId`, `.authType` (Entra app-only), `.certificateS3Path`
and `dataEntityConfiguration.siteUrls` (`RESERVED_BY_TYPE`). It defaults `version` to
"1", which `parameters` may override. `parameters` holds the rest of the connector's
own fields, such as another type's `authType`, and may not set the ones the layer sets
for that type, in any letter case. For SHAREPOINT, `parameters.dataEntityConfiguration`
may set only `crawlFiles`, `crawlPages` and `crawlSubsites`
(`SHAREPOINT_ENTITY_FIELDS`), and `filterConfiguration.inclusionItemPaths`, which
crawls past `site_urls`, is refused. For S3, `filterConfiguration.inclusionPrefixes`,
which the layer's grant follows, is a list of non-empty strings.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from knowledge_layer import names

SITE_URL = re.compile(r"https://[^/\s]+/(sites|teams|personal)/[^/\s]+/?")
#: The connector-parameter paths the layer sets for every connector type.
RESERVED = frozenset(
    {("type",), ("aclEnabled",), ("connectionConfiguration", "secretArn")}
)
#: And those it sets for one type only.
RESERVED_BY_TYPE = {
    "SHAREPOINT": frozenset(
        {
            ("connectionConfiguration", "authType"),
            ("connectionConfiguration", "certificateS3Path"),
            ("connectionConfiguration", "tenantId"),
            ("dataEntityConfiguration", "siteUrls"),
        }
    )
}
#: For SHAREPOINT, the only fields `parameters` may set under `dataEntityConfiguration`
#: (its documented ones besides `siteUrls`), so nothing there widens the crawl past
#: the sites the operator listed except `crawlSubsites`, by choice.
SHAREPOINT_ENTITY_FIELDS = frozenset({"crawlFiles", "crawlPages", "crawlSubsites"})
#: And never `filterConfiguration.inclusionItemPaths`: with it the connector crawls
#: those items without checking them against `siteUrls`.
SHAREPOINT_REFUSED = frozenset({("filterconfiguration", "inclusionitempaths")})


def _lower(path: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(k.lower() for k in path)


def _paths(value: dict, prefix: tuple[str, ...] = ()) -> set[tuple[str, ...]]:
    found = set()
    for key, inner in value.items():
        path = (*prefix, key)
        found.add(path)
        if isinstance(inner, dict):
            found |= _paths(inner, path)
    return found


class Connector(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(pattern=r"^[A-Z][A-Z0-9_]*$")
    secret_name: str | None = None
    tenant_id: str | None = None
    site_urls: list[str] = []
    sync: Literal["none", "daily"] = "daily"
    parameters: dict = {}

    @model_validator(mode="after")
    def _check(self):
        held = RESERVED | RESERVED_BY_TYPE.get(self.type, frozenset())
        # Case-insensitive: `SecretArn` would sit beside the layer's `secretArn`.
        lowered = {_lower(p) for p in held}
        reserved = sorted(
            ".".join(p) for p in _paths(self.parameters) if _lower(p) in lowered
        )
        if reserved:
            raise ValueError(f"parameters may not set {reserved}: the layer sets them")
        for parent in sorted({p[0] for p in held if len(p) > 1}):
            for key in self.parameters:
                if key.lower() != parent.lower():
                    continue
                if key != parent or not isinstance(self.parameters[key], dict):
                    raise ValueError(
                        f"parameters.{key} must be a mapping spelled {parent}: the "
                        "layer sets fields under it"
                    )
        if self.type == "SHAREPOINT":
            entity = self.parameters.get("dataEntityConfiguration") or {}
            beyond = sorted(set(entity) - SHAREPOINT_ENTITY_FIELDS)
            if beyond:
                raise ValueError(
                    f"parameters.dataEntityConfiguration may set only "
                    f"{sorted(SHAREPOINT_ENTITY_FIELDS)}, not {beyond}"
                )
            refused = sorted(
                ".".join(p)
                for p in _paths(self.parameters)
                if _lower(p) in SHAREPOINT_REFUSED
            )
            if refused:
                raise ValueError(
                    f"parameters may not set {refused}: it crawls past site_urls"
                )
        if self.type == "S3":
            bucket = (self.parameters.get("connectionConfiguration") or {}).get(
                "bucketName"
            )
            if not isinstance(bucket, str) or not bucket:
                raise ValueError(
                    "an S3 connector needs parameters.connectionConfiguration.bucketName: "
                    "the layer grants the knowledge base read on that bucket"
                )
            # The layer grants s3:GetObject under each prefix: a string would be
            # read one character at a time, an empty prefix as the whole bucket.
            filters = self.parameters.get("filterConfiguration", {})
            prefixes = (
                filters.get("inclusionPrefixes", ["-"])
                if isinstance(filters, dict)
                else None
            )
            if not (
                isinstance(prefixes, list)
                and prefixes
                and all(isinstance(p, str) and p for p in prefixes)
            ):
                raise ValueError(
                    "parameters.filterConfiguration.inclusionPrefixes is a list of "
                    "non-empty strings; leave it out to crawl the whole bucket"
                )
        if self.type == "SHAREPOINT":
            missing = [
                k
                for k in ("secret_name", "tenant_id", "site_urls")
                if not getattr(self, k)
            ]
            if missing:
                raise ValueError(f"a SHAREPOINT connector needs {missing}")
            bad = [u for u in self.site_urls if not SITE_URL.fullmatch(u)]
            if bad:
                raise ValueError(
                    f"site_urls {bad}: each is https:// and names a site under "
                    "/sites/, /teams/ or /personal/"
                )
        return self


class Base(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1, max_length=200)
    acl: bool
    connectors: list[Connector] = []

    @field_validator("acl")
    @classmethod
    def _no_acl_yet(cls, acl: bool) -> bool:
        if acl:
            raise ValueError(
                "acl: true filters by the person's own permissions, and the people "
                "path that passes a verified person is not built yet; use acl: false"
            )
        return acl


class KnowledgeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bases: dict[str, Base] = {}
    access: dict[str, list[str]] = {}

    @model_validator(mode="after")
    def _check(self):
        for base in self.bases:
            names.target(base)
        for uc, bases in self.access.items():
            unknown = sorted(set(bases) - set(self.bases))
            if unknown:
                raise ValueError(
                    f"access.{uc} names bases {unknown} that are not defined"
                )
        return self


def load(raw: dict | None) -> KnowledgeConfig:
    try:
        return KnowledgeConfig.model_validate(raw or {})
    except ValueError as e:
        raise ValueError(f"platform.yaml layers.knowledge is invalid:\n{e}") from None
