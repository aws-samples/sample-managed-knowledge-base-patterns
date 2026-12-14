"""Live trace pane: turns streamed agent events into a step-by-step request timeline.

`TraceState.apply` is a pure reducer over the events the Runtime streams (see
agent/src/trace_events.py); `render_html` draws the current state. Streamlit redraws the
pane after every event, so each hop lights up as it happens.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from typing import Any

PENDING, RUNNING, DONE, FAILED = "pending", "running", "done", "failed"


@dataclass
class Step:
    key: str
    title: str
    explain: str
    identity: str
    status: str = PENDING
    started_s: float | None = None
    ended_s: float | None = None
    lines: list[str] = field(default_factory=list)


@dataclass
class ToolCall:
    tool_use_id: str
    tool: str
    query: str | None
    started_s: float
    status: str = RUNNING
    ended_s: float | None = None
    progress: list[str] = field(default_factory=list)
    results: int | None = None
    sources: list[str] = field(default_factory=list)
    citations: int | None = None
    error: str | None = None


def _steps() -> list[Step]:
    return [
        Step(
            "invoke",
            "You ask the agent",
            "Streamlit calls InvokeAgentRuntime with your question.",
            "SigV4 · your AWS credentials",
        ),
        Step(
            "runtime",
            "Agent starts on AgentCore Runtime",
            "The Strands agent receives the question in its own isolated session.",
            "Runtime execution role",
        ),
        Step(
            "gateway",
            "Agent connects to AgentCore Gateway",
            "MCP over HTTPS. tools/list returns the one tool this agent may use.",
            "SigV4 · Runtime execution role",
        ),
        Step(
            "model",
            "Claude decides how to answer",
            "Claude on Amazon Bedrock reads the question and chooses to search the knowledge base.",
            "Runtime role · bedrock:InvokeModel",
        ),
        Step(
            "tool",
            "Gateway searches the Managed Knowledge Base",
            "AgenticRetrieveStream plans sub-queries, retrieves, and reranks. The KB ID is fixed "
            "in the Gateway target; the model never sees it.",
            "Gateway execution role",
        ),
        Step(
            "answer",
            "Claude writes a grounded answer",
            "The answer uses only the retrieved results and cites their source documents.",
            "Runtime role · bedrock:InvokeModel",
        ),
    ]


# Which hop of the flow diagram is active for each step.
HOP_FOR_STEP = {
    "invoke": "you",
    "runtime": "runtime",
    "gateway": "gateway",
    "model": "runtime",
    "tool": "kb",
    "answer": "runtime",
}
HOPS = [("you", "You"), ("runtime", "Runtime agent"), ("gateway", "Gateway"), ("kb", "Managed KB")]

RETRIEVAL_STATUS = {"IN_PROGRESS": "…", "SUCCEEDED": "✓", "FAILED": "✗"}


@dataclass
class TraceState:
    steps: list[Step] = field(default_factory=_steps)
    tool_calls: list[ToolCall] = field(default_factory=list)
    error: str | None = None
    finished: bool = False

    def step(self, key: str) -> Step:
        return next(s for s in self.steps if s.key == key)

    def start(self, now_s: float = 0.0) -> None:
        self._set("invoke", RUNNING, now_s)

    def _set(self, key: str, status: str, now_s: float) -> Step:
        step = self.step(key)
        if status == RUNNING and step.started_s is None:
            step.started_s = now_s
        if status in (DONE, FAILED):
            step.started_s = step.started_s if step.started_s is not None else now_s
            step.ended_s = now_s
        step.status = status
        return step

    def _finish_earlier(self, key: str, now_s: float) -> None:
        """Steps before `key` that are still pending or running are complete by now."""
        for step in self.steps:
            if step.key == key:
                return
            if step.status in (PENDING, RUNNING):
                self._set(step.key, DONE, now_s)

    def active_hop(self) -> str | None:
        if self.finished:
            return None
        running = [s for s in self.steps if s.status == RUNNING]
        return HOP_FOR_STEP[running[-1].key] if running else None

    def apply(self, event: dict[str, Any], now_s: float) -> None:
        kind = event.get("type")
        # The Runtime's own errors have type "error"; the AgentCore SDK reports uncaught
        # exceptions as an event with a top-level "error" key and no type.
        if kind == "error" or (kind is None and "error" in event):
            self.fail(str(event.get("message") or event.get("error")), now_s)
            return
        if kind == "result":
            self.finished = True
            return
        if kind != "trace":
            return

        stage, status = event.get("stage"), event.get("status")
        detail = event.get("detail") or {}
        if stage == "retrieval":
            self._retrieval(detail)
            return
        if not isinstance(stage, str) or stage not in HOP_FOR_STEP:
            return
        self._finish_earlier(stage, now_s)
        if status == FAILED:
            step = self._set(stage, FAILED, now_s)
            if detail.get("error"):
                step.lines.append(str(detail["error"]))
            if stage == "tool":
                self._tool_done(detail, now_s, failed=True)
            return

        step = self._set(stage, DONE if status == DONE else RUNNING, now_s)
        if stage == "gateway" and status == DONE:
            step.lines = [f"Tool available: {', '.join(detail.get('tools') or [])}"]
        elif stage == "model" and status == DONE:
            decision = detail.get("decision")
            step.lines = [
                "Decided to call the knowledge-base tool"
                if decision == "call_tool"
                else "Answered without calling the tool"
            ]
        elif stage == "tool" and status == RUNNING:
            self.tool_calls.append(
                ToolCall(
                    tool_use_id=str(detail.get("tool_use_id")),
                    tool=str(detail.get("tool") or ""),
                    query=detail.get("query"),
                    started_s=now_s,
                )
            )
        elif stage == "tool" and status == DONE:
            self._tool_done(detail, now_s, failed=False)
        elif stage == "answer" and status == DONE:
            sources = detail.get("sources") or []
            step.lines = [f"Grounded in {len(sources)} source document(s)"]

    def _tool_done(self, detail: dict[str, Any], now_s: float, failed: bool) -> None:
        call = next(
            (c for c in self.tool_calls if c.tool_use_id == str(detail.get("tool_use_id"))),
            self.tool_calls[-1] if self.tool_calls else None,
        )
        if call is None:
            return
        call.status = FAILED if failed else DONE
        call.ended_s = now_s
        call.results = detail.get("results")
        call.sources = list(detail.get("sources") or [])
        call.citations = detail.get("citations")
        call.error = detail.get("error")

    def _retrieval(self, detail: dict[str, Any]) -> None:
        if not self.tool_calls:
            return
        call = self.tool_calls[-1]
        kind = detail.get("kind")
        if kind == "step":
            mark = RETRIEVAL_STATUS.get(str(detail.get("status")), "·")
            line = f"{mark} {detail.get('step') or 'Step'}"
            if detail.get("message"):
                line += f" — {detail['message']}"
            for query in detail.get("queries") or []:
                line += f"\n   searching: “{query}”"
            if detail.get("results"):
                line += f"\n   {detail['results']} passage(s) retrieved"
            for failure in detail.get("failures") or []:
                line += f"\n   failed: {failure}"
        elif kind == "progress":
            line = f"· {detail.get('message') or 'progress'}"
        else:
            line = f"· {detail.get('message') or ''}".rstrip()
        if line.strip("· ") and (not call.progress or call.progress[-1] != line):
            call.progress.append(line)

    def fail(self, message: str, now_s: float) -> None:
        self.error = message
        self.finished = True
        running = [s for s in self.steps if s.status == RUNNING]
        if running:
            self._set(running[-1].key, FAILED, now_s)
        elif all(s.status == PENDING for s in self.steps):
            self._set("invoke", FAILED, now_s)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
CSS = """
<style>
.mkb-flow{display:flex;align-items:center;gap:.35rem;flex-wrap:wrap;margin:.25rem 0 1rem}
.mkb-hop{padding:.2rem .55rem;border-radius:999px;border:1px solid rgba(128,128,128,.35);
  font-size:.78rem;opacity:.65}
