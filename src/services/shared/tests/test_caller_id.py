"""Unit tests for caller_id: the caller's ID in every auth mode."""

import os

import pytest

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")


@pytest.mark.parametrize(("request_context", "expected"), [
    # cognito: Cognito user pools authorizer
    ({"authorizer": {"claims": {"sub": "cognito-user"}}}, "cognito-user"),
    # oidc on REST, and WebSocket $connect in cognito/oidc: Lambda authorizer context
    ({"authorizer": {"sub": "oidc-user", "principalId": "oidc-user"}}, "oidc-user"),
    # iam: SigV4-signed request
    ({"identity": {"userArn": "arn:aws:iam::123456789012:user/alice"}}, "arn:aws:iam::123456789012:user/alice"),
    # api-key: every holder of the key is one caller
    ({"identity": {"apiKeyId": "k123"}}, "api-key:k123"),
    # nothing identifies the caller
    ({}, "anonymous"),
])
def test_caller_id_in_every_auth_mode(request_context, expected):
    from utils import caller_id
    assert caller_id({"requestContext": request_context}) == expected


def test_caller_id_default_is_configurable():
    from utils import caller_id
    assert caller_id({}, default="unknown") == "unknown"
