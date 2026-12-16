"""Upload the corpus to the Pattern 1 bucket, ingest it into the Managed KB, and wait.

Writes build/ingestion.json and exits non-zero if ingestion fails or rejects a document.
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import UTC, datetime
from typing import Any

import boto3
from pattern import INGESTION_PATH, read_json, region, stack_outputs, write_json
from pattern import corpus as gc

POLL_SECONDS = 10
TIMEOUT_SECONDS = 30 * 60


def current_manifest() -> tuple[str, dict[str, Any]]:
    text = gc.MANIFEST_PATH.read_text(encoding="utf-8")
    return gc.manifest_hash(text), gc.load_yaml(gc.MANIFEST_PATH)


def already_ingested(manifest_sha256: str, knowledge_base_id: str) -> bool:
    if not INGESTION_PATH.exists():
        return False
    previous = read_json(INGESTION_PATH)
    return (
        previous.get("status") == "COMPLETE"
        and previous.get("manifest_sha256") == manifest_sha256
        and previous.get("knowledge_base_id") == knowledge_base_id
    )


def sync_corpus(s3: Any, bucket: str, prefix: str, manifest: dict[str, Any]) -> None:
    wanted = {f"{prefix}{doc['name']}": doc for doc in manifest["documents"]}
    for key, doc in wanted.items():
        body = (gc.DOCUMENTS_DIR / doc["name"]).read_bytes()
        s3.put_object(
            Bucket=bucket,
            Key=key,
            Body=body,
            ContentType="text/markdown; charset=utf-8",
            Metadata={"sha256": doc["sha256"], "corpus-version": str(manifest["corpus_version"])},
        )
        print(f"  uploaded s3://{bucket}/{key}")

    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            if obj["Key"] not in wanted:
                s3.delete_object(Bucket=bucket, Key=obj["Key"])
                print(f"  removed stale s3://{bucket}/{obj['Key']}")


def wait_for_data_source(agent: Any, kb_id: str, ds_id: str) -> None:
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while True:
        status = agent.get_data_source(knowledgeBaseId=kb_id, dataSourceId=ds_id)["dataSource"][
            "status"
        ]
        if status == "AVAILABLE":
            return
        if status in {"DELETE_UNSUCCESSFUL", "DELETING"} or time.monotonic() > deadline:
            raise SystemExit(f"ERROR: data source {ds_id} is {status}")
        print(f"  data source is {status}; waiting")
        time.sleep(POLL_SECONDS)


def run_ingestion(agent: Any, kb_id: str, ds_id: str) -> dict[str, Any]:
    job = agent.start_ingestion_job(
        knowledgeBaseId=kb_id,
        dataSourceId=ds_id,
        description="Northstar corpus sync (scripts/ingest.py)",
    )["ingestionJob"]
    job_id = job["ingestionJobId"]
    print(f"  started ingestion job {job_id}")
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while job["status"] not in {"COMPLETE", "FAILED", "STOPPED"}:
        if time.monotonic() > deadline:
            raise SystemExit(f"ERROR: ingestion job {job_id} did not finish within 30 minutes")
        time.sleep(POLL_SECONDS)
        job = agent.get_ingestion_job(
            knowledgeBaseId=kb_id, dataSourceId=ds_id, ingestionJobId=job_id
        )["ingestionJob"]
        print(f"  {job['status']}")
    return dict(job)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--if-changed",
        action="store_true",
        help="skip when build/ingestion.json already records this corpus as ingested",
    )
    args = parser.parse_args(argv)

    if gc.main([]) != 0:
        return 1
    outputs = stack_outputs()
    kb_id, ds_id = outputs["KnowledgeBaseId"], outputs["DataSourceId"]
    manifest_sha256, manifest = current_manifest()

    if args.if_changed and already_ingested(manifest_sha256, kb_id):
        print(f"Corpus {manifest_sha256[:12]} already ingested into {kb_id}; skipping.")
        return 0

    session = boto3.Session(region_name=region(outputs))
    s3 = session.client("s3")
    agent = session.client("bedrock-agent")

    print(f"Uploading corpus {manifest['corpus_version']} to {outputs['CorpusBucketName']}")
    sync_corpus(s3, outputs["CorpusBucketName"], outputs["CorpusPrefix"], manifest)
    print(f"Ingesting into knowledge base {kb_id}, data source {ds_id}")
    wait_for_data_source(agent, kb_id, ds_id)
    job = run_ingestion(agent, kb_id, ds_id)

    stats = job.get("statistics", {})
    failed = int(stats.get("numberOfDocumentsFailed", 0))
    record = {
        "status": job["status"] if failed == 0 else "FAILED",
        "ingestion_job_id": job["ingestionJobId"],
        "knowledge_base_id": kb_id,
        "data_source_id": ds_id,
        "corpus_version": manifest["corpus_version"],
        "manifest_sha256": manifest_sha256,
        "documents": [doc["name"] for doc in manifest["documents"]],
        "statistics": stats,
        "failure_reasons": job.get("failureReasons", []),
        "completed_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    write_json(INGESTION_PATH, record)

    print(f"Statistics: {stats}")
    if job["status"] != "COMPLETE" or failed:
        for reason in job.get("failureReasons", []):
            print(f"ERROR: {reason}", file=sys.stderr)
        print(
            f"ERROR: ingestion {job['status']} with {failed} rejected document(s). "
            "Per-document reasons are in the KB application logs if log delivery is enabled.",
            file=sys.stderr,
        )
        return 1
    print(f"Ingestion complete; wrote {INGESTION_PATH.relative_to(INGESTION_PATH.parents[1])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