.mkb-hop.active{opacity:1;border-color:#2e86de;background:rgba(46,134,222,.12);font-weight:600}
.mkb-arrow{opacity:.45;font-size:.8rem}
.mkb-step{position:relative;padding:0 0 .9rem 1.9rem;border-left:2px solid rgba(128,128,128,.25);
  margin-left:.55rem}
.mkb-step:last-child{border-left-color:transparent}
.mkb-dot{position:absolute;left:-.62rem;top:0;width:1.15rem;height:1.15rem;border-radius:50%;
  display:flex;align-items:center;justify-content:center;font-size:.7rem;color:#fff;
  background:rgba(128,128,128,.45)}
.mkb-step.running .mkb-dot{background:#2e86de;animation:mkb-pulse 1.2s ease-in-out infinite}
.mkb-step.done .mkb-dot{background:#27ae60}
.mkb-step.failed .mkb-dot{background:#c0392b}
.mkb-step.pending{opacity:.5}
@keyframes mkb-pulse{0%,100%{box-shadow:0 0 0 0 rgba(46,134,222,.6)}
  50%{box-shadow:0 0 0 .35rem rgba(46,134,222,0)}}
.mkb-title{font-weight:600;font-size:.92rem;line-height:1.15rem}
.mkb-time{float:right;font-size:.75rem;opacity:.7;font-variant-numeric:tabular-nums}
.mkb-explain{font-size:.8rem;opacity:.75;margin:.15rem 0 .2rem}
.mkb-id{display:inline-block;font-size:.7rem;padding:.05rem .4rem;border-radius:.3rem;
  background:rgba(128,128,128,.15);margin-bottom:.2rem}
.mkb-line{font-size:.8rem;margin-top:.15rem;white-space:pre-wrap}
.mkb-call{border:1px solid rgba(128,128,128,.25);border-radius:.4rem;padding:.4rem .55rem;
  margin-top:.35rem;font-size:.8rem}
.mkb-call code{font-size:.75rem}
.mkb-progress{font-family:ui-monospace,monospace;font-size:.74rem;white-space:pre-wrap;
  margin:.3rem 0;opacity:.9}
.mkb-muted{opacity:.6;font-style:italic}
.mkb-error{color:#c0392b;font-size:.8rem;white-space:pre-wrap}
</style>
"""

ICONS = {PENDING: "", RUNNING: "●", DONE: "✓", FAILED: "!"}


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _duration(start: float | None, end: float | None, now_s: float) -> str:
    if start is None:
        return ""
    seconds = (end if end is not None else now_s) - start
    suffix = "" if end is not None else " …"
    return f"{seconds:.1f}s{suffix}"


def _render_call(call: ToolCall, now_s: float) -> str:
    parts = [f'<div class="mkb-call"><code>{_e(call.tool)}</code>']
    if call.query:
        parts.append(f"<div>Query: “{_e(call.query)}”</div>")
    if call.progress:
        parts.append(f'<div class="mkb-progress">{_e(chr(10).join(call.progress))}</div>')
    elif call.status == RUNNING:
        parts.append('<div class="mkb-muted">Planning and retrieving…</div>')
    elif call.status == DONE:
        parts.append(
            '<div class="mkb-muted">No live retrieval trace was streamed for this call.</div>'
        )
    if call.status == DONE:
        found = f"{call.results} result(s)" if call.results is not None else "results"
        parts.append(
            f"<div>Returned {_e(found)} in {_duration(call.started_s, call.ended_s, now_s)}"
            f", {_e(call.citations or 0)} citation(s)</div>"
        )
        if call.sources:
            parts.append(
                "<div>Sources: "
                + ", ".join(f"<code>{_e(s)}</code>" for s in call.sources)
                + "</div>"
            )
        else:
            parts.append('<div class="mkb-error">No sources returned</div>')
    if call.error:
        parts.append(f'<div class="mkb-error">{_e(call.error)}</div>')
    parts.append("</div>")
    return "".join(parts)


def render_html(state: TraceState, now_s: float) -> str:
    active = state.active_hop()
    hops = []
    for i, (key, label) in enumerate(HOPS):
        if i:
            hops.append('<span class="mkb-arrow">→</span>')
        css = "mkb-hop active" if key == active else "mkb-hop"
        hops.append(f'<span class="{css}">{_e(label)}</span>')
    out = [CSS, f'<div class="mkb-flow">{"".join(hops)}</div>']

    for step in state.steps:
        out.append(f'<div class="mkb-step {step.status}">')
        out.append(f'<div class="mkb-dot">{ICONS[step.status]}</div>')
        out.append(
            f'<div class="mkb-title">{_e(step.title)}'
            f'<span class="mkb-time">{_duration(step.started_s, step.ended_s, now_s)}</span></div>'
        )
        out.append(f'<div class="mkb-explain">{_e(step.explain)}</div>')
        out.append(f'<span class="mkb-id">{_e(step.identity)}</span>')
        for line in step.lines:
            css = "mkb-error" if step.status == FAILED else "mkb-line"
            out.append(f'<div class="{css}">{_e(line)}</div>')
        if step.key == "tool":
            out.extend(_render_call(call, now_s) for call in state.tool_calls)
        out.append("</div>")

    if state.error:
        out.append(f'<div class="mkb-error">Stopped: {_e(state.error)}</div>')
    return "".join(out)
