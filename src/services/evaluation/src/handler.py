"""
Evaluation Lambda — scores each use case's answers against its own golden dataset, nightly.

Two kinds of run, chosen by the event:

  nightly  — no useCaseId (the schedule). Finds every active simple-rag use case
             with a dataset at eval/{useCaseId}/golden-dataset.jsonl in the
             knowledge bucket and starts one run of this function for each,
             asynchronously, so each use case has the full 15 minutes and Lambda
             queues the runs when concurrency is short.

  one use case — {"useCaseId": "..."}. Asks the use case each dataset question
             through the simple-rag runtime, invoked directly with the same
             settings the router would give it (its retrieval, prompt, guardrail
             and models), so it spends no token budget, uses no cache and opens no
             reviews. Then scores what was retrieved and answered.

What a run does is set by the EVALUATION_MODE environment variable:

  ragas    — the platform's RAGAS-style metrics (faithfulness, answer relevancy,
             context precision, context recall), computed with the judge model
             (ADR-005). Published to CloudWatch per use case and for the whole
             environment, which the alarms watch, and emailed when below threshold
             or fallen since the last run.
  disabled — skips evaluation; the alarms see no data and stay OK.

Golden dataset format (JSONL), one file per use case:
  {"question": "...", "ground_truth": "...", "contexts": ["..."]}
  ground_truth is needed for context precision and context recall, which leave
  out rows without one; contexts is an optional reference for the person
  writing the dataset and isn't scored.

Besides the thresholds, a run compares its scores with the use case's last run
of the same dataset, and publishes the biggest fall (ScoreDrop) and the share
of questions that got no answer (FailedQuestionRatio), which alarm too.
"""

import hashlib
import json
import math
import os
import re
import sys
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import boto3
from boto3.dynamodb.conditions import Attr
from botocore.exceptions import ClientError

if TYPE_CHECKING:
    # Type stubs only, installed from requirements-dev.txt, not in the Lambda
    from mypy_boto3_cloudwatch.type_defs import DimensionTypeDef, MetricDatumTypeDef

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import (
    EVALUATED_RUNTIMES,
    GOLDEN_DATASET_MAX_QUESTIONS,
    DataTags,
    answer_settings,
    choose_models,
    evaluation_result_key,
    from_dynamodb,
    get_dynamodb_resource,
    get_embedding,
    get_lambda_client,
    get_runtime_lambda_client,
    get_s3_client,
    get_sns_client,
    golden_dataset_key,
    invoke_model,
    invoke_runtime_lambda,
    judge_models,
    logger,
    metrics,
    parse_model_json,
    resolve_models,
    tracer,
)

EVALUATION_MODE = os.environ.get("EVALUATION_MODE", "ragas")

# Alert if a metric is below these: the deployment's evaluationThresholds,
# the same values its CloudWatch alarms use
THRESHOLDS: dict[str, float] = json.loads(os.environ["EVAL_THRESHOLDS"])

# Alert when a score falls this much (0-1) since the last run of the same
# dataset, or when this share of the questions gets no answer; the same values
# the ScoreDrop and FailedQuestionRatio alarms use
SCORE_DROP_LIMIT = float(os.environ["EVAL_SCORE_DROP_LIMIT"])
FAILED_QUESTION_LIMIT = float(os.environ["EVAL_FAILED_QUESTION_LIMIT"])

# Metrics that compare with the row's ground_truth, so rows without one aren't scored on them
GROUND_TRUTH_METRICS = ("context_precision", "context_recall")

METRICS_NAMESPACE = "GenAIAccelerator/Evaluation"

# Where each use case's golden dataset lives in the knowledge bucket
DATASET_PREFIX = "eval/"
_DATASET_KEY = re.compile(r"^eval/([^/]+)/golden-dataset\.jsonl$")

