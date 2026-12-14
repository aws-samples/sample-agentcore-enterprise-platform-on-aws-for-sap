"""The manifest region wins over CDK_DEFAULT_REGION; env only fills a gap."""

import json

from app_synth import synth_app

from infra_utils.platform_config import resolve_synth_region


def test_manifest_region_beats_cdk_default_region():
    assert (
        resolve_synth_region(manifest_region="eu-west-1", env_region="us-west-2")
        == "eu-west-1"
    )


def test_cdk_default_region_fills_a_missing_value():
    assert resolve_synth_region(env_region="us-west-2") == "us-west-2"


def test_context_region_wins():
    assert (
        resolve_synth_region("ap-northeast-1", "eu-west-1", "us-west-2")
        == "ap-northeast-1"
    )


def test_default_region():
    assert resolve_synth_region() == "us-east-1"


def test_app_py_synthesizes_into_the_manifest_region():
    # The CDK CLI sets CDK_DEFAULT_REGION from the profile; platform.yaml still wins.
    result, out = synth_app("region: eu-west-1\n", region="us-west-2")
    assert result.returncode == 0, result.stderr[-2000:]
    artifacts = json.loads((out / "manifest.json").read_text())["artifacts"]
    regions = {
        a["environment"].rsplit("/", 1)[-1]
        for a in artifacts.values()
        if a["type"] == "aws:cloudformation:stack"
    }
    assert regions == {"eu-west-1"}
