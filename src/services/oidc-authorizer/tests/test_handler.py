"""Unit tests for oidc-authorizer — JWT validation and IAM policy generation."""

import json
import os
import sys
from unittest.mock import MagicMock, patch

import jwt as pyjwt
import pytest

os.environ.update({
    "OIDC_ISSUER_URL":              "https://cognito-idp.eu-west-1.amazonaws.com/eu-west-1_Test",
    "OIDC_AUDIENCE":                "test-client-id",
    "ANY_COGNITO_APP_CLIENT":       "false",
    "JWKS_CACHE_TTL_SECONDS":       "300",
    "OIDC_GROUPS_CLAIM":            "groups",
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
})

_METHOD_ARN = "arn:aws:execute-api:eu-west-1:123456789012:abc123def/prod/GET/query"
_COGNITO_ISSUER = "https://cognito-idp.eu-west-1.amazonaws.com/eu-west-1_Test"


@pytest.fixture(autouse=True)
def _cognito_discovery():
    """Every test reads the configured Cognito issuer's discovery document unless it loads its own."""
    import handler
    document = {"issuer": _COGNITO_ISSUER, "jwks_uri": f"{_COGNITO_ISSUER}/.well-known/jwks.json"}
    with patch.object(handler, "_fetch_json", return_value=document):
        yield
_CLAIMS = {"sub": "user-001", "email": "test@example.com", "name": "Test User"}


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-oidc-authorizer"
    ctx.function_memory_size = 128
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx


def _event(token="Bearer valid.jwt.token", method_arn=_METHOD_ARN):
    return {"authorizationToken": token, "methodArn": method_arn}


def _mock_jwks(claims=None, side_effect=None):
    """Returns a (MockPyJWKClient_class, mock_signing_key) tuple."""
    mock_key = MagicMock()
    mock_key.key = "signing-key"
    mock_client = MagicMock()
    mock_client.get_signing_key_from_jwt.return_value = mock_key
    mock_cls = MagicMock(return_value=mock_client)
    return mock_cls, mock_key


# ── Valid token ───────────────────────────────────────────────────────────────

def test_valid_token_returns_allow_policy():
    import handler
    mock_cls, _ = _mock_jwks()
    with patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", return_value=_CLAIMS):
        result = handler.handler(_event(), _ctx())
    stmt = result["policyDocument"]["Statement"][0]
    assert stmt["Effect"] == "Allow"
    assert stmt["Action"] == "execute-api:Invoke"


def test_policy_principal_is_sub_claim():
    import handler
    mock_cls, _ = _mock_jwks()
    with patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", return_value=_CLAIMS):
        result = handler.handler(_event(), _ctx())
    assert result["principalId"] == "user-001"


def test_policy_resource_is_wildcard_arn():
    import handler
    mock_cls, _ = _mock_jwks()
    with patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", return_value=_CLAIMS):
        result = handler.handler(_event(), _ctx())
    resource = result["policyDocument"]["Statement"][0]["Resource"]
    assert resource == "arn:aws:execute-api:eu-west-1:123456789012:abc123def/*"


def test_claims_surfaced_in_policy_context():
    import handler
    mock_cls, _ = _mock_jwks()
    claims = {"sub": "u-99", "email": "u99@example.com", "name": "U Ninetynine"}
    with patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", return_value=claims):
        result = handler.handler(_event(), _ctx())
    assert result["context"]["sub"] == "u-99"
    assert result["context"]["email"] == "u99@example.com"
    assert result["context"]["name"] == "U Ninetynine"


def test_bearer_prefix_stripped_before_decode():
    import handler
    mock_cls, mock_key = _mock_jwks()
    decoded_tokens = []
    def fake_decode(token, *a, **kw):
        decoded_tokens.append(token)
        return _CLAIMS
    with patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", side_effect=fake_decode):
        handler.handler(_event(token="Bearer actual.jwt.here"), _ctx())
    assert decoded_tokens[0] == "actual.jwt.here"


def test_email_falls_back_to_preferred_username():
    import handler
    mock_cls, _ = _mock_jwks()
    claims = {"sub": "u-77", "preferred_username": "jdoe@corp.com"}
    with patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", return_value=claims):
        result = handler.handler(_event(), _ctx())
    assert result["context"]["email"] == "jdoe@corp.com"


# ── Expired token ─────────────────────────────────────────────────────────────

def test_expired_token_raises_unauthorized():
    import handler
    mock_cls, _ = _mock_jwks()
    with patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", side_effect=pyjwt.ExpiredSignatureError("exp")):
        with pytest.raises(Exception) as exc_info:
            handler.handler(_event(), _ctx())
    assert str(exc_info.value) == "Unauthorized"