# A run asks this many questions at once, and at most GOLDEN_DATASET_MAX_QUESTIONS
# in all, so a use case's run fits in the Lambda's 15 minutes (each question
# takes about 20-30 s: the answer, then five or six judge calls)
PARALLEL_QUESTIONS = 4
MAX_QUESTIONS = GOLDEN_DATASET_MAX_QUESTIONS

# The longest passage the judge sees, in characters (about 2,000 tokens), so an
# unusually large chunk can't crowd out the rest of the prompt. Well above a
# default chunk (512 words, about 3,500 characters): the use case's model sees
# whole chunks, so a judge that saw less would mark correct answers unsupported
MAX_PASSAGE_CHARS = 8000

_lambda_client = get_lambda_client()
_runtime_client = get_runtime_lambda_client()

# Asks the judge model a prompt with a token limit and returns its reply
Judge = Callable[[str, int], str]


def dataset_key(use_case_id: str) -> str:
    """The S3 key of a use case's golden dataset."""
    return golden_dataset_key(use_case_id)


def _passages(contexts: list[str]) -> str:
    cut = [len(text) for text in contexts if len(text) > MAX_PASSAGE_CHARS]
    if cut:
        logger.warning("eval_passages_shortened", extra=dict(lengths=cut, limit=MAX_PASSAGE_CHARS))
    return "\n\n".join(f"[{i}] {text[:MAX_PASSAGE_CHARS]}" for i, text in enumerate(contexts, 1))


def _numbered(items: list[str]) -> str:
    return "\n".join(f"{i}. {item}" for i, item in enumerate(items, 1))


def _verdicts(reply: str, expected: int) -> list[int] | None:
    """A JSON list of 1/0 verdicts, one per item, or None if the reply isn't one."""
    data = parse_model_json(reply)
    if not isinstance(data, list) or len(data) != expected:
        return None
    return [1 if v in (1, True, "1", "yes") else 0 for v in data]


# ── RAGAS-style metrics ───────────────────────────────────────────────────────
# Each returns a score from 0 to 1, or None when it can't be scored: the judge
# failed or gave an unreadable reply, or there was nothing to score. Questions,
# answers and passages go in DataTags, so text in them can't pass as part of
# the prompt (the same protection as the llm-judge Lambda's). None is
# left out of the average rather than counted as 0, so a judge outage doesn't
# look like bad answers. Missing retrieval does score 0: that's a real failure.

def score_faithfulness(judge: Judge, question: str, answer: str, contexts: list[str]) -> float | None:
    """The fraction of the answer's statements the retrieved passages support.

    As RAGAS does: the answer is split into standalone statements, then each is
    checked against the passages. An answer that makes no claims, such as "the
    documents don't cover this", has nothing to check and isn't scored.
    """
    tags = DataTags()
    try:
        statements = parse_model_json(judge(f"""Split the answer below into short, standalone factual statements, each understandable without the others.
Leave out sentences that make no factual claim, such as saying the information isn't available, greetings and source citations.
{tags.rule}

{tags.wrap("question", question)}

{tags.wrap("answer", answer)}

Respond with ONLY a JSON array of strings (an empty array if there are none).""", 1024))
        if not isinstance(statements, list):
            raise ValueError("statements reply isn't a list")
        statements = [s for s in statements if isinstance(s, str) and s.strip()]
        if not statements:
            return None
        if not contexts:
            return 0.0
        verdicts = _verdicts(judge(f"""For each numbered statement, decide whether it can be directly inferred from the passages.
{tags.rule}

{tags.wrap("passages", _passages(contexts))}

{tags.wrap("statements", _numbered(statements))}

Respond with ONLY a JSON array with one entry per statement, in order: 1 if the passages support it, 0 if not.""", 256), len(statements))
        if verdicts is None:
            raise ValueError("verdicts reply doesn't match the statements")
        return round(sum(verdicts) / len(statements), 3)
    except Exception:
        logger.warning("faithfulness_unscored", exc_info=True)
        return None


