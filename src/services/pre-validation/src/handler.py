"""Pre-Validation Lambda — cheap quality gates before any LLM tokens are spent.

Comprehend checks the language and PII. The Rekognition image check is built but
unused: requests can't carry an image yet.
"""

import base64
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))
import boto3
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import find_pii, logger, metrics, tracer

rekognition = boto3.client("rekognition")
comprehend  = boto3.client("comprehend")

# Comprehend's names, which aren't always Bedrock Guardrails' (a card number
# there is CREDIT_DEBIT_CARD_NUMBER). A wrong name never matches, with no error
HIGH_RISK_PII = {"CREDIT_DEBIT_NUMBER", "SSN", "PASSPORT_NUMBER"}


def _checks_high_risk_pii() -> bool:
    """Whether to check for HIGH_RISK_PII: only "false" turns it off, so a missing or odd value doesn't."""
    return os.environ.get("ENABLE_HIGH_RISK_PII_CHECK", "true").lower() != "false"


@tracer.capture_method
def validate_text(query: str) -> dict:
    if len(query.strip()) < 3:
        return {"valid": False, "reason": "too_short",   "message": "Query is too short."}
    if len(query) > 10_000:
        return {"valid": False, "reason": "too_long",    "message": "Query exceeds maximum length."}

    lang_resp  = comprehend.detect_dominant_language(Text=query[:300])
    languages  = lang_resp.get("Languages", [])
    supported  = {"en", "de", "fr", "es", "it", "nl", "pt"}

    if languages:
        top_lang   = languages[0]["LanguageCode"]
        confidence = languages[0]["Score"]
        if confidence > 0.8 and top_lang not in supported:
            logger.info("language_rejected", extra=dict(language=top_lang))
            return {"valid": False, "reason": "unsupported_language",
                    "message": "This service currently supports English and major European languages."}

    if not _checks_high_risk_pii():
        return {"valid": True}

    # The whole question: it's all stored and sent to the model
    high_risk = [e for e in find_pii(query) if e["Type"] in HIGH_RISK_PII and e["Score"] > 0.9]
    if high_risk:
        logger.warning("pii_detected", extra=dict(types=[e["Type"] for e in high_risk]))
        return {"valid": False, "reason": "pii_detected",
                "message": "Your query contains sensitive personal information. Please remove it and try again."}

    return {"valid": True}


@tracer.capture_method
def validate_image(image_bytes: bytes) -> dict:
    response         = rekognition.detect_moderation_labels(Image={"Bytes": image_bytes}, MinConfidence=75)
    blocked          = {"Explicit Nudity", "Violence", "Visually Disturbing"}
    flagged          = [lbl for lbl in response.get("ModerationLabels", [])
                        if lbl.get("ParentName", lbl["Name"]) in blocked]
    if flagged:
        logger.warning("image_moderated", extra=dict(labels=[lbl["Name"] for lbl in flagged]))
        return {"valid": False, "reason": "image_moderated",
                "message": "The image contains content that cannot be processed."}
    return {"valid": True}


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    logger.append_keys(request_id=event.get("requestId", ""), use_case_id=event.get("useCaseId", ""))
    logger.info("pre_validation_start")

    query      = event.get("query", "")
    image_b64  = event.get("imageBase64")

    result = validate_text(query)
    if not result["valid"]:
        metrics.add_metric("PreValidationRejected", MetricUnit.Count, 1)
        return result

    if image_b64:
        try:
            result = validate_image(base64.b64decode(image_b64))
            if not result["valid"]:
                metrics.add_metric("PreValidationRejected", MetricUnit.Count, 1)
                return result
        except Exception:
            logger.exception("image_decode_error")
            return {"valid": False, "reason": "image_decode_error",
                    "message": "Could not process the provided image."}

    metrics.add_metric("PreValidationPassed", MetricUnit.Count, 1)
    logger.info("pre_validation_passed")
    return {"valid": True}
