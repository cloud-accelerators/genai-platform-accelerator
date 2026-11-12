"""Only the caller who asked can read an async answer."""

import json


def _poll_as(deployment, request_id: str, caller: str) -> dict:
    """GET /query/{requestId} as another caller, by invoking the query-status Lambda directly.

    A second signed-in user would need a second Cognito user with MFA; calling the
    Lambda with another caller's identity checks the same code.
    """
    response = deployment.session.client("lambda").invoke(
        FunctionName=f"{deployment.names.prefix}-query-status",
        Payload=json.dumps({"pathParameters": {"requestId": request_id},
                            "requestContext": {"authorizer": {"claims": {"sub": caller}}}}).encode())
    return json.loads(response["Payload"].read())


def test_someone_elses_async_answer_is_not_found(api, deployment, test_use_cases):
    status, body = api.call("POST", "/query?useCaseId=system-test-pipeline",
                            {"query": "How much is the home office allowance?"})
    assert status == 202, (status, body)
    request_id = body["requestId"]

    owner_status, _ = api.call("GET", f"/query/{request_id}")
    assert owner_status in (200, 202), "the caller who asked should be able to poll for the answer"

    other = _poll_as(deployment, request_id, caller="someone-else")
    assert other["statusCode"] == 404, other
    assert "answer" not in other["body"]
