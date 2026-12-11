"""Signing in and calling the API, and the API refusing requests without a valid sign-in."""


def test_test_user_gets_a_token(token):
    assert token.count(".") == 2, "expected a JWT"


def test_request_without_a_token_is_refused(api):
    status, _ = api.call("POST", "/query?useCaseId=system-test", {"query": "Hello?"}, token=None)
    assert status == 401


def test_unknown_use_case_returns_404(api):
    status, body = api.call("POST", "/query?useCaseId=no-such-use-case", {"query": "Hello?"})
    assert status == 404, body


def test_tampered_token_is_refused(api, token):
    # API Gateway answers 401 with no token, and 403 with one it can't verify
    status, _ = api.call("POST", "/query?useCaseId=system-test", {"query": "Hello?"}, token=token[:-6] + "AAAAAA")
    assert status in (401, 403)


def test_a_renewed_token_is_accepted(member_api, test_member):
    # Tokens last an hour and a full run can take longer, so each test user's is
    # renewed shortly before it expires; renew one now and use it at once
    before = test_member.id_token()
    test_member.renew()
    after = test_member.id_token()
    assert after != before, "renewing gave back the same token"
    status, body = member_api.call("GET", "/registry")
    assert status == 200, body
