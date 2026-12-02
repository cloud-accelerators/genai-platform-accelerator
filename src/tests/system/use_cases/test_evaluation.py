"""The nightly evaluation asks a use case its golden questions and publishes the scores its alarms watch.

Runs the evaluation Lambda for hr-assistant, as each night's run for a use case
does, and once as the schedule does, which starts a run per use case with a
dataset. If hr-assistant has no golden dataset yet, the test uploads the
repository's sample (src/eval/hr-assistant/golden-dataset.jsonl) to
eval/hr-assistant/golden-dataset.jsonl and keeps it, as
docs/runbooks/ragas-evaluation.md describes; a dataset that's already there is
left alone. A run of the sample makes about 40 model and embedding calls, a few cents, outside
the test user's token budget; the nightly run test starts one more in the
background, plus one for any other use case with a dataset.
"""

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from botocore.config import Config
from botocore.exceptions import ClientError

pytestmark = pytest.mark.example_use_cases

NAMESPACE = "GenAIAccelerator/Evaluation"
METRICS = ["Faithfulness", "AnswerRelevancy", "ContextPrecision", "ContextRecall", "FailedQuestionRatio"]
SAMPLE_DATASET = Path(__file__).resolve().parents[3] / "eval" / "hr-assistant" / "golden-dataset.jsonl"
DATASET_KEY = "eval/hr-assistant/golden-dataset.jsonl"


def _invoke(lam, function: str, payload: dict) -> dict:
    response = lam.invoke(FunctionName=function, Payload=json.dumps(payload))
    result = json.loads(response["Payload"].read())
    if "FunctionError" in response:
        pytest.fail(f"the evaluation failed: {result.get('errorMessage', result)}")
    return result


@pytest.fixture(scope="module")
def evaluator(deployment, request) -> dict:
    """The evaluation Lambda, its settings and a client, with hr-assistant's golden dataset in place.

    Uploads the sample documents itself: the example_use_cases marker only does
    that before each test, after module fixtures such as evaluation have already
    run, so on a fresh deployment the evaluation would find no documents to retrieve.
    """
    if deployment.stacks.get("UseCases") in (None, "ROLLBACK_COMPLETE", "DELETE_COMPLETE"):
        pytest.skip("the UseCases stack isn't deployed")
    request.getfixturevalue("example_documents")
    function = f"{deployment.names.prefix}-model-eval"
    lam = deployment.session.client("lambda", config=Config(read_timeout=900, retries={"max_attempts": 0}))
    settings = lam.get_function_configuration(FunctionName=function)["Environment"]["Variables"]
    if settings.get("EVALUATION_MODE") != "ragas":
        pytest.skip(f"evaluationMode is {settings.get('EVALUATION_MODE')}, which publishes no RAGAS scores")

    s3 = deployment.session.client("s3")
    bucket = deployment.outputs["KnowledgeBucketName"]
    try:
        s3.head_object(Bucket=bucket, Key=DATASET_KEY)
    except ClientError:
        s3.upload_file(str(SAMPLE_DATASET), bucket, DATASET_KEY)
    return {"function": function, "lambda": lam, "settings": settings}


@pytest.fixture(scope="module")
def evaluation(evaluator) -> dict:
    """Evaluate hr-assistant once and return the result, with the time it started."""
    started = datetime.now(UTC)
    result = _invoke(evaluator["lambda"], evaluator["function"], {"useCaseId": "hr-assistant"})
    return {"result": result, "started": started, "environment": evaluator["settings"]["ENVIRONMENT"]}


def test_the_use_case_answers_every_question(evaluation):
    result = evaluation["result"]
    assert result.get("status") == "completed", result
    assert result["questionsFailed"] == 0, f"the use case didn't answer some questions: {result}"


def test_every_metric_is_scored(evaluation):
    # The sample's questions are all answered by the example HR policy, so
    # retrieval should find it: a 0 means it didn't, unscored means the judge failed
    result = evaluation["result"]
    scores = result.get("ragasScores", {})
    assert not result.get("unscored"), f"the judge couldn't score: {result['unscored']}"
    assert set(scores) == {"faithfulness", "answer_relevancy", "context_precision", "context_recall"}, scores
    assert all(score > 0 for score in scores.values()), f"a metric scored 0: {scores}"


def test_the_run_is_compared_with_the_last_run_of_the_dataset(evaluation):
    """Every run after the first of a dataset has the fall of each score since the one before."""
    result = evaluation["result"]
    assert result["failedQuestionRatio"] == 0, result
    assert result.get("datasetHash"), result
    drops = result.get("scoreDrops")
    if drops is None:
        # The dataset's first run here, or it changed since the last one
        assert result.get("comparedWith") is None, result
        return
    assert result["comparedWith"], result
    assert set(drops) <= set(result["ragasScores"]), result
    assert all(0 <= drop <= 1 for drop in drops.values()), drops


def test_the_nightly_run_starts_a_run_for_the_use_case(evaluator):
    result = _invoke(evaluator["lambda"], evaluator["function"], {})
    assert result.get("status") == "started", result
    assert "hr-assistant" in result["useCases"], result
    # Use cases it could evaluate but that have no dataset are reported, not silently left out
    assert isinstance(result.get("withoutDataset"), list), result
    assert "hr-assistant" not in result["withoutDataset"], result


def test_scores_reach_the_metrics_the_alarms_watch(deployment, evaluation):
    """The alarms watch each metric with only the Environment dimension.

    ScoreDrop isn't checked: it's published only when there's an earlier run to compare with.
    """
    cloudwatch = deployment.session.client("cloudwatch")
    dimensions = [{"Name": "Environment", "Value": evaluation["environment"]}]
    queries = [{"Id": f"m{i}", "ReturnData": True, "MetricStat": {
        "Metric": {"Namespace": NAMESPACE, "MetricName": name, "Dimensions": dimensions},
        "Period": 60, "Stat": "Minimum"}} for i, name in enumerate(METRICS)]
    missing = METRICS
    deadline = time.monotonic() + 180   # new datapoints can take a minute or two to show
    while missing and time.monotonic() < deadline:
        time.sleep(15)
        results = cloudwatch.get_metric_data(
            MetricDataQueries=queries, StartTime=evaluation["started"] - timedelta(minutes=1),
            EndTime=datetime.now(UTC) + timedelta(minutes=1))["MetricDataResults"]
        missing = [METRICS[int(r["Id"][1:])] for r in results if not r["Values"]]
    assert not missing, f"no datapoint since the run for: {missing}"
