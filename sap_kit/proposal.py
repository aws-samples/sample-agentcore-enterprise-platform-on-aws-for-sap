# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""A proposed SAP write and its digest: the one function `ask()`, `approved()` and a use
case's interceptor check all use, so an approval admits exactly the write a person saw.

Stdlib only, with no package-relative import: a check package, `sap_kit/runs/` and an agent's
`kit/` each link this file.

The write: `{op, service, entity, key, fields: [{name, proposed, current?}]}`. `op` is `update`,
`create` or `function_import`; `key` names the entity's key fields for an update and a create (a
create's call carries them in its payload) and is `{}` for a function import, whose `entity` is
the function's name and whose fields are its parameters. A function import can also carry
`method`, the HTTP method its call names, upper case. Every value is a string. The digest is
SHA-256 of the canonical JSON of `{op, service, entity, key, fields: {name: proposed}}`, plus
`method` when the write names one, sorted keys, no whitespace; `current` only informs the person
and is not in it. A function import approved for one method so never admits the same call with
another, and a call that names no method matches only a write that names none.

A proposal holds 1 to MAX_OPTIONS options, `{id, label, effect?, write?, digest?}`; an option
with a write carries that write's digest, and one without a write makes no SAP change.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re

#: The write a proposal can describe, and its tool.
OPS = {
    "update": "odata_update",
    "create": "odata_create",
    "function_import": "odata_function_import",
}
#: Every SAP write tool. A check refuses those it cannot match to a proposal.
WRITE_TOOLS = ("odata_create", "odata_function_import", "odata_update")
MAX_FIELDS = 40
MAX_OPTIONS = 6
_MAX_TEXT = 1000
_OPTION_ID = re.compile(r"[a-z][a-z0-9_]{0,39}")


def _text(value) -> str:
    if isinstance(value, str):
        text = value
    elif value is None or isinstance(value, (bool, int, float)):
        text = json.dumps(value)
    else:
        raise ValueError("a value must be a string, number, boolean or null")
    if len(text) > _MAX_TEXT:
        raise ValueError(f"a value is longer than {_MAX_TEXT} characters")
    return text


def _name(value, what: str) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= 200:
        raise ValueError(f"{what} must be a string of 1 to 200 characters")
    return value


def narrow(write) -> dict:
    """`write`, checked and with every value a string; ValueError says what is wrong."""
    if not isinstance(write, dict):
        raise ValueError("the write must be an object")  # noqa: TRY004
    op = write.get("op")
    if op not in OPS:
        raise ValueError("op must be update, create or function_import")
    service = _name(write.get("service"), "service")
    entity = _name(write.get("entity"), "entity")
    key = write.get("key")
    if op == "function_import":
        if key not in (None, {}):
            raise ValueError("a function import has no key")
        key = {}
    elif not isinstance(key, dict) or not key:
        raise ValueError("a write names the entity's key")
    key = {_name(k, "a key field"): _text(v) for k, v in key.items()}
    fields = write.get("fields")
    if not isinstance(fields, list) or not 1 <= len(fields) <= MAX_FIELDS:
        raise ValueError(f"fields must list 1 to {MAX_FIELDS} fields")
    out, names = [], set()
    for field in fields:
        if not isinstance(field, dict) or "proposed" not in field:
            raise ValueError("each field is {name, proposed, current?}")
        name = _name(field.get("name"), "a field's name")
        if name in names:
            raise ValueError(f"field {name} is named twice")
        if name in key:
            raise ValueError(f"{name}: a key field cannot also be a field")
        names.add(name)
        row = {"name": name, "proposed": _text(field["proposed"])}
        if field.get("current") is not None:
            row["current"] = _text(field["current"])
        out.append(row)
    narrowed = {
        "op": op,
        "service": service,
        "entity": entity,
        "key": key,
        "fields": out,
    }
    method = write.get("method") if op == "function_import" else None
    if method is not None:
        if not isinstance(method, str) or not re.fullmatch(r"[A-Za-z]{1,10}", method):
            raise ValueError("a function import's method is a word such as GET or POST")
        narrowed["method"] = method.upper()
    return narrowed


