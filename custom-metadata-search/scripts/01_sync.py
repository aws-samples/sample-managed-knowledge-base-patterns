"""Step 1: wait for the sync of the reports and their metadata, and check its result.

`cdk deploy` starts a sync, so by default this script waits for the latest ingestion job
and prints its statistics. Pass --start to start a new sync, for example after you change
a report or a metadata file in the bucket outside of cdk deploy.

    uv run scripts/01_sync.py
"""

from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING, Any

import common

if TYPE_CHECKING:
    from mypy_boto3_bedrock_agent import AgentsforBedrockClient


def latest_job_id(agent: AgentsforBedrockClient, kb_id: str, ds_id: str) -> str | None:
    """Return the ID of the ingestion job that started last, if there is one."""
    jobs = agent.list_ingestion_jobs(
        knowledgeBaseId=kb_id,
        dataSourceId=ds_id,
        sortBy={"attribute": "STARTED_AT", "order": "DESCENDING"},
        maxResults=1,
    )["ingestionJobSummaries"]
    return jobs[0]["ingestionJobId"] if jobs else None


def wait_for_sync(
    agent: AgentsforBedrockClient, kb_id: str, ds_id: str, start: bool
) -> dict[str, Any]:
    """Wait for the latest ingestion job, or start one, and print its result.

    Args:
        agent: A bedrock-agent client.
        kb_id: The knowledge base ID.
        ds_id: The data source ID.
        start: Start a new job instead of waiting for the latest one.

    Returns:
        The finished ingestion job.
    """
    job_id = None if start else latest_job_id(agent, kb_id, ds_id)
    if job_id:
        print(f"Ingestion job {job_id}")
    else:
        job_id = agent.start_ingestion_job(knowledgeBaseId=kb_id, dataSourceId=ds_id)[
            "ingestionJob"
        ]["ingestionJobId"]
        print(f"Started ingestion job {job_id}")

    def job_status() -> tuple[str, dict[str, Any]]:
        job = agent.get_ingestion_job(
            knowledgeBaseId=kb_id, dataSourceId=ds_id, ingestionJobId=job_id
        )["ingestionJob"]
        return job["status"], dict(job)

    job = common.wait_until(
        job_status,
        label="ingestion job",
        done={"COMPLETE"},
        failed={"FAILED", "STOPPED"},
        timeout=3600,
        interval=15,
    )
    stats = job.get("statistics") or {}
    indexed = stats.get("numberOfNewDocumentsIndexed", 0) + stats.get(
        "numberOfModifiedDocumentsIndexed", 0
    )
    print(
        f"Scanned {stats.get('numberOfDocumentsScanned', 0)} documents and "
        f"{stats.get('numberOfMetadataDocumentsScanned', 0)} metadata files, "
        f"indexed {indexed}, failed {stats.get('numberOfDocumentsFailed', 0)}"
    )
    return job


def main() -> None:
    """Wait for the sync and stop with an error if a document failed."""
    parser = argparse.ArgumentParser(
        description="Wait for the sync of the reports and check its result."
    )
    parser.add_argument(
        "--start",
        action="store_true",
        help="Start a new sync instead of waiting for the latest one.",
    )
    common.add_stack_arguments(parser)
    args = parser.parse_args()
    if args.kb_id:
        parser.error(
            "--kb-id isn't enough here: the data source ID comes from the stack."
        )

    session = common.make_session(args.region)
    outputs = common.stack_outputs(session.client("cloudformation"), args.stack_name)
    job = wait_for_sync(
        session.client("bedrock-agent"),
        outputs["KnowledgeBaseId"],
        outputs["DataSourceId"],
        start=args.start,
    )

    # A job can be COMPLETE with documents that failed. A report with more than ten
    # values in a STRING_LIST attribute, for example, isn't ingested, and only
    # failureReasons says so.
    reasons = job.get("failureReasons") or []
    for reason in reasons:
        print(f"  failure: {reason}")
    if reasons or (job.get("statistics") or {}).get("numberOfDocumentsFailed"):
        sys.exit("Some documents weren't ingested. Fix them and run with --start.")
    print("\nNext: uv run scripts/02_measure.py --save baseline")


if __name__ == "__main__":
    main()
