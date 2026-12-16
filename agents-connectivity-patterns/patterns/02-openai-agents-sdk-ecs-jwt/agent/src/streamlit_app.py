"""Streamlit console for Pattern 2. Runs in the same container as the agent.

Each question fetches a fresh five-minute Cognito token, opens an MCP connection to the
Gateway from this process, and runs the OpenAI Agents SDK. The token value is never shown.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import streamlit as st
import yaml
from kb_agent import Settings, ask

QUESTIONS_PATH = Path(__file__).resolve().parent / "suggested-questions.yaml"

IDENTITY_ROWS = [
    ("Your browser → this app", "SSM port forward (ECS) or localhost", "IAM ssm:StartSession"),
    ("This app → Cognito", "App client ID and secret (injected secret)", "Client credentials"),
    ("This app → OpenAI API", "OpenAI API key (injected secret)", "OpenAI project"),
    ("This app → AgentCore Gateway", "5-minute JWT", "Gateway CUSTOM_JWT"),
    ("Gateway → Managed KB", "Gateway execution role", "IAM, this KB only"),
]


def load_questions() -> list[str]:
    if not QUESTIONS_PATH.exists():
        return []
    data = yaml.safe_load(QUESTIONS_PATH.read_text("utf-8"))
    return [" ".join(q["prompt"].split()) for q in data["questions"]]


def sidebar(settings: Settings) -> None:
    with st.sidebar:
        st.header("How it works")
        st.markdown(
            "This container runs the **OpenAI Agents SDK**. It gets a short-lived token "
            "from **Cognito**, opens an **MCP** connection to the **AgentCore Gateway** "
            "itself, and uses the **OpenAI API** only for the model. It has no AWS "
            "credentials for retrieval: the same image works on ECS or on your laptop."
        )
        st.table(
            [
                {"Hop": hop, "Signed with": signed, "Checked by": checked}
                for hop, signed, checked in IDENTITY_ROWS
            ]
        )
        st.caption("Retrieved passages are sent to OpenAI as tool output, so the model can answer.")
        st.subheader("Configuration")
        host = os.environ.get("HOST_LABEL", "local container")
        st.markdown(
            f"- Running on: `{host}`\n"
            f"- Tool: `{settings.tool_name}`\n"
            f"- Cognito client: `{settings.client_id}`\n"
            f"- Model: `{settings.model}`"
        )


def show_result(result: Any) -> None:
    if result.grounded:
        st.success("Grounded: the agent called the retrieval tool and got sources back.")
    else:
        st.warning("Not grounded: no successful tool call returned sources.")
    st.markdown(result.answer or "_No answer text._")
    st.subheader("Sources")
    st.write(", ".join(result.sources) if result.sources else "None")
    st.subheader("MCP calls made by this container")
    rows = [
        {
            "Tool": call.name,
            "Query sent by the model": call.query,
            "Result": "error" if call.is_error else ", ".join(call.sources) or "no sources",
        }
        for call in result.tool_calls
    ]
    if rows:
        st.table(rows)
    else:
        st.write("The agent answered without calling the tool.")
    st.caption(
        f"Token scope {result.token_scope}, valid {result.token_expires_in} s (value not "
        f"shown). Model {result.model}, {result.input_tokens} input and "
        f"{result.output_tokens} output tokens, {result.duration_ms / 1000:.1f} s."
    )


def main() -> None:
    st.set_page_config(page_title="Pattern 2: OpenAI Agents SDK", layout="wide")
    st.title("Pattern 2: OpenAI Agents SDK → AgentCore Gateway (JWT) → Managed KB")
    try:
        settings = Settings.from_env()
    except RuntimeError as error:
        st.error(f"Configuration incomplete: {error}.")
        st.stop()
        return
    sidebar(settings)

    choice = st.selectbox("Suggested question", ["", *load_questions()], index=0)
    custom = st.text_input("Or ask your own question")
    question = custom.strip() or choice
    if st.button("Ask", type="primary", disabled=not question):
        with st.spinner("Getting a token, connecting to the Gateway, running the agent"):
            try:
                result = asyncio.run(ask(question, settings))
            except Exception as error:
                st.error(f"{type(error).__name__}: {error}")
                return
        show_result(result)


main()
