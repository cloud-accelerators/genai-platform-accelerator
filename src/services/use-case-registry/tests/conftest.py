import json
import os
import sys
from unittest.mock import MagicMock

import pytest

# The deployment settings the registry reports as defaults, as the CDK passes them
for name, value in {
    "CIRCUIT_BREAKER_FN": "accelerator-circuit-breaker",
    "BEDROCK_MODEL_ID":   "eu.anthropic.claude-sonnet-4-6",
    "MAX_TOKENS":         "2048",
}.items():
    os.environ.setdefault(name, value)

_SRC    = os.path.normpath(os.path.join(os.path.dirname(__file__), "../src"))
_SHARED = os.path.normpath(os.path.join(os.path.dirname(__file__), "../../shared/src"))


@pytest.fixture(autouse=True)
def _isolate_handler():
    sys.modules.pop("handler", None)
    sys.path.insert(0, _SHARED)
    sys.path.insert(0, _SRC)
    yield
    sys.modules.pop("handler", None)
    for p in [_SRC, _SHARED]:
        try:
            sys.path.remove(p)
        except ValueError:
            pass



@pytest.fixture(autouse=True)
def circuit_breaker(monkeypatch):
    """The circuit breaker's AppConfig flags, as the registry reads them for its defaults."""
    flags = {"activeModel": "eu.anthropic.claude-sonnet-4-6", "enableLlmJudge": True}
    client = MagicMock()
    client.invoke.side_effect = lambda **_: {"Payload": MagicMock(read=lambda: json.dumps(flags).encode())}
    import handler  # after _isolate_handler, so the test's own import gets this module
    monkeypatch.setattr(handler, "get_lambda_client", lambda: client)
    yield flags
