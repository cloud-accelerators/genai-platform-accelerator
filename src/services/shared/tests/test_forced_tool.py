"""Unit tests for invoke_model's forced tool, and models that don't support one."""

from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

TOOL = {"name": "record", "description": "d", "inputSchema": {"json": {"type": "object", "properties": {}}}}


def _error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "simulated"}}, "Converse")


def _response(*blocks: dict, stop_reason: str = "tool_use") -> dict:
    return {"output": {"message": {"content": list(blocks)}},
            "usage": {"inputTokens": 10, "outputTokens": 5}, "stopReason": stop_reason}


_TOOL_REPLY = _response({"toolUse": {"toolUseId": "t", "name": "record", "input": {"score": 4}}})
_TEXT_REPLY = _response({"text": '{"score": 4}'}, stop_reason="end_turn")


@pytest.fixture
def converse(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr("utils.get_bedrock_client", lambda: client)
    monkeypatch.setattr("utils._NO_FORCED_TOOL", set())
    monkeypatch.setattr("utils._record_model_failure", lambda model: None)
    monkeypatch.setattr("utils._time.sleep", lambda seconds: None)
    return client.converse


def _invoke(model: str = "model-a", **kwargs) -> dict:
    from utils import invoke_model
    return invoke_model(model, [{"role": "user", "content": "q"}], fallback_model_id="model-b", **kwargs)


def _sent(converse) -> list[tuple[str, bool]]:
    """Each call's model, and whether it forced the tool."""
    return [(c.kwargs["modelId"], "toolConfig" in c.kwargs) for c in converse.call_args_list]


def test_the_model_is_made_to_use_the_tool(converse):
    converse.return_value = _TOOL_REPLY
    result = _invoke(forced_tool=TOOL)
    assert (result["toolInput"], result["content"]) == ({"score": 4}, "")
    assert converse.call_args.kwargs["toolConfig"] == {
        "tools": [{"toolSpec": TOOL}], "toolChoice": {"tool": {"name": "record"}}}


def test_a_call_without_a_tool_sends_none(converse):
    converse.return_value = _TEXT_REPLY
    result = _invoke()
    assert (result["toolInput"], result["content"]) == (None, '{"score": 4}')
    assert _sent(converse) == [("model-a", False)]


def test_a_model_that_refuses_the_tool_is_called_without_it_from_then_on(converse):
    converse.side_effect = [_error("ValidationException"), _TEXT_REPLY, _TEXT_REPLY]
    for _ in range(2):
        result = _invoke(forced_tool=TOOL)
        assert (result["toolInput"], result["content"]) == (None, '{"score": 4}')
    assert _sent(converse) == [("model-a", True), ("model-a", False), ("model-a", False)]


def test_a_request_thats_bad_for_another_reason_still_fails_and_isnt_remembered(converse):
    converse.side_effect = [_error("ValidationException"), _error("ValidationException"), _TOOL_REPLY]
    with pytest.raises(ClientError):
        _invoke(forced_tool=TOOL)
    assert _invoke(forced_tool=TOOL)["toolInput"] == {"score": 4}
    assert _sent(converse) == [("model-a", True), ("model-a", False), ("model-a", True)]


def test_a_throttled_model_fails_over_with_the_tool(converse):
    converse.side_effect = [_error("ThrottlingException"), _TOOL_REPLY]
    result = _invoke(forced_tool=TOOL)
    assert (result["toolInput"], result["modelUsed"]) == ({"score": 4}, "model-b")
    assert _sent(converse) == [("model-a", True), ("model-b", True)]


def test_a_fallback_that_refuses_the_tool_is_called_without_it(converse):
    converse.side_effect = [_error("ThrottlingException"), _error("ValidationException"), _TEXT_REPLY]
    result = _invoke(forced_tool=TOOL)
    assert (result["content"], result["modelUsed"]) == ('{"score": 4}', "model-b")
    assert _sent(converse) == [("model-a", True), ("model-b", True), ("model-b", False)]
