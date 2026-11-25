import os
import sys

import pytest

_SRC    = os.path.normpath(os.path.join(os.path.dirname(__file__), "../src"))
_SHARED = os.path.normpath(os.path.join(os.path.dirname(__file__), "../../shared/src"))


@pytest.fixture(autouse=True)
def _isolate_handler():
    for mod in ("handler", "managed_agent"):
        sys.modules.pop(mod, None)
    sys.path.insert(0, _SHARED)
    sys.path.insert(0, _SRC)
    yield
    for mod in ("handler", "managed_agent"):
        sys.modules.pop(mod, None)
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
