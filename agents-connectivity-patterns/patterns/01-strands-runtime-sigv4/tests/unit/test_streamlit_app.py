"""Runs the real Streamlit app with a faked Runtime stream (no AWS calls)."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pattern
import runtime_client
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[2] / "ui" / "streamlit_app.py")
TOOL = "managed-kb___AgenticRetrieveStream"
OUTPUTS = {
    "KnowledgeBaseId": "KB123",
    "GatewayId": "gw-1",
    "ToolName": TOOL,
    "RuntimeArn": "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/x",
    "Region": "us-east-1",
}


def trace(stage: str, status: str, /, **detail: Any) -> dict[str, Any]:
    return {"type": "trace", "stage": stage, "status": status, "t_ms": 0, "detail": detail}


def fake_stream(*args: Any, **kwargs: Any) -> Iterator[dict[str, Any]]:
    yield trace("runtime", "done")
    yield trace("gateway", "running")
    yield trace("gateway", "done", tools=[TOOL])
    yield trace("model", "running")
    yield trace("model", "done", decision="call_tool")
    yield trace("tool", "running", tool=TOOL, tool_use_id="t1", query="Severity 1 target")
    yield trace(
        "retrieval",
        "progress",
        kind="step",
        step="Planning",
        status="SUCCEEDED",
        message="planned",
        queries=["sev1"],
        results=0,
        failures=[],
    )
    yield trace(
        "tool",
        "done",
        tool_use_id="t1",
        results=2,
        sources=["support-policy.md"],
        citations=1,
        duration_ms=800,
    )
    yield trace("answer", "running")
    yield {"type": "text", "data": "The target is 30 minutes."}
    yield trace("answer", "done", grounded=True, sources=["support-policy.md"])
    yield {
        "type": "result",
        "answer": "The target is 30 minutes.",
        "sources": ["support-policy.md"],
        "tool_name": TOOL,
        "tool_calls": 1,
        "tool_errors": 0,
        "citation_count": 1,
        "grounded": True,
        "duration_ms": 1200,
    }


def setup(monkeypatch: Any, tmp_path: Path) -> None:
    ingestion = tmp_path / "ingestion.json"
    ingestion.write_text(
        json.dumps(
            {
                "status": "COMPLETE",
                "knowledge_base_id": "KB123",
                "corpus_version": "1.0.0",
                "documents": ["a.md"],
                "completed_at": "2026-10-09T00:00:00+00:00",
            }
        )
    )
    monkeypatch.setattr(pattern, "stack_outputs", lambda: dict(OUTPUTS))
    monkeypatch.setattr(pattern, "INGESTION_PATH", ingestion)
    monkeypatch.setattr(pattern, "LATEST_RESULT_PATH", tmp_path / "latest-result.json")
    monkeypatch.setattr(runtime_client, "invoke_stream", fake_stream)


def all_markdown(at: AppTest) -> str:
    return "\n".join(m.value for m in at.markdown)


def test_idle_page_shows_pending_trace(monkeypatch: Any, tmp_path: Path) -> None:
    setup(monkeypatch, tmp_path)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert "Live trace" in [h.value for h in at.subheader]
    assert "mkb-step pending" in all_markdown(at)


def test_asking_a_question_renders_answer_and_completed_trace(
    monkeypatch: Any, tmp_path: Path
) -> None:
    setup(monkeypatch, tmp_path)
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.button(key="severity-one").click().run()
    assert not at.exception
    page = all_markdown(at)
    assert "The target is 30 minutes." in page
    assert "support-policy.md" in page
    assert "mkb-step done" in page and "mkb-step running" not in page
    assert "Planning" in page and "sev1" in page
    assert json.loads((tmp_path / "latest-result.json").read_text())["sources"] == [
        "support-policy.md"
    ]

    # A rerun (any interaction) keeps showing the last question and trace.
    at.run()
    assert "The target is 30 minutes." in all_markdown(at)
    assert "mkb-step done" in all_markdown(at)
