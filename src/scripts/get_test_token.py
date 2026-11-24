r"""Test-user login helper — prints a Cognito ID token for calling the API.

The user pool requires MFA with an authenticator app and only allows SRP
sign-in, which the AWS CLI can't do on its own. This script signs in with SRP,
sets up TOTP MFA on the user's first sign-in (saving the secret to a file), and
answers the MFA challenge on later sign-ins from that file.

Use it for tests with a dedicated test user, never a real person's
account: anyone with the secret file can generate that user's MFA codes.

Usage:
    python src/scripts/get_test_token.py \
        --user-pool-id eu-west-2_XXXXXXXXX --client-id <app client id> \
        --username system-test@example.com \
        --password-file ~/.accelerator/system-test-password \
        --totp-secret-file ~/.accelerator/system-test-totp \
        > ~/.accelerator/id-token

Needs pycognito and pyotp (in requirements-dev.txt) and AWS credentials only
for the Region. The token lasts an hour.
"""

import argparse
import os
import sys

import boto3
import pyotp
from accelerator_config import aws_setup_region
from pycognito.aws_srp import AWSSRP


def _write_private(path: str, text: str) -> None:
    """Write text to path, readable only by the current user."""
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(text)


def get_id_token(pool_id: str, client_id: str, username: str, password: str,
                 secret_file: str, region: str) -> str:
    """Sign in with SRP and TOTP MFA and return the ID token."""
    idp = boto3.client("cognito-idp", region_name=region)
    srp = AWSSRP(username=username, password=password, pool_id=pool_id,
                 client_id=client_id, client=idp)

    resp = idp.initiate_auth(AuthFlow="USER_SRP_AUTH", ClientId=client_id,
                             AuthParameters=srp.get_auth_params())
    resp = idp.respond_to_auth_challenge(
        ClientId=client_id, ChallengeName="PASSWORD_VERIFIER",
        ChallengeResponses=srp.process_challenge(resp["ChallengeParameters"],
                                                 srp.get_auth_params()))

    challenge = resp.get("ChallengeName")
    if challenge == "MFA_SETUP":
        assoc = idp.associate_software_token(Session=resp["Session"])
        secret = assoc["SecretCode"]
        _write_private(secret_file, secret)
        print(f"MFA set up; secret saved to {secret_file}", file=sys.stderr)
        verified = idp.verify_software_token(Session=assoc["Session"],
                                             UserCode=pyotp.TOTP(secret).now())
        resp = idp.respond_to_auth_challenge(
            ClientId=client_id, ChallengeName="MFA_SETUP", Session=verified["Session"],
            ChallengeResponses={"USERNAME": username})
    elif challenge == "SOFTWARE_TOKEN_MFA":
        with open(secret_file) as f:
            code = pyotp.TOTP(f.read().strip()).now()
        resp = idp.respond_to_auth_challenge(
            ClientId=client_id, ChallengeName="SOFTWARE_TOKEN_MFA", Session=resp["Session"],
            ChallengeResponses={
                "USERNAME": resp["ChallengeParameters"].get("USER_ID_FOR_SRP", username),
                "SOFTWARE_TOKEN_MFA_CODE": code,
            })

    if "AuthenticationResult" not in resp:
        sys.exit(f"Sign-in stopped at an unexpected challenge: {resp.get('ChallengeName')}")
    return resp["AuthenticationResult"]["IdToken"]


def main() -> None:
    """Parse arguments and print the ID token to stdout."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--user-pool-id", required=True, help="UserPoolId stack output")
    parser.add_argument("--client-id", required=True, help="UserPoolClientId stack output")
    parser.add_argument("--username", required=True, help="the test user's email")
    parser.add_argument("--password-file", required=True, help="file holding the password")
    parser.add_argument("--totp-secret-file", required=True,
                        help="MFA secret file: written on first sign-in, read afterwards")
    parser.add_argument("--region", help="the user pool's Region (default: the Region from your AWS setup)")
    args = parser.parse_args()
    region = args.region or aws_setup_region()
    if not region:
        sys.exit("No Region set: pass --region, set AWS_REGION, or set one for your profile with aws configure")

    with open(os.path.expanduser(args.password_file)) as f:
        password = f.read().strip()
    print(get_id_token(args.user_pool_id, args.client_id, args.username, password,
                       os.path.expanduser(args.totp_secret_file), region))


if __name__ == "__main__":
    main()
