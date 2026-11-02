"""Unit tests for from_dynamodb in shared utils."""

import json
import os
from decimal import Decimal

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")


def test_numbers_become_int_or_float_and_item_serialises():
    from utils import from_dynamodb
    item = {
        "useCaseId": "hr",
        "judgeConfidenceThreshold": Decimal("4"),
        "temperature": Decimal("0.2"),
        "pipeline": [{"step": Decimal("1")}],
        "active": True,
    }
    converted = from_dynamodb(item)
    assert converted["judgeConfidenceThreshold"] == 4
    assert isinstance(converted["judgeConfidenceThreshold"], int)
    assert converted["temperature"] == 0.2
    assert converted["pipeline"][0]["step"] == 1
    json.dumps(converted)   # raises TypeError if any Decimal is left
