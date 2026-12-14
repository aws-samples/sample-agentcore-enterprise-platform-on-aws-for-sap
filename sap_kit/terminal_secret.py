# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Write a credential pair to Secrets Manager from a terminal, never from argv or a pipe. Shared by the layers' operator commands."""

import json
import sys


def store(
    name: str, id_key: str, secret_key: str, region: str | None, owner: str
) -> int:
    """Create secret `name`, or put a new version merged over the old one. An exit code.

    The value is read with getpass from a terminal only: never argv, never a pipe, so
    it is not in `ps`, shell history or a CI log.
    """
    from getpass import getpass

    import boto3

    if not sys.stdin.isatty():
        print("FAIL: secrets reads the credential from a terminal", file=sys.stderr)
        return 1
    sm = boto3.client("secretsmanager", region_name=region)
    try:
        current = json.loads(sm.get_secret_value(SecretId=name)["SecretString"])
    except sm.exceptions.ResourceNotFoundException:
        current = None
    except ValueError:
        current = "not JSON"
    if current is not None and not isinstance(current, dict):
        print(f"FAIL: {name} is not a JSON object; fix it by hand", file=sys.stderr)
        return 1
    old_id = str((current or {}).get(id_key) or "")
    if current is None:
        print(f"{name}: does not exist yet; it will be created")
    else:
        stored = "set" if current.get(secret_key) else "unset"
        print(f"{name}: {id_key}={old_id or '(unset)'}, {secret_key} {stored}")
    new_id = input(f"{id_key}{f' [{old_id}]' if old_id else ''}: ").strip() or old_id
    value = getpass(f"{secret_key}: ")
    if not new_id or not value:
        print(f"FAIL: both {id_key} and {secret_key} are needed", file=sys.stderr)
        return 1
    body = json.dumps({**(current or {}), id_key: new_id, secret_key: value})
    if current is None:
        sm.create_secret(
            Name=name, SecretString=body, Description=f"{owner}: written by ops.py"
        )
    else:
        sm.put_secret_value(SecretId=name, SecretString=body)
    print(f"OK: {name}: {id_key}={new_id}, {secret_key} stored")
    return 0
