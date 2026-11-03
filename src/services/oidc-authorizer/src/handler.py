"""
OIDC Authorizer Lambda — validates JWTs for API Gateway against the issuer's JWKS.

Deployed twice from this code:
  - as the REST API's token authorizer in the oidc auth mode, reading the
    bearer token from the Authorization header
  - as the WebSocket API's $connect request authorizer in the cognito and oidc
    auth modes, reading the token from the "token" query parameter (browsers
    can't set headers on a WebSocket connection). In cognito mode the issuer is
    the user pool and the audience its app client, so it accepts the same ID
    token as the REST API.

Validates the JWT's signature, audience and issuer, then returns an Allow policy
for every route on the API so API Gateway can cache it. The sub, email and name
claims are passed to downstream Lambdas in requestContext.authorizer. Any
missing, invalid or expired token gets a 401.
"""

import os

import jwt
from aws_lambda_powertools import Logger, Tracer
from jwt import PyJWKClient

logger = Logger()
tracer = Tracer()

ISSUER   = os.environ["OIDC_ISSUER_URL"].rstrip("/")
AUDIENCE = os.environ["OIDC_AUDIENCE"]

# Module-level client — JWKS keys cached across warm invocations
_jwks_client: PyJWKClient | None = None


def _get_jwks_client() -> PyJWKClient:
    global _jwks_client
    if _jwks_client is None:
        _jwks_client = PyJWKClient(
            f"{ISSUER}/.well-known/jwks.json",
            cache_keys=True,
        )
    return _jwks_client


@tracer.capture_lambda_handler
@logger.inject_lambda_context
def handler(event, context):
    logger.append_keys(method_arn=event.get("methodArn", ""))
    # TOKEN authorizer (REST): the Authorization header. REQUEST authorizer
    # (WebSocket $connect): the token query parameter.
    token = (event.get("authorizationToken")
             or (event.get("queryStringParameters") or {}).get("token")
             or "").removeprefix("Bearer ")
    method_arn = event["methodArn"]

    try:
        client = _get_jwks_client()
        signing_key = client.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256", "RS384", "RS512", "ES256", "ES384", "ES512"],
            audience=AUDIENCE,
            issuer=ISSUER,
        )
        principal = claims.get("sub", "unknown")
        logger.info("Token validated", extra={"principal": principal})
        return _build_policy(principal, "Allow", method_arn, claims)

    except jwt.ExpiredSignatureError:
        logger.warning("Token expired")
        raise Exception("Unauthorized")  # API GW returns 401 on this specific exception message

    except Exception as exc:
        logger.warning("Token invalid", extra={"error": str(exc)})
        raise Exception("Unauthorized")


def _build_policy(principal: str, effect: str, method_arn: str, claims: dict | None = None) -> dict:
    # Wildcard the stage+method so a cached policy covers all routes on this API
    parts     = method_arn.split(":")
    partition = parts[1]   # aws, aws-us-gov or aws-cn — taken from the incoming ARN
    region    = parts[3]
    account   = parts[4]
    api_id    = parts[5].split("/")[0]
    wildcard  = f"arn:{partition}:execute-api:{region}:{account}:{api_id}/*"

    policy: dict = {
        "principalId": principal,
        "policyDocument": {
            "Version": "2012-10-17",
            "Statement": [{"Action": "execute-api:Invoke", "Effect": effect, "Resource": wildcard}],
        },
    }
    if claims:
        # Surface key claims to Lambda handlers via event.requestContext.authorizer
        policy["context"] = {
            "sub":   claims.get("sub", ""),
            "email": claims.get("email", claims.get("preferred_username", "")),
            "name":  claims.get("name", ""),
        }
    return policy
