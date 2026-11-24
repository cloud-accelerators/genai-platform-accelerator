#!/usr/bin/env python3
"""Network clean-up — deletes the security groups a switch to serviceNetwork "public", or a teardown, left behind.

When Lambdas leave the VPC, AWS detaches their network interfaces but deletes
them in its own time, sometimes hours later. CloudFormation tries to delete the
Lambdas' security group a few times over about an hour, then gives up without
failing the stack, and leaves the group behind. The AgentCore Runtime's group
is kept on purpose, because AgentCore can hold its interfaces for up to 8 hours.
A left-behind Lambdas' group has a fixed name, so a later switch back to "vpc"
fails until it's gone.

This deletes detached Lambda network interfaces in those groups, then each
group nothing holds any more, and says what still holds the others. It never
touches a group the Foundation stack still manages, so it's safe on any
deployment; it waits while Foundation is being updated. Run it after a switch
to "public", once Foundation's update has finished, and again later for the
AgentCore group. See docs/runbooks/teardown-failures.md.

Usage:
  python src/scripts/clean_up_network.py dev            # dry run: lists what was left behind
  python src/scripts/clean_up_network.py dev --delete   # deletes it
"""

import argparse
import sys

import boto3
from accelerator_config import ConfigError, load_config
from teardown_environment import Teardown


def main() -> None:
    """Parse arguments, resolve the account and Region, and clean up."""
    parser = argparse.ArgumentParser(description="Delete the security groups a switch or teardown left behind.")
    parser.add_argument("env", nargs="?", default="dev", help="environment name, as in env.<name>.json")
    parser.add_argument("--delete", action="store_true", help="actually delete (default is a dry run)")
    args = parser.parse_args()

    try:
        config = load_config(args.env)
    except ConfigError as exc:
        sys.exit(str(exc))
    region = config["region"]
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]

    Teardown(args.env, region, account, config, dry_run=not args.delete).clean_up_network()


if __name__ == "__main__":
    main()
