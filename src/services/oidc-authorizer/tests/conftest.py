import os
import sys

import pytest

_SRC = os.path.normpath(os.path.join(os.path.dirname(__file__), "../src"))

_REQUIRED_ENV = {
    "OIDC_ISSUER_URL":             "https://cognito-idp.eu-west-1.amazonaws.com/eu-west-1_Test",
    "OIDC_AUDIENCE":               "test-client-id",
    "ANY_COGNITO_APP_CLIENT":       "false",
    "JWKS_CACHE_TTL_SECONDS":      "300",
    "OIDC_GROUPS_CLAIM":           "groups",
    "POWERTOOLS_SERVICE_NAME":     "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
}


@pytest.fixture(autouse=True)
def _isolate_handler():
    sys.modules.pop("handler", None)
    sys.path.insert(0, _SRC)
    for k, v in _REQUIRED_ENV.items():
        os.environ.setdefault(k, v)
        if not os.environ.get(k):
            os.environ[k] = v
    yield
    sys.modules.pop("handler", None)
    try:
        sys.path.remove(_SRC)
    except ValueError:
        pass
