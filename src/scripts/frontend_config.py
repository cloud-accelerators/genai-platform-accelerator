#!/usr/bin/env python3
"""Frontend config — writes the example UIs' config.js from a deployment's stack outputs.

The example UIs in src/frontend read their settings from window.ACCELERATOR_CONFIG,
set by public/config.js. This script reads the API URL, the Cognito sign-in domain
and the example UIs' app client ID from the deployed stacks and writes that file for both apps;
the admin console (hitl-review) also gets adminGroups and reviewerGroups from the
environment's config, to decide which tabs to show, and hitlTimeoutHours, to mark
reviews whose window has passed.

The deployment needs authMode "cognito", which gives the Security stack its Cognito
sign-in domain, and the ExampleFrontends stack, which holds the example UIs' own
app client on the user pool.

Usage:
  python src/scripts/frontend_config.py dev
  python src/scripts/frontend_config.py dev --chat-use-case hr-assistant

Then run an app with: cd src/frontend/hitl-review && npm run dev
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import boto3
from accelerator_config import ConfigError, load_config
from resource_names import stack_name

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
APPS = ("hitl-review", "use-case-chat")


def stack_outputs(cloudformation, stack_name: str) -> dict[str, str]:
    """Return a stack's outputs as {OutputKey: OutputValue}."""
    try:
        stack = cloudformation.describe_stacks(StackName=stack_name)["Stacks"][0]
    except cloudformation.exceptions.ClientError as exc:
        sys.exit(f"Can't read stack {stack_name}: {exc}")
    return {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}


def main() -> None:
    """Read the stack outputs and write config.js for each example UI."""
    parser = argparse.ArgumentParser(description="Write the example UIs' config.js from stack outputs.")
    parser.add_argument("env", nargs="?", default="dev", help="environment name, as in env.<name>.json")
    parser.add_argument("--chat-use-case", help="use case the chat UI opens on (default: the first registered)")
    args = parser.parse_args()

    try:
        config = load_config(args.env)
    except ConfigError as exc:
        sys.exit(str(exc))
    if (config.get("authMode") or "cognito") != "cognito":
        sys.exit('The example UIs sign in through Cognito: they need authMode "cognito" (see docs/guides/example-frontends.md)')

    cloudformation = boto3.client("cloudformation", region_name=config["region"])
    security = stack_outputs(cloudformation, stack_name(config, "Security", args.env))
    frontends = stack_outputs(cloudformation, stack_name(config, "ExampleFrontends", args.env))
    orchestration = stack_outputs(cloudformation, stack_name(config, "Orchestration", args.env))
    if "CognitoHostedUiDomain" not in security:
        sys.exit("The Security stack has no CognitoHostedUiDomain output: deploy it, and with an existing "
                 "user pool (cognitoUserPoolId) set cognitoUserPoolDomainPrefix to its domain")
    if "ExampleFrontendsClientId" not in frontends:
        sys.exit("The ExampleFrontends stack has no ExampleFrontendsClientId output: deploy it")

    settings = {
        "apiBase": orchestration["ApiEndpoint"].rstrip("/"),
        "cognitoDomain": security["CognitoHostedUiDomain"],
        "cognitoClientId": frontends["ExampleFrontendsClientId"],
    }
    for app in APPS:
        app_settings: dict[str, Any] = dict(settings)
        if app == "use-case-chat" and args.chat_use_case:
            app_settings["defaultUseCaseId"] = args.chat_use_case
        if app == "hitl-review":
            # Which tabs to show; the API checks the groups on every request
            app_settings["adminGroups"] = config.get("adminGroups") or ["admins"]
            app_settings["reviewerGroups"] = config.get("reviewerGroups") or ["reviewers"]
            app_settings["hitlTimeoutHours"] = config.get("hitlTimeoutHours") or 24
        target = FRONTEND / app / "public" / "config.js"
        target.parent.mkdir(exist_ok=True)
        target.write_text(
            "// Written by src/scripts/frontend_config.py — not committed\n"
            f"window.ACCELERATOR_CONFIG = {json.dumps(app_settings, indent=2)};\n"
        )
        print(f"Wrote {target.relative_to(FRONTEND.parents[1])}")


if __name__ == "__main__":
    main()
