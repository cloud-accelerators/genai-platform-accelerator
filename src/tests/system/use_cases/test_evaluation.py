"""The nightly evaluation scores the golden dataset and publishes the scores its alarms watch.

Runs the evaluation Lambda once, as the nightly schedule does, labelled
hr-assistant. If the deployment has no golden dataset yet, the test uploads the
repository's sample (src/eval/golden-dataset.jsonl) and keeps it, as
docs/runbooks/ragas-evaluation.md describes; a dataset that's already there is
left alone. One run makes about 50 model calls, a few cents, outside the test
user's token budget.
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
METRICS = ["Faithfulness", "AnswerRelevancy", "ContextPrecision", "ContextRecall"]
SAMPLE_DATASET = Path(__file__).resolve().parents[3] / "eval" / "golden-dataset.jsonl"


@pytest.fixture(scope="module")
def evaluation(deployment) -> dict:
    """Run the evaluation once and return its result, with the time it started and its settings."""
    function = f"{deployment.names.prefix}-model-eval"
    lam = deployment.session.client("lambda", config=Config(read_timeout=900, retries={"max_attempts": 0}))
    settings = lam.get_function_configuration(FunctionName=function)["Environment"]["Variables"]
    if settings.get("EVALUATION_MODE") not in ("ragas", "both"):
        pytest.skip(f"evaluationMode is {settings.get('EVALUATION_MODE')}, which publishes no RAGAS scores")

    s3 = deployment.session.client("s3")
    bucket, key = deployment.outputs["KnowledgeBucketName"], settings["EVAL_DATASET_S3_KEY"]
    try:
        s3.head_object(Bucket=bucket, Key=key)
    except ClientError:
        s3.upload_file(str(SAMPLE_DATASET), bucket, key)

    started = datetime.now(UTC)
    response = lam.invoke(FunctionName=function, Payload=json.dumps({"useCaseId": "hr-assistant"}))
    result = json.loads(response["Payload"].read())
    if "FunctionError" in response:
        pytest.fail(f"the evaluation failed: {result.get('errorMessage', result)}")
    return {"result": result, "started": started, "environment": settings["ENVIRONMENT"]}


def test_every_metric_is_scored(evaluation):
    # A metric whose scoring fails, for example for a missing setting, scores 0
    scores = evaluation["result"].get("ragasScores", {})
    assert set(scores) == {"faithfulness", "answer_relevancy", "context_precision", "context_recall"}, scores
    assert all(score > 0 for score in scores.values()), f"a metric scored 0, so its scoring failed: {scores}"


def test_scores_reach_the_metrics_the_alarms_watch(deployment, evaluation):
    """The alarms watch each metric with only the Environment dimension."""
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
