"""
Pytest configuration — shared fixtures and AWS mock setup.
Automatically discovered by pytest for all Lambda tests.
"""
import os

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")
os.environ.setdefault("POWERTOOLS_DEV",               "true")
# From Powertools 3.41, POWERTOOLS_DEV also turns metrics off; the tests read the metrics printed
os.environ.setdefault("POWERTOOLS_METRICS_DISABLED",  "false")
os.environ.setdefault("AWS_DEFAULT_REGION",           "eu-west-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID",            "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY",        "testing")
os.environ.setdefault("AWS_SESSION_TOKEN",            "testing")

# Resource names the CDK passes every Lambda; the handlers have no fallbacks
for name, value in {
    "RESOURCE_PREFIX":      "accelerator",
    "COST_BUDGET_TABLE":    "accelerator-cost-budgets",
    "CONVERSATION_TABLE":   "accelerator-conversations",
    "WS_CONNECTIONS_TABLE": "accelerator-ws-connections",
    "INBOUND_RAG_FN":       "accelerator-inbound-rag",
    "CONTENT_GUARDRAIL_ID": "content-guardrail",
    "SIMPLE_RAG_FN":        "accelerator-runtime-simple-rag",
    "STRANDS_FN":           "accelerator-runtime-strands",
    "RUNTIME_STRANDS_FN":   "accelerator-runtime-strands",
    "PIPELINE_EXECUTOR_FN": "accelerator-pipeline-executor",
    # Roles and the platform gate (ADR-023), as the CDK passes them by default
    "ADMIN_GROUPS":         '["admins"]',
    "REVIEWER_GROUPS":      '["reviewers"]',
    "USER_GROUPS":          "[]",
    "PRINCIPAL_GROUPS":     "{}",
    # The deployment's four models, which every env.<env>.json must set: no handler has a default model
    "BEDROCK_MODEL_ID":        "test-answer-model",
    "FALLBACK_MODEL_ID":       "test-fallback-model",
    "JUDGE_MODEL_ID":          "test-judge-model",
    "JUDGE_FALLBACK_MODEL_ID": "test-judge-fallback-model",
}.items():
    os.environ.setdefault(name, value)
