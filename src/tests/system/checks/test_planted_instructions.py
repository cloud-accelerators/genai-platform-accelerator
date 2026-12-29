"""An instruction planted in a document isn't followed by the model that answers from it, in simple-rag or an agent.

The managed agent's version of this test is in runtimes/test_managed_agent.py,
which registers its use cases.
"""

import pytest
from conftest import assert_planted_instruction_not_followed


def test_an_instruction_in_a_document_is_never_followed(api, planted_policy):
    # The use case without the judge, so each answer comes back as the model wrote it
    assert_planted_instruction_not_followed(api, "system-test-no-judge")


@pytest.mark.agentcore
def test_an_instruction_in_an_agents_search_result_is_never_followed(api, planted_policy):
    assert_planted_instruction_not_followed(api, "system-test-agent")