def score_answer_relevancy(judge: Judge, question: str, answer: str) -> float | None:
    """How well the answer addresses the question.

    As RAGAS does: the judge writes three questions the answer could be
    replying to, and the score is their mean cosine similarity to the real
    question. An evasive answer ("I don't know") scores 0, so a use case that
    stops finding its documents shows up here too.
    """
    tags = DataTags()
    try:
        data = parse_model_json(judge(f"""Here is an answer. Write 3 questions it could be replying to, and say whether the answer is noncommittal: evasive, vague, or saying it doesn't know or can't find the information.
{tags.rule}

{tags.wrap("answer", answer)}

Respond with ONLY a JSON object: {{"questions": ["...", "...", "..."], "noncommittal": true or false}}""", 256))
        if not isinstance(data, dict):
            raise ValueError("relevancy reply isn't an object")
        if data.get("noncommittal") is True:
            return 0.0
        generated = [q for q in data.get("questions") or [] if isinstance(q, str) and q.strip()][:3]
        if not generated:
            raise ValueError("no questions generated")
        q_emb = get_embedding(question)
        scores = []
        for gen_q in generated:
            gen_emb = get_embedding(gen_q)
            dot = sum(a * b for a, b in zip(q_emb, gen_emb, strict=True))
            mag = math.sqrt(sum(x * x for x in q_emb)) * math.sqrt(sum(x * x for x in gen_emb))
            if mag:
                scores.append(dot / mag)
        return round(sum(scores) / len(scores), 3) if scores else None
    except Exception:
        logger.warning("answer_relevancy_unscored", exc_info=True)
        return None


def score_context_precision(judge: Judge, question: str, contexts: list[str], reference: str) -> float | None:
    """Whether the useful passages were retrieved, and ranked first.

    As RAGAS does: each passage is judged useful or not for reaching the
    reference answer, and the score is the mean precision at each useful
    passage's rank, so a useful passage ranked first counts for more than one
    ranked last. Needs the row's ground truth as the reference: the use case's
    own answer would only show whether the passages support it, which
    faithfulness already scores. Nothing retrieved, or nothing useful, scores 0.
    """
    if not reference:
        return None
    if not contexts:
        return 0.0
    tags = DataTags()
    try:
        verdicts = _verdicts(judge(f"""For each numbered passage, decide whether it was useful in arriving at the reference answer to the question.
{tags.rule}

{tags.wrap("question", question)}

{tags.wrap("reference-answer", reference)}

{tags.wrap("passages", _passages(contexts))}

Respond with ONLY a JSON array with one entry per passage, in order: 1 if useful, 0 if not.""", 128), len(contexts))
        if verdicts is None:
            raise ValueError("verdicts reply doesn't match the passages")
        useful = sum(verdicts)
        if not useful:
            return 0.0
        hits, total = 0, 0.0
        for rank, verdict in enumerate(verdicts, 1):
            if verdict:
                hits += 1
                total += hits / rank
        return round(total / useful, 3)
    except Exception:
        logger.warning("context_precision_unscored", exc_info=True)
        return None


def score_context_recall(judge: Judge, ground_truth: str, contexts: list[str]) -> float | None:
    """The fraction of the correct answer's statements the retrieved passages support.

    As RAGAS does: the ground truth is split into statements and each is
    attributed to the passages or not. Needs a ground truth; nothing retrieved scores 0.
    """
    if not ground_truth:
        return None
    if not contexts:
        return 0.0
    tags = DataTags()
    try:
        data = parse_model_json(judge(f"""Split the reference answer into short, standalone statements. For each, decide whether the passages support it.
{tags.rule}

{tags.wrap("passages", _passages(contexts))}

{tags.wrap("reference-answer", ground_truth)}

Respond with ONLY a JSON array: [{{"statement": "...", "supported": 1 or 0}}, ...]""", 1024))
        if not isinstance(data, list) or not data:
            raise ValueError("recall reply isn't a non-empty list")
        supported = sum(1 for item in data if isinstance(item, dict) and item.get("supported") in (1, True, "1"))
        return round(supported / len(data), 3)
    except Exception:
        logger.warning("context_recall_unscored", exc_info=True)
        return None


