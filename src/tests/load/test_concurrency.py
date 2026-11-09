"""Load: requests at once all finish, with throttled calls retried (docs/architecture/data-flows.md#retries-and-back-off).

Optional: run it occasionally, not with every system test run, for example after
changing the retry code or the Lambda quota, or before a release. It's marked
costly, so it only runs with -m costly. With the account's Lambda concurrency quota at the
default of 1,000, every request should complete. With a much lower quota, as in
a new account, some can still fail, but none may be left showing RUNNING.
"""

from concurrent.futures import ThreadPoolExecutor

import pytest

pytestmark = pytest.mark.costly

REQUESTS = 8
AMPLE_QUOTA = 100


def test_pipelines_at_once_all_finish_and_none_are_left_running(api, deployment, test_use_cases, test_documents):
    with ThreadPoolExecutor(max_workers=REQUESTS) as pool:
        results = list(pool.map(lambda _: api.ask("system-test-pipeline", "How much is the home office allowance?",
                                                  timeout=300), range(REQUESTS)))
    started = [r for r in results if r["httpStatus"] != 500 or r.get("requestId")]
    left_running = [r.get("requestId") for r in started if r["status"] in ("RUNNING", "PENDING", "TIMED_OUT")]
    assert left_running == [], f"left without a final status: {left_running}"

    quota = deployment.session.client("lambda").get_account_settings()["AccountLimit"]["ConcurrentExecutions"]
    if quota >= AMPLE_QUOTA:
        failed = [(r.get("httpStatus"), r.get("status")) for r in results if r["status"] != "COMPLETED"]
        assert failed == [], f"failed with a Lambda concurrency quota of {quota}: {failed}"
