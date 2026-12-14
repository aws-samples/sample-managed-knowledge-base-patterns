"""Layer 1 diagnostic: verify the ingested corpus, then call Managed KB Retrieve directly.

If this fails, the problem is the KB, data source, or ingestion, not Gateway or the agent.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

import boto3
from botocore.exceptions import ClientError
from pattern import (
    INGESTION_PATH,
    SMOKE_QUESTION_IDS,
    SMOKE_TEST_PATH,
    missing_facts,
    question_by_id,
    read_json,
    region,
    retrieval_result,
    stack_outputs,
    write_json,
)
from pattern import corpus as gc

NUMBER_OF_RESULTS = 5


def check_ingested_corpus(s3: Any, outputs: dict[str, str]) -> list[str]:
    """Compare build/ingestion.json and the bucket contents with the committed manifest."""
    errors: list[str] = []
    manifest_text = gc.MANIFEST_PATH.read_text(encoding="utf-8")
    manifest = gc.load_yaml(gc.MANIFEST_PATH)
    if not INGESTION_PATH.exists():
        return ["build/ingestion.json not found; run scripts/ingest.sh"]
    ingestion = read_json(INGESTION_PATH)
    if ingestion.get("status") != "COMPLETE":
        errors.append(f"last ingestion status is {ingestion.get('status')}")
    if ingestion.get("manifest_sha256") != gc.manifest_hash(manifest_text):
        errors.append("last ingestion used a different corpus manifest; rerun ingestion")
    if ingestion.get("knowledge_base_id") != outputs["KnowledgeBaseId"]:
        errors.append("last ingestion targeted a different knowledge base")

    bucket, prefix = outputs["CorpusBucketName"], outputs["CorpusPrefix"]
    for doc in manifest["documents"]:
        key = f"{prefix}{doc['name']}"
        try:
            head = s3.head_object(Bucket=bucket, Key=key)
        except ClientError:
            errors.append(f"s3://{bucket}/{key} is missing")
            continue
        if head.get("Metadata", {}).get("sha256") != doc["sha256"]:
            errors.append(f"s3://{bucket}/{key} does not match the manifest hash")
    return errors


def retrieve(runtime: Any, kb_id: str, text: str) -> list[dict[str, Any]]:
    response = runtime.retrieve(
        knowledgeBaseId=kb_id,
        retrievalQuery={"text": text},
        retrievalConfiguration={
            "managedSearchConfiguration": {"numberOfResults": NUMBER_OF_RESULTS}
        },
    )
    results: list[dict[str, Any]] = response.get("retrievalResults", [])
    return results


def result_sources(results: list[dict[str, Any]]) -> list[str]:
    sources: list[str] = []
    for result in results:
        uri = result.get("location", {}).get("s3Location", {}).get("uri") or result.get(
            "metadata", {}
        ).get("x-amz-bedrock-kb-source-uri")
        if isinstance(uri, str) and retrieval_result.source_name(uri) not in sources:
            sources.append(retrieval_result.source_name(uri))
    return sources


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--question", action="append", help="question id (repeatable)")
    args = parser.parse_args(argv)

    outputs = stack_outputs()
    session = boto3.Session(region_name=region(outputs))
    kb_id = outputs["KnowledgeBaseId"]

    failures = check_ingested_corpus(session.client("s3"), outputs)
    if failures:
        for failure in failures:
            print(f"FAIL corpus: {failure}", file=sys.stderr)
        return 1
    print("PASS corpus: ingested documents match the committed manifest")

    runtime = session.client("bedrock-agent-runtime")
    report: list[dict[str, Any]] = []
    for question_id in args.question or SMOKE_QUESTION_IDS:
        question = question_by_id(question_id)
        results = retrieve(runtime, kb_id, question.prompt)
        sources = result_sources(results)
        content = " ".join(r.get("content", {}).get("text", "") for r in results)
        found_expected = [s for s in question.expected_sources if s in sources]
        facts_missing = missing_facts(content, question.required_facts)
        ok = bool(results) and bool(found_expected)
        report.append(
            {
                "question_id": question.id,
                "passed": ok,
                "result_count": len(results),
                "sources": sources,
                "missing_facts_in_chunks": facts_missing,
            }
        )
        status = "PASS" if ok else "FAIL"
        print(f"{status} retrieve {question.id}: {len(results)} results, sources={sources}")
        if facts_missing:
            print(
                f"  note: chunks did not contain facts {facts_missing} (agentic retrieval "
                "may still find them)"
            )
        if not ok:
            failures.append(question.id)

    smoke = read_json(SMOKE_TEST_PATH) if SMOKE_TEST_PATH.exists() else {}
    smoke["direct_retrieve"] = {"knowledge_base_id": kb_id, "questions": report}
    write_json(SMOKE_TEST_PATH, smoke)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
