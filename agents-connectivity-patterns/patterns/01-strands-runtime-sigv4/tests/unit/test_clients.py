"""Unit tests for the Runtime SSE client, fact checks, and Gateway smoke helpers."""

import pytest
from gateway_smoke import result_shape, schema_mentions
from pattern import load_questions, missing_facts, missing_sources
from runtime_client import collect, new_session_id, parse_sse


def test_session_id_meets_runtime_length_rule() -> None:
    assert 33 <= len(new_session_id()) <= 256


def test_parse_sse_reads_data_lines_only() -> None:
    lines = [b": keepalive", b'data: {"type": "text", "data": "hi"}', b"", b'data: "raw"']
    assert list(parse_sse(lines)) == [
        {"type": "text", "data": "hi"},
        {"type": "text", "data": "raw"},
    ]


def test_collect_returns_result() -> None:
    events = [{"type": "text", "data": "a"}, {"type": "result", "answer": "a"}]
    assert collect(events)["answer"] == "a"


def test_collect_raises_on_sdk_error_event() -> None:
    with pytest.raises(RuntimeError, match="boom"):
        collect([{"error": "Exception", "error_type": "X", "message": "boom"}])


def test_collect_raises_without_result() -> None:
    with pytest.raises(RuntimeError):
        collect([{"type": "text", "data": "a"}])


def test_missing_facts_any_of_case_insensitive() -> None:
    facts = [{"id": "day", "any_of": ["Tuesday"]}, {"id": "t", "any_of": ["01:00", "1 AM"]}]
    assert missing_facts("every tuesday at 1 am UTC", facts) == []
    assert missing_facts("every Tuesday", facts) == ["t"]


def test_missing_sources() -> None:
    assert missing_sources(["a.md"], ["a.md", "b.md"]) == ["b.md"]


def test_questions_load_with_required_facts() -> None:
    questions = load_questions()
    assert len(questions) == 5
    assert all(q.required_facts and q.expected_sources for q in questions)
    assert all("\n" not in q.prompt for q in questions)


def test_schema_mentions_detects_kb_id() -> None:
    assert schema_mentions({"properties": {"knowledgeBaseId": {}}}, "knowledgeBaseId")
    assert not schema_mentions({"properties": {"messages": {}}}, "knowledgeBaseId")


def test_result_shape_omits_content() -> None:
    shape = result_shape({"content": [{"type": "text", "text": "secret answer"}], "isError": False})
    assert "secret answer" not in str(shape)
    assert shape["content_types"] == ["text"]
