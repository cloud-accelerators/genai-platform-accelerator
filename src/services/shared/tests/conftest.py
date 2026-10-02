import os
import sys

import pytest

_SRC = os.path.normpath(os.path.join(os.path.dirname(__file__), "../src"))


@pytest.fixture(autouse=True)
def _isolate_shared():
    sys.path.insert(0, _SRC)
    yield
    try:
        sys.path.remove(_SRC)
    except ValueError:
        pass
