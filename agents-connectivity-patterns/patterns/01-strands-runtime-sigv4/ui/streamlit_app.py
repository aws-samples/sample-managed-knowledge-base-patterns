"""Pattern 1 test console: local Streamlit -> AgentCore Runtime -> Gateway -> Managed KB."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import streamlit as st
from botocore.exceptions import BotoCoreError, ClientError

PATTERN_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PATTERN_DIR / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pattern  # noqa: E402
from runtime_client import invoke_stream, new_session_id  # noqa: E402
from trace_view import TraceState, render_html  # noqa: E402

CONNECTION_PATH = (
    "Streamlit → InvokeAgentRuntime (SigV4, your credentials) → Strands on AgentCore "
    "Runtime → Gateway MCP (SigV4, Runtime role) → Managed Knowledge Base"
)


def corpus_summary() -> str:
    """Intro paragraph and documents table from corpus/README.md."""
    text = (pattern.CORPUS_DIR / "README.md").read_text(encoding="utf-8")
    intro = text.split("\n\n")[1]
    documents = text.split("## Documents", 1)[1].split("\n## ", 1)[0]
    return f"{intro}\n\n{documents.strip()}"


def ingestion_status(outputs: dict[str, str]) -> tuple[bool, str]:
    if not pattern.INGESTION_PATH.exists():
        return False, "Not ingested. Run ./deploy.sh."
    data = pattern.read_json(pattern.INGESTION_PATH)
    if data.get("knowledge_base_id") != outputs["KnowledgeBaseId"]:
        return False, "Ingestion record is for a different knowledge base. Run ./deploy.sh."
    if data.get("status") != "COMPLETE":
        return False, f"Last ingestion {data.get('status')}. Run ./deploy.sh."
    return True, (
        f"Ingested corpus {data['corpus_version']} ({len(data['documents'])} documents) "
        f"at {data['completed_at']}"
    )


def save_result(
    question_id: str, result: dict[str, Any], outputs: dict[str, str], session_id: str
) -> None:
    pattern.write_json(
        pattern.LATEST_RESULT_PATH,
        {
            "pattern": pattern.PATTERN_ID,
            "question_id": question_id,
            "answer": result["answer"],
            "sources": result["sources"],
            "tool_name": result["tool_name"],
            "knowledge_base_id": outputs["KnowledgeBaseId"],
            "gateway_id": outputs["GatewayId"],
            "correlation_id": session_id,
            "duration_ms": result["duration_ms"],
        },
    )


TRACE_REDRAW_SECONDS = 0.25


def show_trace(placeholder: Any, state: TraceState, now_s: float) -> None:
    placeholder.markdown(render_html(state, now_s), unsafe_allow_html=True)


def ask(question_id: str, prompt: str, outputs: dict[str, str], trace_box: Any) -> dict[str, Any]:
    """Invoke the agent, streaming the answer here and every hop into the trace pane."""
    session_id = new_session_id()
    state = TraceState()
    started = time.monotonic()
    state.start(0.0)
    show_trace(trace_box, state, 0.0)

    answer_box = st.empty()
    text = ""
    result: dict[str, Any] | None = None
    last_draw = 0.0
    try:
        for event in invoke_stream(
            outputs["RuntimeArn"], pattern.region(outputs), prompt, session_id
        ):
            now = time.monotonic() - started
            if event.get("type") == "text":
                text += event["data"]
                answer_box.markdown(text)
                if now - last_draw < TRACE_REDRAW_SECONDS:
                    continue
            else:
                state.apply(event, now)
                if event.get("type") == "result":
                    result = event
            show_trace(trace_box, state, now)
            last_draw = now
            if state.error:
                break
    except (ClientError, BotoCoreError) as error:
        # Error codes and messages only; never request headers or credentials.
        if isinstance(error, ClientError):
            err = error.response.get("Error", {})
            state.fail(
                f"{err.get('Code', 'Error')}: {err.get('Message', '')}", time.monotonic() - started
            )
        else:
            state.fail(type(error).__name__, time.monotonic() - started)

    now = time.monotonic() - started
    if result is None and not state.error:
        state.fail("The agent stream ended without a result.", now)
    show_trace(trace_box, state, now)
    if result is not None:
        save_result(question_id, result, outputs, session_id)
    return {
        "question": prompt,
        "answer": (result or {}).get("answer") or text,
        "result": result,
        "state": state,
        "elapsed_s": now,
        "session_id": session_id,
    }


def show_outcome(run: dict[str, Any]) -> None:
    result = run["result"]
    state: TraceState = run["state"]
    if state.error:
        st.error(state.error)
    if result is None:
        return
    if result["grounded"]:
        st.success("Answered from the knowledge base")
        st.markdown("**Sources:** " + ", ".join(f"`{s}`" for s in result["sources"]))
    else:
        st.warning("No retrieved sources came back, so this answer is not treated as grounded.")
    with st.expander("Diagnostics"):
        st.json(
            {
                "tool_name": result["tool_name"],
                "tool_calls": result["tool_calls"],
                "tool_errors": result["tool_errors"],
                "citation_count": result["citation_count"],
                "agent_duration_ms": result["duration_ms"],
                "round_trip_s": round(run["elapsed_s"], 1),
                "runtime_session_id": run["session_id"],
            }
        )


def sidebar(outputs: dict[str, str], ingested: bool, message: str) -> None:
    with st.sidebar:
        st.subheader("How this pattern works")
        st.markdown(
            "Every hop is authenticated with **IAM (SigV4)**; there are no tokens or API keys.\n\n"
            "1. Your credentials invoke the agent on **AgentCore Runtime**.\n"
            "2. The agent's **Runtime role** signs MCP calls to **AgentCore Gateway**.\n"
            "3. The Gateway's **execution role** runs `AgenticRetrieveStream` on the "
            "**Managed Knowledge Base**.\n\n"
            "Watch each hop live in the trace pane as you ask a question."
        )
        st.subheader("Knowledge base")
        st.write(f"`{outputs['KnowledgeBaseId']}`")
        (st.success if ingested else st.error)(message)
        st.caption(f"Gateway tool: `{outputs['ToolName']}`")
        with st.expander("Corpus", expanded=False):
            st.markdown(corpus_summary())


def main() -> None:
    st.set_page_config(page_title="Pattern 1: Strands on AgentCore Runtime", layout="wide")
    st.title("Pattern 1: Strands on AgentCore Runtime with SigV4")
    st.caption(CONNECTION_PATH)

    outputs = pattern.stack_outputs()
    ingested, message = ingestion_status(outputs)
    sidebar(outputs, ingested, message)

    left, right = st.columns([3, 2], gap="large")
    with right:
        st.subheader("Live trace")
        trace_box = st.empty()

    with left:
        st.subheader("Ask")
        chosen: tuple[str, str] | None = None
        for question in pattern.load_questions():
            if st.button(question.prompt, key=question.id, disabled=not ingested):
                chosen = (question.id, question.prompt)
        custom = st.chat_input("Or ask your own question", disabled=not ingested)
        if custom:
            chosen = ("custom", custom)

        if chosen:
            st.markdown(f"**Question:** {chosen[1]}")
            run = ask(chosen[0], chosen[1], outputs, trace_box)
            st.session_state["last_run"] = run
            show_outcome(run)
        elif "last_run" in st.session_state:
            run = st.session_state["last_run"]
            st.markdown(f"**Question:** {run['question']}")
            st.markdown(run["answer"])
            show_outcome(run)
            show_trace(trace_box, run["state"], run["elapsed_s"])
        else:
            show_trace(trace_box, TraceState(), 0.0)
            right.caption("Ask a question to watch each hop light up as it happens.")


main()
