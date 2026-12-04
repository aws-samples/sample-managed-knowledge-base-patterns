"""Shared helpers for the custom metadata search sample.

The scripts use the default AWS credential and Region chain (environment variables,
AWS_PROFILE, or the AWS CLI configuration). They find the knowledge base in the outputs
of the CloudFormation stack that `cdk deploy` creates, or take its ID from --kb-id.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, EventStreamError

if TYPE_CHECKING:
    from mypy_boto3_bedrock_agent import AgentsforBedrockClient
    from mypy_boto3_bedrock_agent_runtime import AgentsforBedrockRuntimeClient
    from mypy_boto3_cloudformation import CloudFormationClient

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE.parent / "data"
QUESTIONS_FILE = DATA_DIR / "questions.json"
# Saved runs of 02_measure.py. The folder is in .gitignore.
RUNS_DIR = HERE.parent / "runs"

DEFAULT_STACK_NAME = "custom-metadata-search"
STACK_OUTPUTS = ("KnowledgeBaseId", "DataSourceId", "BucketName")

# The fields that 03_make_searchable.py makes searchable. department and doc_id are left
# out: the sample uses department only in filters, and doc_id is an internal ID.
SEARCHABLE_FIELDS: list[dict[str, str]] = [
    {"name": "author", "type": "STRING", "searchability": "ENABLED"},
    {"name": "product_model", "type": "STRING", "searchability": "ENABLED"},
    {"name": "projects", "type": "STRING_LIST", "searchability": "ENABLED"},
    {"name": "status", "type": "STRING", "searchability": "ENABLED"},
]

# Each question is scored on its first five results.
TOP = 5

# The groups of data/questions.json, in the order of the tables that 02_measure.py prints.
ATTRIBUTE_GROUPS = {
    "author": "Author",
    "model": "Product model",
    "project": "Project",
    "status": "Status",
    "combined": "Combination of attributes",
}
CONTROL_GROUP = "control"
VARIANT_GROUP = "variant"

RETRY_CONFIG = Config(retries={"max_attempts": 8, "mode": "standard"})
# The stream of an agentic retrieval can pause while the agent searches, so a long read
# timeout keeps the connection open.
STREAM_CONFIG = Config(
    read_timeout=600, retries={"max_attempts": 3, "mode": "standard"}
)

# Managed models plan the searches, rerank the results, and write the answer.
AGENTIC_CONFIGURATION = {
    "foundationModelType": "MANAGED",
    "rerankingModelType": "MANAGED",
}

T = TypeVar("T")


# ---------------------------------------------------------------- session and stack


def make_session(region: str | None = None) -> boto3.Session:
    """Return a session with a Region, or stop with a hint if none is configured.

    Args:
        region: The Region from --region, if given.

    Returns:
        A session for that Region or for the configured one.
    """
    session = boto3.Session(region_name=region)
    # Boto3 reads AWS_DEFAULT_REGION but not AWS_REGION, which the AWS CDK CLI and other
    # SDKs read. Fall back to it so that either variable works.
    if not session.region_name and os.environ.get("AWS_REGION"):
        session = boto3.Session(region_name=os.environ["AWS_REGION"])
    if not session.region_name:
        sys.exit(
            "Set a Region first: export AWS_DEFAULT_REGION=<region>, or pass --region."
        )
    return session


def add_stack_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the arguments that say which knowledge base a script works on."""
    parser.add_argument(
        "--stack-name",
        default=DEFAULT_STACK_NAME,
        help=f"The stack that cdk deploy created (default: {DEFAULT_STACK_NAME}).",
    )
    parser.add_argument(
        "--region", help="AWS Region (default: your configured Region)."
    )
    parser.add_argument(
        "--kb-id", help="Use this knowledge base instead of the stack's."
    )


