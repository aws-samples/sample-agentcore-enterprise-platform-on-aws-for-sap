# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

import infra_utils.platform_config as pc
from scripts.preflight import (
    CommandResult,
    CommandRunner,
    Preflight,
    _assert_read_only_aws_calls,
    declared_secrets,
)

ACCOUNT = "111122223333"
DEMO_LAYERS = Path(__file__).resolve().parent / "fixtures" / "platform" / "layers"


@pytest.fixture
def demo_layer(monkeypatch) -> None:
    """The tests' own layer, `demo`, as the installed layers, so a manifest may enable it."""
    monkeypatch.setattr(
        pc, "discover_layers", lambda *_: pc._discover(DEMO_LAYERS, pc.LayerManifest)
    )


@pytest.fixture
def tmp_path() -> Iterator[Path]:
    """A private temp dir independent of pytest's basetemp.

    The built-in fixture fails at setup when the configured basetemp parent
    does not exist; these tests only need an empty scratch directory.
    """
    with tempfile.TemporaryDirectory() as directory:
        yield Path(directory)


class FakeRunner:
    def __init__(
        self, overrides: dict[tuple[str, ...], CommandResult] | None = None
    ) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.overrides = overrides or {}

    def run(self, args: Sequence[str]) -> CommandResult:
        call = tuple(args)
        self.calls.append(call)
        for prefix, result in self.overrides.items():
            if call[: len(prefix)] == prefix:
                return result
        defaults = {
            ("node", "--version"): CommandResult(0, "v20.19.0"),
            ("npm", "--version"): CommandResult(0, "10.8.2"),
            ("aws", "--version"): CommandResult(0, "aws-cli/2.31.0"),
            ("bash", "--version"): CommandResult(0, "GNU bash, version 5.2.37"),
            ("npx", "--no-install", "cdk"): CommandResult(0, "2.1024.0"),
            (
                "aws",
                "sts",
                "get-caller-identity",
            ): CommandResult(
                0,
                f"{ACCOUNT}\tarn:aws:sts::{ACCOUNT}:assumed-role/EbaOperator/session",
            ),
            ("aws", "configure", "get"): CommandResult(0, "us-east-1"),
            ("aws", "secretsmanager", "describe-secret"): CommandResult(
                0, '{"Name": "x", "VersionIdsToStages": {"v1": ["AWSCURRENT"]}}'
            ),
            ("aws", "secretsmanager", "get-secret-value"): CommandResult(0, "32"),
            ("aws", "bedrock", "get-inference-profile"): CommandResult(
                0, f"arn:aws:bedrock:us-east-1:{ACCOUNT}:inference-profile/test"
            ),
            ("aws", "iam", "get-account-summary"): CommandResult(0, "120\t1000"),
        }
        for prefix, result in defaults.items():
            if call[: len(prefix)] == prefix:
                return result
        return CommandResult(1, stderr=f"unexpected test command: {call}")


def _which(command: str) -> str | None:
    return None if command == "docker" else f"/test/bin/{command}"


def _manifest(tmp_path: Path, *, account: str = ACCOUNT) -> Path:
    path = tmp_path / "platform.yaml"
    path.write_text(
        f"""
project: preflight-test
environment: dev
region: us-east-1
deployment:
  platform_account: "{account}"
identity:
  idp: entra_id
  tenant_id: "697a5720-ec4f-42dc-9713-d01182b20533"
  client_id: "bec79924-165d-42b5-8ae7-f9f57fc6dbaa"
  client_secret_name: agentcore/test-idp
agents:
  model_id: us.anthropic.claude-sonnet-4-6
""",
        encoding="utf-8",
    )
    return path


def _preflight(path: Path, runner: FakeRunner, repo_root: Path) -> Preflight:
    return Preflight(
        path,
        runner=runner,
        which=_which,
        python_version=(3, 13, 7),
        repo_root=repo_root,
    )


