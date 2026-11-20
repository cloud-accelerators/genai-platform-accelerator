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
