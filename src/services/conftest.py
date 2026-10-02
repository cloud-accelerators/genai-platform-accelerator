"""
Pytest configuration — shared fixtures and AWS mock setup.
Automatically discovered by pytest for all Lambda tests.
"""
import os

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")
os.environ.setdefault("POWERTOOLS_DEV",               "true")
os.environ.setdefault("AWS_DEFAULT_REGION",           "eu-west-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID",            "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY",        "testing")
os.environ.setdefault("AWS_SESSION_TOKEN",            "testing")
