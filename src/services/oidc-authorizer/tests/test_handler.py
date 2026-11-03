"""Unit tests for oidc-authorizer — JWT validation and IAM policy generation."""

import os
from unittest.mock import MagicMock, patch

import jwt as pyjwt
import pytest

os.environ.update({
    "OIDC_ISSUER_URL":              "https://cognito-idp.eu-west-1.amazonaws.com/eu-west-1_Test",
    "OIDC_AUDIENCE":                "test-client-id",
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
})

_METHOD_ARN = "arn:aws:execute-api:eu-west-1:123456789012:abc123def/prod/GET/query"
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