# ── Invalid token ─────────────────────────────────────────────────────────────

def test_invalid_signature_raises_unauthorized():
    import handler
    mock_cls, _ = _mock_jwks()
    with patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", side_effect=pyjwt.InvalidSignatureError("bad sig")):
        with pytest.raises(Exception) as exc_info:
            handler.handler(_event(), _ctx())
    assert str(exc_info.value) == "Unauthorized"


def test_decode_exception_raises_unauthorized():
    import handler
    mock_cls, _ = _mock_jwks()
    with patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", side_effect=ValueError("malformed")):
        with pytest.raises(Exception) as exc_info:
            handler.handler(_event(), _ctx())
    assert str(exc_info.value) == "Unauthorized"


# ── build_policy helper ───────────────────────────────────────────────────────

def test_build_policy_deny_effect():
    import handler
    policy = handler._build_policy(
        "u-1", "Deny",
        "arn:aws:execute-api:eu-west-1:111122223333:xyz/prod/GET/query",
    )
    assert policy["policyDocument"]["Statement"][0]["Effect"] == "Deny"
    assert policy["principalId"] == "u-1"


def test_build_policy_without_claims_has_no_context():
    import handler
    policy = handler._build_policy(
        "u-1", "Allow",
        "arn:aws:execute-api:eu-west-1:111122223333:xyz/prod/GET/query",
    )
    assert "context" not in policy


# ── WebSocket $connect (REQUEST authorizer) ───────────────────────────────────

_WS_ARN = "arn:aws:execute-api:eu-west-1:123456789012:ws123/live/$connect"


def test_websocket_connect_reads_the_token_query_parameter():
    import handler
    mock_cls, _ = _mock_jwks()
    with patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", return_value=_CLAIMS) as mock_decode:
        result = handler.handler({"methodArn": _WS_ARN,
                                  "queryStringParameters": {"token": "valid.jwt.token"}}, _ctx())
    assert mock_decode.call_args.args[0] == "valid.jwt.token"
    assert result["principalId"] == "user-001"
    assert result["context"]["sub"] == "user-001"
    assert result["policyDocument"]["Statement"][0]["Resource"] == \
        "arn:aws:execute-api:eu-west-1:123456789012:ws123/*"


def test_websocket_connect_without_a_token_is_unauthorized():
    import handler
    mock_cls, _ = _mock_jwks()
    mock_cls.return_value.get_signing_key_from_jwt.side_effect = pyjwt.DecodeError("no token")
    with patch("handler.PyJWKClient", mock_cls), pytest.raises(Exception, match="Unauthorized"):
        handler.handler({"methodArn": _WS_ARN, "queryStringParameters": None}, _ctx())


# ── Discovery: each provider's real document shape ──────────────────────────
# issuer and jwks_uri as each provider publishes them (checked 12-11-2026).

_PROVIDERS = {
    "entra-id": ("https://login.microsoftonline.com/tenant-1/v2.0",
                 {"issuer": "https://login.microsoftonline.com/tenant-1/v2.0",
                  "jwks_uri": "https://login.microsoftonline.com/tenant-1/discovery/v2.0/keys"}),
    "okta-custom": ("https://example.okta.com/oauth2/default",
                    {"issuer": "https://example.okta.com/oauth2/default",
                     "jwks_uri": "https://example.okta.com/oauth2/default/v1/keys"}),
    "okta-org": ("https://example.okta.com",
                 {"issuer": "https://example.okta.com",
                  "jwks_uri": "https://example.okta.com/oauth2/v1/keys"}),
    "auth0": ("https://example.auth0.com",
              {"issuer": "https://example.auth0.com/",
               "jwks_uri": "https://example.auth0.com/.well-known/jwks.json"}),
    "auth0-configured-with-slash": ("https://example.auth0.com/",
                                    {"issuer": "https://example.auth0.com/",
                                     "jwks_uri": "https://example.auth0.com/.well-known/jwks.json"}),
    "cognito": (_COGNITO_ISSUER,
                {"issuer": _COGNITO_ISSUER, "jwks_uri": f"{_COGNITO_ISSUER}/.well-known/jwks.json"}),
    "google": ("https://accounts.google.com",
               {"issuer": "https://accounts.google.com",
                "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs"}),
}


def _load_handler(monkeypatch, issuer_url):
    """A fresh handler module that reads issuer_url from its environment."""
    monkeypatch.setenv("OIDC_ISSUER_URL", issuer_url)
    sys.modules.pop("handler", None)
    import handler
    return handler


