import os
import sys

import pytest

_SRC    = os.path.normpath(os.path.join(os.path.dirname(__file__), "../src"))
_SHARED = os.path.normpath(os.path.join(os.path.dirname(__file__), "../../../shared/src"))


@pytest.fixture(autouse=True)
def _isolate_handler():
    sys.modules.pop("handler", None)
    sys.path.insert(0, _SHARED)
    sys.path.insert(0, _SRC)
    yield
    sys.path.remove(_SRC)
    sys.path.remove(_SHARED)
    sys.modules.pop("handler", None)


_SHARED_TESTS = os.path.normpath(os.path.join(os.path.dirname(__file__), "../../../shared/tests"))


@pytest.fixture(autouse=True)
def fake_kms(_isolate_handler, monkeypatch):
    """KMS for the caller assertions the airline tools check (shared/tests/fake_kms.py)."""
    sys.path.insert(0, _SHARED_TESTS)
    import fake_kms as fake_kms_module
    fake = fake_kms_module.install(monkeypatch)
    yield fake
    sys.path.remove(_SHARED_TESTS)
