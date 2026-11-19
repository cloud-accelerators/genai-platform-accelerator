"""Long questions and system prompts get through the WAF, and the API's own limits refuse longer ones with a reason.

The WAF's managed rules block request bodies over 8 KB unless that rule is
counted, which refuses these with a bare 403 before any Lambda runs. The
question test asks the model once, so it counts against the token budget.
"""

import uuid

QUESTION_USE_CASE = "system-test-no-judge"
PROMPT_USE_CASE = "system-test-delete"

# Over 8 KB as a JSON body, under the API's own limits
LONG_TEXT_CHARS = 9_000


def _long_text(sentence: str, chars: int) -> str:
    return (sentence * (chars // len(sentence) + 1))[:chars]


def test_a_question_over_8_kb_is_answered(api, test_use_cases):
    question = _long_text("How many days of annual leave do employees get? ", LONG_TEXT_CHARS)
    status, body = api.call("POST", f"/query?useCaseId={QUESTION_USE_CASE}",
                            {"query": question, "sessionId": uuid.uuid4().hex})
    assert status == 200, f"HTTP {status} {body}"
    assert body.get("answer"), body


def test_a_system_prompt_over_8_kb_is_saved(api, test_use_cases):
    _, before = api.call("GET", f"/registry/{PROMPT_USE_CASE}")
    prompt = _long_text("You are a helpful assistant who answers from the documents. ", LONG_TEXT_CHARS)
    try:
        status, body = api.call("PUT", f"/registry/{PROMPT_USE_CASE}", {"systemPrompt": prompt})
        assert status == 200, f"HTTP {status} {body}"
        _, after = api.call("GET", f"/registry/{PROMPT_USE_CASE}")
        assert after.get("systemPrompt") == prompt
    finally:
        api.call("PUT", f"/registry/{PROMPT_USE_CASE}", {"systemPrompt": before.get("systemPrompt", "")})


def test_a_system_prompt_over_the_limit_is_refused_with_a_reason(api, test_use_cases):
    status, body = api.call("PUT", f"/registry/{PROMPT_USE_CASE}", {"systemPrompt": "x" * 20_001})
    assert status == 400, f"HTTP {status} {body}"
    assert body.get("error") == "systemPrompt must be at most 20,000 characters", body
