"""
Evaluation Lambda — scores answer quality against a golden dataset.

Runs nightly against a golden dataset. Supports two strategies, selected by
the EVALUATION_MODE environment variable:

  ragas    — custom RAGAS-style metrics inline (faithfulness, answer relevancy,
             context precision, context recall). Runs synchronously inside Lambda.
             Best for: per-use-case RAG quality trending, custom thresholds, no
             additional AWS service setup.

  bedrock  — submits an async Amazon Bedrock Model Evaluation job (Builtin metrics:
             Correctness, Completeness, Helpfulness, NotHarmful, NotRefused).
             Runs asynchronously — the job completes in minutes and writes results
             to S3. Best for: managed evaluation, model comparisons, compliance.

  both     — runs RAGAS inline then submits a Bedrock evaluation job.

  disabled — skips evaluation entirely. Alarms remain but will not fire
             (TreatMissingData = NOT_BREACHING).

Golden dataset format (JSONL in S3):
  {"question": "...", "ground_truth": "...", "contexts": ["...", "..."]}
  (contexts are optional for Bedrock mode; required for RAGAS context metrics)

RAGAS metrics published as CloudWatch custom metrics per use case, and
for the whole environment, which the alarms watch.
SNS alert sent if any RAGAS metric drops below threshold.
Bedrock evaluation results are written to s3://{bucket}/bedrock-eval-results/.
"""

import json
import os
import re
import sys
from datetime import UTC, datetime

import boto3
from botocore.exceptions import ClientError

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import (
    get_embedding,
    get_s3_client,
    get_sns_client,
    invoke_model,
    logger,
    metrics,
    parse_model_json,
    tracer,
)

EVALUATION_MODE = os.environ.get("EVALUATION_MODE", "ragas")

# RAGAS thresholds — alert if metric drops below these
THRESHOLDS = {
    "faithfulness":      0.75,
    "answer_relevancy":  0.70,
    "context_precision": 0.65,
    "context_recall":    0.65,
}

JUDGE_MODEL = os.environ.get("JUDGE_MODEL_ID", "eu.anthropic.claude-haiku-4-5-20251001-v1:0")

# Bedrock Model Evaluation built-in metrics for Question & Answer task type
BEDROCK_EVAL_METRICS = [
    "Builtin.Correctness",
    "Builtin.Completeness",
    "Builtin.Helpfulness",
    "Builtin.NotHarmful",
    "Builtin.NotRefused",
]


# ── RAGAS-style metric implementations ───────────────────────────────────────

def score_faithfulness(question: str, answer: str, contexts: list[str]) -> float:
    """
    Score faithfulness: the fraction of the answer's claims the context supports.

    Asks the judge model, claim by claim, whether each one is grounded in the context.
    """
    context_text = "\n\n".join(contexts)
    prompt = f"""Given the following context and answer, identify each factual claim
in the answer. For each claim, determine if it is directly supported by the context.

Context:
{context_text}

Answer:
{answer}

Respond with ONLY a JSON object:
{{"total_claims": <int>, "supported_claims": <int>, "unsupported": ["<claim>"]}}"""

    try:
        result = invoke_model(
            model_id=JUDGE_MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=512,
            temperature=0.0,
        )
        data = parse_model_json(result["content"])
        total     = max(data.get("total_claims", 1), 1)
        supported = data.get("supported_claims", 0)
        return round(supported / total, 3)
    except Exception:
        logger.exception("faithfulness_score_error")
        return 0.0


