"""Tests for the committed dataset and for the rule that the sample is English only."""

from __future__ import annotations

import collections
import json
import re
from pathlib import Path

import build_dataset
import pytest

from tests.conftest import ROOT

REPORTS_DIR = ROOT / "data" / "reports"
ATTRIBUTES = {"author", "product_model", "projects", "status", "department", "doc_id"}

# Folders that hold installed or generated files, and files that aren't text.
SKIPPED_FOLDERS = {
    "node_modules",
    "cdk.out",
    "dist",
    "coverage",
    "runs",
    "__pycache__",
}
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".zip"}
# Hiragana, katakana, CJK ideographs, Hangul, and full-width forms.
CJK = re.compile(
    "[\\u3000-\\u30ff\\u3400-\\u4dbf\\u4e00-\\u9fff\\uac00-\\ud7af\\uf900-\\ufaff\\uff00-\\uffef]"
)


def attributes_of(report: str) -> dict[str, object]:
    """Return the attribute values in the metadata file of a report."""
    content = json.loads((REPORTS_DIR / f"{report}.txt.metadata.json").read_text())
    values: dict[str, object] = {}
    for name, attribute in content["metadataAttributes"].items():
        value = attribute["value"]
        values[name] = (
            value["stringListValue"]
            if value["type"] == "STRING_LIST"
            else value["stringValue"]
        )
    return values


def sample_files() -> list[Path]:
    """Return the text files of the sample, without installed or generated ones."""
    files = []
    for path in sorted(ROOT.rglob("*")):
        parts = path.relative_to(ROOT).parts
        if any(part in SKIPPED_FOLDERS or part.startswith(".") for part in parts[:-1]):
            continue
        if path.is_file() and path.suffix not in BINARY_SUFFIXES:
            files.append(path)
    return files


def test_the_committed_files_are_what_the_generator_writes() -> None:
    files = build_dataset.render()
    assert len(files) == 101
    for path, content in files.items():
        assert path.read_text(encoding="ascii") == content, path.name


def test_the_reports_folder_holds_only_reports_and_their_metadata_files() -> None:
    names = sorted(path.name for path in REPORTS_DIR.iterdir())
    reports = [f"report-{number:02d}.txt" for number in range(1, 51)]
    assert names == sorted(reports + [f"{name}.metadata.json" for name in reports])


def test_the_dataset_is_ascii_only() -> None:
    for path in [*REPORTS_DIR.iterdir(), ROOT / "data" / "questions.json"]:
        assert path.read_bytes().isascii(), path.name


def test_no_file_of_the_sample_has_japanese_chinese_or_korean_text() -> None:
    files = sample_files()
    assert len(files) > 100
    found = [
        str(path.relative_to(ROOT))
        for path in files
        if CJK.search(path.read_text(encoding="utf-8", errors="ignore"))
    ]
    assert found == []


def test_every_report_has_the_six_attributes_with_the_documented_types() -> None:
    for number in range(1, 51):
        report = f"report-{number:02d}"
        attributes = attributes_of(report)
        assert set(attributes) == ATTRIBUTES, report
        assert isinstance(attributes["projects"], list), report
        assert attributes["doc_id"] == f"DOC-{1000 + number}", report


def test_no_report_has_more_list_values_than_a_document_can_ingest() -> None:
    # A document with more than ten values in a STRING_LIST attribute isn't ingested.
    for number in range(1, 51):
        projects = attributes_of(f"report-{number:02d}")["projects"]
        assert isinstance(projects, list)
        assert 1 <= len(projects) <= 10


