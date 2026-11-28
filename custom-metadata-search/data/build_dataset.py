"""Generate the sample dataset: 50 service reports and 30 labeled questions.

The output is committed, so you don't need to run this to use the sample:

- data/reports/report-NN.txt, the text of each report
- data/reports/report-NN.txt.metadata.json, its metadata attributes
- data/questions.json, the questions and the reports that are relevant to each

Run it after you change the lists below. With --check it writes nothing and fails if the
committed files differ from what it would generate.

    uv run data/build_dataset.py
    uv run data/build_dataset.py --check
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

Doc = dict[str, Any]
Test = Callable[[Doc], bool]

HERE = Path(__file__).resolve().parent
REPORTS_DIR = HERE / "reports"
QUESTIONS_FILE = HERE / "questions.json"

REPORTS = 50
REPORTS_PER_AUTHOR = 5
# A document with more values than this in a STRING_LIST attribute isn't ingested.
MAX_LIST_VALUES = 10

# Ten authors with five reports each. The department follows the author.
AUTHORS = [
    ("Mary Major", "Field Service"),
    ("Richard Roe", "Field Service"),
    ("Akua Mansa", "Quality"),
    ("Carlos Salazar", "Field Service"),
    ("Saanvi Sarkar", "Research"),
    ("Paulo Santos", "Quality"),
    ("Zhang Wei", "Research"),
    ("Martha Rivera", "Quality"),
    ("Diego Ramirez", "Field Service"),
    ("Nikki Wolf", "Research"),
]
# Five product models with ten reports each. Every author has one report per model.
MODELS = ["XR-200", "XR-350", "TQ-80", "HV-1200", "DL-45"]
STATUSES = ["approved", "draft", "archived"]
# Ten projects with six reports each. Ten reports belong to two projects.
PROJECTS = [
    "Kestrel",
    "Lantern",
    "Maple",
    "Osprey",
    "Quartz",
    "Sparrow",
    "Thistle",
    "Juniper",
    "Harbor",
    "Cobalt",
]
# Other names that users type for a project, stored in the same STRING_LIST.
ALIASES = {"Quartz": ["Plant 2 expansion"]}

# One observation per report. Two of them name an attribute value of other reports:
# report-37 names Mary Major, and report-39 names the XR-350. Both reports are written by
# Martha Rivera (Quality). They show that a match in the text still ranks.
OBSERVATIONS = [
    "Average response time improved by 8 percent after the dispatch schedule was revised.",
    "Two units needed a seal replacement during routine checks.",
    "Customer callbacks dropped by 5 percent compared with last month.",
    "A firmware update was rolled out to all units in the northern region.",
    "Three units reported a pressure warning that cleared after recalibration.",
    "The average repair time stayed the same as last month.",
    "Travel time per visit went down after routes were regrouped by district.",
    "One unit was taken out of service for a bearing replacement.",
    "Remote diagnostics resolved 12 cases without a site visit.",
    "Filter replacements were completed ahead of schedule.",
    "Customer satisfaction scores rose slightly after follow-up calls were introduced.",
    "A recurring sensor fault was traced to a loose connector.",
    "Two units were relocated to the new test bench.",
    "Lubricant consumption was lower than planned.",
    "A coolant leak was found and repaired at one site.",
    "Spare parts arrived late because of a supplier delay.",
    "Noise levels on four units were above the expected range.",
    "The team replaced worn drive belts on six units.",
    "A power interruption stopped two units for half a day.",
    "Calibration records were moved to the new logging system.",
    "One site requested weekend visits during its peak season.",
    "Battery backups were tested on all units.",
    "A software license renewal was completed for the diagnostic tablets.",
    "Corrosion was found on outdoor cabinets at the coastal site.",
    "Technicians completed refresher training on lockout procedures.",
    "Vibration readings on three units returned to normal after rebalancing.",
    "A door interlock failed its safety test and was replaced.",
    "Paper checklists were replaced with a mobile form.",
    "Two warranty claims were filed for cracked housings.",
    "An overheating alarm was traced to a blocked air intake.",
    "Inspection photos are now attached to each work order.",
    "A hydraulic hose showed wear and was replaced at one site.",
    "Emergency stop buttons were tested on all units.",
    "The team cleared a backlog of twelve overdue inspections.",
    "Dust filters at the gravel site clogged twice as fast as expected.",
    "A replacement control board shipped with the wrong firmware version.",
    "Mary Major covered two site visits for the team during the holiday week.",
    "Grounding cables were inspected after a lightning strike near one site.",
    "One customer asked about an upgrade from the XR-200 to the XR-350.",
    "Two technicians were certified for work at height.",
    "Conveyor alignment was corrected on three units.",
    "The night shift reported fewer false alarms after a threshold change.",
    "A fuel gauge was recalibrated after inconsistent readings.",
    "Safety signage was updated at five sites.",
    "The shared tool inventory was audited and two torque wrenches were replaced.",
    "Operators at one site asked for a shorter startup checklist.",
    "A cracked viewing window was replaced on one unit.",
    "Oil samples from four units were sent to the lab for analysis.",
    "Handheld scanners were introduced for tracking spare parts.",
    "One site visit was postponed because of road closures.",
]
NEXT_STEPS = [
    "focus on spare parts inventory",
    "review the inspection checklist",
    "train two new technicians",
    "collect vibration measurements",
    "update the calibration guide",
    "test a new diagnostic tool",
    "renew safety certifications",
    "audit the maintenance logs",
]


def build_documents() -> list[Doc]:
    """Return the 50 reports with their metadata attributes.

    Returns:
        One dictionary per report. ``projects`` holds the values stored in the metadata
        file (project names and their other names). ``project_names`` holds only the
        project names, which the questions use.
    """
    documents = []
    for n in range(REPORTS):
        a, k = divmod(n, REPORTS_PER_AUTHOR)
        author, department = AUTHORS[a]
        project_names = [PROJECTS[(n * 3) % len(PROJECTS)]]
        if k == 0:
            # The first report of each author belongs to a second project.
            project_names.append(PROJECTS[(a * 7 + 3) % len(PROJECTS)])
        projects = []
        for project in project_names:
            projects.append(project)
            projects.extend(ALIASES.get(project, []))
        inspections = 26 + (n * 7) % 23
        documents.append(
            {
                "id": f"report-{n + 1:02d}",
                "author": author,
                "department": department,
                "product_model": MODELS[(a + k) % len(MODELS)],
                "status": STATUSES[n % len(STATUSES)],
                "project_names": project_names,
                "projects": projects,
                "doc_id": f"DOC-{1001 + n}",
                "body": (
                    "Monthly service report. "
                    f"Technicians completed {inspections} scheduled inspections this month. "
                    f"{OBSERVATIONS[n]} "
                    f"Next month the team will {NEXT_STEPS[n % len(NEXT_STEPS)]}."
                ),
            }
        )
    return documents


def metadata_file(document: Doc) -> dict[str, Any]:
    """Return the content of the .metadata.json file of a report.

    Args:
        document: A report from ``build_documents``.

    Returns:
        The ``metadataAttributes`` object that the S3 data source reads.
    """

    def string(value: str) -> dict[str, Any]:
        return {"value": {"type": "STRING", "stringValue": value}}

    return {
        "metadataAttributes": {
            "author": string(document["author"]),
            "product_model": string(document["product_model"]),
            "projects": {
                "value": {
                    "type": "STRING_LIST",
                    "stringListValue": document["projects"],
                }
            },
            "status": string(document["status"]),
            "department": string(document["department"]),
            "doc_id": string(document["doc_id"]),
        }
    }


def has(field: str, value: str) -> Test:
    """Match reports whose attribute equals the value, or contains it if it's a list."""

    def test(document: Doc) -> bool:
        actual = document[field]
        return value in actual if isinstance(actual, list) else bool(actual == value)

    return test


