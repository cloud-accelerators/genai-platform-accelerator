"""Unit tests for ingestion Lambda — chunking strategies and object keys."""

import pytest


def test_chunk_fixed_single_chunk():
    from handler import chunk_fixed
    text   = " ".join(["word"] * 100)
    chunks = chunk_fixed(text, size=200, overlap=10)
    assert len(chunks) == 1
    assert "word" in chunks[0]

def test_chunk_fixed_multiple_chunks():
    from handler import chunk_fixed
    text   = " ".join(["word"] * 600)
    chunks = chunk_fixed(text, size=200, overlap=50)
    assert len(chunks) > 1

def test_chunk_fixed_overlap():
    from handler import chunk_fixed
    words  = [str(i) for i in range(100)]
    text   = " ".join(words)
    chunks = chunk_fixed(text, size=60, overlap=10)
    last_word_of_first = chunks[0].split()[-1]
    assert last_word_of_first in chunks[1]

def test_chunk_fixed_filters_short():
    from handler import chunk_fixed
    text   = "a b c"
    chunks = chunk_fixed(text, size=500, overlap=10)
    assert len(chunks) == 0

def test_chunk_semantic_preserves_sentences():
    from handler import chunk_semantic
    text = (
        "The quick brown fox jumps over the lazy dog. "
        "Pack my box with five dozen liquor jugs. "
        "How vexingly quick daft zebras jump."
    )
    chunks = chunk_semantic(text, max_chunk_words=100)
    full = " ".join(chunks)
    assert "quick brown fox" in full
    assert "daft zebras" in full

def test_chunk_semantic_respects_size():
    from handler import chunk_semantic
    text   = " ".join(["word"] * 1000)
    chunks = chunk_semantic(text, max_chunk_words=100)
    for chunk in chunks:
        assert len(chunk.split()) <= 110

def test_chunk_hierarchical_produces_parents_and_children():
    from handler import chunk_hierarchical
    text   = "## Section One\n\nThis is the first section.\n\n## Section Two\n\nThis is the second section."
    chunks = chunk_hierarchical(text)
    types  = {c["chunkType"] for c in chunks}
    assert "parent" in types

def test_chunk_hierarchical_children_reference_parent():
    from handler import chunk_hierarchical
    text   = "## Section\n\nSentence one. Sentence two. Sentence three. Sentence four. Sentence five."
    chunks = chunk_hierarchical(text)
    for c in chunks:
        assert "parentId" in c


@pytest.mark.parametrize("key, use_case_id, filename", [
    ("documents/hr/leave.pdf", "hr", "leave.pdf"),
    # IDs and folders named like the top folder decide who may read the file
    ("documents/hr-documents/leave.pdf", "hr-documents", "leave.pdf"),
    ("documents/legal-documents/2026/x.pdf", "legal-documents", "2026/x.pdf"),
    ("documents/hr/documents/leave.pdf", "hr", "documents/leave.pdf"),
    ("documents/leave.pdf", None, "leave.pdf"),
])
def test_the_use_case_is_the_folder_under_documents(key, use_case_id, filename):
    from handler import _parse_key
    assert _parse_key("bucket", key)[:2] == (use_case_id, filename)
