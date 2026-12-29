"""With enablePiiScrubbing on, audit records hold no personal details from a question or its answer.

Every person, address and phone number is made up. The question gives the
asker's details, and the document it's about gives a contact's, so both texts
have some to remove. Audit records are written in three places, and each is
checked: the router for an answer it waited for, the router for a cached
answer, and the async post-processor for an agent's.
"""

import json

import pytest
from boto3.dynamodb.conditions import Key
from conftest import asked_twice, delete_document, semantic_cache_on

KEY = "documents/system-test/desk-booking-policy.txt"
CONTACT = ("Priya Marlowe", "priya.marlowe@example.com", "020 7946 0958")
ASKER = ("Daniel Whitcombe", "daniel.whitcombe@example.com", "07700 900123")
POLICY = ("Harbourline Logistics desk booking policy. Desks are booked a week ahead. "
          f"The desk booking contact is {CONTACT[0]}. Email {CONTACT[1]} or phone {CONTACT[2]}.\n")
QUESTION = (f"My name is {ASKER[0]}, my email is {ASKER[1]} and my phone number is {ASKER[2]}. "
            "Who is the desk booking contact, and what are their email address and phone number?")


@pytest.fixture(scope="module")
def policy_with_a_contact(deployment, test_use_cases, upload_and_ingest, tmp_path_factory):
    """Put a policy that names a contact in the system-test index; delete it afterwards."""
    if not deployment.config.get("enablePiiScrubbing", False):
        pytest.skip("enablePiiScrubbing is off")
    path = tmp_path_factory.mktemp("contact") / "desk-booking-policy.txt"
    path.write_text(POLICY)
    try:
        ingested = upload_and_ingest({"policy": (path, KEY)}).get("policy")
        assert ingested and ingested["status"] == "COMPLETE", ingested
        yield
    finally:
        delete_document(deployment, KEY)


def _assert_audit_record_is_scrubbed(deployment, result: dict, cached: bool) -> None:
    # The caller still gets the contact's details, so the answer had some to scrub
    assert CONTACT[1] in result["answer"], result

    table = deployment.session.resource("dynamodb").Table(deployment.names.table("metrics"))
    records = table.query(KeyConditionExpression=Key("pk").eq(f"REQUEST#{result['requestId']}"),
                          ConsistentRead=True)["Items"]
    assert records, f"no audit record for {result['requestId']}"
    for record in records:
        assert record["cacheHit"] is cached, record
        # Scrubbed, not replaced whole because the check failed ([SCRUB_FAILED])
        assert "[REDACTED:EMAIL]" in record["query"], record["query"]
        assert "[REDACTED:EMAIL]" in record["answer"], record["answer"]
        # Anywhere in the record, not only in the two fields that are scrubbed
        stored = json.dumps(record, default=str, ensure_ascii=False)
        left = [detail for detail in (*ASKER, *CONTACT) if detail in stored]
        assert not left, f"personal details in the audit record: {left}\n{stored}"


def test_a_sync_and_a_cached_answers_audit_records_hold_no_personal_details(deployment, api, policy_with_a_contact):
    # Judge off, so the first answer is always cached
    with semantic_cache_on(api, "system-test-no-judge"):
        first, second = asked_twice(api, "system-test-no-judge", QUESTION)
    assert not first.get("cached"), first
    assert second.get("cached") is True, second
    _assert_audit_record_is_scrubbed(deployment, first, cached=False)
    _assert_audit_record_is_scrubbed(deployment, second, cached=True)


@pytest.mark.agentcore
def test_an_agent_answers_audit_record_holds_no_personal_details(deployment, api, policy_with_a_contact):
    result = api.ask("system-test-agent", QUESTION)
    assert result["status"] == "COMPLETED", result
    _assert_audit_record_is_scrubbed(deployment, result, cached=False)