def score_answer_relevancy(question: str, answer: str) -> float:
    """
    Score answer relevancy: how well the answer addresses the question.

    Generates N questions from the answer and measures their cosine similarity
    to the original question. High similarity = high relevancy.
    """
    import math

    prompt = f"""Given the following answer, generate 3 questions that this answer
could be responding to. Return ONLY a JSON array of question strings.

Answer: {answer}"""

    try:
        result = invoke_model(
            model_id=JUDGE_MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=256,
            temperature=0.0,
        )
        generated = parse_model_json(result["content"])
        if not generated:
            return 0.0

        q_emb  = get_embedding(question)
        scores = []
        for gen_q in generated[:3]:
            gen_emb = get_embedding(gen_q)
            dot     = sum(a * b for a, b in zip(q_emb, gen_emb, strict=True))
            mag_a   = math.sqrt(sum(x**2 for x in q_emb))
            mag_b   = math.sqrt(sum(x**2 for x in gen_emb))
            if mag_a and mag_b:
                scores.append(dot / (mag_a * mag_b))
        return round(sum(scores) / len(scores), 3) if scores else 0.0
    except Exception:
        logger.exception("answer_relevancy_score_error")
        return 0.0


def score_context_precision(question: str, answer: str,
                             contexts: list[str], ground_truth: str) -> float:
    """
    Score context precision: the fraction of retrieved chunks relevant to the question.

    Penalises noisy retrieval.
    """
    if not contexts:
        return 0.0

    relevant = 0
    for ctx in contexts:
        prompt = f"""Is the following context chunk useful for answering the question?

Question: {question}
Context chunk: {ctx[:500]}

Answer with ONLY 'yes' or 'no'."""
        try:
            result = invoke_model(
                model_id=JUDGE_MODEL,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=10,
                temperature=0.0,
            )
            if "yes" in result["content"].lower():
                relevant += 1
        except Exception:
            pass

    return round(relevant / len(contexts), 3)


def score_context_recall(question: str, ground_truth: str,
                          contexts: list[str]) -> float:
    """
    Score context recall: how much of the ground truth the retrieved context supports.

    Penalises missing context.
    """
    context_text = "\n\n".join(contexts)
    prompt = f"""Given the following context and ground truth answer, determine what
fraction of the ground truth answer's key claims are supported by the context.

Context:
{context_text}

Ground truth answer:
{ground_truth}

Respond with ONLY a JSON object:
{{"total_claims": <int>, "claims_in_context": <int>}}"""

    try:
        result = invoke_model(
            model_id=JUDGE_MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=256,
            temperature=0.0,
        )
        data  = parse_model_json(result["content"])
        total = max(data.get("total_claims", 1), 1)
        found = data.get("claims_in_context", 0)
        return round(found / total, 3)
    except Exception:
        logger.exception("context_recall_score_error")
        return 0.0


# ── Evaluation runner ─────────────────────────────────────────────────────────

@tracer.capture_method
def run_evaluation(dataset: list[dict], use_case_id: str) -> dict:
    """Run all metrics on the dataset and return aggregate scores."""
    scores: dict[str, list[float]] = {k: [] for k in THRESHOLDS}

    for i, item in enumerate(dataset):
        question     = item["question"]
        ground_truth = item.get("ground_truth", "")
        contexts     = item.get("contexts", [])
        answer       = item.get("answer", "")  # pre-generated or generate on the fly

        if not answer:
            # Generate answer from contexts (simulate what the system would produce)
            ctx_text = "\n\n".join(contexts)
            try:
                result = invoke_model(
                    model_id=os.environ.get("BEDROCK_MODEL_ID", JUDGE_MODEL),
                    messages=[{"role": "user",
                               "content": f"Context:\n{ctx_text}\n\nQuestion: {question}"}],
                    system_prompt="Answer based only on the provided context.",
                    max_tokens=512,
                )
                answer = result["content"]
            except Exception:
                logger.exception("eval_generation_error", extra=dict(item_idx=i))
                continue

        scores["faithfulness"].append(
            score_faithfulness(question, answer, contexts))
        scores["answer_relevancy"].append(
            score_answer_relevancy(question, answer))
        scores["context_precision"].append(
            score_context_precision(question, answer, contexts, ground_truth))
        scores["context_recall"].append(
            score_context_recall(question, ground_truth, contexts))

        logger.info("eval_item_complete",
                    extra=dict(item=i+1, total=len(dataset)))

    # Aggregate
    aggregated = {
        metric: round(sum(vals) / len(vals), 3) if vals else 0.0
        for metric, vals in scores.items()
    }
    return aggregated