def every(*tests: Test) -> Test:
    """Match reports that pass all the tests."""
    return lambda document: all(test(document) for test in tests)


# (ID, group, question, relevant reports, what the question changes). The first 15 name an
# attribute value as stored, the next 5 ask about the content of one report (the control
# group), and the last 10 ask in another way.
QUESTIONS: list[tuple[str, str, str, Test, str]] = [
    ("Q01", "author", "reports written by Mary Major", has("author", "Mary Major"), ""),
    ("Q02", "author", "Akua Mansa monthly report", has("author", "Akua Mansa"), ""),
    (
        "Q03",
        "author",
        "what did Paulo Santos report",
        has("author", "Paulo Santos"),
        "",
    ),
    (
        "Q04",
        "model",
        "service report for the XR-350",
        has("product_model", "XR-350"),
        "",
    ),
    (
        "Q05",
        "model",
        "HV-1200 inspection results",
        has("product_model", "HV-1200"),
        "",
    ),
    ("Q06", "model", "DL-45 maintenance report", has("product_model", "DL-45"), ""),
    (
        "Q07",
        "project",
        "status of project Kestrel",
        has("project_names", "Kestrel"),
        "",
    ),
    ("Q08", "project", "Osprey progress update", has("project_names", "Osprey"), ""),
    ("Q09", "project", "project Lantern report", has("project_names", "Lantern"), ""),
    ("Q10", "status", "approved reports", has("status", "approved"), ""),
    ("Q11", "status", "archived service reports", has("status", "archived"), ""),
    ("Q12", "status", "reports that are still in draft", has("status", "draft"), ""),
    (
        "Q13",
        "combined",
        "Richard Roe report on the XR-350",
        every(has("author", "Richard Roe"), has("product_model", "XR-350")),
        "",
    ),
    (
        "Q14",
        "combined",
        "approved HV-1200 reports",
        every(has("status", "approved"), has("product_model", "HV-1200")),
        "",
    ),
    (
        "Q15",
        "combined",
        "draft report about project Harbor by Carlos Salazar",
        every(
            has("author", "Carlos Salazar"),
            has("project_names", "Harbor"),
            has("status", "draft"),
        ),
        "",
    ),
    (
        "C01",
        "control",
        "how did response time change after the dispatch schedule was revised",
        has("id", "report-01"),
        "",
    ),
    (
        "C02",
        "control",
        "which unit needed a bearing replacement",
        has("id", "report-08"),
        "",
    ),
    ("C03", "control", "coolant leak repair", has("id", "report-15"), ""),
    (
        "C04",
        "control",
        "corrosion on outdoor cabinets at the coastal site",
        has("id", "report-24"),
        "",
    ),
    (
        "C05",
        "control",
        "site visit postponed because of road closures",
        has("id", "report-50"),
        "",
    ),
    (
        "V01",
        "variant",
        "reports written by mary major",
        has("author", "Mary Major"),
        "Lowercase",
    ),
    (
        "V02",
        "variant",
        "reports written by Major",
        has("author", "Mary Major"),
        "Surname only",
    ),
    (
        "V03",
        "variant",
        "reports written by Major, Mary",
        has("author", "Mary Major"),
        "Reversed order",
    ),
    (
        "V04",
        "variant",
        "reports written by M. Major",
        has("author", "Mary Major"),
        "Initial",
    ),
    (
        "V05",
        "variant",
        "service report for the XR350",
        has("product_model", "XR-350"),
        "No hyphen",
    ),
    (
        "V06",
        "variant",
        "service report for the XR 350",
        has("product_model", "XR-350"),
        "Space instead of hyphen",
    ),
    (
        "V07",
        "variant",
        "reports that have been signed off",
        has("status", "approved"),
        "Paraphrase of approved",
    ),
    (
        "V08",
        "variant",
        "Plant 2 expansion update",
        has("project_names", "Quartz"),
        "Formal project name, stored in the list",
    ),
    (
        "V09",
        "variant",
        "Line 4 retrofit update",
        has("project_names", "Sparrow"),
        "Formal project name, not stored",
    ),
    (
        "V10",
        "variant",
        "reports from the Field Service department",
        has("department", "Field Service"),
        "Field isn't searchable",
    ),
]


