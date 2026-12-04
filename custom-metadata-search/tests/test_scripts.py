"""Tests for the numbered scripts."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import boto3
import common
import pytest
from botocore.stub import Stubber

from tests.conftest import load_script

sync = load_script("01_sync.py")
measure = load_script("02_measure.py")
make_searchable = load_script("03_make_searchable.py")
ask = load_script("04_ask.py")
filter_script = load_script("05_filter.py")

KB, DS, JOB = "1234567890", "ABCDEFGHIJ", "KLMNOPQRST"
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
IDS = {"knowledgeBaseId": KB, "dataSourceId": DS}
ROLE = "arn:aws:iam::123456789012:role/knowledge-base"
CONFIGURATION = {
    "type": "MANAGED",
    "managedKnowledgeBaseConfiguration": {"embeddingModelType": "MANAGED"},
}


def job(status: str, **extra: Any) -> dict[str, Any]:
    return {
        "ingestionJob": {
            **IDS,
            "ingestionJobId": JOB,
            "status": status,
            "startedAt": NOW,
            "updatedAt": NOW,
            "statistics": {
                "numberOfDocumentsScanned": 50,
                "numberOfMetadataDocumentsScanned": 50,
                "numberOfNewDocumentsIndexed": 50,
            },
            **extra,
        }
    }


def knowledge_base(
    status: str = "ACTIVE", fields: list[dict[str, str]] | None = None, **extra: Any
) -> dict[str, Any]:
    return {
        "knowledgeBase": {
            "knowledgeBaseId": KB,
            "name": "custom-metadata-search-kb",
            "knowledgeBaseArn": f"arn:aws:bedrock:us-east-1:123456789012:knowledge-base/{KB}",
            "roleArn": ROLE,
            "knowledgeBaseConfiguration": CONFIGURATION,
            "status": status,
            "createdAt": NOW,
            "updatedAt": NOW,
            **({"metadataConfigurations": fields} if fields is not None else {}),
            **extra,
        }
    }


def question_result(
    question_id: str,
    group: str,
    relevant: int,
    possible: int,
    returned: list[str],
    note: str = "",
) -> common.QuestionResult:
    return common.QuestionResult(
        id=question_id,
        group=group,
        text=f"question {question_id}",
        note=note,
        expected=returned[:relevant],
        returned=returned,
        scores=[],
        relevant=relevant,
        possible=possible,
    )


# ---------------------------------------------------------------- 01_sync.py


@pytest.mark.usefixtures("no_sleep")
def test_waits_for_the_ingestion_job_that_cdk_deploy_started(
    capsys: pytest.CaptureFixture[str],
) -> None:
    agent = boto3.client("bedrock-agent")
    with Stubber(agent) as stub:
        stub.add_response(
            "list_ingestion_jobs",
            {"ingestionJobSummaries": [job("IN_PROGRESS")["ingestionJob"]]},
            {
                **IDS,
                "sortBy": {"attribute": "STARTED_AT", "order": "DESCENDING"},
                "maxResults": 1,
            },
        )
        stub.add_response(
            "get_ingestion_job", job("IN_PROGRESS"), {**IDS, "ingestionJobId": JOB}
        )
        stub.add_response(
            "get_ingestion_job", job("COMPLETE"), {**IDS, "ingestionJobId": JOB}
        )
        finished = sync.wait_for_sync(agent, KB, DS, start=False)
        stub.assert_no_pending_responses()
    assert finished["status"] == "COMPLETE"
    out = capsys.readouterr().out
    assert f"Ingestion job {JOB}" in out
    assert "Scanned 50 documents and 50 metadata files, indexed 50, failed 0" in out


def test_start_begins_a_new_ingestion_job() -> None:
    agent = boto3.client("bedrock-agent")
    with Stubber(agent) as stub:
        # No list_ingestion_jobs call: --start doesn't wait for the latest job.
        stub.add_response("start_ingestion_job", job("STARTING"), IDS)
        stub.add_response(
            "get_ingestion_job", job("COMPLETE"), {**IDS, "ingestionJobId": JOB}
        )
        sync.wait_for_sync(agent, KB, DS, start=True)
        stub.assert_no_pending_responses()


def test_a_first_sync_starts_when_there_is_no_ingestion_job_yet() -> None:
    agent = boto3.client("bedrock-agent")
    with Stubber(agent) as stub:
        stub.add_response("list_ingestion_jobs", {"ingestionJobSummaries": []})
        stub.add_response("start_ingestion_job", job("STARTING"), IDS)
        stub.add_response("get_ingestion_job", job("COMPLETE"))
        sync.wait_for_sync(agent, KB, DS, start=False)
        stub.assert_no_pending_responses()


def test_a_failed_ingestion_job_stops_the_script() -> None:
    agent = boto3.client("bedrock-agent")
    with Stubber(agent) as stub:
        stub.add_response("start_ingestion_job", job("STARTING"), IDS)
        stub.add_response("get_ingestion_job", job("FAILED"))
        with pytest.raises(SystemExit) as stopped:
            sync.wait_for_sync(agent, KB, DS, start=True)
    assert "ingestion job is FAILED" in str(stopped.value)


def run_sync_main(monkeypatch: pytest.MonkeyPatch, finished: dict[str, Any]) -> None:
    monkeypatch.setattr(sys, "argv", ["01_sync.py"])
    monkeypatch.setattr(
        common,
        "stack_outputs",
        lambda *_: {"KnowledgeBaseId": KB, "DataSourceId": DS, "BucketName": "b"},
    )
    monkeypatch.setattr(sync, "wait_for_sync", lambda *_, **__: finished)
    sync.main()


def test_a_partial_failure_stops_the_script_with_the_reasons(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The job is COMPLETE, and only failureReasons says that a document was left out.
    finished = job("COMPLETE", failureReasons=["report-51.txt: too many list values"])
    with pytest.raises(SystemExit) as stopped:
        run_sync_main(monkeypatch, finished["ingestionJob"])
    assert "Some documents weren't ingested" in str(stopped.value)
    assert "failure: report-51.txt: too many list values" in capsys.readouterr().out


def test_a_clean_sync_points_to_the_next_step(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run_sync_main(monkeypatch, job("COMPLETE")["ingestionJob"])
    assert (
        "Next: uv run scripts/02_measure.py --save baseline" in capsys.readouterr().out
    )


def test_sync_needs_the_stack_for_the_data_source_id(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["01_sync.py", "--kb-id", KB])
    with pytest.raises(SystemExit):
        sync.main()
    assert "the data source ID comes from the stack" in capsys.readouterr().err


# ---------------------------------------------------------------- 02_measure.py


@pytest.mark.usefixtures("no_sleep")
def test_until_stable_stops_when_two_runs_return_the_same_reports(
    capsys: pytest.CaptureFixture[str],
) -> None:
    runs = iter(
        [
            [
                question_result(
                    "Q01", "author", 2, 5, ["report-37", "report-01", "report-02"]
                )
            ],
            [
                question_result(
                    "Q01", "author", 4, 5, ["report-37", "report-05", "report-03"]
                )
            ],
            [
                question_result(
                    "Q01", "author", 4, 5, ["report-37", "report-05", "report-03"]
                )
            ],
        ]
    )
    results = measure.run_until_stable(lambda: next(runs))
    assert results[0].relevant == 4
    out = capsys.readouterr().out
    assert "1 question(s) returned different reports than the run before" in out
    assert "runs 2 and 3 returned the same reports" in out


@pytest.mark.usefixtures("no_sleep")
def test_until_stable_gives_up_and_shows_the_last_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    counter = iter(range(100))

    def run() -> list[common.QuestionResult]:
        return [question_result("Q01", "author", 0, 5, [f"report-{next(counter):02d}"])]

    results = measure.run_until_stable(run, max_runs=3)
    assert results[0].returned == ["report-02"]
    assert "still changed after 3 runs" in capsys.readouterr().out


def test_the_tables_show_before_and_after(capsys: pytest.CaptureFixture[str]) -> None:
    before = [
        question_result("Q01", "author", 0, 5, []),
        question_result("C01", "control", 1, 1, ["report-01"]),
        question_result("V01", "variant", 0, 5, [], note="Lowercase"),
    ]
    after = [
        question_result("Q01", "author", 4, 5, ["report-01"] * 4),
        question_result("C01", "control", 1, 1, ["report-01"]),
        question_result("V01", "variant", 4, 5, ["report-01"] * 4, note="Lowercase"),
    ]
    measure.print_groups(after, before)
    measure.print_variants(after, before)
    lines = [" ".join(line.split()) for line in capsys.readouterr().out.splitlines()]
    assert "Questions Before After" in lines
    assert "Author (1) 0/5 4/5" in lines
    assert "All questions that name an attribute (1) 0/5 4/5" in lines
    assert "Control questions about report content (1) 1/1 1/1" in lines
    assert "Question What changed Before After" in lines
    assert "question V01 Lowercase 0/5 4/5" in lines


def test_the_tables_of_one_run_have_one_column(
    capsys: pytest.CaptureFixture[str],
) -> None:
    results = [
        question_result("Q01", "author", 4, 5, ["report-01"] * 4),
        question_result("V01", "variant", 4, 5, ["report-01"] * 4, note="Lowercase"),
    ]
    measure.print_groups(results, None)
    measure.print_variants(results, None)
    measure.print_details(results)
    lines = [" ".join(line.split()) for line in capsys.readouterr().out.splitlines()]
    assert "Questions Relevant" in lines
    assert "Author (1) 4/5" in lines
    assert "question V01 Lowercase 4/5" in lines
    assert "Q01 4/5 question Q01" in lines
    assert "01* 01* 01* 01*" in lines


def test_measure_runs_one_group_saves_and_compares(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(common, "RUNS_DIR", tmp_path / "runs")
    fields = [{"name": "author", "type": "STRING", "searchability": "ENABLED"}]
    monkeypatch.setattr(
        common,
        "get_knowledge_base",
        lambda *_: knowledge_base(fields=fields)["knowledgeBase"],
    )
    sent: list[str] = []

    def fake_run(
        _runtime: Any, _kb: str, questions: Any
    ) -> list[common.QuestionResult]:
        sent.extend(question["id"] for question in questions)
        return [
            question_result(q["id"], q["group"], 1, 1, ["report-01"]) for q in questions
        ]

    monkeypatch.setattr(common, "run_questions", fake_run)
    common.save_run("baseline", [], [question_result("C01", "control", 0, 1, [])])
    monkeypatch.setattr(
        sys,
        "argv",
        ["02_measure.py", "--kb-id", KB, "--group", "control", "--compare", "baseline",
         "--save", "after"],
    )  # fmt: skip
    measure.main()

    assert sent == ["C01", "C02", "C03", "C04", "C05"]
    out = capsys.readouterr().out
    assert "Searchable fields: author" in out
    assert "Before: baseline (searchable fields: none)" in out
    # The saved run has one of the five questions, so only that one is compared.
    lines = [" ".join(line.split()) for line in out.splitlines()]
    assert "Control questions about report content (5) 0/1 5/5" in lines
    saved = json.loads((tmp_path / "runs" / "after.json").read_text())
    assert saved["searchableFields"] == ["author"]
    assert [item["id"] for item in saved["results"]] == sent


# ---------------------------------------------------------------- 03_make_searchable.py


def test_merged_configurations_keep_the_current_fields() -> None:
    current = [
        {"name": "department", "type": "STRING", "searchability": "DISABLED"},
        {"name": "author", "type": "STRING", "searchability": "DISABLED"},
    ]
    assert make_searchable.merged_configurations(current, common.SEARCHABLE_FIELDS) == [
        {"name": "department", "type": "STRING", "searchability": "DISABLED"},
        {"name": "author", "type": "STRING", "searchability": "ENABLED"},
        {"name": "product_model", "type": "STRING", "searchability": "ENABLED"},
        {"name": "projects", "type": "STRING_LIST", "searchability": "ENABLED"},
        {"name": "status", "type": "STRING", "searchability": "ENABLED"},
    ]


def test_merged_configurations_refuse_to_change_a_type() -> None:
    current = [{"name": "projects", "type": "STRING", "searchability": "ENABLED"}]
    with pytest.raises(SystemExit) as stopped:
        make_searchable.merged_configurations(current, common.SEARCHABLE_FIELDS)
    assert "projects is already a STRING field" in str(stopped.value)


@pytest.mark.usefixtures("no_sleep")
def test_update_sends_the_settings_of_the_knowledge_base_back_with_the_fields() -> None:
    agent = boto3.client("bedrock-agent")
    with Stubber(agent) as stub:
        stub.add_response(
            "get_knowledge_base",
            knowledge_base(description="Monthly service reports"),
            {"knowledgeBaseId": KB},
        )
        stub.add_response(
            "update_knowledge_base",
            knowledge_base("UPDATING"),
            {
                "knowledgeBaseId": KB,
                "name": "custom-metadata-search-kb",
                "description": "Monthly service reports",
                "roleArn": ROLE,
                "knowledgeBaseConfiguration": CONFIGURATION,
                "metadataConfigurations": common.SEARCHABLE_FIELDS,
            },
        )
        stub.add_response("get_knowledge_base", knowledge_base("UPDATING"))
        stub.add_response(
            "get_knowledge_base", knowledge_base(fields=common.SEARCHABLE_FIELDS)
        )
        updated = make_searchable.update_metadata_configurations(
            agent, KB, common.SEARCHABLE_FIELDS
        )
        stub.assert_no_pending_responses()
    assert common.searchable_fields(updated) == [
        "author",
        "product_model",
        "projects",
        "status",
    ]


@pytest.mark.usefixtures("no_sleep")
def test_an_empty_list_removes_every_field_and_no_description_is_sent() -> None:
    agent = boto3.client("bedrock-agent")
    with Stubber(agent) as stub:
        stub.add_response(
            "get_knowledge_base", knowledge_base(fields=common.SEARCHABLE_FIELDS)
        )
        stub.add_response(
            "update_knowledge_base",
            knowledge_base("UPDATING"),
            {
                "knowledgeBaseId": KB,
                "name": "custom-metadata-search-kb",
                "roleArn": ROLE,
                "knowledgeBaseConfiguration": CONFIGURATION,
                "metadataConfigurations": [],
            },
        )
        stub.add_response("get_knowledge_base", knowledge_base(fields=[]))
        make_searchable.update_metadata_configurations(agent, KB, [])
        stub.assert_no_pending_responses()


@pytest.mark.usefixtures("no_sleep")
def test_an_update_that_cannot_be_applied_stops_with_the_failure_reasons() -> None:
    agent = boto3.client("bedrock-agent")
    with Stubber(agent) as stub:
        stub.add_response("get_knowledge_base", knowledge_base())
        stub.add_response("update_knowledge_base", knowledge_base("UPDATING"))
        stub.add_response(
            "get_knowledge_base",
            knowledge_base(
                "UPDATE_UNSUCCESSFUL",
                failureReasons=["The type of a field can't change"],
            ),
        )
        with pytest.raises(SystemExit) as stopped:
            make_searchable.update_metadata_configurations(agent, KB, [])
    assert "knowledge base is UPDATE_UNSUCCESSFUL" in str(stopped.value)
    assert "The type of a field can't change" in str(stopped.value)


def run_make_searchable(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str]
) -> list[dict[str, str]]:
    sent: list[list[dict[str, str]]] = []
    current = [{"name": "department", "type": "STRING", "searchability": "ENABLED"}]
    monkeypatch.setattr(
        common,
        "get_knowledge_base",
        lambda *_: knowledge_base(fields=current)["knowledgeBase"],
    )

    def fake_update(_agent: Any, _kb: str, configurations: Any) -> dict[str, Any]:
        sent.append(list(configurations))
        updated: dict[str, Any] = knowledge_base(fields=list(configurations))[
            "knowledgeBase"
        ]
        return updated

    monkeypatch.setattr(make_searchable, "update_metadata_configurations", fake_update)
    monkeypatch.setattr(
        sys, "argv", ["03_make_searchable.py", "--kb-id", KB, *arguments]
    )
    make_searchable.main()
    return sent[0]


def test_the_default_adds_the_four_fields_to_the_current_ones(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sent = run_make_searchable(monkeypatch, [])
    assert [item["name"] for item in sent] == [
        "department",
        "author",
        "product_model",
        "projects",
        "status",
    ]
    out = capsys.readouterr().out
    assert "projects        STRING_LIST  ENABLED" in out
    assert "02_measure.py --until-stable --compare baseline" in out


def test_reset_sends_an_empty_list(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_make_searchable(monkeypatch, ["--reset"]) == []
    assert "  none" in capsys.readouterr().out


# ---------------------------------------------------------------- 04_ask.py and 05_filter.py


def test_ask_sends_the_default_question_and_reports_the_searches(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        common, "get_knowledge_base", lambda *_: knowledge_base()["knowledgeBase"]
    )
    runtime = boto3.client("bedrock-agent-runtime")
    monkeypatch.setattr(boto3.Session, "client", lambda *_, **__: runtime)
    document = "s3://amzn-s3-demo-bucket/reports/report-02.txt"
    events = [
        {
            "traceEvent": {
                "attributes": {
                    "step": "SpeculativeRetrieval",
                    "status": "SUCCEEDED",
                    "retrievalResponse": [{"metadata": {"_document_id": document}}],
                }
            }
        },
        {
            "result": {
                "generatedResponse": {
                    "answer": "Mary Major wrote report-02.",
                    "citations": [
                        {
                            "startIndex": 0,
                            "endIndex": 5,
                            "references": [{"resultIndex": 0}],
                        }
                    ],
                },
                "results": [{"metadata": {"_document_id": document}}],
            }
        },
    ]
    requests: list[dict[str, Any]] = []

    def fake_stream(**request: Any) -> dict[str, Any]:
        requests.append(request)
        return {"ResponseMetadata": {"RequestId": "request-1234"}, "stream": events}

    monkeypatch.setattr(runtime, "agentic_retrieve_stream", fake_stream)
    monkeypatch.setattr(
        sys, "argv", ["04_ask.py", "--kb-id", KB, "--department", "Quality"]
    )
    ask.main()

    assert requests == [
        common.agentic_request(
            KB, ask.DEFAULT_QUESTION, common.department_filter("Quality")
        )
    ]
    out = capsys.readouterr().out
    assert "Searchable fields: none" in out
    assert "Searches: 1" in out
    assert "Cited reports: report-02" in out
    assert "Request ID: request-1234" in out


def test_reports_of_department_reads_the_metadata_files() -> None:
    quality = filter_script.reports_of_department("Quality")
    assert len(quality) == 15
    assert {"report-15", "report-27", "report-40"} <= quality
    assert filter_script.reports_of_department("Sales") == set()


def test_filter_counts_the_relevant_reports_of_the_department(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        common,
        "get_knowledge_base",
        lambda *_: knowledge_base(fields=common.SEARCHABLE_FIELDS)["knowledgeBase"],
    )
    calls: list[tuple[str, Any]] = []

    def fake_retrieve(
        _runtime: Any, _kb: str, question: str, metadata_filter: Any = None
    ) -> list[dict[str, Any]]:
        calls.append((question, metadata_filter))
        return [
            {
                "documentId": f"s3://amzn-s3-demo-bucket/reports/{report}.txt",
                "score": 0.5,
                "metadata": {"department": "Quality"},
            }
            for report in (
                "report-39",
                "report-15",
                "report-40",
                "report-27",
                "report-14",
            )
        ]

    monkeypatch.setattr(common, "retrieve", fake_retrieve)
    monkeypatch.setattr(sys, "argv", ["05_filter.py", "--kb-id", KB])
    filter_script.main()

    assert calls == [
        (
            "service report for the XR-350",
            {"equals": {"key": "department", "value": "Quality"}},
        )
    ]
    out = capsys.readouterr().out
    assert 'Filter: {"equals": {"key": "department", "value": "Quality"}}' in out
    assert (
        "3 of the 3 relevant reports of the Quality department are in the results: "
        "report-15, report-27, report-40"
    ) in out
