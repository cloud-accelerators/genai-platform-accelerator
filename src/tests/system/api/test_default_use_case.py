"""The default use case: off, a question must name its use case (docs/configuration.md#roles-and-access).

With the production rules the default use case is off unless enableDefaultUseCase
turns it on, so a question that names no use case, or names `default`, gets a 400.
The test skips when the default use case is on: answering from the default index
would use tokens and needs documents there. Nothing is answered, so no tokens are used.
"""

import pytest
from accelerator_config import is_production


@pytest.mark.parametrize("path", ["/query", "/query?useCaseId=default"])
def test_a_question_that_names_no_use_case_gets_400_when_the_default_is_off(deployment, api, path):
    config = deployment.config
    if config.get("enableDefaultUseCase", not is_production(config)):
        pytest.skip("the default use case is on (enableDefaultUseCase, or deploymentType dev)")
    status, body = api.call("POST", path, {"query": "What is the leave policy?"})
    assert status == 400, body
    assert body.get("error") == "useCaseId is required", body