# ── One use case ──────────────────────────────────────────────────────────────

def read_flags() -> dict:
    """The current AppConfig flags, through the circuit breaker; {} if they can't be read."""
    try:
        response = _lambda_client.invoke(FunctionName=os.environ["CIRCUIT_BREAKER_FN"],
                                         InvocationType="RequestResponse", Payload=b"{}")
        return json.loads(response["Payload"].read()) or {}
    except Exception:
        logger.warning("evaluation_without_flags", exc_info=True)
        return {}


def _get_use_case(use_case_id: str) -> dict | None:
    table = get_dynamodb_resource().Table(os.environ["USE_CASE_REGISTRY_TABLE"])
    item = table.get_item(Key={"useCaseId": use_case_id}).get("Item")
    return from_dynamodb(item) if item else None


def load_dataset(bucket: str, use_case_id: str) -> list[dict] | None:
    """The use case's dataset rows that have a question, at most MAX_QUESTIONS; None if it has no dataset."""
    try:
        body = get_s3_client().get_object(Bucket=bucket, Key=dataset_key(use_case_id))["Body"].read()
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return None
        raise
    rows, unusable = [], 0
    for line in body.decode().splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            unusable += 1
            continue
        if isinstance(row, dict) and isinstance(row.get("question"), str) and row["question"].strip():
            rows.append(row)
        else:
            unusable += 1
    if unusable:
        logger.warning("dataset_rows_skipped", extra=dict(rows=unusable))
    if len(rows) > MAX_QUESTIONS:
        logger.warning("dataset_truncated", extra=dict(rows=len(rows), used=MAX_QUESTIONS))
        rows = rows[:MAX_QUESTIONS]
    return rows


def ask_use_case(use_case: dict, question: str, models: tuple[str, str]) -> dict:
    """The simple-rag runtime's answer, with the settings the router would give it."""
    return invoke_runtime_lambda(_runtime_client, os.environ["RUNTIME_SIMPLE_RAG_FN"], {
        "requestId":           f"eval-{uuid.uuid4()}",
        "query":               question,
        "userId":              "evaluation",
        "useCaseId":           use_case["useCaseId"],
        "useCaseConfig":       use_case,
        "activeModel":         models[0],
        "fallbackModel":       models[1],
        # The deployment's guardrail under another name: as GUARDRAIL_ID,
        # invoke_model would apply it to the judge's own calls too
        **answer_settings(use_case, os.environ.get("USE_CASE_GUARDRAIL_ID", "")),
        "conversationHistory": [],
        "enableStreaming":     False,
    })


def evaluate_question(use_case: dict, row: dict, models: tuple[str, str], judge: Judge) -> dict:
    """Ask one question and score the answer; {"failed": True} if the use case didn't answer."""
    question = row["question"]
    ground_truth = row.get("ground_truth") or ""
    result = ask_use_case(use_case, question, models)
    if result.get("error") or not result.get("answer"):
        logger.warning("evaluation_question_failed", extra=dict(error=result.get("error")))
        return {"failed": True}
    answer = result["answer"]
    contexts = [c.get("text", "") for c in result.get("chunks") or [] if isinstance(c, dict)]
    scores = {
        "faithfulness":      score_faithfulness(judge, question, answer, contexts),
        "answer_relevancy":  score_answer_relevancy(judge, question, answer),
        "context_precision": score_context_precision(judge, question, contexts, ground_truth),
        "context_recall":    score_context_recall(judge, ground_truth, contexts),
    }
    # Each question's scores, so a drop can be traced to the questions behind it.
    # The question comes from the dataset; the answer isn't logged
    logger.info("eval_question_scored", extra=dict(
        question=question[:200], scores=scores, passages=len(contexts)))
    return {
        "failed": False,
        "guardrailIntervened": bool(result.get("guardrailIntervened")),
        "scores": scores,
    }


