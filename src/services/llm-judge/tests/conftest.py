import os
import sys

import pytest

_SRC    = os.path.normpath(os.path.join(os.path.dirname(__file__), "../src"))
_SHARED = os.path.normpath(os.path.join(os.path.dirname(__file__), "../../shared/src"))


os.environ.setdefault("JUDGE_GUARDRAIL_ID", "judge-guardrail")


class FakeGuardrail:
    """Records apply_guardrail calls; finds no attack unless `reply` is changed."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.reply: dict | Exception = {"action": "NONE", "assessments": []}

    def apply_guardrail(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture(autouse=True)
def guardrail(monkeypatch, _isolate_handler) -> FakeGuardrail:
    import handler
    fake = FakeGuardrail()
    monkeypatch.setattr(handler, "get_bedrock_client", lambda: fake)
    return fake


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

