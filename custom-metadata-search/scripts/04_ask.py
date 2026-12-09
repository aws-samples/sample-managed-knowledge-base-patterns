"""Step 4: ask a question through agentic retrieval and read the trace.

With AgenticRetrieveStream, an agent plans searches and writes an answer. Searchable
metadata fields apply to its searches too. Run this before and after
03_make_searchable.py to compare how many searches the agent needs.

    uv run scripts/04_ask.py
    uv run scripts/04_ask.py "Which reports cover the Osprey project?"
"""

from __future__ import annotations

import argparse
import sys

import common
from botocore.exceptions import ClientError

DEFAULT_QUESTION = "Which reports did Mary Major write, and what did each one cover?"


def main() -> None:
    """Ask the question and print the trace, the answer, and the cited reports."""
    parser = argparse.ArgumentParser(
        description="Ask a question with AgenticRetrieveStream and read the trace."
    )
    parser.add_argument(
        "question",
        nargs="?",
        default=DEFAULT_QUESTION,
        help=f'Your question in quotes (default: "{DEFAULT_QUESTION}").',
    )
    parser.add_argument(
        "--department",
        help="Limit every search of the agent to the reports of this department, "
        "for example Quality.",
    )
    common.add_stack_arguments(parser)
    args = parser.parse_args()

    session = common.make_session(args.region)
    kb_id = common.knowledge_base_id(session, args)
    fields = common.searchable_fields(
        common.get_knowledge_base(session.client("bedrock-agent"), kb_id)
    )
    print(f"Searchable fields: {', '.join(fields) or 'none'}")
    print(f"Question: {args.question}\n")

    runtime = session.client("bedrock-agent-runtime", config=common.STREAM_CONFIG)
    metadata_filter = (
        common.department_filter(args.department) if args.department else None
    )
    try:
        response = runtime.agentic_retrieve_stream(
            **common.agentic_request(kb_id, args.question, metadata_filter)
        )
    except ClientError as error:
        sys.exit(f"AgenticRetrieveStream failed: {common.explain(error)}")
    request_id = response["ResponseMetadata"]["RequestId"]
    outcome = common.print_stream(response["stream"], request_id)

    print(f"\nSearches: {outcome.searches}")
    if outcome.cited_reports:
        print(f"Cited reports: {', '.join(outcome.cited_reports)}")
    print(f"Request ID: {request_id}")


if __name__ == "__main__":
    main()
