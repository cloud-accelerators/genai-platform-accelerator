"""Keyword search: a passage found by an exact code that search by meaning can't tell apart.

Uploads ten short policy notices to the system-test use case, alike in every word
but their policy number and what each covers, so the numbers are all that tells
them apart, then checks a search for one number finds its notice first with the
keyword search beside the vector search. With keyword search off, whether the
search by meaning still found it is printed, not checked: on dev, Titan Text
Embeddings v2 found it too (13-12-2026), as ten notices are few enough for the
number's tokens to tip the vectors. Calls inbound-rag directly, as the
runtimes do, with reranking off so the order is the search's own. Skipped unless
the deployment's backend is OpenSearch Serverless, the one that searches by keyword.
"""

import json
import time
import uuid

import pytest
from conftest import delete_document, wait_for_status

# (policy number, what it covers): the numbers share no word, so each matches one notice only
POLICIES = [
    ("HX-58317-KT", "bicycles"), ("HX-20946-LM", "jewellery"), ("HX-77152-QB", "laptops"),
    ("HX-31608-RW", "musical instruments"), ("HX-49273-ZD", "garden furniture"),
    ("HX-86025-PJ", "cameras"), ("HX-12784-VN", "watches"), ("HX-65439-SC", "rugs and carpets"),
    ("HX-93561-GF", "mobile phones"), ("HX-04817-YH", "paintings"),
]
WANTED = 0
QUESTION = f"What does Harbourline policy {POLICIES[WANTED][0]} cover?"
LOG_WAIT_SECONDS = 90


def _key(number: str) -> str:
    return f"documents/system-test/keyword-search-{number.lower()}.txt"


@pytest.fixture(scope="module")
def inbound_rag_function(deployment) -> str:
    """inbound-rag's name, skipping the module unless the deployment searches by keyword."""
    function = f"{deployment.names.prefix}-inbound-rag"
    variables = deployment.session.client("lambda").get_function_configuration(
        FunctionName=function)["Environment"]["Variables"]
    if variables.get("VECTOR_STORE_BACKEND") != "opensearch":
        pytest.skip("only OpenSearch Serverless searches by keyword")
    return function


@pytest.fixture(scope="module")
def policy_notices(deployment, test_use_cases, inbound_rag_function, upload_and_ingest, tmp_path_factory):
    """The ten notices, ingested; deleted again afterwards."""
    folder = tmp_path_factory.mktemp("keyword-search")
    files = {}
    for number, item in POLICIES:
        path = folder / f"{number}.txt"
        path.write_text(f"Harbourline home contents policy {number} covers {item} against theft, fire and "
                        f"accidental damage, up to the limit on the policy schedule.\n")
        files[number] = (path, _key(number))
    ingested = upload_and_ingest(files)
    try:
        missing = {n: (ingested.get(n) or {}).get("status") for n, _ in POLICIES
                   if (ingested.get(n) or {}).get("status") != "COMPLETE"}
        assert not missing, f"not ingested: {missing}"
        yield
    finally:
        for number, _ in POLICIES:
            delete_document(deployment, _key(number))
        for number, _ in POLICIES:
            wait_for_status(deployment, _key(number), ("DELETED",))


@pytest.fixture(scope="module")
def search(deployment, inbound_rag_function):
    lam = deployment.session.client("lambda")

    def run(**extra) -> tuple[str, dict]:
        request_id = str(uuid.uuid4())
        response = lam.invoke(FunctionName=inbound_rag_function, Payload=json.dumps({
            "query": QUESTION, "topK": 1, "indexName": "system-test", "enableReranking": False,
            "requestId": request_id, "useCaseId": "system-test", **extra,
        }))
        result = json.loads(response["Payload"].read())
        assert "FunctionError" not in response and not result.get("error"), result
        return request_id, result
    return run


def _retrieval_entry(deployment, request_id: str) -> dict | None:
    """inbound-rag's rag_retrieval_complete entry for the request, waiting for it to arrive."""
    logs = deployment.session.client("logs")
    group = f"/aws/lambda/{deployment.names.prefix}-inbound-rag"
    deadline = time.monotonic() + LOG_WAIT_SECONDS
    while True:
        events = logs.filter_log_events(logGroupName=group, startTime=int((time.time() - 600) * 1000),
                                        filterPattern=f'"rag_retrieval_complete" "{request_id}"')["events"]
        if events:
            return json.loads(events[0]["message"])
        if time.monotonic() >= deadline:
            return None
        time.sleep(5)


def test_a_search_for_an_exact_code_finds_the_passage_that_holds_it(deployment, policy_notices, search):
    number, item = POLICIES[WANTED]
    request_id, result = search()
    assert result["chunks"], result
    top = result["chunks"][0]
    assert number in top["text"] and item in top["text"], top["text"]
    assert result["sources"][0].endswith(_key(number).rsplit("/", 1)[1]), result["sources"]
    entry = _retrieval_entry(deployment, request_id)
    assert entry and entry["keyword_search"] is True, entry


def test_a_use_case_with_keyword_search_off_searches_by_meaning_only(deployment, policy_notices, search):
    request_id, result = search(enableKeywordSearch=False)
    entry = _retrieval_entry(deployment, request_id)
    assert entry and entry["keyword_search"] is False, entry
    # Search by meaning can still find it, from the number's tokens or by chance, so this is shown, not checked
    top = result["chunks"][0]["text"] if result["chunks"] else ""
    print(f"by meaning only, the top passage {'was' if POLICIES[WANTED][0] in top else 'was not'} "
          f"the one asked about: {top[:80]}")