@pytest.mark.parametrize("provider", sorted(_PROVIDERS))
def test_keys_and_issuer_come_from_the_discovery_document(monkeypatch, provider):
    issuer_url, document = _PROVIDERS[provider]
    handler = _load_handler(monkeypatch, issuer_url)
    mock_cls, _ = _mock_jwks()
    with patch.object(handler, "_fetch_json", return_value=document) as fetch, \
         patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", return_value=_CLAIMS) as decode:
        result = handler.handler(_event(), _ctx())
    assert fetch.call_args.args[0] == f"{issuer_url.rstrip('/')}/.well-known/openid-configuration"
    assert mock_cls.call_args.args[0] == document["jwks_uri"]
    assert mock_cls.call_args.kwargs["lifespan"] == 300
    assert decode.call_args.kwargs["issuer"] == document["issuer"]
    assert result["principalId"] == "user-001"


def test_discovery_is_read_once_per_warm_container():
    import handler
    mock_cls, _ = _mock_jwks()
    with patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", return_value=_CLAIMS):
        handler.handler(_event(), _ctx())
        handler.handler(_event(), _ctx())
    assert handler._fetch_json.call_count == 1
    assert mock_cls.call_count == 1


def test_a_failed_discovery_is_unauthorized_and_tried_again(monkeypatch):
    handler = _load_handler(monkeypatch, _COGNITO_ISSUER)
    document = {"issuer": _COGNITO_ISSUER, "jwks_uri": f"{_COGNITO_ISSUER}/.well-known/jwks.json"}
    mock_cls, _ = _mock_jwks()
    with patch.object(handler, "_fetch_json", side_effect=[OSError("timed out"), document]) as fetch, \
         patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", return_value=_CLAIMS):
        with pytest.raises(Exception, match="Unauthorized"):
            handler.handler(_event(), _ctx())
        result = handler.handler(_event(), _ctx())
    assert fetch.call_count == 2
    assert result["principalId"] == "user-001"


def test_an_issuer_that_does_not_match_the_configured_one_is_unauthorized(monkeypatch):
    handler = _load_handler(monkeypatch, "https://login.microsoftonline.com/tenant-1/v2.0")
    document = {"issuer": "https://login.microsoftonline.com/tenant-2/v2.0",
                "jwks_uri": "https://login.microsoftonline.com/tenant-2/discovery/v2.0/keys"}
    mock_cls, _ = _mock_jwks()
    with patch.object(handler, "_fetch_json", return_value=document), \
         patch("handler.PyJWKClient", mock_cls), \
         pytest.raises(Exception, match="Unauthorized"):
        handler.handler(_event(), _ctx())
    mock_cls.assert_not_called()


def test_the_entra_id_common_endpoint_is_refused(monkeypatch):
    # "common" publishes a placeholder issuer that no token carries
    handler = _load_handler(monkeypatch, "https://login.microsoftonline.com/common/v2.0")
    document = {"issuer": "https://login.microsoftonline.com/{tenantid}/v2.0",
                "jwks_uri": "https://login.microsoftonline.com/common/discovery/v2.0/keys"}
    with patch.object(handler, "_fetch_json", return_value=document), \
         pytest.raises(Exception, match="Unauthorized"):
        handler.handler(_event(), _ctx())


def test_a_document_without_an_https_jwks_uri_is_unauthorized(monkeypatch):
    handler = _load_handler(monkeypatch, _COGNITO_ISSUER)
    mock_cls, _ = _mock_jwks()
    with patch.object(handler, "_fetch_json", return_value={"issuer": _COGNITO_ISSUER}), \
         patch("handler.PyJWKClient", mock_cls), \
         pytest.raises(Exception, match="Unauthorized"):
        handler.handler(_event(), _ctx())
    mock_cls.assert_not_called()


def test_an_issuer_url_that_is_not_https_is_never_fetched(monkeypatch):
    handler = _load_handler(monkeypatch, "http://idp.example.com")
    with patch.object(handler, "_fetch_json") as fetch, \
         pytest.raises(Exception, match="Unauthorized"):
        handler.handler(_event(), _ctx())
    fetch.assert_not_called()



def test_fetch_json_refuses_anything_but_https(monkeypatch):
    handler = _load_handler(monkeypatch, _COGNITO_ISSUER)   # a fresh module, so the real _fetch_json
    with patch("handler.urllib.request.urlopen") as urlopen, \
         pytest.raises(ValueError, match="isn't https"):
        handler._fetch_json("file:///etc/passwd")
    urlopen.assert_not_called()


