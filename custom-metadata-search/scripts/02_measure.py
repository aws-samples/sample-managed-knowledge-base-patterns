"""Step 2: send the labeled questions to Retrieve and count the relevant results.

For each question, the score is the number of relevant reports in the first five results.
Save a run before you make metadata fields searchable, and compare with it afterward:

    uv run scripts/02_measure.py --save baseline
    uv run scripts/03_make_searchable.py
    uv run scripts/02_measure.py --until-stable --compare baseline
"""

from __future__ import annotations

import argparse
import os
import time
from collections.abc import Callable, Sequence
from typing import Any

import common
from common import QuestionResult

# Results can take a moment to settle after the knowledge base returns to ACTIVE.
SETTLE_SECONDS = 60
MAX_SETTLE_RUNS = 6

GROUPS = [*common.ATTRIBUTE_GROUPS, common.CONTROL_GROUP, common.VARIANT_GROUP]


def run_until_stable(
    run: Callable[[], list[QuestionResult]],
    wait_seconds: int = SETTLE_SECONDS,
    max_runs: int = MAX_SETTLE_RUNS,
) -> list[QuestionResult]:
    """Run the questions until two runs in a row return the same reports.

    Args:
        run: Sends every question and returns the results.
        wait_seconds: Seconds to wait between runs.
        max_runs: The most runs to try.

    Returns:
        The results of the last run.
    """
    previous = run()
    for attempt in range(2, max_runs + 1):
        print(f"  waiting {wait_seconds} s before run {attempt}", flush=True)
        time.sleep(wait_seconds)
        current = run()
        if common.same_reports(previous, current):
            print(f"  runs {attempt - 1} and {attempt} returned the same reports")
            return current
        changed = sum(a.returned != b.returned for a, b in zip(previous, current))
        print(f"  {changed} question(s) returned different reports than the run before")
        previous = current
    print(f"  the results still changed after {max_runs} runs; showing the last run")
    return previous


def print_table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    """Print rows in columns that are as wide as their longest value."""
    widths = [
        max(len(str(row[column])) for row in [header, *rows])
        for column in range(len(header))
    ]
    for row in [header, ["-" * width for width in widths], *rows]:
        print("  ".join(str(value).ljust(width) for value, width in zip(row, widths)))


def print_groups(
    results: Sequence[QuestionResult], before: Sequence[QuestionResult] | None
) -> None:
    """Print the relevant results in the top five for each group of questions."""
    rows = common.group_rows(results)
    if not rows:
        return
    print("\nRelevant results in the top five, by group of questions")
    if before is None:
        print_table(["Questions", "Relevant"], [row[1:] for row in rows])
        return
    # Compare only the questions that both runs have.
    current = {result.id for result in results}
    earlier = {
        key: count
        for key, _, count in common.group_rows(
            [result for result in before if result.id in current]
        )
    }
    print_table(
        ["Questions", "Before", "After"],
        [(label, earlier.get(key, "-"), count) for key, label, count in rows],
    )


def print_variants(
    results: Sequence[QuestionResult], before: Sequence[QuestionResult] | None
) -> None:
    """Print one row for each question that asks in another way."""
    variants = [result for result in results if result.group == common.VARIANT_GROUP]
    if not variants:
        return
    print("\nRelevant results in the top five, for different ways of asking")
    if before is None:
        print_table(
            ["Question", "What changed", "Relevant"],
            [(v.text, v.note, common.fraction([v])) for v in variants],
        )
        return
    earlier = {result.id: common.fraction([result]) for result in before}
    print_table(
        ["Question", "What changed", "Before", "After"],
        [
            (v.text, v.note, earlier.get(v.id, "-"), common.fraction([v]))
            for v in variants
        ],
    )


def print_details(results: Sequence[QuestionResult]) -> None:
    """Print the reports that each question returned, with the relevant ones marked."""
    print("\nReports in the top five (* is relevant)")
    for result in results:
        reports = " ".join(
            f"{report.removeprefix('report-')}{'*' if report in result.expected else ''}"
            for report in result.returned
        )
        print(
            f"  {result.id} {common.fraction([result]):>4}  {result.text}\n"
            f"           {reports}"
        )


def main() -> None:
    """Run the questions, print the tables, and save or compare the run."""
    parser = argparse.ArgumentParser(
        description="Send the labeled questions to Retrieve and count the relevant "
        "reports in the first five results."
    )
    parser.add_argument(
        "--save",
        metavar="NAME",
        help="Save the run as runs/NAME.json, for example baseline.",
    )
    parser.add_argument(
        "--compare",
        metavar="NAME",
        help="Show a saved run as the Before column next to this run.",
    )
    parser.add_argument(
        "--group",
        action="append",
        choices=GROUPS,
        help="Run only the questions of this group. Repeat for more groups.",
    )
    parser.add_argument(
        "--until-stable",
        action="store_true",
        help=f"Repeat every {SETTLE_SECONDS} s until two runs return the same reports. "
        "Use it after you change the searchable fields.",
    )
    parser.add_argument(
        "--details",
        action="store_true",
        help="Also print the reports that each question returned.",
    )
    common.add_stack_arguments(parser)
    args = parser.parse_args()

    session = common.make_session(args.region)
    kb_id = common.knowledge_base_id(session, args)
    fields = common.searchable_fields(
        common.get_knowledge_base(session.client("bedrock-agent"), kb_id)
    )
    print(f"Searchable fields: {', '.join(fields) or 'none'}")

    questions: list[dict[str, Any]] = [
        question
        for question in common.load_questions()
        if not args.group or question["group"] in args.group
    ]
    runtime = session.client("bedrock-agent-runtime", config=common.RETRY_CONFIG)

    def run() -> list[QuestionResult]:
        print(f"Sending {len(questions)} questions", flush=True)
        return common.run_questions(runtime, kb_id, questions)

    results = run_until_stable(run) if args.until_stable else run()

    before = None
    if args.compare:
        before_fields, before = common.load_run(args.compare)
        print(
            f"\nBefore: {args.compare} "
            f"(searchable fields: {', '.join(before_fields) or 'none'})"
        )
    print_groups(results, before)
    print_variants(results, before)
    if args.details:
        print_details(results)
    if args.save:
        path = common.save_run(args.save, fields, results)
        print(f"\nSaved to {os.path.relpath(path)}")
    if not fields:
        print("\nNext: uv run scripts/03_make_searchable.py")


if __name__ == "__main__":
    main()
