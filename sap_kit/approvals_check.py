# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""A use case's approvals check: its SAP calls stay inside its allowlist, and a write goes
through only with a live grant for exactly that write (`sap_kit/approvals.py` builds what it
reads).

Linked into the use case's check package, `<module>_check/`, beside `emergency_stop.py`,
`proposal.py`, `run_grant.py` and the SAP layer's `trusted.py`; the package's `__init__.py` is
`check = approvals_check.checker("<name>", allowed=ALLOWED, reads=READS)`, from its own
`allowed.py`. It imports nothing from `sap_kit`, so it works bundled on its own.

The interceptor runs it on every SAP target (prefix `sap-`), so it decides only its own use
case's calls, in this order:

- a call to no SAP target, or a read when `reads` is None, passes on, read nothing;
- a call from an app its settings do not name passes on: the layer's check and the other use
  cases' checks decide it;
- its own read must name a service in `reads`;
- its own write must be a create or an update inside `allowed` (a create's key is split out of
  its payload by the allowlist's key names), else it is refused before any grant is read;
- then it is refused while the emergency stop stands, without a live grant for this run and
  client whose secret matches, or when the grant's digest or SAP target is not this call's
  (a grant with no target pins none and refuses);
- else the check spends the grant, a delete conditional on its secret and digest, and lets
  the write through: a grant admits its one write once, and a second call holds no live grant.

Its reads, all with the interceptor's role: the settings `<SSM_PREFIX>/use-cases/<name>/
approvals-check` (`{grants_table, callers, stop_parameter, stop_missing_stands}`; other keys
are ignored; `stop_missing_stands` makes a missing stop parameter stand), trusted
only when CloudFormation wrote them and kept TTL_SECONDS; the stop parameter and the run's
grant on each of its own writes, and the grant's delete when the write goes through. A
failed settings or grant read or delete raises, which the interceptor
turns into a refusal of every call on its targets until the read works again, as the layer's
own check does. The stop never raises: a stop that cannot be read, or settings that name no
stop parameter, count as a stop standing, so the write is refused.
"""

from __future__ import annotations

import hmac
import json
import os
import time
from collections.abc import Callable, Collection

from . import emergency_stop, proposal, run_grant, trusted

TTL_SECONDS = 60
TARGET_PREFIX = "sap-"
SUFFIX = ". This is an authorization decision; retrying will not change it."

_clients_cache = None
_cache: tuple[float, dict] | None = None


def _clients():
    global _clients_cache
    if _clients_cache is None:
        import boto3

        _clients_cache = (boto3.client("ssm"), boto3.resource("dynamodb"))
    return _clients_cache


def _settings(name: str) -> dict:
    global _cache
    now = time.monotonic()
    if _cache is None or now - _cache[0] >= TTL_SECONDS:
        ssm, _ = _clients()
        value = trusted.cloudformation_wrote(
            ssm, f"{os.environ['SSM_PREFIX']}/use-cases/{name}/approvals-check"
        )
        _cache = (now, json.loads(value))
    return _cache[1]


def decide(
    *,
    name: str,
    tool: str,
    arguments,
    allowed: dict,
    reads: Collection[str] | None,
    callers: Callable[[], Collection[str]],
    caller: Callable[[], str],
    stopped: Callable[[], bool],
    grant: Callable[[], object | None],
    spend: Callable[[object], bool],
    secret: str | None,
    now: int,
) -> str | None:
    """The refusal for this call, or None. Callables, so a call refused or passed on its
    name alone reads nothing; `spend(grant)` deletes the grant that admits this write, and is
    False when it is already gone."""
    target, _, bare = tool.partition("___")
    is_write = bare in proposal.WRITE_TOOLS
    if not target.startswith(TARGET_PREFIX) or (not is_write and reads is None):
        return None
    if caller() not in callers():
        return None
    if "___" in bare:
        return f"{name} does not make the call {tool}"
    args = arguments if isinstance(arguments, dict) else {}
    if not is_write:
        # A write's own service is readable too: the re-read and read-back use it.
        readable = set(reads) | set(allowed)
        if args.get("service_name") in readable:
            return None
        return f"{name} reads only {', '.join(sorted(readable)) or 'no service'}"
    service = args.get("service_name")
    entity = args.get(
        "function_name" if bare == "odata_function_import" else "entity_set"
    )
    rule = (allowed.get(service) or {}).get(entity)
    if rule is None:
        return f"{service}/{entity} is not a write this use case makes"
    if not proposal.text_only(args):
        return f"{name} writes only text values; this call sends another type"
    write = proposal.of_call(bare, args, key_names=rule["key"])
    if write is None:
        return f"this call does not name every key field of {service}/{entity}"
    reason = proposal.outside(write, allowed)
    if reason:
        return reason
    if stopped():
        return f"the emergency stop stands for {name}: no SAP write goes through"
    no_grant = f"{name}'s SAP writes need an approved proposal, and this call holds no live grant for one"
    found = grant()
    if found is None or not run_grant.live(found, caller(), secret, now):
        return no_grant
    if not found.digest or not hmac.compare_digest(
        found.digest, proposal.digest(write)
    ):
        return f"this write is not the one {name}'s approved proposal names"
    if not found.target or not hmac.compare_digest(found.target, target):
        return f"this write goes to {target}, not the system {name}'s approved proposal names"
    # Spent before the write, so a repeat of it (a retry, a compromised runtime) finds none.
    if not spend(found):
        return no_grant
    return None


def checker(name: str, *, allowed: dict, reads: Collection[str] | None = None):
    """The interceptor's `check(body, headers)` for use case `name`."""
    reads = None if reads is None else frozenset(reads)

    def check(body: dict, headers: dict | None) -> str | None:
        params = body.get("params") or {}
        tool = str(params.get("name") or "")
        target, _, bare = tool.partition("___")
        if not target.startswith(TARGET_PREFIX) or (
            reads is None and bare not in proposal.WRITE_TOOLS
        ):
            return None
        settings = _settings(name)
        _, dynamodb = _clients()
        run_id = run_grant.header(headers, run_grant.RUN_ID_HEADER)

        def grant():
            item = run_grant.read(grants(), run_id) if run_id else None
            return run_grant.Grant.of(item) if item else None

        def grants():
            return dynamodb.Table(settings["grants_table"])

        def stopped() -> bool:
            name = settings.get("stop_parameter")
            if not name:
                return True
            return (
                emergency_stop.standing(
                    _clients()[0],
                    name,
                    missing_stands=settings.get("stop_missing_stands") is True,
                )
                is not None
            )

        reason = decide(
            name=name,
            tool=tool,
            arguments=params.get("arguments"),
            allowed=allowed,
            reads=reads,
            callers=lambda: settings["callers"],
            caller=lambda: run_grant.caller_key(run_grant.bearer_claims(headers)),
            stopped=stopped,
            grant=grant,
            spend=lambda found: run_grant.spend(grants(), found),
            secret=run_grant.header(headers, run_grant.grant_header(name)),
            now=int(time.time()),
        )
        return None if reason is None else reason + SUFFIX

    return check
