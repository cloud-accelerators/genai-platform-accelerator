"""Unit tests for get_embedding: each supported embedding model's request and response format."""

import io
import json
import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")


def _embed(monkeypatch, model: str, response: dict, text: str = "hello", purpose: str | None = None):
    from utils import get_embedding
    monkeypatch.setenv("EMBEDDING_MODEL_ID", model)
    client = MagicMock()
    client.invoke_model.return_value = {"body": io.BytesIO(json.dumps(response).encode())}
    with patch("utils.get_bedrock_client", return_value=client):
        vector = get_embedding(text) if purpose is None else get_embedding(text, purpose)
    return vector, json.loads(client.invoke_model.call_args.kwargs["body"]), client


@pytest.mark.parametrize("model", ["amazon.titan-embed-text-v2:0", "amazon.titan-embed-text-v1"])
def test_titan_takes_input_text_and_returns_embedding(monkeypatch, model):
    vector, body, client = _embed(monkeypatch, model, {"embedding": [0.1, 0.2]}, "x" * 9000)
    assert vector == [0.1, 0.2]
    assert body == {"inputText": "x" * 8000}
    assert client.invoke_model.call_args.kwargs["modelId"] == model


@pytest.mark.parametrize("model", ["cohere.embed-english-v3", "cohere.embed-multilingual-v3"])
def test_cohere_takes_texts_and_returns_embeddings(monkeypatch, model):
    vector, body, _ = _embed(monkeypatch, model, {"embeddings": [[0.3, 0.4]]}, "y" * 3000)
    assert vector == [0.3, 0.4]
    assert body == {"texts": ["y" * 2048], "truncate": "END", "input_type": "search_query"}


def test_cohere_embeds_documents_and_queries_differently(monkeypatch):
    from utils import DOCUMENT, QUERY
    _, document, _ = _embed(monkeypatch, "cohere.embed-english-v3", {"embeddings": [[0.1]]}, purpose=DOCUMENT)
    _, query, _ = _embed(monkeypatch, "cohere.embed-english-v3", {"embeddings": [[0.1]]}, purpose=QUERY)
    assert (document["input_type"], query["input_type"]) == ("search_document", "search_query")


def test_an_inference_profile_is_recognised_by_its_model(monkeypatch):
    _, body, _ = _embed(monkeypatch, "eu.cohere.embed-english-v3", {"embeddings": [[0.1]]})
    assert "texts" in body


@pytest.mark.parametrize("model", ["cohere.embed-v4:0", "amazon.nova-pro-v1:0"])
def test_an_unsupported_model_is_refused_with_its_name(monkeypatch, model):
    with pytest.raises(ValueError, match=model):
        _embed(monkeypatch, model, {})
