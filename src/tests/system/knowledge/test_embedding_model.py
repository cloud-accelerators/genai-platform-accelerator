"""Each indexed chunk records the embedding model that made it, so two models' vectors are never compared.

Reads the system-test index in S3 Vectors directly; skipped on other backends.
"""

import pytest


@pytest.fixture(scope="module")
def vectors(deployment, test_documents):
    if deployment.config.get("vectorStoreBackend", "s3vectors") != "s3vectors":
        pytest.skip("the system-test index is only read directly in S3 Vectors")
    client = deployment.session.client("s3vectors")
    bucket = deployment.names.vector_bucket
    listed = client.list_vectors(vectorBucketName=bucket, indexName="system-test",
                                 returnMetadata=True, maxResults=500)
    return listed["vectors"]


def test_chunks_record_the_deployments_embedding_model(deployment, vectors):
    assert vectors, "the system-test index has no chunks"
    models = {v.get("metadata", {}).get("embeddingModel") for v in vectors}
    assert models == {deployment.config["embeddingModelId"]}, models