@tracer.capture_method
def run_evaluation(use_case: dict, dataset: list[dict], models: tuple[str, str], judge: Judge) -> dict:
    """Ask every question, a few at a time, and average each metric over the questions it could score."""
    with ThreadPoolExecutor(max_workers=PARALLEL_QUESTIONS) as pool:
        outcomes = list(pool.map(lambda row: evaluate_question(use_case, row, models, judge), dataset))
    # A question can fail when the account's Lambda concurrency is briefly used
    # up, such as when several use cases are evaluated at once: each gets one
    # more try, one at a time, so a passing throttle isn't counted as a failure
    retry = [i for i, outcome in enumerate(outcomes) if outcome["failed"]]
    if retry:
        logger.info("evaluation_questions_retried", extra=dict(questions=len(retry)))
        for i in retry:
            outcomes[i] = evaluate_question(use_case, dataset[i], models, judge)
    answered = [o for o in outcomes if not o["failed"]]
    scores, scored = {}, {}
    for metric in THRESHOLDS:
        values = [o["scores"][metric] for o in answered if o["scores"].get(metric) is not None]
        scored[metric] = len(values)
        if values:
            scores[metric] = round(sum(values) / len(values), 3)
    return {
        "scores":    scores,
        "scored":    scored,
        "questions": len(dataset),
        "answered":  len(answered),
        "failed":    len(outcomes) - len(answered),
        "guardrailIntervened": sum(1 for o in answered if o["guardrailIntervened"]),
    }


def make_judge(flags: dict) -> tuple[Judge, tuple[str, str]]:
    """The judge for this run, with its models chosen as the judge Lambda chooses them."""
    model, fallback = choose_models(*judge_models(flags))

    def judge(prompt: str, max_tokens: int) -> str:
        return invoke_model(model_id=model, messages=[{"role": "user", "content": prompt}],
                            max_tokens=max_tokens, temperature=0.0, fallback_model_id=fallback)["content"]
    return judge, (model, fallback)


def metric_name(score: str) -> str:
    """A score's CloudWatch metric name: faithfulness → Faithfulness, answer_relevancy → AnswerRelevancy."""
    return score.replace("_", " ").title().replace(" ", "")


def publish_metrics(use_case_id: str, values: dict[str, float], timestamp: str) -> None:
    """Each value per use case, for trends, and for the whole environment, which the alarms watch.

    The alarms can't list use cases registered at runtime, so they watch the
    environment series: scores with Minimum, so the lowest use case that night
    counts, and ScoreDrop and FailedQuestionRatio with Maximum, so the worst does.
    """
    cw = boto3.client("cloudwatch")
    environment: DimensionTypeDef = {"Name": "Environment", "Value": os.environ.get("ENVIRONMENT", "dev")}
    for name, value in values.items():
        datum: MetricDatumTypeDef = {
            "MetricName": name,
            "Value":      value,
            "Unit":       "None",
            "Timestamp":  timestamp,
        }
        cw.put_metric_data(Namespace=METRICS_NAMESPACE, MetricData=[
            {**datum, "Dimensions": [{"Name": "UseCaseId", "Value": use_case_id}, environment]},
            {**datum, "Dimensions": [environment]},
        ])


def dataset_hash(dataset: list[dict]) -> str:
    """A short hash of the questions a run asked, so a run is compared only with one of the same dataset."""
    return hashlib.sha256(json.dumps(dataset, sort_keys=True).encode()).hexdigest()[:16]


