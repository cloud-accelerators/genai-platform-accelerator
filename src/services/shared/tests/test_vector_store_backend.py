"""Unit tests for choosing a vector store backend per use case."""

import os

import pytest

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")


def test_use_case_backend_wins(monkeypatch):
    from utils import vector_store_backend
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "s3vectors")
    assert vector_store_backend({"vectorStoreBackend": "bedrock-kb"}) == "bedrock-kb"


@pytest.mark.parametrize("use_case", [None, {}, {"vectorStoreBackend": None}])
def test_falls_back_to_the_deployment_backend(monkeypatch, use_case):
    from utils import vector_store_backend
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "opensearch")
    assert vector_store_backend(use_case) == "opensearch"


@pytest.mark.parametrize(("default", "bucket", "kb", "expected"), [
    ("s3vectors",  "accelerator-vectors-x", "",      {"s3vectors"}),
    ("s3vectors",  "accelerator-vectors-x", "KB123", {"s3vectors", "bedrock-kb"}),
    # bedrock-kb with the Knowledge Base Foundation created: the bucket exists too
    ("bedrock-kb", "accelerator-vectors-x", "KB123", {"s3vectors", "bedrock-kb"}),
    # bedrock-kb with an existing Knowledge Base: no bucket
    ("bedrock-kb", "",                      "KB123", {"bedrock-kb"}),
    ("opensearch", "",                      "",      {"opensearch"}),
])
def test_available_backends(monkeypatch, default, bucket, kb, expected):
    from utils import available_vector_store_backends
    monkeypatch.setenv("VECTOR_STORE_BACKEND", default)
    monkeypatch.setenv("S3_VECTOR_BUCKET_NAME", bucket)
    monkeypatch.setenv("BEDROCK_KB_ID", kb)
    assert available_vector_store_backends() == expected


def test_get_vector_store_refuses_bedrock_kb():
    from utils import get_vector_store
    with pytest.raises(ValueError):
        get_vector_store("bedrock-kb")


@pytest.mark.parametrize(("location", "source"), [
    # A Knowledge Base names a document by its URI; the other backends by its key
    ({"s3Location": {"uri": "s3://knowledge-bucket/documents/hr/leave.txt"}}, "documents/hr/leave.txt"),
    ({"webLocation": {"url": "https://example.com/leave"}}, "https://example.com/leave"),
    ({}, "bedrock-kb"),
])
def test_a_knowledge_base_result_is_named_by_its_key(location, source):
    from utils import kb_result_source
    assert kb_result_source({"location": location}) == source


@pytest.fixture
def data_source(monkeypatch):
    """kb_data_source_id with its parameter set, a fresh cache and SSM mocked."""
    from unittest.mock import MagicMock

    import utils
    monkeypatch.setenv("BEDROCK_KB_DATA_SOURCE_PARAMETER", "/accelerator-knowledge-base-data-source")
    monkeypatch.setattr(utils, "_kb_data_source_cache", {"at": 0.0, "value": ""})
    ssm = MagicMock()
    ssm.get_parameter.return_value = {"Parameter": {"Value": "DS1"}}
    monkeypatch.setattr(utils, "get_ssm_client", lambda: ssm)
    return utils, ssm


def test_the_data_source_is_read_from_its_parameter_once(data_source):
    utils, ssm = data_source
    assert utils.kb_data_source_id() == "DS1"
    assert utils.kb_data_source_id() == "DS1"
    ssm.get_parameter.assert_called_once_with(Name="/accelerator-knowledge-base-data-source")


def test_a_refresh_reads_a_replaced_data_source(data_source):
    utils, ssm = data_source
    utils.kb_data_source_id()
    ssm.get_parameter.return_value = {"Parameter": {"Value": "DS2"}}
    assert utils.kb_data_source_id(refresh=True) == "DS2"


def test_an_unreadable_parameter_keeps_the_last_value(data_source):
    utils, ssm = data_source
    utils.kb_data_source_id()
    ssm.get_parameter.side_effect = RuntimeError("throttled")
    assert utils.kb_data_source_id(refresh=True) == "DS1"


def test_no_parameter_means_no_data_source(data_source, monkeypatch):
    utils, ssm = data_source
    monkeypatch.delenv("BEDROCK_KB_DATA_SOURCE_PARAMETER")
    assert utils.kb_data_source_id() == ""
    ssm.get_parameter.assert_not_called()
