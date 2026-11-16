"""Unit tests for caller groups, platform roles and the userGroups gate (ADR-023)."""

import json

import pytest

SESSION_ARN = "arn:aws:sts::123456789012:assumed-role/ci-deployer/run-4711"
ROLE_ARN    = "arn:aws:iam::123456789012:role/ci-deployer"


def _event(request_context: dict) -> dict:
    return {"requestContext": request_context}


def _cognito(groups=None) -> dict:
    claims = {"sub": "cognito-user"}
    if groups is not None:
        claims["cognito:groups"] = groups
    return _event({"authorizer": {"claims": claims}})


def _oidc(groups=None) -> dict:
    authorizer = {"sub": "oidc-user", "principalId": "oidc-user"}
    if groups is not None:
        authorizer["groups"] = groups
    return _event({"authorizer": authorizer})


@pytest.mark.parametrize(("value", "expected"), [
    # API Gateway's REST Cognito authorizer passes list claims as a string; accept every shape
    ("admins", {"admins"}),
    ("admins,reviewers", {"admins", "reviewers"}),
    ("[admins reviewers]", {"admins", "reviewers"}),
    ("[admins, reviewers]", {"admins", "reviewers"}),
    ('["admins","reviewers"]', {"admins", "reviewers"}),
    (["admins", "reviewers"], {"admins", "reviewers"}),
    ("", set()),
    (None, set()),
])
def test_cognito_groups_claim_in_every_shape(value, expected):
    from utils import caller_groups
    assert caller_groups(_cognito(value)) == expected


def test_oidc_groups_come_from_the_authorizer_json():
    from utils import caller_groups
    # The authorizer passes a JSON list; names may contain spaces (Entra app roles, other IdPs)
    assert caller_groups(_oidc(json.dumps(["HR Staff", "admins"]))) == {"HR Staff", "admins"}
    assert caller_groups(_oidc()) == set()


def test_iam_groups_match_the_role_of_an_assumed_role_session(monkeypatch):
    from utils import caller_groups
    monkeypatch.setenv("PRINCIPAL_GROUPS", json.dumps({ROLE_ARN: ["admins"]}))
    # Any session name: a CI run's or a task's session changes, its role doesn't
    assert caller_groups(_event({"identity": {"userArn": SESSION_ARN}})) == {"admins"}


def test_iam_groups_match_an_iam_user_or_an_exact_session(monkeypatch):
    from utils import caller_groups
    user = "arn:aws:iam::123456789012:user/alice"
    monkeypatch.setenv("PRINCIPAL_GROUPS", json.dumps({user: ["reviewers"], SESSION_ARN: ["hr"],
                                                       ROLE_ARN: ["admins"]}))
    assert caller_groups(_event({"identity": {"userArn": user}})) == {"reviewers"}
    assert caller_groups(_event({"identity": {"userArn": SESSION_ARN}})) == {"hr", "admins"}


def test_iam_caller_not_in_the_map_has_no_groups(monkeypatch):
    from utils import caller_groups
    monkeypatch.setenv("PRINCIPAL_GROUPS", json.dumps({ROLE_ARN: ["admins"]}))
    other = "arn:aws:sts::123456789012:assumed-role/AdministratorAccess/alice"
    assert caller_groups(_event({"identity": {"userArn": other}})) == set()


def test_api_key_groups_match_the_key_id(monkeypatch):
    from utils import caller_groups
    monkeypatch.setenv("PRINCIPAL_GROUPS", json.dumps({"api-key:k123": ["admins"]}))
    assert caller_groups(_event({"identity": {"apiKeyId": "k123"}})) == {"admins"}


def test_a_caller_with_no_identity_has_no_groups():
    from utils import caller_groups
    assert caller_groups({}) == set()


def test_principal_role_arn_keeps_the_partition_and_leaves_other_ids_alone():
    from utils import principal_role_arn
    assert principal_role_arn(SESSION_ARN) == ROLE_ARN
    assert (principal_role_arn("arn:aws-us-gov:sts::123456789012:assumed-role/r/s")
            == "arn:aws-us-gov:iam::123456789012:role/r")
    assert principal_role_arn("api-key:k123") == "api-key:k123"