def stack_outputs(
    cloudformation: CloudFormationClient, stack_name: str
) -> dict[str, str]:
    """Return the outputs of the deployed stack, and stop with a hint if it isn't there.

    Args:
        cloudformation: A CloudFormation client.
        stack_name: The name of the stack that cdk deploy created.

    Returns:
        The stack outputs by name.
    """
    try:
        stacks = cloudformation.describe_stacks(StackName=stack_name)["Stacks"]
    except ClientError as error:
        if "does not exist" in error.response.get("Error", {}).get("Message", ""):
            region = cloudformation.meta.region_name
            sys.exit(
                f"Stack {stack_name} isn't deployed in {region}. Deploy it first "
                "(see README.md), or pass --stack-name, --region, or --kb-id."
            )
        raise
    outputs = {
        output["OutputKey"]: output["OutputValue"]
        for output in stacks[0].get("Outputs", [])
        if "OutputKey" in output and "OutputValue" in output
    }
    missing = [key for key in STACK_OUTPUTS if key not in outputs]
    if missing:
        sys.exit(
            f"Stack {stack_name} has no {', '.join(missing)} output. "
            "Is it the custom metadata search stack, and did the deploy finish?"
        )
    return outputs


def knowledge_base_id(session: boto3.Session, args: argparse.Namespace) -> str:
    """Return --kb-id if given, otherwise the knowledge base of the stack.

    Args:
        session: The session to read the stack with.
        args: Parsed arguments from a parser that used ``add_stack_arguments``.

    Returns:
        The knowledge base ID.
    """
    if args.kb_id:
        return str(args.kb_id)
    return stack_outputs(session.client("cloudformation"), args.stack_name)[
        "KnowledgeBaseId"
    ]


def wait_until(
    fetch: Callable[[], tuple[str, T]],
    *,
    label: str,
    done: set[str],
    failed: frozenset[str] | set[str] = frozenset(),
    timeout: int = 900,
    interval: int = 10,
) -> T:
    """Call fetch() until it returns a status in done.

    Args:
        fetch: Returns the current status and a detail value.
        label: What is being waited for, for the progress lines.
        done: The statuses that end the wait.
        failed: The statuses that stop the script with an error.
        timeout: Seconds after which the script stops waiting.
        interval: Seconds between calls.

    Returns:
        The detail value that fetch returned with a status in done.
    """
    start = time.monotonic()
    while True:
        status, detail = fetch()
        elapsed = int(time.monotonic() - start)
        # Flush, so progress shows up when output goes to a file or a pipe.
        print(f"  {label}: {status} ({elapsed} s)", flush=True)
        if status in done:
            return detail
        if status in failed:
            sys.exit(f"{label} is {status}: {detail}")
        if elapsed > timeout:
            sys.exit(f"Stopped waiting for {label} after {timeout} s.")
        time.sleep(interval)


def explain(error: ClientError) -> str:
    """Return the code, the message, and the request ID of an AWS error."""
    detail = error.response.get("Error", {})
    request_id = error.response.get("ResponseMetadata", {}).get("RequestId")
    suffix = f" (request ID {request_id})" if request_id else ""
    return f"{detail.get('Code')}: {detail.get('Message')}{suffix}"


# ---------------------------------------------------------------- knowledge base


def searchable_fields(knowledge_base: Mapping[str, Any]) -> list[str]:
    """Return the names of the metadata fields that are searchable, in order.

    Args:
        knowledge_base: The ``knowledgeBase`` object of a GetKnowledgeBase response.

    Returns:
        The names of the fields whose searchability is ENABLED.
    """
    return [
        str(item["name"])
        for item in knowledge_base.get("metadataConfigurations") or []
        if item.get("searchability") == "ENABLED"
    ]


def get_knowledge_base(agent: AgentsforBedrockClient, kb_id: str) -> dict[str, Any]:
    """Return the knowledge base, with its status and metadata configurations."""
    return dict(agent.get_knowledge_base(knowledgeBaseId=kb_id)["knowledgeBase"])


# ---------------------------------------------------------------- questions and scores


def load_questions(path: Path = QUESTIONS_FILE) -> list[dict[str, Any]]:
    """Return the labeled questions of data/questions.json."""
    questions: list[dict[str, Any]] = json.loads(path.read_text())["questions"]
    return questions


