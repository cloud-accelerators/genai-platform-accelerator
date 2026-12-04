"""Network: a Lambda runtime called after its connection sat idle, with serviceNetwork "vpc" (docs/configuration.md#service-network).

The agent dispatcher keeps its connection to Lambda between invocations, and
calls to runtimes are never retried. In the VPC a connection left idle for over
about six minutes was dropped on the way, so the next pipeline or Strands Lambda
run failed at once. It happened when agent questions on AgentCore, which don't
use that connection, kept the dispatcher's environment warm meanwhile. Without
them Lambda starts a new environment, with a new connection, and all is well.

So the test asks the pipeline, keeps the dispatcher busy with a short question to
the Strands agent on AgentCore about once a minute for seven minutes, then asks
the pipeline again. It takes about eight minutes, so it runs only with "vpc".
"""

import time

import pytest

PIPELINE = "system-test-pipeline"
AGENTCORE_AGENT = "system-test-agent"
QUESTION = "How much is the home office allowance?"
IDLE_SECS = 420
KEEP_WARM_EVERY_SECS = 50


def test_a_pipeline_run_after_its_connection_sat_idle_completes(deployment, api, test_use_cases, test_documents):
    if deployment.config.get("serviceNetwork", "public") != "vpc":
        pytest.skip('only with serviceNetwork "vpc"; it takes about eight minutes')
    first = api.ask(PIPELINE, QUESTION)
    assert first["status"] == "COMPLETED", first

    idle_until = time.monotonic() + IDLE_SECS
    while time.monotonic() < idle_until:
        time.sleep(KEEP_WARM_EVERY_SECS)
        api.ask(AGENTCORE_AGENT, "Reply with just the word OK.")

    second = api.ask(PIPELINE, QUESTION)
    assert second["status"] == "COMPLETED", second