# ── Bedrock Model Evaluation (managed async) ──────────────────────────────────

@tracer.capture_method
def _bedrock_eval_names(use_case_id: str, timestamp: str) -> tuple[str, str]:
    """The evaluation job and dataset names, within Bedrock's 63-character limits.

    Both start with RESOURCE_PREFIX, like every other resource the deployment
    names. The job name allows only lowercase letters, numbers and hyphens.
    """
    prefix = os.environ["RESOURCE_PREFIX"]
    safe_id = re.sub(r"[^a-z0-9-]+", "-", use_case_id.lower()).strip("-") or "use-case"
    head, tail = f"{prefix}-eval-", f"-{timestamp}"
    job_name = head + safe_id[:63 - len(head) - len(tail)].rstrip("-") + tail
    dataset_name = f"{prefix}-{use_case_id}"[:63]
    return job_name, dataset_name


def submit_bedrock_evaluation(dataset: list[dict], use_case_id: str, bucket: str) -> str:
    """Transform the golden dataset to Bedrock QA format and submit an evaluation job.

    Bedrock format: {"prompt": "...", "referenceResponse": "..."}
    Our format:     {"question": "...", "ground_truth": "...", "contexts": [...]}

    The job runs asynchronously; results are written to s3://{bucket}/bedrock-eval-results/.
    Returns the job ARN for tracking.
    """
    role_arn = os.environ.get("EVALUATION_ROLE_ARN", "")
    if not role_arn:
        logger.warning("bedrock_eval_no_role_arn_configured")
        return ""

    bedrock_client = boto3.client("bedrock")
    s3 = get_s3_client()
    now = datetime.now(UTC)

    # Transform dataset — Bedrock QA evaluation only needs prompt + referenceResponse
    bedrock_items = [
        {"prompt": item["question"], "referenceResponse": item.get("ground_truth", "")}
        for item in dataset
        if item.get("question") and item.get("ground_truth")
    ]
    if not bedrock_items:
        logger.warning("bedrock_eval_no_valid_items",
                       extra=dict(total_items=len(dataset)))
        return ""

    timestamp = now.strftime("%Y%m%d%H%M")
    input_key  = f"bedrock-eval-input/{use_case_id}/{timestamp}/dataset.jsonl"
    output_prefix = f"bedrock-eval-results/{use_case_id}/{timestamp}/"

    s3.put_object(
        Bucket=bucket,
        Key=input_key,
        Body="\n".join(json.dumps(item) for item in bedrock_items).encode(),
        ContentType="application/jsonlines",
    )
    logger.info("bedrock_eval_dataset_uploaded",
                extra=dict(key=input_key, items=len(bedrock_items)))

    job_name, dataset_name = _bedrock_eval_names(use_case_id, timestamp)
    response = bedrock_client.create_evaluation_job(
        jobName=job_name,
        jobDescription=f"Automated evaluation for use case: {use_case_id}",
        roleArn=role_arn,
        evaluationConfig={
            "automated": {
                "datasetMetricConfigs": [
                    {
                        "taskType": "QuestionAndAnswer",
                        "dataset": {
                            "name": dataset_name,
                            "datasetLocation": {
                                "s3Uri": f"s3://{bucket}/{input_key}",
                            },
                        },
                        "metricNames": BEDROCK_EVAL_METRICS,
                    }
                ]
            }
        },
        inferenceConfig={
            "models": [
                {
                    "bedrockModel": {
                        "modelIdentifier": os.environ.get(
                            "BEDROCK_MODEL_ID",
                            "eu.anthropic.claude-sonnet-4-6",
                        ),
                        "inferenceParams": json.dumps({
                            "maxTokens": 512,
                            "temperature": 0.0,
                        }),
                    }
                }
            ]
        },
        outputDataConfig={
            "s3Uri": f"s3://{bucket}/{output_prefix}",
        },
    )

    job_arn = response["jobArn"]
    logger.info("bedrock_eval_job_submitted",
                extra=dict(job_name=job_name, job_arn=job_arn,
                           output_prefix=output_prefix))
    metrics.add_metric("BedrockEvalJobsSubmitted", MetricUnit.Count, 1)
    return job_arn


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    s3            = get_s3_client()
    bucket        = os.environ["KNOWLEDGE_BUCKET"]
    dataset_key   = os.environ.get("EVAL_DATASET_S3_KEY", "eval/golden-dataset.jsonl")
    alert_topic   = os.environ.get("ALERT_TOPIC_ARN", "")
    use_case_id   = event.get("useCaseId", "default")
    eval_mode     = EVALUATION_MODE

    logger.info("evaluation_start",
                extra=dict(dataset_key=dataset_key, use_case_id=use_case_id,
                           eval_mode=eval_mode))

    if eval_mode == "disabled":
        logger.info("evaluation_disabled")
        return {"status": "skipped", "reason": "evaluationMode=disabled"}

    # Load golden dataset
    try:
        obj     = s3.get_object(Bucket=bucket, Key=dataset_key)
        dataset = [json.loads(line) for line in
                   obj["Body"].read().decode().strip().splitlines()
                   if line.strip()]
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "NoSuchKey":
            logger.warning("golden_dataset_not_found", extra=dict(key=dataset_key))
            return {"status": "skipped", "reason": "golden dataset not found"}
        raise

    logger.info("dataset_loaded", extra=dict(items=len(dataset)))

    result: dict = {
        "useCaseId":  use_case_id,
        "evalMode":   eval_mode,
        "datasetSize": len(dataset),
    }

    # ── RAGAS path ────────────────────────────────────────────────────────────
    if eval_mode in ("ragas", "both"):
        scores = run_evaluation(dataset, use_case_id)
        now    = datetime.now(UTC).isoformat()
        logger.info("ragas_evaluation_complete", extra=dict(scores=scores))

        cw = boto3.client("cloudwatch")
        environment = {"Name": "Environment", "Value": os.environ.get("ENVIRONMENT", "dev")}
        for metric_name, value in scores.items():
            datum = {
                "MetricName": metric_name.replace("_", " ").title().replace(" ", ""),
                "Value":      value,
                "Unit":       "None",
                "Timestamp":  now,
            }
            # Per use case for trends, and for the whole environment, which
            # the alarms watch: they can't list use cases registered at runtime
            cw.put_metric_data(
                Namespace="GenAIAccelerator/Evaluation",
                MetricData=[
                    {**datum, "Dimensions": [{"Name": "UseCaseId", "Value": use_case_id},
                                             environment]},
                    {**datum, "Dimensions": [environment]},
                ],
            )
            metrics.add_metric(f"Eval_{metric_name}", MetricUnit.Count,
                               int(value * 100))

        failed = {k: v for k, v in scores.items()
                  if v < THRESHOLDS.get(k, 0.0)}
        if failed and alert_topic:
            sns = get_sns_client()
            sns.publish(
                TopicArn=alert_topic,
                Subject=f"Accelerator RAGAS evaluation alert — {use_case_id}",
                Message=json.dumps({
                    "useCaseId":      use_case_id,
                    "evaluatedAt":    now,
                    "scores":         scores,
                    "belowThreshold": failed,
                    "thresholds":     THRESHOLDS,
                }, indent=2),
            )
            logger.warning("ragas_alert_sent",
                           extra=dict(failed_metrics=list(failed.keys())))

        result["ragasScores"]    = scores
        result["ragasAlerts"]    = list(failed.keys())
        result["ragasEvaluatedAt"] = now

    # ── Bedrock Model Evaluation path (async) ─────────────────────────────────
    if eval_mode in ("bedrock", "both"):
        try:
            job_arn = submit_bedrock_evaluation(dataset, use_case_id, bucket)
            result["bedrockEvalJobArn"] = job_arn
        except Exception:
            logger.exception("bedrock_eval_submission_failed")
            result["bedrockEvalJobArn"] = None

    return result
