"""Step 5: add a metadata filter for a condition that must always hold.

A searchable field ranks the reports that match. A filter returns only the reports that
match. This script sends one question with a filter on the department, so every result
comes from that department, and the searchable fields rank the reports inside it.

    uv run scripts/05_filter.py
    uv run scripts/05_filter.py "approved reports" --department Research
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import common
from botocore.exceptions import ClientError

DEFAULT_QUESTION = "service report for the XR-350"
DEFAULT_DEPARTMENT = "Quality"
REPORTS_DIR = common.DATA_DIR / "reports"


def reports_of_department(department: str, reports_dir: Path = REPORTS_DIR) -> set[str]:
    """Return the reports whose metadata file names this department.

    Args:
        department: A value of the department attribute, such as Quality.
        reports_dir: The folder of the reports and their metadata files.

    Returns:
        Report IDs, such as report-15.
    """
    reports = set()
    for path in sorted(reports_dir.glob("*.metadata.json")):
        attributes = json.loads(path.read_text())["metadataAttributes"]
        if attributes["department"]["value"]["stringValue"] == department:
            reports.add(common.report_id(path.name.removesuffix(".metadata.json")))
    return reports


def main() -> None:
    """Send the question with the department filter and print the results."""
    parser = argparse.ArgumentParser(
        description="Send a question to Retrieve with a metadata filter on the "
        "department."
    )
    parser.add_argument(
        "question",
        nargs="?",
        default=DEFAULT_QUESTION,
        help=f'Your question in quotes (default: "{DEFAULT_QUESTION}").',
    )
    parser.add_argument(
        "--department",
        default=DEFAULT_DEPARTMENT,
        help=f"Return only the reports of this department (default: {DEFAULT_DEPARTMENT}).",
    )
    common.add_stack_arguments(parser)
    args = parser.parse_args()

    session = common.make_session(args.region)
    kb_id = common.knowledge_base_id(session, args)
    fields = common.searchable_fields(
        common.get_knowledge_base(session.client("bedrock-agent"), kb_id)
    )
    metadata_filter = common.department_filter(args.department)
    print(f"Searchable fields: {', '.join(fields) or 'none'}")
    print(f"Question: {args.question}")
    print(f"Filter: {json.dumps(metadata_filter)}\n")

    runtime = session.client("bedrock-agent-runtime", config=common.RETRY_CONFIG)
    try:
        results = common.retrieve(runtime, kb_id, args.question, metadata_filter)
    except ClientError as error:
        sys.exit(f"Retrieve failed: {common.explain(error)}")
    common.print_results(results)

    # For a question of the question set, count the relevant reports that the filter
    # leaves: the relevant reports of this department.
    known = next(
        (q for q in common.load_questions() if q["text"] == args.question), None
    )
    if known:
        relevant = set(known["expected"]) & reports_of_department(args.department)
        returned = [
            common.report_id(str(item.get("documentId", ""))) for item in results
        ]
        found, possible = common.score(relevant, returned)
        print(
            f"\n{found} of the {possible} relevant reports of the {args.department} "
            f"department are in the results: {', '.join(sorted(relevant))}"
        )


if __name__ == "__main__":
    main()