def report_id(document_id: str) -> str:
    """Return the report that a document ID names.

    Retrieve returns the S3 URI of a document, such as
    ``s3://amzn-s3-demo-bucket/reports/report-02.txt``. The questions name reports by
    file name without the extension, such as ``report-02``.

    Args:
        document_id: The ``documentId`` of a retrieval result.

    Returns:
        The file name without its folder and its last extension.
    """
    name = document_id.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[0] if "." in name else name


def score(expected: Iterable[str], returned: Iterable[str]) -> tuple[int, int]:
    """Count the relevant reports among the returned ones.

    Args:
        expected: The reports that are relevant to the question.
        returned: The reports of the first five results.

    Returns:
        The number of different returned reports that are relevant, and the most that
        the question can score: five, or the number of relevant reports if it's lower.
    """
    relevant = set(expected)
    return len(relevant & set(returned)), min(TOP, len(relevant))


def department_filter(department: str) -> dict[str, Any]:
    """Return the metadata filter that keeps only the reports of one department."""
    return {"equals": {"key": "department", "value": department}}


def retrieve(
    runtime: AgentsforBedrockRuntimeClient,
    kb_id: str,
    question: str,
    metadata_filter: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return the first five results of a Retrieve request.

    The request is the same whether or not metadata fields are searchable. The setting
    is on the knowledge base.

    Args:
        runtime: A bedrock-agent-runtime client.
        kb_id: The knowledge base ID.
        question: The query text.
        metadata_filter: A metadata filter, for conditions that must always hold.

    Returns:
        The retrieval results, best first.
    """
    # A plain dict, because the filter is optional. Boto3 validates the request.
    search: dict[str, Any] = {"numberOfResults": TOP}
    if metadata_filter:
        search["filter"] = dict(metadata_filter)
    response = runtime.retrieve(
        knowledgeBaseId=kb_id,
        retrievalQuery={"text": question},
        retrievalConfiguration={"managedSearchConfiguration": search},  # type: ignore[typeddict-item]
    )
    return [dict(result) for result in response["retrievalResults"]]


@dataclass
class QuestionResult:
    """The first five results of one question, and its score."""

    id: str
    group: str
    text: str
    note: str
    expected: list[str]
    returned: list[str]
    scores: list[float | None]
    relevant: int
    possible: int

    def to_json(self) -> dict[str, Any]:
        """Return the result as a JSON object for a saved run."""
        return dict(vars(self))


def run_questions(
    runtime: AgentsforBedrockRuntimeClient,
    kb_id: str,
    questions: Sequence[Mapping[str, Any]],
) -> list[QuestionResult]:
    """Send every question to Retrieve and score its first five results.

    Args:
        runtime: A bedrock-agent-runtime client.
        kb_id: The knowledge base ID.
        questions: Questions of data/questions.json.

    Returns:
        One result per question, in the same order.
    """
    results = []
    for question in questions:
        found = retrieve(runtime, kb_id, question["text"])
        returned = [report_id(str(item.get("documentId", ""))) for item in found]
        relevant, possible = score(question["expected"], returned)
        results.append(
            QuestionResult(
                id=question["id"],
                group=question["group"],
                text=question["text"],
                note=question.get("note", ""),
                expected=list(question["expected"]),
                returned=returned,
                scores=[item.get("score") for item in found],
                relevant=relevant,
                possible=possible,
            )
        )
    return results


def same_reports(
    first: Sequence[QuestionResult], second: Sequence[QuestionResult]
) -> bool:
    """Return whether two runs returned the same reports in the same order."""
    return [result.returned for result in first] == [
        result.returned for result in second
    ]


def fraction(results: Iterable[QuestionResult]) -> str:
    """Return the relevant and possible counts of some results as ``n/m``."""
    items = list(results)
    relevant = sum(result.relevant for result in items)
    possible = sum(result.possible for result in items)
    return f"{relevant}/{possible}"


def group_rows(results: Sequence[QuestionResult]) -> list[tuple[str, str, str]]:
    """Return the rows of the table by group: a key, a label, and the ``n/m`` count.

    Args:
        results: The results of one run.

    Returns:
        A row for each attribute group that has questions, a row for all of them, and a
        row for the control group. The key names the group, so the rows of two runs can
        be matched.
    """
    rows = []
    for group, label in ATTRIBUTE_GROUPS.items():
        items = [result for result in results if result.group == group]
        if items:
            rows.append((group, f"{label} ({len(items)})", fraction(items)))
    attribute = [result for result in results if result.group in ATTRIBUTE_GROUPS]
    if attribute:
        rows.append(
            (
                "attributes",
                f"All questions that name an attribute ({len(attribute)})",
                fraction(attribute),
            )
        )
    control = [result for result in results if result.group == CONTROL_GROUP]
    if control:
        rows.append(
            (
                CONTROL_GROUP,
                f"Control questions about report content ({len(control)})",
                fraction(control),
            )
        )
    return rows


def save_run(
    name: str, fields: Sequence[str], results: Sequence[QuestionResult]
) -> Path:
    """Save a run under runs/<name>.json, with the fields that were searchable.

    Args:
        name: A name for the run, such as baseline.
        fields: The names of the searchable fields at the time of the run.
        results: The results of the run.

    Returns:
        The path of the saved file.
    """
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    path = RUNS_DIR / f"{name}.json"
    record = {
        "savedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "searchableFields": list(fields),
        "results": [result.to_json() for result in results],
    }
    path.write_text(json.dumps(record, indent=2) + "\n")
    return path


def load_run(name: str) -> tuple[list[str], list[QuestionResult]]:
    """Load a run that ``save_run`` saved, and stop with a hint if it isn't there.

    Args:
        name: The name the run was saved under.

    Returns:
        The searchable fields at the time of the run, and its results.
    """
    path = RUNS_DIR / f"{name}.json"
    if not path.is_file():
        sys.exit(
            f"No saved run named {name}. Save one first: "
            f"uv run scripts/02_measure.py --save {name}"
        )
    record = json.loads(path.read_text())
    return (
        list(record["searchableFields"]),
        [QuestionResult(**result) for result in record["results"]],
    )


# ---------------------------------------------------------------- agentic retrieval


def agentic_request(
    kb_id: str, question: str, metadata_filter: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Build an AgenticRetrieveStream request for one question.

    Like Retrieve, the request doesn't mention the searchable fields.

    Args:
        kb_id: The knowledge base ID.
        question: The question to answer.
        metadata_filter: A metadata filter that every search of the agent must use.

    Returns:
        The keyword arguments of ``agentic_retrieve_stream``.
    """
    knowledge_base: dict[str, Any] = {"knowledgeBaseId": kb_id}
    if metadata_filter:
        knowledge_base["retrievalOverrides"] = {"filter": dict(metadata_filter)}
    return {
        "messages": [{"role": "user", "content": {"text": question}}],
        "retrievers": [{"configuration": {"knowledgeBase": knowledge_base}}],
        "agenticRetrieveConfiguration": dict(AGENTIC_CONFIGURATION),
    }


def result_report(result: Mapping[str, Any]) -> str | None:
    """Return the report that a result of an agentic retrieval came from."""
    metadata = result.get("metadata") or {}
    source = (
        metadata.get("_document_id")
        or result.get("documentId")
        or metadata.get("_source_uri")
    )
    return report_id(str(source)) if source else None


def cited_reports(result: Mapping[str, Any]) -> list[str]:
    """Return the reports that the answer's citations point to, without repeats.

    Args:
        result: The ``result`` event of the stream.

    Returns:
        Report IDs in the order the answer cites them.
    """
    generated = result.get("generatedResponse") or {}
    results = result.get("results") or []
    cited: list[str] = []
    for citation in generated.get("citations") or []:
        for reference in citation.get("references") or []:
            index = reference.get("resultIndex")
            if isinstance(index, int) and 0 <= index < len(results):
                report = result_report(results[index])
                if report and report not in cited:
                    cited.append(report)
    return cited


# The steps of the trace in which the agent searches the knowledge base. The first search
# uses the question as it is (SpeculativeRetrieval). Later ones use queries that the
# agent plans (Retrieval).
SEARCH_STEPS = {"SpeculativeRetrieval", "Retrieval"}


@dataclass
class StreamOutcome:
    """What an agentic retrieval did: its searches, its answer, and its citations."""

    answer: str = ""
    searches: int = 0
    queries: list[str] = field(default_factory=list)
    cited_reports: list[str] = field(default_factory=list)
    result: dict[str, Any] = field(default_factory=dict)


def print_stream(
    stream: Iterable[Mapping[str, Any]], request_id: str | None = None
) -> StreamOutcome:
    """Print the trace steps, the reports of each search, and the answer as they arrive.

    Args:
        stream: The ``stream`` of an AgenticRetrieveStream response.
        request_id: Goes into the error message if the stream fails partway.

    Returns:
        The searches that the agent ran, the answer, and the reports it cites.
    """
    start = time.monotonic()
    outcome = StreamOutcome()
    text_parts: list[str] = []
    in_answer = False
    try:
        for event in stream:
            seconds = time.monotonic() - start
            if "traceEvent" in event:
                if in_answer:
                    # A trace event can arrive after the answer started.
                    print()
                    in_answer = False
                attributes = event["traceEvent"].get("attributes", {})
                step, status = attributes.get("step"), attributes.get("status")
                print(f"[{seconds:6.1f} s] {step} {status}")
                for failure in attributes.get("failures") or []:
                    print(f"           failure: {failure.get('message')}")
                # A Planning step lists the searches that the agent decided to run.
                for action in attributes.get("actions") or []:
                    query = (
                        (action.get("retrieve") or {}).get("inputQuery") or {}
                    ).get("text")
                    if query:
                        outcome.queries.append(query)
                        print(f"           next search: {query}")
                if step in SEARCH_STEPS and status == "SUCCEEDED":
                    outcome.searches += 1
                    reports = [
                        result_report(item) or "?"
                        for item in attributes.get("retrievalResponse") or []
                    ]
                    print(f"           returned: {' '.join(reports) or 'nothing'}")
            elif "responseEvent" in event:
                if not text_parts:
                    print("\nAnswer:")
                chunk = event["responseEvent"].get("text", "")
                text_parts.append(chunk)
                print(chunk, end="", flush=True)
                in_answer = True
            elif "result" in event:
                outcome.result = dict(event["result"])
    except EventStreamError as error:
        detail = error.response.get("Error", {})
        suffix = f" (request ID {request_id})" if request_id else ""
        sys.exit(
            f"\nThe stream returned an error: {detail.get('Code')}: {detail.get('Message')}{suffix}"
        )
    if in_answer:
        print()

    generated = outcome.result.get("generatedResponse") or {}
    outcome.answer = generated.get("answer") or "".join(text_parts)
    outcome.cited_reports = cited_reports(outcome.result)
    return outcome


# ---------------------------------------------------------------- output


def print_results(results: Iterable[Mapping[str, Any]]) -> None:
    """Print retrieval results with the metadata attributes of each report."""
    for number, item in enumerate(results, 1):
        metadata = item.get("metadata") or {}
        value = item.get("score")
        shown = f"{value:.2f}" if isinstance(value, (int, float)) else "-"
        projects = metadata.get("projects") or []
        if isinstance(projects, str):
            projects = [projects]
        print(
            f"{number:>2}. {report_id(str(item.get('documentId', ''))):<10} {shown:>5}  "
            f"{metadata.get('author', '-')!s:<15} "
            f"{metadata.get('product_model', '-')!s:<8} "
            f"{metadata.get('status', '-')!s:<9} "
            f"{metadata.get('department', '-')!s:<14} "
            f"{', '.join(str(project) for project in projects)}"
        )