def build_questions(documents: list[Doc]) -> list[dict[str, Any]]:
    """Return the labeled questions with the IDs of their relevant reports.

    Args:
        documents: The reports from ``build_documents``.

    Returns:
        One dictionary per question, in the order of ``QUESTIONS``.
    """
    questions = []
    for question_id, group, text, test, note in QUESTIONS:
        question: dict[str, Any] = {"id": question_id, "group": group, "text": text}
        if note:
            question["note"] = note
        question["expected"] = [doc["id"] for doc in documents if test(doc)]
        questions.append(question)
    return questions


def render() -> dict[Path, str]:
    """Return every file of the dataset as a mapping of path to content.

    Returns:
        The report files, their metadata files, and the questions file.

    Raises:
        ValueError: If the dataset breaks one of its own rules.
    """
    documents = build_documents()
    questions = build_questions(documents)
    if len(set(OBSERVATIONS)) != REPORTS:
        raise ValueError(f"expected {REPORTS} different observations")
    for document in documents:
        if len(document["projects"]) > MAX_LIST_VALUES:
            raise ValueError(f"{document['id']} has too many values in projects")
    for question in questions:
        if not question["expected"]:
            raise ValueError(f"{question['id']} has no relevant report")

    files: dict[Path, str] = {}
    for document in documents:
        report = REPORTS_DIR / f"{document['id']}.txt"
        files[report] = document["body"] + "\n"
        files[report.with_name(report.name + ".metadata.json")] = (
            json.dumps(metadata_file(document), indent=2) + "\n"
        )
    files[QUESTIONS_FILE] = json.dumps({"questions": questions}, indent=2) + "\n"
    for path, content in files.items():
        if not content.isascii():
            raise ValueError(f"{path.name} must be ASCII only")
    return files


def main() -> None:
    """Write the dataset, or with --check compare it with the committed files."""
    parser = argparse.ArgumentParser(description="Generate the sample dataset.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Write nothing. Fail if the committed files differ from the output.",
    )
    args = parser.parse_args()

    files = render()
    expected_reports = {path.name for path in files if path.parent == REPORTS_DIR}
    extra = (
        sorted(
            path.name
            for path in REPORTS_DIR.iterdir()
            if path.name not in expected_reports and not path.name.startswith(".")
        )
        if REPORTS_DIR.is_dir()
        else []
    )
    if args.check:
        stale = sorted(
            path.name
            for path, content in files.items()
            if not path.is_file() or path.read_text(encoding="ascii") != content
        )
        if stale or extra:
            sys.exit(
                f"Out of date: {', '.join(stale + extra)}. Run data/build_dataset.py."
            )
        print(f"{len(files)} files are up to date.")
        return

    if extra:
        sys.exit(f"Remove these files from data/reports first: {', '.join(extra)}")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    for path, content in files.items():
        path.write_text(content, encoding="ascii")
    print(f"Wrote {len(files)} files under {HERE}.")


if __name__ == "__main__":
    main()
