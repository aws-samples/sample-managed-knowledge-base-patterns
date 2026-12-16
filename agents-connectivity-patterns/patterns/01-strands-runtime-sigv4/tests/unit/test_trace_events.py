"""Unit tests for normalizing the Managed KB connector's streamed trace."""

import json

from trace_events import Tracer, retrieval_progress, tool_query

NESTED = {
    "traceEvent": {
        "id": "e1",
        "timestamp": 1,
        "attributes": {
            "step": "Retrieval",
            "status": "IN_PROGRESS",
            "message": "Searching the knowledge base",
            "actions": [
                {"retrieve": {"inputQuery": {"text": "Severity 1 response target"}}},
                {"fullDocumentExpansion": {"documentId": "support-policy.md"}},
            ],
            "retrievalResponse": [{"content": {"text": "secret passage text"}}],
        },
    }
}


def test_nested_trace_event_is_summarized_without_content() -> None:
    progress = retrieval_progress("notifications/message", {"level": "info", "data": NESTED})
    assert progress is not None
    assert progress["kind"] == "step"
    assert progress["step"] == "Retrieval"
    assert progress["status"] == "IN_PROGRESS"
    assert progress["queries"] == ["Severity 1 response target"]
    assert progress["documents"] == ["support-policy.md"]
    assert progress["results"] == 1
    assert "secret passage text" not in json.dumps(progress)


def test_trace_event_as_json_string() -> None:
    data = json.dumps(NESTED)
    progress = retrieval_progress("notifications/message", {"data": data})
    assert progress is not None and progress["step"] == "Retrieval"


def test_flat_trace_event() -> None:
    data = {"step": "Planning", "status": "SUCCEEDED", "message": "Planned 2 queries"}
    progress = retrieval_progress("notifications/message", {"data": data})
    assert progress is not None and progress["step"] == "Planning"


def test_failures_are_reported() -> None:
    data = {
        "attributes": {
            "step": "Retrieval",
            "status": "FAILED",
            "message": "x",
            "failures": [{"message": "AccessDenied"}],
        }
    }
    progress = retrieval_progress("notifications/message", {"data": data})
    assert progress is not None and progress["failures"] == ["AccessDenied"]


def test_plain_log_and_progress_notifications() -> None:
    log = retrieval_progress("notifications/message", {"level": "info", "data": "hello"})
    assert log == {"kind": "log", "level": "info", "message": "hello"}
    progress = retrieval_progress(
        "notifications/progress", {"progress": 1, "total": 3, "message": "Loading"}
    )
    assert progress is not None and progress["kind"] == "progress"


def test_answer_chunks_and_other_methods_are_ignored() -> None:
    chunk = retrieval_progress("notifications/message", {"data": {"responseEvent": {"text": "a"}}})
    assert chunk == {"kind": "answer_chunk"}
    assert retrieval_progress("notifications/tools/list_changed", {}) is None
    assert retrieval_progress("notifications/message", None) is None


def test_tool_query_extracts_last_message_text() -> None:
    tool_input = {"messages": [{"role": "user", "content": {"text": "q1"}}]}
    assert tool_query(tool_input) == "q1"
    assert tool_query({}) is None
    assert tool_query("bad") is None


def test_tracer_events_are_json_safe() -> None:
    event = Tracer().event("tool", "running", tool="t", query=None)
    assert event["type"] == "trace" and event["t_ms"] >= 0
    json.dumps(event)
