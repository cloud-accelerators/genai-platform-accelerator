"""A deployment's config file, with its Region worked out the way the CDK app does.

The config file's region wins. Left out, it's the Region from your AWS setup:
AWS_REGION, then AWS_DEFAULT_REGION, then your profile's region from
aws configure. resolveRegion() in src/infra/lib/config.ts follows the same
order, so the scripts and system tests look where the stacks were deployed.

Run it to print a deployment's Region, for shell commands in the docs:

    python src/scripts/accelerator_config.py dev
"""

import argparse
import json
import os
import sys
from pathlib import Path

import boto3

CONFIG_DIR = Path(__file__).resolve().parents[1] / "infra" / "config"


class ConfigError(Exception):
    """The config file is missing, or no Region is set anywhere."""


def aws_setup_region() -> str | None:
    """The Region from your AWS setup, or None if it doesn't set one."""
    return os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or boto3.Session().region_name


def load_config(env: str) -> dict:
    """Read env.<env>.json and fill in its region.

    Raises:
        ConfigError: if the file is missing, or neither it nor the AWS setup gives a Region.
    """
    path = CONFIG_DIR / f"env.{env}.json"
    if not path.exists():
        raise ConfigError(f"No config at {path}: copy env.example.json to env.{env}.json")
    config = json.loads(path.read_text())
    config["region"] = config.get("region") or aws_setup_region()
    if not config["region"]:
        raise ConfigError(f'No Region set: add "region" to {path.name}, set AWS_REGION, '
                          "or set one for your profile with aws configure set region <region>")
    return config


def main() -> None:
    """Print the Region of the deployment named on the command line."""
    parser = argparse.ArgumentParser(description="Print a deployment's Region.")
    parser.add_argument("env", nargs="?", default="dev", help="environment name, as in env.<name>.json")
    args = parser.parse_args()
    try:
        print(load_config(args.env)["region"])
    except ConfigError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
