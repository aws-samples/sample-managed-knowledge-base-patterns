"""Tests for the helpers that the scripts share."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import boto3
import common
import pytest
from botocore.exceptions import ClientError
from botocore.model import Shape
from botocore.stub import Stubber
from botocore.validate import validate_parameters

from tests.conftest import ROOT

KB = "1234567890"
BUCKET = "amzn-s3-demo-bucket"
FIXTURE = json.loads((ROOT / "tests" / "fixtures" / "scoring.json").read_text())


def result(report: str, score: float = 0.5, **metadata: Any) -> dict[str, Any]:
    """Return a retrieval result for a report, as Retrieve returns it."""
    return {
        "content": {"text": "Monthly service report."},
        "documentId": f"s3://{BUCKET}/reports/{report}.txt",
        "score": score,
        "metadata": metadata,
    }


def retrieve_parameters(question: str, **search: Any) -> dict[str, Any]:
    return {
        "knowledgeBaseId": KB,
        "retrievalQuery": {"text": question},
        "retrievalConfiguration": {
            "managedSearchConfiguration": {"numberOfResults": 5, **search}
        },
    }


def trace(step: str, status: str, **attributes: Any) -> dict[str, Any]:
    return {
        "traceEvent": {"attributes": {"step": step, "status": status, **attributes}}
    }


def retrieved(*reports: str) -> list[dict[str, Any]]:
    return [
        {"metadata": {"_document_id": f"s3://{BUCKET}/reports/{report}.txt"}}
        for report in reports
    ]


def input_shape(client: Any, operation: str) -> Shape:
    """Return the request shape of an operation in the Boto3 service model."""
    shape = client.meta.service_model.operation_model(operation).input_shape
    assert shape is not None
    return shape  # type: ignore[no-any-return]


# ---------------------------------------------------------------- session and stack


def test_make_session_falls_back_to_aws_region(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AWS_DEFAULT_REGION")
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    assert common.make_session().region_name == "us-west-2"


def test_make_session_stops_without_a_region(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AWS_DEFAULT_REGION")
    with pytest.raises(SystemExit) as stopped:
        common.make_session()
    assert "Set a Region first" in str(stopped.value)


def test_stack_outputs_returns_the_outputs_by_name() -> None:
    cloudformation = boto3.client("cloudformation")
    outputs = {
        "KnowledgeBaseId": KB,
        "DataSourceId": "ABCDEFGHIJ",
        "BucketName": BUCKET,
    }
    with Stubber(cloudformation) as stub:
        stub.add_response(
            "describe_stacks",
            {
                "Stacks": [
                    {
                        "StackName": "custom-metadata-search",
                        "CreationTime": "2026-01-01T00:00:00Z",
                        "StackStatus": "CREATE_COMPLETE",
                        "Outputs": [
                            {"OutputKey": key, "OutputValue": value}
                            for key, value in outputs.items()
                        ],
                    }
                ]
            },
            {"StackName": "custom-metadata-search"},
        )
        assert common.stack_outputs(cloudformation, "custom-metadata-search") == outputs


def test_stack_outputs_stops_with_a_hint_when_the_stack_is_missing() -> None:
    cloudformation = boto3.client("cloudformation")
    with Stubber(cloudformation) as stub:
        stub.add_client_error(
            "describe_stacks",
            "ValidationError",
            "Stack with id custom-metadata-search does not exist",
        )
        with pytest.raises(SystemExit) as stopped:
            common.stack_outputs(cloudformation, "custom-metadata-search")
    assert "isn't deployed in us-east-1" in str(stopped.value)


def test_stack_outputs_stops_when_it_is_another_stack() -> None:
    cloudformation = boto3.client("cloudformation")
    with Stubber(cloudformation) as stub:
        stub.add_response(
            "describe_stacks",
            {
                "Stacks": [
                    {
                        "StackName": "other",
                        "CreationTime": "2026-01-01T00:00:00Z",
                        "StackStatus": "CREATE_COMPLETE",
                    }
                ]
            },
        )
        with pytest.raises(SystemExit) as stopped:
            common.stack_outputs(cloudformation, "other")
    assert "KnowledgeBaseId, DataSourceId, BucketName" in str(stopped.value)


def test_stack_outputs_raises_other_errors() -> None:
    cloudformation = boto3.client("cloudformation")
    with Stubber(cloudformation) as stub:
        stub.add_client_error("describe_stacks", "AccessDenied", "not allowed")
        with pytest.raises(ClientError):
            common.stack_outputs(cloudformation, "custom-metadata-search")


def test_kb_id_argument_skips_the_stack() -> None:
    parser = argparse.ArgumentParser()
    common.add_stack_arguments(parser)
    args = parser.parse_args(["--kb-id", KB])
    # The session is never used, so no client is created and no call is made.
    assert common.knowledge_base_id(boto3.Session(), args) == KB


@pytest.mark.usefixtures("no_sleep")
def test_wait_until_returns_the_detail_of_the_done_status(
    capsys: pytest.CaptureFixture[str],
) -> None:
    statuses = iter([("UPDATING", 1), ("UPDATING", 2), ("ACTIVE", 3)])
    assert common.wait_until(lambda: next(statuses), label="kb", done={"ACTIVE"}) == 3
    assert capsys.readouterr().out.count("kb: UPDATING") == 2


def test_wait_until_stops_on_a_failed_status() -> None:
    with pytest.raises(SystemExit) as stopped:
        common.wait_until(
            lambda: ("UPDATE_UNSUCCESSFUL", "the type can't change"),
            label="knowledge base",
            done={"ACTIVE"},
            failed={"UPDATE_UNSUCCESSFUL"},
        )
    assert "UPDATE_UNSUCCESSFUL: the type can't change" in str(stopped.value)


@pytest.mark.usefixtures("no_sleep")
def test_wait_until_stops_after_the_timeout() -> None:
    with pytest.raises(SystemExit) as stopped:
        common.wait_until(
            lambda: ("UPDATING", None), label="kb", done={"ACTIVE"}, timeout=-1
        )
    assert "Stopped waiting for kb" in str(stopped.value)


# ---------------------------------------------------------------- knowledge base


def test_searchable_fields_lists_only_the_enabled_ones() -> None:
    knowledge_base = {
        "metadataConfigurations": [
            {"name": "author", "type": "STRING", "searchability": "ENABLED"},
            {"name": "status", "type": "STRING", "searchability": "DISABLED"},
            {"name": "projects", "type": "STRING_LIST", "searchability": "ENABLED"},
        ]
    }
    assert common.searchable_fields(knowledge_base) == ["author", "projects"]
    assert common.searchable_fields({}) == []


def test_the_fields_to_make_searchable_pass_parameter_validation() -> None:
    # The request shape of the blog post, checked against the Boto3 service model.
    agent = boto3.client("bedrock-agent")
    shape = input_shape(agent, "UpdateKnowledgeBase")
    validate_parameters(
        {
            "knowledgeBaseId": KB,
            "name": "custom-metadata-search-kb",
            "roleArn": "arn:aws:iam::123456789012:role/knowledge-base",
            "knowledgeBaseConfiguration": {
                "type": "MANAGED",
                "managedKnowledgeBaseConfiguration": {"embeddingModelType": "MANAGED"},
            },
            "metadataConfigurations": common.SEARCHABLE_FIELDS,
        },
        shape,
    )
    assert [field["name"] for field in common.SEARCHABLE_FIELDS] == [
        "author",
        "product_model",
        "projects",
        "status",
    ]
    assert {f["name"]: f["type"] for f in common.SEARCHABLE_FIELDS}["projects"] == (
        "STRING_LIST"
    )


# ---------------------------------------------------------------- questions and scores


@pytest.mark.parametrize(
    "case", FIXTURE["reportIds"], ids=lambda case: case["reportId"]
)
def test_report_id_names_the_file_without_folder_and_extension(
    case: dict[str, str],
) -> None:
    # The same cases as backend/src/knowledge-base.test.ts, so both languages agree.
    assert common.report_id(case["documentId"]) == case["reportId"]


@pytest.mark.parametrize("case", FIXTURE["scores"], ids=lambda case: case["name"])
def test_score_counts_the_relevant_reports_in_the_top_five(
    case: dict[str, Any],
) -> None:
    # The same cases as frontend/src/evaluation/scoring.test.ts.
    assert common.score(case["expected"], case["returned"]) == (
        case["relevant"],
        case["possible"],
    )


def test_retrieve_asks_for_five_results_and_no_filter() -> None:
    runtime = boto3.client("bedrock-agent-runtime")
    with Stubber(runtime) as stub:
        stub.add_response(
            "retrieve",
            {"retrievalResults": [result("report-02", author="Mary Major")]},
            retrieve_parameters("reports written by Mary Major"),
        )
        results = common.retrieve(runtime, KB, "reports written by Mary Major")
        stub.assert_no_pending_responses()
    assert results[0]["documentId"].endswith("report-02.txt")


def test_retrieve_sends_the_metadata_filter() -> None:
    runtime = boto3.client("bedrock-agent-runtime")
    metadata_filter = common.department_filter("Quality")
    assert metadata_filter == {"equals": {"key": "department", "value": "Quality"}}
    with Stubber(runtime) as stub:
        stub.add_response(
            "retrieve",
            {"retrievalResults": []},
            retrieve_parameters(
                "service report for the XR-350", filter=metadata_filter
            ),
        )
        assert (
            common.retrieve(
                runtime, KB, "service report for the XR-350", metadata_filter
            )
            == []
        )
        stub.assert_no_pending_responses()


def test_run_questions_scores_each_question() -> None:
    questions = [
        {
            "id": "Q01",
            "group": "author",
            "text": "reports written by Mary Major",
            "expected": ["report-01", "report-02"],
        },
        {
            "id": "V09",
            "group": "variant",
            "text": "Line 4 retrofit update",
            "note": "Formal project name, not stored",
            "expected": ["report-06"],
        },
    ]
    runtime = boto3.client("bedrock-agent-runtime")
    with Stubber(runtime) as stub:
        stub.add_response(
            "retrieve",
            {
                "retrievalResults": [
                    result("report-37", 0.83),
                    result("report-02", 0.72),
                ]
            },
            retrieve_parameters("reports written by Mary Major"),
        )
        stub.add_response(
            "retrieve",
            {"retrievalResults": [result("report-04", 0.2)]},
            retrieve_parameters("Line 4 retrofit update"),
        )
        results = common.run_questions(runtime, KB, questions)
        stub.assert_no_pending_responses()
    first, second = results
    assert (first.returned, first.scores) == (["report-37", "report-02"], [0.83, 0.72])
    assert (first.relevant, first.possible, first.note) == (1, 2, "")
    assert (second.relevant, second.possible) == (0, 1)
    assert second.note == "Formal project name, not stored"


def question_result(
    question_id: str, group: str, relevant: int, possible: int, returned: list[str]
) -> common.QuestionResult:
    return common.QuestionResult(
        id=question_id,
        group=group,
        text=f"question {question_id}",
        note="",
        expected=[],
        returned=returned,
        scores=[],
        relevant=relevant,
        possible=possible,
    )


def test_group_rows_add_up_the_groups_in_the_order_of_the_blog_post() -> None:
    results = [
        question_result("Q01", "author", 4, 5, []),
        question_result("Q02", "author", 5, 5, []),
        question_result("Q04", "model", 4, 5, []),
        question_result("Q13", "combined", 1, 1, []),
        question_result("C01", "control", 1, 1, []),
        question_result("V01", "variant", 4, 5, []),
    ]
    assert common.group_rows(results) == [
        ("author", "Author (2)", "9/10"),
        ("model", "Product model (1)", "4/5"),
        ("combined", "Combination of attributes (1)", "1/1"),
        ("attributes", "All questions that name an attribute (4)", "14/16"),
        ("control", "Control questions about report content (1)", "1/1"),
    ]
    assert common.group_rows(results[-1:]) == []


def test_same_reports_compares_the_reports_and_their_order() -> None:
    first = [question_result("Q01", "author", 1, 1, ["report-01", "report-02"])]
    same = [question_result("Q01", "author", 1, 1, ["report-01", "report-02"])]
    reordered = [question_result("Q01", "author", 1, 1, ["report-02", "report-01"])]
    assert common.same_reports(first, same)
    assert not common.same_reports(first, reordered)


def test_a_saved_run_loads_with_its_searchable_fields(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(common, "RUNS_DIR", tmp_path / "runs")
    results = [question_result("Q01", "author", 4, 5, ["report-37", "report-05"])]
    path = common.save_run("baseline", ["author"], results)
    assert path == tmp_path / "runs" / "baseline.json"
    assert common.load_run("baseline") == (["author"], results)


def test_load_run_stops_with_a_hint_when_the_run_is_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(common, "RUNS_DIR", tmp_path)
    with pytest.raises(SystemExit) as stopped:
        common.load_run("baseline")
    assert "uv run scripts/02_measure.py --save baseline" in str(stopped.value)


# ---------------------------------------------------------------- agentic retrieval


def test_agentic_request_sends_managed_models_and_passes_validation() -> None:
    request = common.agentic_request(KB, "Which reports did Mary Major write?")
    assert request == {
        "messages": [
            {"role": "user", "content": {"text": "Which reports did Mary Major write?"}}
        ],
        "retrievers": [{"configuration": {"knowledgeBase": {"knowledgeBaseId": KB}}}],
        "agenticRetrieveConfiguration": {
            "foundationModelType": "MANAGED",
            "rerankingModelType": "MANAGED",
        },
    }
    runtime = boto3.client("bedrock-agent-runtime")
    shape = input_shape(runtime, "AgenticRetrieveStream")
    validate_parameters(request, shape)


def test_agentic_request_puts_the_filter_on_every_search() -> None:
    metadata_filter = common.department_filter("Quality")
    request = common.agentic_request(KB, "question", metadata_filter)
    knowledge_base = request["retrievers"][0]["configuration"]["knowledgeBase"]
    assert knowledge_base["retrievalOverrides"] == {"filter": metadata_filter}
    runtime = boto3.client("bedrock-agent-runtime")
    shape = input_shape(runtime, "AgenticRetrieveStream")
    validate_parameters(request, shape)


def test_print_stream_counts_searches_and_reads_the_citations(
    capsys: pytest.CaptureFixture[str],
) -> None:
    results = retrieved("report-37", "report-05", "report-03")
    stream = [
        trace("SpeculativeRetrieval", "IN_PROGRESS"),
        trace("SpeculativeRetrieval", "SUCCEEDED", retrievalResponse=results),
        trace("Planning", "IN_PROGRESS"),
        trace(
            "Planning",
            "SUCCEEDED",
            actions=[{"retrieve": {"inputQuery": {"text": "Mary Major author"}}}],
        ),
        trace("Retrieval", "IN_PROGRESS"),
        trace("Retrieval", "SUCCEEDED", retrievalResponse=results[1:]),
        {"responseEvent": {"text": "Mary Major wrote "}},
        {"responseEvent": {"text": "two reports."}},
        trace("Planning", "SUCCEEDED", actions=[]),
        {
            "result": {
                "generatedResponse": {
                    "answer": "Mary Major wrote two reports.",
                    "citations": [
                        {
                            "startIndex": 0,
                            "endIndex": 5,
                            "references": [{"resultIndex": 1}, {"resultIndex": 2}],
                        },
                        {
                            "startIndex": 6,
                            "endIndex": 9,
                            "references": [{"resultIndex": 1}, {"resultIndex": 9}],
                        },
                    ],
                },
                "results": results,
            }
        },
    ]
    outcome = common.print_stream(stream)
    assert outcome.searches == 2
    assert outcome.queries == ["Mary Major author"]
    assert outcome.answer == "Mary Major wrote two reports."
    assert outcome.cited_reports == ["report-05", "report-03"]
    out = capsys.readouterr().out
    assert "returned: report-37 report-05 report-03" in out
    assert "next search: Mary Major author" in out
    # A trace line after the answer starts on its own line.
    assert "two reports.\n[" in out


def test_print_stream_shows_failures_and_falls_back_to_the_streamed_text(
    capsys: pytest.CaptureFixture[str],
) -> None:
    stream = [
        trace("Retrieval", "FAILED", failures=[{"message": "the search timed out"}]),
        {"responseEvent": {"text": "No answer."}},
    ]
    outcome = common.print_stream(stream)
    assert (outcome.searches, outcome.answer, outcome.cited_reports) == (
        0,
        "No answer.",
        [],
    )
    assert "failure: the search timed out" in capsys.readouterr().out


def test_print_stream_stops_with_the_request_id_when_the_stream_fails() -> None:
    from botocore.exceptions import EventStreamError

    def failing() -> Any:
        yield trace("Planning", "IN_PROGRESS")
        raise EventStreamError(
            {"Error": {"Code": "throttlingException", "Message": "slow down"}},
            "AgenticRetrieveStream",
        )

    with pytest.raises(SystemExit) as stopped:
        common.print_stream(failing(), "request-1234")
    assert "throttlingException: slow down (request ID request-1234)" in str(
        stopped.value
    )


def test_print_results_shows_the_attributes_of_each_report(
    capsys: pytest.CaptureFixture[str],
) -> None:
    common.print_results(
        [
            result(
                "report-39",
                0.68,
                author="Martha Rivera",
                product_model="XR-200",
                status="archived",
                department="Quality",
                projects=["Quartz", "Plant 2 expansion"],
            ),
            {"documentId": f"s3://{BUCKET}/reports/report-14.txt"},
        ]
    )
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == [
        "1.", "report-39", "0.68", "Martha", "Rivera", "XR-200", "archived", "Quality",
        "Quartz,", "Plant", "2", "expansion",
    ]  # fmt: skip
    assert lines[1].split()[:3] == ["2.", "report-14", "-"]


def test_explain_includes_the_request_id() -> None:
    response: Any = {
        "Error": {"Code": "ValidationException", "Message": "bad field"},
        "ResponseMetadata": {"RequestId": "request-1234"},
    }
    error = ClientError(response, "UpdateKnowledgeBase")
    assert (
        common.explain(error)
        == "ValidationException: bad field (request ID request-1234)"
    )