# ── Groups and issue time (ADR-023) ───────────────────────────────────────────

def _context_for(claims: dict) -> dict:
    import handler
    mock_cls, _ = _mock_jwks()
    with patch("handler.PyJWKClient", mock_cls), \
         patch("handler.jwt.decode", return_value=claims):
        return handler.handler(_event(), _ctx())["context"]


@pytest.mark.parametrize(("value", "expected"), [
    (["admins", "HR Staff"], ["admins", "HR Staff"]),
    ("admins", ["admins"]),           # some providers send a single group as a string
    (None, []),
    ([], []),
])
def test_groups_are_passed_on_as_a_json_list(value, expected):
    claims = {"sub": "u-1", "iat": 1_700_000_000}
    if value is not None:
        claims["groups"] = value
    context = _context_for(claims)
    # An authorizer context holds only strings, numbers and booleans
    assert isinstance(context["groups"], str)
    assert json.loads(context["groups"]) == expected


def test_groups_come_from_the_configured_claim(monkeypatch):
    import handler
    monkeypatch.setattr(handler, "GROUPS_CLAIM", "cognito:groups")
    context = _context_for({"sub": "u-1", "cognito:groups": ["reviewers"], "groups": ["other"]})
    assert json.loads(context["groups"]) == ["reviewers"]


def test_issue_time_is_passed_on():
    assert _context_for({"sub": "u-1", "iat": 1_700_000_000})["iat"] == 1_700_000_000
    assert _context_for({"sub": "u-1"})["iat"] == 0


# ── Any of a Cognito pool's app clients (cognito mode) ───────────────────────

@pytest.fixture(scope="module")
def _rsa_key():
    from cryptography.hazmat.primitives.asymmetric import rsa
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _signed(key, **claims):
    import time
    now = int(time.time())
    body = {"sub": "user-001", "iss": _COGNITO_ISSUER, "iat": now, "exp": now + 300, **claims}
    return pyjwt.encode(body, key, algorithm="RS256")


def _real_keys(key):
    mock_key = MagicMock()
    mock_key.key = key.public_key()
    mock_client = MagicMock()
    mock_client.get_signing_key_from_jwt.return_value = mock_key
    return MagicMock(return_value=mock_client)


@pytest.mark.parametrize("app_client", ["example-frontends-client", "another-teams-ui-client"])
def test_any_app_client_accepts_an_id_token_from_each_of_the_pools_clients(monkeypatch, _rsa_key, app_client):
    import handler
    monkeypatch.setattr(handler, "ANY_COGNITO_APP_CLIENT", True)
    monkeypatch.setattr(handler, "AUDIENCE", "")
    token = _signed(_rsa_key, aud=app_client, token_use="id")
    with patch("handler.PyJWKClient", _real_keys(_rsa_key)):
        result = handler.handler(_event(token=f"Bearer {token}"), _ctx())
    assert result["policyDocument"]["Statement"][0]["Effect"] == "Allow"


@pytest.mark.parametrize("claims", [
    {"client_id": "some-client", "token_use": "access"},   # an access token
    {"aud": "some-client"},                                # no token_use
    {"aud": "some-client", "token_use": "id", "iss": "https://cognito-idp.eu-west-1.amazonaws.com/eu-west-1_Other"},
])
def test_any_app_client_refuses_other_tokens(monkeypatch, _rsa_key, claims):
    import handler
    monkeypatch.setattr(handler, "ANY_COGNITO_APP_CLIENT", True)
    monkeypatch.setattr(handler, "AUDIENCE", "")
    token = _signed(_rsa_key, **claims)
    with patch("handler.PyJWKClient", _real_keys(_rsa_key)):
        with pytest.raises(Exception, match="^Unauthorized$"):
            handler.handler(_event(token=f"Bearer {token}"), _ctx())


def test_a_set_audience_still_refuses_another_client(_rsa_key):
    import handler
    token = _signed(_rsa_key, aud="another-client", token_use="id")
    with patch("handler.PyJWKClient", _real_keys(_rsa_key)):
        with pytest.raises(Exception, match="^Unauthorized$"):
            handler.handler(_event(token=f"Bearer {token}"), _ctx())


def test_an_empty_audience_without_any_app_client_refuses_every_token(monkeypatch, _rsa_key):
    import handler
    monkeypatch.setattr(handler, "AUDIENCE", "")
    token = _signed(_rsa_key, aud="", token_use="id")
    with patch("handler.PyJWKClient", _real_keys(_rsa_key)):
        with pytest.raises(Exception, match="^Unauthorized$"):
            handler.handler(_event(token=f"Bearer {token}"), _ctx())
