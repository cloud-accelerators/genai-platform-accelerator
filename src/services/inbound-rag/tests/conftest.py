import os
import sys

import pytest

# Read at import time with no fallback; empty turns reranking off, tests that rerank set the module's values
os.environ.setdefault("RERANK_MODEL_ID", "")
os.environ.setdefault("RERANK_REGION", "")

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
