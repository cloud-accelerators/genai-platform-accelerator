"""Smoke: the pipeline runtime runs every step and returns the last step's answer."""


def test_pipeline_runs_every_step_and_completes(api, test_use_cases, test_documents):
    result = api.ask("system-test-pipeline", "How much is the home office allowance?")
    assert result["status"] == "COMPLETED", result
    assert "340" in result["answer"]