def canonical(write) -> str:
    w = narrow(write)
    bound = {
        "op": w["op"],
        "service": w["service"],
        "entity": w["entity"],
        "key": w["key"],
        "fields": {f["name"]: f["proposed"] for f in w["fields"]},
    }
    if "method" in w:
        bound["method"] = w["method"]
    return json.dumps(
        bound,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def digest(write) -> str:
    return hashlib.sha256(canonical(write).encode()).hexdigest()


def narrow_options(options) -> list[dict]:
    """`options`, checked, each write narrowed and its digest recomputed; ValueError says
    what is wrong."""
    if not isinstance(options, list) or not 1 <= len(options) <= MAX_OPTIONS:
        raise ValueError(f"a proposal has 1 to {MAX_OPTIONS} options")
    out, ids = [], set()
    for o in options:
        if not isinstance(o, dict):
            raise ValueError("each option is {id, label, effect?, write?}")  # noqa: TRY004
        oid = o.get("id")
        if not isinstance(oid, str) or not _OPTION_ID.fullmatch(oid) or oid in ids:
            raise ValueError("option ids are unique, lower case, 1 to 40 characters")
        ids.add(oid)
        label = o.get("label")
        if not isinstance(label, str) or not label.strip() or len(label) > 80:
            raise ValueError(f"option {oid}: a label of 1 to 80 characters")
        row = {"id": oid, "label": label}
        if o.get("effect") is not None:
            if not isinstance(o["effect"], str) or len(o["effect"]) > 240:
                raise ValueError(f"option {oid}: an effect of up to 240 characters")
            row["effect"] = o["effect"]
        if o.get("write") is not None:
            row["write"] = narrow(o["write"])
            row["digest"] = digest(row["write"])
        out.append(row)
    return out


def option(options: list[dict], option_id) -> dict:
    """The option named `option_id`; KeyError when there is none."""
    for o in options:
        if o["id"] == option_id:
            return o
    raise KeyError(option_id)


def same_digest(given, expected) -> bool:
    """`compare_digest` on two non-empty ASCII strings; anything else is no match."""
    texts = all(isinstance(v, str) and v and v.isascii() for v in (given, expected))
    return texts and hmac.compare_digest(given, expected)


def outside(write: dict, allowed: dict) -> str | None:
    """Why the use case's allowlist refuses `write` (narrowed), or None.

    `allowed`: service -> entity -> {"ops": [...], "key": [...], "fields": [...]}.
    """
    rule = (allowed.get(write["service"]) or {}).get(write["entity"])
    where = f"{write['service']}/{write['entity']}"
    if rule is None:
        return f"{where} is not a write this use case makes"
    if write["op"] not in rule["ops"]:
        return f"this use case does not {write['op']} {where}"
    if sorted(write["key"]) != sorted(rule["key"]):
        return f"{where} is keyed by {', '.join(rule['key'])}"
    off = sorted({f["name"] for f in write["fields"]} - set(rule["fields"]))
    if off:
        return f"this use case may not change {', '.join(off)} on {where}"
    return None


def text_only(arguments) -> bool:
    """Are the payload and identifier values of a write call all strings? A digest binds
    text, so a call sending null, a number or a boolean cannot be the approved write."""
    if not isinstance(arguments, dict):
        return True
    return all(
        isinstance(v, str)
        for part in (
            arguments.get("payload"),
            arguments.get("identifier_fields"),
            arguments.get("parameters"),
        )
        if isinstance(part, dict)
        for v in part.values()
    )


def of_call(tool: str, arguments, *, key_names=None) -> dict | None:
    """The write a SAP write tool's call makes, narrowed; None when no proposal can match it
    (a nested value, a parameter that is not text, a create whose key `key_names` cannot
    split out)."""
    op = next((o for o, t in OPS.items() if t == tool), None)
    if op is None or not isinstance(arguments, dict) or not text_only(arguments):
        return None
    payload = arguments.get("parameters" if op == "function_import" else "payload")
    if not isinstance(payload, dict):
        return None
    if op == "function_import":
        key, rest = {}, payload
    elif op == "update":
        key, rest = arguments.get("identifier_fields"), payload
    else:
        if not key_names or any(k not in payload for k in key_names):
            return None
        key = {k: payload[k] for k in key_names}
        rest = {k: v for k, v in payload.items() if k not in key}
    if not isinstance(key, dict) or any(
        isinstance(v, (dict, list)) for v in (*key.values(), *rest.values())
    ):
        return None
    write = {
        "op": op,
        "service": arguments.get("service_name"),
        "entity": arguments.get(
            "function_name" if op == "function_import" else "entity_set"
        ),
        "key": key,
        "fields": [{"name": k, "proposed": v} for k, v in rest.items()],
    }
    if op == "function_import" and arguments.get("method") is not None:
        write["method"] = arguments["method"]
    try:
        return narrow(write)
    except ValueError:
        return None


def call_digest(tool: str, arguments, *, key_names=None) -> str | None:
    write = of_call(tool, arguments, key_names=key_names)
    return None if write is None else digest(write)


def arguments(write) -> tuple[str, dict]:
    """The bare tool and the arguments that make `write`."""
    w = narrow(write)
    fields = {f["name"]: f["proposed"] for f in w["fields"]}
    if w["op"] == "function_import":
        args = {
            "service_name": w["service"],
            "function_name": w["entity"],
            "parameters": fields,
        }
        if "method" in w:
            args["method"] = w["method"]
        return OPS["function_import"], args
    args = {"service_name": w["service"], "entity_set": w["entity"]}
    if w["op"] == "update":
        args |= {"identifier_fields": w["key"], "payload": fields}
    else:
        args["payload"] = {**w["key"], **fields}
    return OPS[w["op"]], args