def test_preflight_passes_with_read_only_calls(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # An exported region outranks the manifest's, and this asserts the manifest's.
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    runner = FakeRunner()

    result = _preflight(_manifest(tmp_path), runner, tmp_path).run()

    output = capsys.readouterr().out
    assert result == 0
    assert f"matches pinned account {ACCOUNT}" in output
    assert "agentcore/test-idp exists and is non-empty" in output
    assert "is discoverable from us-east-1" in output
    assert "No AWS resources were changed." in output
    _assert_read_only_aws_calls(runner.calls)


def test_preflight_fails_on_missing_secret_without_printing_a_value(
    tmp_path: Path, capsys
) -> None:
    runner = FakeRunner(
        {
            (
                "aws",
                "secretsmanager",
                "describe-secret",
            ): CommandResult(254, stderr="ResourceNotFoundException")
        }
    )

    result = _preflight(_manifest(tmp_path), runner, tmp_path).run()

    output = capsys.readouterr().out
    assert result == 1
    assert "agentcore/test-idp does not exist" in output
    assert "create or repair it before build" in output
    assert "secret-string" not in output.lower()
    _assert_read_only_aws_calls(runner.calls)


def test_preflight_checks_every_secret_a_layer_or_use_case_names(
    tmp_path: Path, capsys, demo_layer
) -> None:
    """A layer's or use case's `secret_name` / `*_secret_name` is a secret the operator
    creates (a layer's system secret, for one): doctor checks it exists, and core names
    no layer to do it."""
    path = _manifest(tmp_path)
    path.write_text(
        path.read_text(encoding="utf-8")
        + """layers:
  demo:
    systems:
      s4: {secret_name: lab/sap/s4, unattended: {secret_name: lab/sap/s4-m2m}}
""",
        encoding="utf-8",
    )
    runner = FakeRunner(
        {
            (
                "aws",
                "secretsmanager",
                "describe-secret",
            ): CommandResult(254, stderr="ResourceNotFoundException")
        }
    )

    result = _preflight(path, runner, tmp_path).run()

    output = capsys.readouterr().out
    assert result == 1
    assert "lab/sap/s4 does not exist" in output
    assert "lab/sap/s4-m2m does not exist" in output
    assert "layers.demo.systems.s4.secret_name" in output
    assert "no pre-created secret is required" not in output
    _assert_read_only_aws_calls(runner.calls)
    # A use case's `<what>_secret_name` counts too; other keys and empty values don't.
    assert declared_secrets(
        {
            "bo": {
                "direct": {"delegating_secret_name": "lab/d", "client_id": "x"},
                "a": "",
            }
        },
        "use_cases",
    ) == [("use_cases.bo.direct.delegating_secret_name", "lab/d")]


def test_preflight_stops_account_scoped_reads_on_account_mismatch(
    tmp_path: Path, capsys
) -> None:
    runner = FakeRunner()

    result = _preflight(
        _manifest(tmp_path, account="999988887777"), runner, tmp_path
    ).run()

    output = capsys.readouterr().out
    assert result == 1
    assert f"credentials resolve to {ACCOUNT}" in output
    assert "platform.yaml pins 999988887777" in output
    assert not any(call[:2] == ("aws", "secretsmanager") for call in runner.calls)
    assert not any(call[:2] == ("aws", "bedrock") for call in runner.calls)
    _assert_read_only_aws_calls(runner.calls)


def test_preflight_fails_when_migration_build_context_is_missing(
    tmp_path: Path, capsys
) -> None:
    manifest = tmp_path / "migration.yaml"
    manifest.write_text(
        f"""
project: migration-test
environment: eba
region: us-east-1
deployment:
  platform_account: "{ACCOUNT}"
migration:
  source:
    platform: ec2
    build:
      context: ./customer-agent
      dockerfile: Dockerfile
    port: 8000
    invoke_path: /run
  target:
    runtime: agentcore
    mode: adapter
""",
        encoding="utf-8",
    )
    runner = FakeRunner()

    result = _preflight(manifest, runner, tmp_path).run()

    output = capsys.readouterr().out
    assert result == 1
    assert "build context does not exist" in output
    assert "migrated container owns its model configuration" in output
    _assert_read_only_aws_calls(runner.calls)


_NOT_FOUND = {
    ("aws", "secretsmanager", "describe-secret"): CommandResult(
        254, stderr="ResourceNotFoundException"
    )
}


def _migration_manifest(tmp_path: Path) -> Path:
    manifest = tmp_path / "migration.yaml"
    manifest.write_text(
        f"""
project: migration-test
environment: eba
region: us-east-1
deployment:
  platform_account: "{ACCOUNT}"
migration:
  source:
    platform: ec2
    build:
      context: ./customer-agent
      dockerfile: Dockerfile
    port: 8000
    invoke_path: /run
    secrets: [JIRA_TOKEN, GIT_TOKEN]
  target:
    runtime: agentcore
    mode: adapter
""",
        encoding="utf-8",
    )
    return manifest


def test_read_only_access_checks_secrets_without_reading_a_value(
    tmp_path: Path, capsys, demo_layer
) -> None:
    # ReadOnlyAccess allows DescribeSecret but not GetSecretValue: a declared
    # runtime secret is never read, and the IdP secret's value check only warns.
    path = _manifest(tmp_path)
    path.write_text(
        path.read_text(encoding="utf-8")
        + "layers:\n  demo:\n    systems:\n      s4: {secret_name: lab/sap/s4}\n",
        encoding="utf-8",
    )
    runner = FakeRunner(
        {
            ("aws", "secretsmanager", "get-secret-value"): CommandResult(
                254, stderr="AccessDeniedException"
            )
        }
    )

    result = _preflight(path, runner, tmp_path).run_secrets_only()

    output = capsys.readouterr().out
    assert result == 0
    assert "lab/sap/s4 exists in us-east-1" in output
    assert "it is not checked for an empty value" in output
    reads = [
        c
        for c in runner.calls
        if c[:3] == ("aws", "secretsmanager", "get-secret-value")
    ]
    assert [c[4] for c in reads] == ["agentcore/test-idp"]


@pytest.mark.parametrize(
    "described, message",
    [
        ('{"VersionIdsToStages": {}}', "has no value yet"),
        (
            '{"DeletedDate": "2026-12-01", "VersionIdsToStages": {"v": ["AWSCURRENT"]}}',
            "is scheduled for deletion",
        ),
    ],
)
def test_a_secret_without_a_current_value_fails(
    tmp_path: Path, capsys, described: str, message: str
) -> None:
    runner = FakeRunner(
        {("aws", "secretsmanager", "describe-secret"): CommandResult(0, described)}
    )

    result = _preflight(_manifest(tmp_path), runner, tmp_path).run_secrets_only()

    assert result == 1
    assert f"agentcore/test-idp {message}" in capsys.readouterr().out


def test_an_empty_idp_secret_fails(tmp_path: Path, capsys) -> None:
    runner = FakeRunner(
        {("aws", "secretsmanager", "get-secret-value"): CommandResult(0, "0")}
    )

    result = _preflight(_manifest(tmp_path), runner, tmp_path).run_secrets_only()

    assert result == 1
    assert "agentcore/test-idp is empty or binary" in capsys.readouterr().out


def test_secrets_only_reports_missing_migration_secret_names(
    tmp_path: Path, capsys
) -> None:
    runner = FakeRunner(_NOT_FOUND)

    result = _preflight(
        _migration_manifest(tmp_path), runner, tmp_path
    ).run_secrets_only()

    output = capsys.readouterr().out
    assert result == 1
    assert "Missing or unusable declared secrets:" in output
    assert "migration-test/eba/migration/JIRA_TOKEN" in output
    assert "migration-test/eba/migration/GIT_TOKEN" in output
    # Only the secret check runs: no local tool probes.
    assert not any(call[0] in {"node", "npm", "npx"} for call in runner.calls)
    _assert_read_only_aws_calls(runner.calls)


def test_secrets_only_reports_missing_idp_secret(tmp_path: Path, capsys) -> None:
    runner = FakeRunner(_NOT_FOUND)

    result = _preflight(_manifest(tmp_path), runner, tmp_path).run_secrets_only()

    output = capsys.readouterr().out
    assert result == 1
    assert "Missing or unusable declared secrets: agentcore/test-idp" in output


def test_secrets_only_passes_when_secrets_exist(tmp_path: Path, capsys) -> None:
    runner = FakeRunner()

    result = _preflight(
        _migration_manifest(tmp_path), runner, tmp_path
    ).run_secrets_only()

    assert result == 0
    assert "All declared secrets exist" in capsys.readouterr().out


def test_secrets_only_can_skip_an_idp_secret_about_to_be_upserted(
    tmp_path: Path,
) -> None:
    runner = FakeRunner(_NOT_FOUND)

    result = _preflight(_manifest(tmp_path), runner, tmp_path).run_secrets_only(
        skip_idp=True
    )

    assert result == 0
    assert not any(call[:2] == ("aws", "secretsmanager") for call in runner.calls)


def test_secrets_only_without_manifest_has_nothing_to_check(tmp_path: Path) -> None:
    runner = FakeRunner()

    result = _preflight(tmp_path / "absent.yaml", runner, tmp_path).run_secrets_only()

    assert result == 0
    assert runner.calls == []


def test_preflight_fails_bash_older_than_4_4(tmp_path: Path, capsys) -> None:
    runner = FakeRunner(
        {("bash", "--version"): CommandResult(0, "GNU bash, version 4.2.46(2)-release")}
    )

    result = _preflight(_manifest(tmp_path), runner, tmp_path).run()

    output = capsys.readouterr().out
    assert result == 1
    assert "[FAIL] Bash: GNU bash, version 4.2.46(2)-release" in output
    assert "version 4.4+ is required" in output


@pytest.mark.parametrize(
    "version",
    ["GNU bash, version 4.4.20(1)-release", "GNU bash, version 5.2.37(1)-release"],
)
def test_preflight_passes_bash_4_4_and_newer(
    tmp_path: Path, capsys, version: str
) -> None:
    runner = FakeRunner({("bash", "--version"): CommandResult(0, version)})

    result = _preflight(_manifest(tmp_path), runner, tmp_path).run()

    output = capsys.readouterr().out
    assert result == 0
    assert f"[PASS] Bash: {version}" in output


def test_deploy_bash_check_compares_minor_before_other_code() -> None:
    script = (Path(__file__).resolve().parents[1] / "scripts" / "deploy.sh").read_text(
        encoding="utf-8"
    )
    check = script.index("BASH_VERSINFO[1]")
    assert check < script.index("export AWS_PAGER")
    assert "bash 4.4 or newer" in script
    assert "brew install bash" in script
    assert "AWS CloudShell" in script


def test_deploy_secret_gate_fails_closed_without_dependencies() -> None:
    script = (Path(__file__).resolve().parents[1] / "scripts" / "deploy.sh").read_text(
        encoding="utf-8"
    )
    body = script.split("check_declared_secrets() {", 1)[1].split("\n}\n", 1)[0]
    branch = body.split("        3) ", 1)[1].split(";;", 1)[0]
    assert "exit 1" in branch
    assert "skipped" not in body


def test_read_only_guard_rejects_mutating_aws_call() -> None:
    calls = [("aws", "secretsmanager", "create-secret", "--name", "example")]

    try:
        _assert_read_only_aws_calls(calls)
    except AssertionError as exc:
        assert "unapproved AWS call" in str(exc)
    else:
        raise AssertionError("read-only guard accepted create-secret")


def test_command_runner_blocks_unapproved_aws_call_before_execution() -> None:
    result = CommandRunner().run(("aws", "cloudformation", "deploy"))

    assert result.returncode == 1
    assert result.stderr == "blocked non-read-only AWS command"


def test_preflight_checks_an_imported_vpcs_subnets(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    import json

    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)

    vpc = "vpc-0abc1234def56789a"
    path = _manifest(tmp_path)
    path.write_text(
        path.read_text()
        + f"""
security:
  networking: true
  vpc:
    vpc_id: {vpc}
    private_subnet_ids: [subnet-0aaa1111bbbb2222c, subnet-0ddd3333eeee4444f]
    cidr: 10.1.0.0/16
"""
    )
    describe = ("aws", "ec2", "describe-subnets")
    for zones, expected in [
        (["use1-az1", "use1-az2"], "[PASS] Imported VPC"),
        (["use1-az1", "use1-az3"], "AgentCore does not support AZ IDs ['use1-az3']"),
        (["use1-az1", "use1-az1"], "all in one AZ"),
    ]:
        rows = [[f"subnet-{i}", vpc, z] for i, z in enumerate(zones)]
        runner = FakeRunner({describe: CommandResult(0, json.dumps(rows))})
        _preflight(path, runner, tmp_path).run()
        assert expected in capsys.readouterr().out
        _assert_read_only_aws_calls(runner.calls)


def test_preflight_checks_what_core_endpoints_do_to_an_imported_vpc(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    import json

    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    vpc = "vpc-0abc1234def56789a"
    path = _manifest(tmp_path)
    path.write_text(
        path.read_text()
        + f"""
security:
  networking: true
  vpc:
    vpc_id: {vpc}
    private_subnet_ids: [subnet-0aaa1111bbbb2222c, subnet-0ddd3333eeee4444f]
    cidr: 10.1.0.0/16
"""
    )
    subnets = [[f"subnet-{i}", vpc, z] for i, z in enumerate(["use1-az1", "use1-az2"])]
    for ranges, endpoints, expected in [
        (["10.1.0.0/16"], [], "10.1.0.0/16 is the VPC's own"),
        (["10.9.0.0/16"], [], "is not within"),
        (
            ["10.0.0.0/8"],
            ["com.amazonaws.us-east-1.ecr.dkr"],
            "already has private-DNS endpoints ['com.amazonaws.us-east-1.ecr.dkr']",
        ),
    ]:
        runner = FakeRunner(
            {
                ("aws", "ec2", "describe-subnets"): CommandResult(
                    0, json.dumps(subnets)
                ),
                ("aws", "ec2", "describe-vpcs"): CommandResult(0, json.dumps(ranges)),
                ("aws", "ec2", "describe-vpc-endpoints"): CommandResult(
                    0, json.dumps(endpoints)
                ),
            }
        )
        _preflight(path, runner, tmp_path).run()
        assert expected in capsys.readouterr().out
        _assert_read_only_aws_calls(runner.calls)


def test_preflight_fails_node_below_the_minor_floor(tmp_path: Path, capsys) -> None:
    for version, ok in (("v20.18.1", False), ("v22.11.0", False), ("v22.12.0", True)):
        runner = FakeRunner({("node", "--version"): CommandResult(0, version)})
        _preflight(_manifest(tmp_path), runner, tmp_path).run()
        output = capsys.readouterr().out
        assert (f"[FAIL] node: {version}" in output) is not ok, (version, output)


def test_a_us_model_in_an_eu_region_names_the_eu_profile(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # The shipped default is a us. profile; outside the US it is invalid, and the fix
    # is one line the failure should give.
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    path = _manifest(tmp_path)
    path.write_text(
        path.read_text().replace("region: us-east-1", "region: eu-central-1")
    )
    runner = FakeRunner(
        {
            ("aws", "bedrock", "get-inference-profile"): CommandResult(
                1, stderr="nope"
            ),
            # Which prefix a Region serves differs by model: doctor asks it.
            ("aws", "bedrock", "list-inference-profiles"): CommandResult(
                0, "eu.anthropic.claude-sonnet-4-6\tglobal.anthropic.claude-sonnet-4-6"
            ),
        }
    )

    _preflight(path, runner, tmp_path).run()

    assert (
        "eu-central-1 serves eu.anthropic.claude-sonnet-4-6, "
        "global.anthropic.claude-sonnet-4-6: set agents.model_id"
    ) in capsys.readouterr().out


def test_an_exported_region_that_contradicts_the_manifest_warns(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # AWS CloudShell exports AWS_REGION; platform.yaml's region is the one used.
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    runner = FakeRunner()
    result = _preflight(_manifest(tmp_path), runner, tmp_path).run()
    out = capsys.readouterr().out
    assert result == 0
    assert "[WARN]" in out or "WARN" in out
    assert (
        "AWS_REGION=us-west-2 is exported, but platform.yaml sets region: us-east-1. "
        "Using us-east-1"
    ) in out
    regional = [c for c in runner.calls if "--region" in c]
    assert regional and all(c[c.index("--region") + 1] == "us-east-1" for c in regional)


def test_too_few_iam_roles_left_fails_before_the_deploy(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # Seen live: 999 of 1000 roles, and the deploy failed 23 minutes in.
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    runner = FakeRunner(
        {("aws", "iam", "get-account-summary"): CommandResult(0, "990\t1000")}
    )
    assert _preflight(_manifest(tmp_path), runner, tmp_path).run() != 0
    assert "990 of the account's 1000 roles are in use" in capsys.readouterr().out


@pytest.mark.parametrize(
    "version, ok", [((3, 13, 7), True), ((3, 14, 0), True), ((3, 12, 9), False)]
)
def test_python_3_13_or_newer_passes(tmp_path: Path, version, ok) -> None:
    flight = Preflight(
        _manifest(tmp_path),
        runner=FakeRunner(),
        which=_which,
        python_version=version,
        repo_root=tmp_path,
    )
    flight._check_local_tools()
    assert bool(flight.reporter.failed) is not ok


@pytest.mark.parametrize(
    "model, looked_up",
    [
        (
            "arn:aws:bedrock:us-east-1:111111111111:application-inference-profile/a1b2",
            "get-inference-profile",
        ),
        ("arn:aws:bedrock:us-east-1:111111111111:provisioned-model/abc", None),
    ],
)
def test_a_model_arn_warns_instead_of_failing(tmp_path: Path, capsys, model, looked_up):
    path = _manifest(tmp_path)
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "model_id: us.anthropic.claude-sonnet-4-6", f"model_id: {model}"
        ),
        encoding="utf-8",
    )
    runner = FakeRunner(
        {("aws", "bedrock", "get-inference-profile"): CommandResult(254, stderr="x")}
    )
    flight = _preflight(path, runner, tmp_path)
    assert flight._load_manifest()
    flight._check_model()
    out = capsys.readouterr().out
    assert flight.reporter.failed == 0
    assert model in out
    bedrock = [c[2] for c in runner.calls if c[:2] == ("aws", "bedrock")]
    assert bedrock == ([looked_up] if looked_up else [])
