#!/usr/bin/env python3
r"""
Seed knowledge base script — ingests local documents into an OpenSearch Serverless index.

Usage:
  python scripts/seed_knowledge_base.py \\
    --source-dir ./docs/knowledge \\
    --endpoint <opensearch-collection-endpoint> \\
    --index hr-assistant

--region defaults to the Region from your AWS setup.

--index is the use case's knowledgeIndexName (its useCaseId unless it set one);
it defaults to the shared accelerator-knowledge index.

Supports: .pdf, .txt, .md, .docx
"""

import argparse
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import Request, urlopen

import boto3
from accelerator_config import aws_setup_region
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

# Add shared utils to path, for the index mapping the ingestion Lambda also uses
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../services/shared/src"))
os.environ.setdefault("POWERTOOLS_SERVICE_NAME", "seed-knowledge-base")
from utils import DEFAULT_KNOWLEDGE_INDEX, opensearch_index_body  # noqa: E402

CHUNK_SIZE = 500        # words per chunk
CHUNK_OVERLAP = 50      # words overlap between chunks
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL_ID", "amazon.titan-embed-text-v2:0")


def chunk_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    words = text.split()
    chunks = []
    i = 0
    while i < len(words):
        chunk = " ".join(words[i:i + chunk_size])
        chunks.append(chunk)
        i += chunk_size - overlap
    return chunks


def get_embedding(text: str, region: str) -> list[float]:
    client = boto3.client("bedrock-runtime", region_name=region)
    response = client.invoke_model(
        modelId=EMBEDDING_MODEL,
        body=json.dumps({"inputText": text}),
        contentType="application/json",
        accept="application/json",
    )
    body = json.loads(response["body"].read())
    return body["embedding"]


def _credentials():
    """The caller's AWS credentials, to sign OpenSearch Serverless requests with."""
    found = boto3.Session().get_credentials()
    if found is None:
        sys.exit("No AWS credentials found: sign in first (aws sso login, or aws login)")
    return found.get_frozen_credentials()


def opensearch_index(endpoint: str, region: str, index: str, doc_id: str, document: dict) -> dict:
    credentials = _credentials()
    url = f"https://{endpoint}/{index}/_doc/{doc_id}"
    payload = json.dumps(document).encode()

    aws_request = AWSRequest(method="PUT", url=url, data=payload,
                             headers={"Content-Type": "application/json"})
    SigV4Auth(credentials, "aoss", region).add_auth(aws_request)

    req = Request(url, data=payload, headers=dict(aws_request.headers), method="PUT")
    with urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def ensure_index(endpoint: str, region: str, index: str) -> None:
    """Create the vector index if it doesn't exist."""
    credentials = _credentials()
    url = f"https://{endpoint}/{index}"

    aws_request = AWSRequest(method="HEAD", url=url, headers={})
    SigV4Auth(credentials, "aoss", region).add_auth(aws_request)
    req = Request(url, headers=dict(aws_request.headers), method="HEAD")

    try:
        urlopen(req, timeout=5)
        print(f"Index {index} already exists")
        return
    except Exception:
        pass

    # Create the index with the kNN mapping, sized to the embedding model's output
    index_body = opensearch_index_body(len(get_embedding("dimension probe", region)))

    payload = json.dumps(index_body).encode()
    aws_request = AWSRequest(method="PUT", url=url, data=payload,
                             headers={"Content-Type": "application/json"})
    SigV4Auth(credentials, "aoss", region).add_auth(aws_request)
    req = Request(url, data=payload, headers=dict(aws_request.headers), method="PUT")

    with urlopen(req, timeout=10) as resp:
        result = json.loads(resp.read())
        print(f"Created index {index}: {result}")


def ingest_file(filepath: Path, endpoint: str, region: str, index: str) -> int:
    print(f"Ingesting: {filepath}")

    if filepath.suffix == ".txt" or filepath.suffix == ".md":
        text = filepath.read_text(encoding="utf-8")
    else:
        print(f"  Skipping unsupported format: {filepath.suffix}")
        return 0

    chunks = chunk_text(text)
    print(f"  {len(chunks)} chunks")

    indexed = 0
    for i, chunk in enumerate(chunks):
        if len(chunk.strip()) < 50:
            continue

        embedding = get_embedding(chunk, region)

        doc_id = hashlib.sha256(f"{filepath.name}:{i}".encode()).hexdigest()[:16]
        document = {
            "text": chunk,
            "embedding": embedding,
            "source": str(filepath),
            "title": filepath.stem,
            "page": i + 1,
            "ingestedAt": datetime.now(UTC).isoformat(),
            "isCorrected": False,
        }

        opensearch_index(endpoint, region, index, doc_id, document)
        indexed += 1
        if indexed % 10 == 0:
            print(f"  {indexed}/{len(chunks)} chunks indexed...")

    return indexed


def main():
    parser = argparse.ArgumentParser(description="Seed the GenAI Platform Accelerator knowledge base")
    parser.add_argument("--source-dir", required=True, help="Directory containing documents to ingest")
    parser.add_argument("--endpoint", required=True, help="OpenSearch collection endpoint (without https://)")
    parser.add_argument("--region", help="the collection's Region (default: the Region from your AWS setup)")
    parser.add_argument("--index", default=DEFAULT_KNOWLEDGE_INDEX,
                        help="The use case's knowledgeIndexName (default: the shared index)")
    args = parser.parse_args()
    region = args.region or aws_setup_region()
    if not region:
        sys.exit("No Region set: pass --region, set AWS_REGION, or set one for your profile with aws configure")

    source_dir = Path(args.source_dir)
    if not source_dir.exists():
        print(f"Error: source directory {source_dir} does not exist")
        sys.exit(1)

    ensure_index(args.endpoint, region, args.index)

    total = 0
    for filepath in source_dir.rglob("*"):
        if filepath.is_file() and filepath.suffix in (".txt", ".md", ".pdf", ".docx"):
            total += ingest_file(filepath, args.endpoint, region, args.index)

    print(f"\nDone. Total chunks indexed: {total}")


if __name__ == "__main__":
    main()