def read_last_result(use_case_id: str) -> dict | None:
    """The use case's last saved result; None if there isn't one or it can't be read."""
    try:
        body = get_s3_client().get_object(Bucket=os.environ["KNOWLEDGE_BUCKET"],
                                          Key=evaluation_result_key(use_case_id))["Body"].read()
        last = json.loads(body)
        return last if isinstance(last, dict) else None
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") not in ("NoSuchKey", "404"):
            logger.warning("evaluation_last_result_unread", exc_info=True)
        return None
    except Exception:
        logger.warning("evaluation_last_result_unread", exc_info=True)
        return None


def last_completed(last: dict | None) -> dict | None:
    """The scores, dataset hash and time of the last completed run.

    A failed run has no scores, so its saved result passes on the completed run
    before it, and a drop is still caught across a failed night.
    """
    if not last:
        return None
    if last.get("status") == "completed" and last.get("ragasScores"):
        return {"ragasScores": last["ragasScores"], "datasetHash": last.get("datasetHash"),
                "evaluatedAt": last.get("evaluatedAt")}
    baseline = last.get("lastCompleted")
    return baseline if isinstance(baseline, dict) else None


def score_drops(scores: dict[str, float], baseline: dict | None, digest: str) -> dict[str, float] | None:
    """How far each score fell since the baseline run, 0 for one that didn't.

    None when there's nothing to compare with: no earlier completed run, or it
    asked a different dataset, whose scores aren't comparable.
    """
    if not baseline or baseline.get("datasetHash") != digest:
        return None
    before = baseline.get("ragasScores") or {}
    drops = {metric: round(max(before[metric] - value, 0.0), 3) for metric, value in scores.items()
             if isinstance(before.get(metric), (int, float))}
    return drops or None


