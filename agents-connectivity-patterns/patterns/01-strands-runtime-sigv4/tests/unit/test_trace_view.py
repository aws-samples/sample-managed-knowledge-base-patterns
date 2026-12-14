"""Unit tests for the live trace pane reducer and renderer."""

from typing import Any

from trace_view import DONE, FAILED, PENDING, RUNNING, TraceState, render_html


def trace(stage: str, status: str, /, **detail: Any) -> dict[str, Any]:
    return {"type": "trace", "stage": stage, "status": status, "t_ms": 0, "detail": detail}


HAPPY_PATH = [
    trace("runtime", "done"),
    trace("gateway", "running"),
    trace("gateway", "done", tools=["managed-kb___AgenticRetrieveStream"]),
    trace("model", "running"),
    trace("model", "done", decision="call_tool"),
    trace(
        "tool",
        "running",
        tool="managed-kb___AgenticRetrieveStream",
        tool_use_id="t1",
        query="Severity 1 target",
    ),
    trace(
        "retrieval",
        "progress",
        kind="step",
        step="Planning",
        status="SUCCEEDED",
        message="planned",
        queries=["sev1 response"],
        results=0,
        failures=[],
    ),
    trace(
        "tool",
        "done",
        tool_use_id="t1",
        results=3,
        sources=["support-policy.md"],
        citations=2,
        duration_ms=900,
    ),
    trace("answer", "running"),
    {"type": "text", "data": "30 minutes"},
    trace("answer", "done", grounded=True, sources=["support-policy.md"]),
    {"type": "result", "answer": "30 minutes", "grounded": True},
]


def statuses(state: TraceState) -> dict[str, str]:
    return {step.key: step.status for step in state.steps}


def test_initial_state_is_all_pending() -> None:
    state = TraceState()
    assert set(statuses(state).values()) == {PENDING}
    assert state.active_hop() is None


def test_happy_path_marks_every_step_done() -> None:
    state = TraceState()
    state.start(0.0)
    for i, event in enumerate(HAPPY_PATH):
        state.apply(event, float(i))
    assert set(statuses(state).values()) == {DONE}
    assert state.finished
    call = state.tool_calls[0]
    assert call.status == DONE
    assert call.sources == ["support-policy.md"]
    assert call.progress and "Planning" in call.progress[0] and "sev1 response" in call.progress[0]


def test_steps_progress_live_and_hop_follows_the_running_step() -> None:
    state = TraceState()
    state.start(0.0)
    assert state.active_hop() == "you"
    for i, event in enumerate(HAPPY_PATH[:6]):
        state.apply(event, float(i))
    assert statuses(state)["tool"] == RUNNING
    assert statuses(state)["answer"] == PENDING
    assert state.active_hop() == "kb"


def test_first_runtime_event_completes_the_invoke_step() -> None:
    state = TraceState()
    state.start(0.0)
    state.apply(trace("runtime", "done"), 1.5)
    invoke = state.step("invoke")
    assert invoke.status == DONE and invoke.ended_s == 1.5


def test_failure_marks_the_failing_step() -> None:
    state = TraceState()
    state.start(0.0)
    for event in HAPPY_PATH[:2]:
        state.apply(event, 1.0)
    state.apply(trace("gateway", "failed", error="AccessDeniedException: InvokeGateway"), 2.0)
    assert statuses(state)["gateway"] == FAILED
    assert "AccessDenied" in state.step("gateway").lines[0]


def test_sdk_error_event_stops_the_trace() -> None:
    state = TraceState()
    state.start(0.0)
    state.apply(trace("runtime", "done"), 1.0)
    state.apply(trace("gateway", "running"), 1.0)
    state.apply({"error": "Exception", "error_type": "X", "message": "boom"}, 2.0)
    assert state.error == "boom" and state.finished
    assert statuses(state)["gateway"] == FAILED


def test_client_error_before_any_event_fails_the_invoke_step() -> None:
    state = TraceState()
    state.fail("AccessDeniedException: InvokeAgentRuntime", 0.5)
    assert statuses(state)["invoke"] == FAILED


def test_duplicate_progress_lines_are_collapsed() -> None:
    state = TraceState()
    state.start(0.0)
    for event in HAPPY_PATH[:6]:
        state.apply(event, 1.0)
    progress = trace("retrieval", "progress", kind="step", step="Retrieval", status="IN_PROGRESS")
    state.apply(progress, 2.0)
    state.apply(progress, 2.1)
    assert len(state.tool_calls[0].progress) == 1


def test_render_escapes_untrusted_text() -> None:
    state = TraceState()
    state.start(0.0)
    for event in HAPPY_PATH[:5]:
        state.apply(event, 1.0)
    state.apply(
        trace("tool", "running", tool="t", tool_use_id="x", query="<script>alert(1)</script>"), 2.0
    )
    html_out = render_html(state, 3.0)
    assert "<script>alert(1)</script>" not in html_out
    assert "&lt;script&gt;" in html_out


def test_render_shows_running_durations_and_sources() -> None:
    state = TraceState()
    state.start(0.0)
    for i, event in enumerate(HAPPY_PATH[:6]):
        state.apply(event, float(i))
    running = render_html(state, 7.0)
    assert "mkb-step running" in running and "…" in running
    for i, event in enumerate(HAPPY_PATH[6:], start=6):
        state.apply(event, float(i))
    done = render_html(state, 12.0)
    assert "support-policy.md" in done and "mkb-step running" not in done