def test_the_attribute_values_are_spread_as_the_readme_says() -> None:
    documents = build_dataset.build_documents()

    def counts(field: str) -> dict[str, int]:
        return dict(collections.Counter(document[field] for document in documents))

    assert set(counts("author").values()) == {5}
    assert len(counts("author")) == 10
    assert set(counts("product_model").values()) == {10}
    assert counts("status") == {"approved": 17, "draft": 17, "archived": 16}
    assert counts("department") == {"Field Service": 20, "Quality": 15, "Research": 15}
    projects = collections.Counter(
        project for document in documents for project in document["project_names"]
    )
    assert set(projects.values()) == {6}
    assert len(projects) == 10
    assert sum(len(document["project_names"]) == 2 for document in documents) == 10


def test_attribute_values_are_not_in_the_text_of_their_own_report() -> None:
    # The sample works only if a report's text doesn't name its own attributes. The one
    # exception is report-39, whose text compares its product model with another one.
    for document in build_dataset.build_documents():
        body = document["body"]
        values = [
            document["author"],
            document["department"],
            document["doc_id"],
            *document["projects"],
        ]
        if document["id"] != "report-39":
            values.append(document["product_model"])
        for value in values:
            assert value not in body, (document["id"], value)


def test_two_reports_name_an_attribute_value_of_other_reports() -> None:
    documents = {doc["id"]: doc for doc in build_dataset.build_documents()}
    names_an_author = documents["report-37"]
    assert "Mary Major" in names_an_author["body"]
    assert names_an_author["author"] == "Martha Rivera"
    names_a_model = documents["report-39"]
    assert "XR-350" in names_a_model["body"]
    assert names_a_model["product_model"] == "XR-200"
    assert names_a_model["department"] == "Quality"


def test_the_quality_department_has_three_reports_about_the_xr_350() -> None:
    # The filter example of 05_filter.py counts on these three reports.
    reports = [
        document["id"]
        for document in build_dataset.build_documents()
        if document["department"] == "Quality" and document["product_model"] == "XR-350"
    ]
    assert reports == ["report-15", "report-27", "report-40"]


def test_the_question_set_has_thirty_questions_in_seven_groups() -> None:
    questions = json.loads((ROOT / "data" / "questions.json").read_text())["questions"]
    assert len(questions) == 30
    assert len({question["id"] for question in questions}) == 30
    assert len({question["text"] for question in questions}) == 30
    groups = collections.Counter(question["group"] for question in questions)
    assert groups == {
        "author": 3,
        "model": 3,
        "project": 3,
        "status": 3,
        "combined": 3,
        "control": 5,
        "variant": 10,
    }


def test_every_question_names_reports_that_exist() -> None:
    questions = json.loads((ROOT / "data" / "questions.json").read_text())["questions"]
    for question in questions:
        assert question["expected"], question["id"]
        assert len(set(question["expected"])) == len(question["expected"])
        for report in question["expected"]:
            assert (REPORTS_DIR / f"{report}.txt").is_file(), (question["id"], report)
        assert bool(question.get("note")) == (question["group"] == "variant")


def test_the_most_that_the_attribute_questions_can_score_is_sixty_six() -> None:
    questions = json.loads((ROOT / "data" / "questions.json").read_text())["questions"]
    named = [q for q in questions if q["group"] not in ("control", "variant")]
    assert sum(min(5, len(question["expected"])) for question in named) == 66


def test_check_fails_when_a_committed_file_is_out_of_date(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(build_dataset, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(build_dataset, "QUESTIONS_FILE", tmp_path / "questions.json")
    monkeypatch.setattr(build_dataset, "HERE", tmp_path)

    monkeypatch.setattr("sys.argv", ["build_dataset.py"])
    build_dataset.main()
    assert len(list((tmp_path / "reports").iterdir())) == 100

    monkeypatch.setattr("sys.argv", ["build_dataset.py", "--check"])
    build_dataset.main()
    assert "101 files are up to date." in capsys.readouterr().out

    (tmp_path / "reports" / "report-02.txt").write_text("changed\n")
    (tmp_path / "reports" / "report-51.txt").write_text("extra\n")
    with pytest.raises(SystemExit) as stopped:
        build_dataset.main()
    assert "report-02.txt, report-51.txt" in str(stopped.value)
