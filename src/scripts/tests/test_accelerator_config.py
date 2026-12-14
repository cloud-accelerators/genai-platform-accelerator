"""Tests for accelerator_config.py: the Region in the CDK app's order, and the docs' shell variables."""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import accelerator_config  # noqa: E402
from accelerator_config import ConfigError, is_production, load_config, shell_variables  # noqa: E402


@pytest.fixture
def aws_setup(monkeypatch: pytest.MonkeyPatch):
    """No Region in the environment, and a profile whose Region each test sets."""
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    session = MagicMock(region_name=None)
    monkeypatch.setattr(accelerator_config.boto3, "Session", lambda: session)
    return session


@pytest.fixture
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(accelerator_config, "CONFIG_DIR", tmp_path)
    return tmp_path


def write_config(config_dir: Path, config: dict) -> None:
    (config_dir / "env.test.json").write_text(json.dumps(config))


def test_config_region_wins_over_aws_setup(aws_setup, config_dir, monkeypatch):
    monkeypatch.setenv("AWS_REGION", "eu-west-2")
    write_config(config_dir, {"region": "eu-west-1"})
    assert load_config("test")["region"] == "eu-west-1"


def test_aws_region_comes_before_aws_default_region_and_profile(aws_setup, config_dir, monkeypatch):
    monkeypatch.setenv("AWS_REGION", "eu-west-2")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-3")
    aws_setup.region_name = "eu-central-1"
    write_config(config_dir, {})
    assert load_config("test")["region"] == "eu-west-2"


def test_aws_default_region_comes_before_profile(aws_setup, config_dir, monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-3")
    aws_setup.region_name = "eu-central-1"
    write_config(config_dir, {})
    assert load_config("test")["region"] == "eu-west-3"


def test_falls_back_to_profile_region(aws_setup, config_dir):
    aws_setup.region_name = "eu-central-1"
    write_config(config_dir, {"appName": "genai"})
    assert load_config("test") == {"appName": "genai", "region": "eu-central-1"}


def test_fails_clearly_with_no_region_anywhere(aws_setup, config_dir):
    write_config(config_dir, {})
    with pytest.raises(ConfigError, match="No Region set"):
        load_config("test")


def test_fails_clearly_with_no_config_file(aws_setup, config_dir):
    with pytest.raises(ConfigError, match="copy env.example.json to env.test.json"):
        load_config("test")


def test_example_config_leaves_region_to_aws_setup(aws_setup):
    aws_setup.region_name = "eu-central-1"
    assert load_config("example")["region"] == "eu-central-1"


@pytest.mark.parametrize("config, production", [
    ({"deploymentType": "dev"}, False),
    ({"deploymentType": "prod"}, True),
    ({}, True),
    ({"deploymentType": "Dev"}, True),
])
def test_only_deployment_type_dev_is_not_production(config, production):
    assert is_production(config) is production


def test_shell_variables_use_the_default_names():
    assert shell_variables({"region": "eu-west-1"}, "dev") == {
        "ENV": "dev", "REGION": "eu-west-1", "APP": "genai-accelerator", "STACK": "GenaiAccelerator"}


def test_shell_variables_follow_app_name_and_environment():
    variables = shell_variables({"region": "eu-west-2", "appName": "gen-ai-accelerator"}, "prod")
    assert variables == {"ENV": "prod", "REGION": "eu-west-2", "APP": "gen-ai-accelerator", "STACK": "GenAiAccelerator"}


def test_shell_prints_assignments_for_eval(aws_setup, config_dir, monkeypatch, capsys):
    write_config(config_dir, {"region": "eu-west-1", "appName": "acme-genai"})
    monkeypatch.setattr(accelerator_config, "caller_account", lambda region: "123456789012")
    monkeypatch.setattr(sys, "argv", ["accelerator_config.py", "test", "--shell"])
    accelerator_config.main()
    assert capsys.readouterr().out.splitlines() == [
        "ENV=test", "REGION=eu-west-1", "APP=acme-genai", "STACK=AcmeGenai", "ACCOUNT=123456789012",
        "export AWS_REGION=eu-west-1"]


def test_shell_leaves_account_out_and_says_so_without_credentials(aws_setup, config_dir, monkeypatch, capsys):
    write_config(config_dir, {"region": "eu-west-1"})
    monkeypatch.setattr(accelerator_config, "caller_account", lambda region: None)
    monkeypatch.setattr(sys, "argv", ["accelerator_config.py", "test", "--shell"])
    accelerator_config.main()
    out = capsys.readouterr()
    assert out.out.splitlines() == [
        "ENV=test", "REGION=eu-west-1", "APP=genai-accelerator", "STACK=GenaiAccelerator", "export AWS_REGION=eu-west-1"]
    assert "ACCOUNT not set" in out.err