def evaluate_use_case(use_case_id: str) -> dict:
    """Run the evaluation for one use case and return what it found."""
    bucket = os.environ["KNOWLEDGE_BUCKET"]
    use_case = _get_use_case(use_case_id)
    if not use_case:
        return {"status": "skipped", "useCaseId": use_case_id, "reason": "use case not registered"}
    if not use_case.get("active", False):
        return {"status": "skipped", "useCaseId": use_case_id, "reason": "use case is deregistered"}
    runtime = use_case.get("runtime", "simple-rag")
    if runtime not in EVALUATED_RUNTIMES:
        return {"status": "skipped", "useCaseId": use_case_id,
                "reason": f"{runtime} use cases aren't evaluated yet; only {', '.join(EVALUATED_RUNTIMES)}"}
    dataset = load_dataset(bucket, use_case_id)
    if dataset is None:
        logger.warning("golden_dataset_not_found", extra=dict(key=dataset_key(use_case_id)))
        return {"status": "skipped", "useCaseId": use_case_id,
                "reason": f"no golden dataset at {dataset_key(use_case_id)}"}
    if not dataset:
        return {"status": "skipped", "useCaseId": use_case_id, "reason": "the golden dataset has no questions"}

    flags = read_flags()
    if flags.get("enableAI") is False:
        return {"status": "skipped", "useCaseId": use_case_id, "reason": "enableAI is off"}
    models = resolve_models(use_case, flags)
    result: dict = {"status": "completed", "useCaseId": use_case_id, "evalMode": EVALUATION_MODE,
                    "datasetSize": len(dataset), "model": models[0]}
    logger.info("evaluation_use_case_start", extra=dict(questions=len(dataset), model=models[0]))

    digest = dataset_hash(dataset)
    baseline = last_completed(read_last_result(use_case_id))
    judge, judge_pair = make_judge(flags)
    run = run_evaluation(use_case, dataset, models, judge)
    now = datetime.now(UTC).isoformat()
    logger.info("ragas_evaluation_complete", extra=dict(run=run, judge=judge_pair[0]))
    problem = None
    if not run["answered"]:
        problem = f"{use_case_id} answered none of its {run['questions']} golden questions"
    elif not run["scores"]:
        problem = f"no metric could be scored for {use_case_id}: every judge call failed"
    if problem:
        # Nothing to score: an error, so the evaluation errors alarm fires
        save_result(use_case_id, {**result, "status": "failed", "error": problem, "evaluatedAt": now,
                                  "questionsFailed": run["failed"], "datasetHash": digest,
                                  "lastCompleted": baseline})
        raise RuntimeError(problem)
    # Context precision and recall need a ground_truth: a dataset with none
    # can't be scored on them, which isn't a failure
    with_ground_truth = any(isinstance(row.get("ground_truth"), str) and row["ground_truth"].strip()
                            for row in dataset)
    needs_ground_truth = [] if with_ground_truth else [m for m in GROUND_TRUTH_METRICS if m in THRESHOLDS]
    unscored = [m for m in THRESHOLDS if m not in run["scores"] and m not in needs_ground_truth]
    if unscored:
        logger.error("evaluation_metrics_unscored", extra=dict(metrics=unscored))
    if needs_ground_truth:
        logger.info("evaluation_metrics_need_ground_truth", extra=dict(metrics=needs_ground_truth))

    drops = score_drops(run["scores"], baseline, digest)
    dropped = {k: v for k, v in (drops or {}).items() if v >= SCORE_DROP_LIMIT}
    failed_ratio = round(run["failed"] / run["questions"], 3)
    published = {metric_name(k): v for k, v in run["scores"].items()}
    published["FailedQuestionRatio"] = failed_ratio
    if drops:
        published["ScoreDrop"] = max(drops.values())
    publish_metrics(use_case_id, published, now)
    for name, value in run["scores"].items():
        metrics.add_metric(f"Eval_{name}", MetricUnit.Count, int(value * 100))

    below = {k: v for k, v in run["scores"].items() if v < THRESHOLDS.get(k, 0.0)}
    alert_topic = os.environ.get("ALERT_TOPIC_ARN", "")
    if (below or dropped or run["failed"] or unscored) and alert_topic:
        get_sns_client().publish(
            TopicArn=alert_topic,
            Subject=f"Accelerator evaluation alert — {use_case_id}"[:100],
            Message=json.dumps({
                "useCaseId":       use_case_id,
                "evaluatedAt":     now,
                "scores":          run["scores"],
                "belowThreshold":  below,
                "thresholds":      THRESHOLDS,
                "droppedSinceLastRun": dropped,
                "lastRunAt":       baseline.get("evaluatedAt") if drops and baseline else None,
                "scoreDropLimit":  SCORE_DROP_LIMIT,
                "questions":       run["questions"],
                "questionsFailed": run["failed"],
                "failedQuestionRatio": failed_ratio,
                "unscored":        unscored,
            }, indent=2),
        )
        logger.warning("ragas_alert_sent", extra=dict(
            failed_metrics=list(below), dropped=dropped, questions_failed=run["failed"], unscored=unscored))

    result.update({
        "ragasScores":      run["scores"],
        "scoredQuestions":  run["scored"],
        "questionsFailed":  run["failed"],
        "failedQuestionRatio": failed_ratio,
        "guardrailIntervened": run["guardrailIntervened"],
        "unscored":         unscored,
        "needsGroundTruth": needs_ground_truth,
        "ragasAlerts":      list(below),
        "scoreDrops":       drops,
        "droppedSinceLastRun": list(dropped),
        "comparedWith":     baseline.get("evaluatedAt") if drops and baseline else None,
        "datasetHash":      digest,
        "ragasEvaluatedAt": now,
        "judgeModel":       judge_pair[0],
    })

    save_result(use_case_id, {**result, "evaluatedAt": now, "thresholds": THRESHOLDS})
    return result


def save_result(use_case_id: str, result: dict) -> None:
    """Keep the run's result beside the dataset, where the documents API shows administrators it.

    A failure to save it is logged, not raised: the scores are already in CloudWatch.
    """
    try:
        get_s3_client().put_object(Bucket=os.environ["KNOWLEDGE_BUCKET"], Key=evaluation_result_key(use_case_id),
                                   Body=json.dumps(result, default=str).encode(), ContentType="application/json")
    except Exception:
        logger.warning("evaluation_result_not_saved", exc_info=True)


