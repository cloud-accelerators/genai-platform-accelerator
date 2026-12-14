"""A deployment's config file, with its Region worked out the way the CDK app does.

The config file's region wins. Left out, it's the Region from your AWS setup:
AWS_REGION, then AWS_DEFAULT_REGION, then your profile's region from
aws configure. resolveRegion() in src/infra/lib/config.ts follows the same
order, so the scripts and system tests look where the stacks were deployed.

Run it to print a deployment's Region:

    python src/scripts/accelerator_config.py dev

or, with --shell, the shell variables the commands in the docs use, so they
name the stacks and resources of your deployment whatever its appName and
environment:

    eval "$(python src/scripts/accelerator_config.py dev --shell)"

That sets ENV (the environment), REGION, APP (the appName, which starts every
resource name, such as ${APP}-metrics), STACK (the start of every stack name,
such as ${STACK}Orchestration-${ENV}) and ACCOUNT (the account your AWS
credentials are for, which bucket names include). Without working credentials
it leaves ACCOUNT out and says so. It also exports AWS_REGION as REGION, so
AWS CLI commands without --region go to the deployment's Region.
"""

import argparse
import json
import os
import shlex
import sys
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from resource_names import resource_prefix, stack_name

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


def is_production(config: dict) -> bool:
    """Whether the deployment gets the production rules: unless its deploymentType is "dev".

    Never decided by the environment name. The same rule as isProduction() in
    src/infra/lib/config.ts, except that an invalid value, which the CDK app
    refuses, counts as production here.
    """
    return config.get("deploymentType") != "dev"


def caller_account(region: str) -> str | None:
    """The account the current AWS credentials are for, or None without working credentials."""
    try:
        return boto3.client("sts", region_name=region).get_caller_identity()["Account"]
    except (BotoCoreError, ClientError):
        return None


def shell_variables(config: dict, env: str, account: str | None = None) -> dict[str, str]:
    """The variables the docs' commands use: ENV, REGION, APP, STACK, and ACCOUNT when known."""
    variables = {
        "ENV": env,
        "REGION": config["region"],
        "APP": resource_prefix(config),
        "STACK": stack_name(config, "", env).removesuffix(f"-{env}"),
    }
    if account:
        variables["ACCOUNT"] = account
    return variables


def main() -> None:
    """Print the Region of the deployment named on the command line, or with --shell its variables."""
    parser = argparse.ArgumentParser(description="Print a deployment's Region, or the docs' shell variables.")
    parser.add_argument("env", nargs="?", default="dev", help="environment name, as in env.<name>.json")
    parser.add_argument("--shell", action="store_true",
                        help="print ENV, REGION, APP, STACK and ACCOUNT as shell assignments, and export AWS_REGION, for eval")
    args = parser.parse_args()
    try:
        config = load_config(args.env)
    except ConfigError as exc:
        sys.exit(str(exc))
    if args.shell:
        account = caller_account(config["region"])
        if not account:
            print("ACCOUNT not set: no working AWS credentials (sign in, then run this again)", file=sys.stderr)
        for name, value in shell_variables(config, args.env, account).items():
            print(f"{name}={shlex.quote(value)}")
        print(f"export AWS_REGION={shlex.quote(config['region'])}")
    else:
        print(config["region"])


if __name__ == "__main__":
    main()
