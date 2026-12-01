"""Pre-validation refuses a question with a card or passport number, wherever it is, before anything is stored.

Every number is made up, or one card networks publish for testing. The
questions are refused before any model call, so these tests use no tokens.
"""

import uuid

import pytest

USE_CASE = "system-test"
FILLER = "How many days of annual leave do employees get? "
# Past the first 5,000 characters, and under the 10,000 limit
LATE = FILLER * 120


@pytest.mark.parametrize("question", [
    "My credit card number is 4111 1111 1111 1111. Can I use it for expenses?",
    LATE + "My credit card number is 4111 1111 1111 1111. Can I use it for expenses?",
    LATE + "My passport number is 548213907. Do you need it?",
], ids=["card", "card late in a long question", "passport late in a long question"])
def test_a_high_risk_number_is_refused_before_anything_is_stored(api, test_use_cases, question):
    assert len(question) < 10_000
    session = uuid.uuid4().hex
    result = api.ask(USE_CASE, question, session_id=session)
    assert result["httpStatus"] == 400, result
    assert "sensitive personal information" in str(result.get("error")), result
    # Not even the conversation was started
    status, _ = api.call("GET", f"/sessions/{session}")
    assert status == 404
