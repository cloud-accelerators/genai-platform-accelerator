import os
import sys

import pytest

_SRC    = os.path.normpath(os.path.join(os.path.dirname(__file__), "../src"))
_SHARED = os.path.normpath(os.path.join(os.path.dirname(__file__), "../../shared/src"))

_REQUIRED_ENV = {
    "USE_CASE_REGISTRY_TABLE": "accelerator-use-case-registry",
    "SIMPLE_RAG_FN":           "accelerator-runtime-simple-rag",
    "STRANDS_FN":              "accelerator-runtime-strands",
    "RUNTIME_STRANDS_RUNTIME_ARN": "arn:aws:bedrock-agentcore:eu-west-1:123456789012:runtime/strands-abc",
}


@pytest.fixture(autouse=True)
def _isolate_handler():
    sys.modules.pop("handler", None)
    sys.path.insert(0, _SHARED)
    sys.path.insert(0, _SRC)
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


_SHARED_TESTS = os.path.normpath(os.path.join(os.path.dirname(__file__), "../../shared/tests"))


@pytest.fixture(autouse=True)
def fake_kms(_isolate_handler, monkeypatch):
    """KMS for the caller assertion this Lambda signs (shared/tests/fake_kms.py)."""
    sys.path.insert(0, _SHARED_TESTS)
    import fake_kms as fake_kms_module
    fake = fake_kms_module.install(monkeypatch)
    yield fake
    sys.path.remove(_SHARED_TESTS)