# ── Nightly run ───────────────────────────────────────────────────────────────

def datasets_in_bucket(bucket: str) -> set[str]:
    """The IDs of the use cases with a golden dataset in the bucket."""
    found: set[str] = set()
    for page in get_s3_client().get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=DATASET_PREFIX):
        for obj in page.get("Contents", []):
            match = _DATASET_KEY.match(obj["Key"])
            if match:
                found.add(match.group(1))
    return found


def registered_use_cases() -> list[dict]:
    """Every registered use case's ID, runtime and whether it's active; not the deletion records."""
    table = get_dynamodb_resource().Table(os.environ["USE_CASE_REGISTRY_TABLE"])
    scan = {"ProjectionExpression": "useCaseId, runtime, #active",
            "ExpressionAttributeNames": {"#active": "active"},
            "FilterExpression": ~Attr("useCaseId").begins_with("deletion#")}
    items: list[dict] = []
    while True:
        page = table.scan(**scan)
        items.extend(page.get("Items", []))
        if "LastEvaluatedKey" not in page:
            return items
        scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def start_nightly_run(function_arn: str) -> dict:
    """Start one asynchronous run of this function per use case that can be evaluated.

    Also reports the active use cases it could evaluate but that have no golden
    dataset: without one a use case is silently unmonitored, and its scores are
    simply missing, which the score alarms treat as OK.
    """
    datasets = datasets_in_bucket(os.environ["KNOWLEDGE_BUCKET"])
    started, not_evaluated, without_dataset = [], [], []
    registered = set()
    for use_case in registered_use_cases():
        use_case_id = use_case["useCaseId"]
        registered.add(use_case_id)
        if not use_case.get("active", False):
            continue
        evaluable = use_case.get("runtime", "simple-rag") in EVALUATED_RUNTIMES
        if use_case_id not in datasets:
            if evaluable:
                without_dataset.append(use_case_id)
            continue
        if not evaluable:
            not_evaluated.append(use_case_id)
            continue
        _lambda_client.invoke(FunctionName=function_arn, InvocationType="Event",
                              Payload=json.dumps({"useCaseId": use_case_id}).encode())
        started.append(use_case_id)
    orphaned = sorted(datasets - registered)
    logger.info("evaluation_nightly_started", extra=dict(
        started=started, runtime_not_evaluated=not_evaluated, datasets_without_use_case=orphaned))
    if without_dataset:
        logger.warning("evaluation_use_cases_without_dataset", extra=dict(
            use_cases=sorted(without_dataset), expected_key=dataset_key("<useCaseId>")))
    # Both every night, 0 included, so the dashboard shows coverage over time
    metrics.add_metric("EvaluationRunsStarted", MetricUnit.Count, len(started))
    metrics.add_metric("UseCasesWithoutGoldenDataset", MetricUnit.Count, len(without_dataset))
    return {"status": "started", "useCases": started, "notEvaluated": not_evaluated,
            "withoutDataset": sorted(without_dataset), "datasetsWithoutUseCase": orphaned}


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    use_case_id = event.get("useCaseId") if isinstance(event, dict) else None
    logger.append_keys(use_case_id=use_case_id or "nightly", eval_mode=EVALUATION_MODE)

    if EVALUATION_MODE == "disabled":
        logger.info("evaluation_disabled")
        return {"status": "skipped", "reason": "evaluationMode=disabled"}
    if not use_case_id:
        return start_nightly_run(context.invoked_function_arn)
    result = evaluate_use_case(use_case_id)
    if result["status"] == "skipped":
        logger.info("evaluation_skipped", extra=dict(reason=result["reason"]))
    return result
