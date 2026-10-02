"""Unit tests for semantic cache Lambda."""

import math
from unittest.mock import MagicMock

import pytest


def _ctx():
    return MagicMock()

def test_cosine_similarity_identical_vectors():
    from handler import _cosine_similarity
    v = [0.1, 0.2, 0.3, 0.4]
    assert _cosine_similarity(v, v) == pytest.approx(1.0, abs=1e-6)

def test_cosine_similarity_orthogonal_vectors():
    from handler import _cosine_similarity
    a = [1.0, 0.0]
    b = [0.0, 1.0]
    assert _cosine_similarity(a, b) == pytest.approx(0.0, abs=1e-6)

def test_cosine_similarity_zero_vector():
    from handler import _cosine_similarity
    assert _cosine_similarity([0.0, 0.0], [1.0, 0.0]) == 0.0

def test_cosine_similarity_known_angle():
    from handler import _cosine_similarity
    a = [1.0, 0.0]
    b = [1.0, 1.0]
    assert _cosine_similarity(a, b) == pytest.approx(1 / math.sqrt(2), abs=1e-4)

def test_cache_key_deterministic():
    from handler import _cache_key
    assert _cache_key("Hello World", "ns") == _cache_key("Hello World", "ns")

def test_cache_key_case_insensitive():
    from handler import _cache_key
    assert _cache_key("HELLO", "ns") == _cache_key("hello", "ns")

def test_cache_key_namespace_isolated():
    from handler import _cache_key
    assert _cache_key("same query", "ns1") != _cache_key("same query", "ns2")

def test_cache_key_length():
    from handler import _cache_key
    assert len(_cache_key("any query", "ns")) == 32

def test_handler_unknown_action():
    import handler
    result = handler.handler({"action": "explode", "query": "test"}, _ctx())
    assert "error" in result
