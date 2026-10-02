import os
import sys

import pytest

_SRC    = os.path.normpath(os.path.join(os.path.dirname(__file__), "../src"))
_SHARED = os.path.normpath(os.path.join(os.path.dirname(__file__), "../../shared/src"))


_REQUIRED_ENV = {
    "ASYNC_RESULTS_TABLE":        "accelerator-async-results",
    "METRICS_TABLE":              "accelerator-metrics",
    "COST_BUDGET_TABLE":          "accelerator-cost-budgets",
    "CONVERSATION_TABLE":         "accelerator-conversations",
    "LLM_JUDGE_FN":               "accelerator-llm-judge",
    "SEMANTIC_CACHE_FN":          "accelerator-semantic-cache",
    "HITL_SFN_ARN":               "arn:aws:states:eu-west-1:123456789012:stateMachine:hitl",
    "WS_CALLBACK_URL":            "https://ws.execute-api.eu-west-1.amazonaws.com/prod",
    "MAX_CONVERSATION_TURNS":     "20",
}


@pytest.fixture(autouse=True)
def _isolate_handler():
    sys.modules.pop("handler", None)
    sys.path.insert(0, _SHARED)
    sys.path.insert(0, _SRC)
    # Restore any env vars that other tests may have deleted without monkeypatch
    for k, v in _REQUIRED_ENV.items():
        os.environ.setdefault(k, v)
        if not os.environ.get(k):
            os.environ[k] = v
    yield
    sys.modules.pop("handler", None)
    for p in [_SRC, _SHARED]:
        try:
            sys.path.remove(p)
        except ValueError:
            pass