@pytest.mark.parametrize(("groups", "roles"), [
    ("admins", {"admin"}),
    ("reviewers", {"reviewer"}),
    ("admins,reviewers", {"admin", "reviewer"}),
    ("hr-staff", set()),
    (None, set()),
])
def test_caller_roles_follow_the_configured_groups(groups, roles):
    from utils import caller_roles
    assert caller_roles(_cognito(groups)) == roles


def test_roles_use_the_configured_group_names(monkeypatch):
    from utils import caller_roles
    monkeypatch.setenv("ADMIN_GROUPS", json.dumps(["platform-admins"]))
    assert caller_roles(_cognito("admins")) == set()
    assert caller_roles(_cognito("platform-admins")) == {"admin"}


def test_require_role_refuses_with_403_and_lets_the_role_through():
    from utils import ADMIN, REVIEWER, require_role
    assert require_role(_cognito(None), ADMIN)["statusCode"] == 403
    assert require_role(_cognito("reviewers"), ADMIN)["statusCode"] == 403
    assert require_role(_cognito("admins"), ADMIN) is None
    assert require_role(_cognito("reviewers"), REVIEWER) is None


def test_administrators_can_do_what_reviewers_can():
    from utils import REVIEWER, require_role
    assert require_role(_cognito("admins"), REVIEWER) is None


def test_a_refusal_is_readable_by_a_browser_app():
    from utils import ADMIN, require_role
    response = require_role(_cognito(None), ADMIN)
    assert response["headers"]["Access-Control-Allow-Origin"] == "*"
    assert json.loads(response["body"]) == {"error": "Forbidden"}


def test_platform_gate_is_open_when_user_groups_is_empty():
    from utils import require_platform_user
    assert require_platform_user(_cognito(None)) is None


def test_platform_gate_refuses_callers_outside_user_groups(monkeypatch):
    from utils import require_platform_user
    monkeypatch.setenv("USER_GROUPS", json.dumps(["genai-users"]))
    assert require_platform_user(_cognito(None))["statusCode"] == 403
    assert require_platform_user(_cognito("hr-staff"))["statusCode"] == 403
    assert require_platform_user(_cognito("genai-users")) is None


def test_platform_gate_always_lets_administrators_and_reviewers_through(monkeypatch):
    from utils import require_platform_user
    monkeypatch.setenv("USER_GROUPS", json.dumps(["genai-users"]))
    assert require_platform_user(_cognito("admins")) is None
    assert require_platform_user(_cognito("reviewers")) is None


def test_platform_gate_in_iam_mode_uses_principal_groups(monkeypatch):
    from utils import require_platform_user
    monkeypatch.setenv("USER_GROUPS", json.dumps(["genai-users"]))
    monkeypatch.setenv("PRINCIPAL_GROUPS", json.dumps({ROLE_ARN: ["genai-users"]}))
    assert require_platform_user(_event({"identity": {"userArn": SESSION_ARN}})) is None
    broad = "arn:aws:sts::123456789012:assumed-role/AdministratorAccess/alice"
    assert require_platform_user(_event({"identity": {"userArn": broad}}))["statusCode"] == 403


@pytest.mark.parametrize(("request_context", "expected"), [
    ({"authorizer": {"claims": {"sub": "u-1", "email": "alice@example.com"}}}, "alice@example.com"),
    ({"authorizer": {"sub": "u-2", "email": "bob@corp.com", "name": "Bob"}}, "bob@corp.com"),
    ({"authorizer": {"sub": "u-3", "email": "", "name": "Carol Jones"}}, "Carol Jones"),
    ({"authorizer": {"sub": "u-4", "email": "", "name": ""}}, "u-4"),
    ({"identity": {"userArn": SESSION_ARN}}, SESSION_ARN),
])
def test_caller_name_is_readable_and_falls_back_to_the_id(request_context, expected):
    from utils import caller_name
    assert caller_name(_event(request_context)) == expected
