"""
OIDC Authorizer Lambda — validates JWTs for API Gateway against the issuer's published keys.

Deployed twice from this code:
  - as the REST API's token authorizer in the oidc auth mode, reading the
    bearer token from the Authorization header
  - as the WebSocket API's $connect request authorizer in the cognito and oidc
    auth modes, reading the token from the "token" query parameter (browsers
    can't set headers on a WebSocket connection). In cognito mode the issuer is
    the user pool and any of its app clients may be the audience
    (ANY_COGNITO_APP_CLIENT), so it accepts the same ID tokens as the REST API's
    Cognito authorizer, whichever browser UI's app client signed the user in.

On a cold start it reads the issuer's OpenID Connect discovery document
({issuer}/.well-known/openid-configuration) to find where the signing keys are
(jwks_uri) and the issuer exactly as tokens state it. Providers publish keys in
different places (Entra ID at .../discovery/v2.0/keys, Okta at .../v1/keys,
Cognito and Auth0 at .../.well-known/jwks.json), and some issuers end in a slash
(Auth0), so neither can be derived from the configured URL.

Validates the JWT's signature, audience (or, for any of a Cognito pool's app
clients, that it's an ID token) and issuer, then returns an Allow policy
for every route on the API so API Gateway can cache it. The sub, email and name
claims, the caller's groups (from the claim named by OIDC_GROUPS_CLAIM, as a
JSON list, because an authorizer context holds only strings, numbers and
booleans) and the token's issue time (iat) are passed to downstream Lambdas in
requestContext.authorizer. Any missing, invalid or expired token gets a 401.
"""

import json
import os
import urllib.request

import jwt
from aws_lambda_powertools import Logger, Tracer
from jwt import PyJWKClient

logger = Logger()
tracer = Tracer()

ISSUER_URL = os.environ["OIDC_ISSUER_URL"]
AUDIENCE   = os.environ["OIDC_AUDIENCE"]
# "true" in cognito mode: an ID token from any of the user pool's app clients
# is accepted, as the REST API's Cognito authorizer accepts it, and OIDC_AUDIENCE is empty
ANY_COGNITO_APP_CLIENT = os.environ["ANY_COGNITO_APP_CLIENT"] == "true"
# How long fetched signing keys are reused before they're fetched again (oidcJwksCacheTtlSeconds)
KEYS_CACHE_SECONDS = int(os.environ["JWKS_CACHE_TTL_SECONDS"])
# The claim holding the caller's groups (oidcGroupsClaim; "cognito:groups" for Cognito)
GROUPS_CLAIM = os.environ["OIDC_GROUPS_CLAIM"]

# Well inside the function's 10-second timeout
_FETCH_TIMEOUT_SECONDS = 5

# Read from the discovery document once per warm container; the key client
# caches the signing keys. A failed discovery isn't cached, so the next
# invocation tries again.
_issuer: str | None = None
_jwks_client: PyJWKClient | None = None


class DiscoveryError(Exception):
    """The issuer's discovery document couldn't be read, or doesn't match the configured issuer."""


def _fetch_json(url: str) -> dict:
    # Only https, so no file: or custom scheme can be opened
    if not url.startswith("https://"):
        raise ValueError(f"refusing to fetch a URL that isn't https: {url!r}")
    with urllib.request.urlopen(url, timeout=_FETCH_TIMEOUT_SECONDS) as response:  # nosec B310
        return json.load(response)


def _discover() -> tuple[str, PyJWKClient]:
    """The issuer as tokens state it, and a key client for its jwks_uri."""
    global _issuer, _jwks_client
    if _jwks_client is None:
        if not ISSUER_URL.startswith("https://"):
            raise DiscoveryError(f"OIDC_ISSUER_URL must start with https://, got {ISSUER_URL!r}")
        url = f"{ISSUER_URL.rstrip('/')}/.well-known/openid-configuration"
        try:
            document = _fetch_json(url)
        except Exception as exc:
            raise DiscoveryError(f"couldn't read {url}: {exc}") from exc
        issuer, jwks_uri = document.get("issuer") or "", document.get("jwks_uri") or ""
        # The configured URL may differ from the issuer only by a trailing slash;
        # anything else is a mistyped issuer, or the wrong one.
        if issuer.rstrip("/") != ISSUER_URL.rstrip("/"):
            raise DiscoveryError(f"the discovery document's issuer {issuer!r} isn't OIDC_ISSUER_URL {ISSUER_URL!r}")
        if not jwks_uri.startswith("https://"):
            raise DiscoveryError(f"the discovery document has no https jwks_uri: {jwks_uri!r}")
        _jwks_client = PyJWKClient(jwks_uri, cache_keys=True, lifespan=KEYS_CACHE_SECONDS,
                                   timeout=_FETCH_TIMEOUT_SECONDS)
        _issuer = issuer
    # Both are set together above, so neither is None here
    return _issuer or "", _jwks_client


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
        if not ANY_COGNITO_APP_CLIENT and not AUDIENCE:
            raise DiscoveryError("OIDC_AUDIENCE is empty, so no token could be checked against it")
        issuer, client = _discover()
        signing_key = client.get_signing_key_from_jwt(token)
        audience_check: dict = ({"options": {"verify_aud": False}} if ANY_COGNITO_APP_CLIENT
                                else {"audience": AUDIENCE})
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256", "RS384", "RS512", "ES256", "ES384", "ES512"],
            issuer=issuer,
            **audience_check,
        )
        # The pool's issuer means one of its app clients was the audience; an
        # access token, which has no audience, isn't what the REST API accepts either
        if ANY_COGNITO_APP_CLIENT and (claims.get("token_use") != "id" or not claims.get("aud")):
            raise jwt.InvalidTokenError("not a Cognito ID token")
        principal = claims.get("sub", "unknown")
        logger.info("Token validated", extra={"principal": principal})
        return _build_policy(principal, "Allow", method_arn, claims)

    except DiscoveryError as exc:
        # A configuration or provider problem, not a bad token: every caller is refused until it's fixed
        logger.error("OIDC discovery failed", extra={"error": str(exc)})
        raise Exception("Unauthorized")

    except jwt.ExpiredSignatureError:
        logger.warning("Token expired")
        raise Exception("Unauthorized")  # API GW returns 401 on this specific exception message

    except Exception as exc:
        logger.warning("Token invalid", extra={"error": str(exc)})
        raise Exception("Unauthorized")


def _groups(value) -> list[str]:
    """The groups claim as a list of names: providers send a list, or one name as a string."""
    if isinstance(value, list):
        return [str(item) for item in value if item not in (None, "")]
    if isinstance(value, str) and value:
        return [value]
    return []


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
            "groups": json.dumps(_groups(claims.get(GROUPS_CLAIM))),
            "iat":    int(claims["iat"]) if isinstance(claims.get("iat"), (int, float)) else 0,
        }
    return policy
