import os
import sys

import pytest

_SRC    = os.path.normpath(os.path.join(os.path.dirname(__file__), "../src"))
_SHARED = os.path.normpath(os.path.join(os.path.dirname(__file__), "../../../shared/src"))
_PARENT = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture(autouse=True)
def _isolate_handler():
    sys.modules.pop("handler", None)
    sys.path.insert(0, _SHARED)
    sys.path.insert(0, _SRC)
    sys.path.insert(0, _PARENT)
    yield
    sys.modules.pop("handler", None)
    for p in [_SRC, _SHARED, _PARENT]:
        try:
            sys.path.remove(p)
        except ValueError:
            pass
