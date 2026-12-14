"""Local Streamlit console for Pattern 3: ask Claude, Gemini, or OpenAI, whose hosted MCP
connector reaches the KB through Gateway. The token value is never displayed."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import streamlit as st

PATTERN_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PATTERN_DIR / "scripts"))

from pattern import (  # noqa: E402
    PROVIDERS,
    STACK_OUTPUTS_PATH,
    Provider,
    api_key_configured,
    load_questions,
    model,
    provider,
    read_json,
    region,
)

DATA_NOTES = {
    "claude": "Retrieved passages pass through Anthropic. The MCP connector is not eligible "
    "for zero data retention.",
    "gemini": "Retrieved passages pass through Google. On the free tier, Google may use "
    "requests to improve its products.",
    "openai": "Retrieved passages pass through OpenAI. The request sets store=false; your "
    "organization's retention settings apply.",
}


def identity_rows(chosen: Provider) -> list[tuple[str, str, str]]:
    return [
        (
            "This app → Cognito",
            f"{chosen.label} app client secret (read with your IAM credentials)",
            "Client credentials grant, scope northstar-kb/retrieve",
        ),
        (f"This app → {chosen.label} API", f"Your {chosen.api_key_env}", "Provider account"),
        (
            f"{chosen.label} → AgentCore Gateway",
            "The 5-minute JWT this app passed in the request",
            "Gateway CUSTOM_JWT: issuer, client ID, scope",
        ),
        ("Gateway → Managed KB", "Gateway execution role", "IAM, this KB only"),
    ]


def load_outputs() -> dict[str, str] | None:
    if not STACK_OUTPUTS_PATH.exists():
        return None
    return {k: str(v) for k, v in read_json(STACK_OUTPUTS_PATH).items()}


def sidebar(outputs: dict[str, str]) -> Provider:
    with st.sidebar:
        default = list(PROVIDERS).index(provider().name)
        chosen = PROVIDERS[
            st.radio(
                "Model provider",
                list(PROVIDERS),
                index=default,
                format_func=lambda name: PROVIDERS[name].label,
            )
        ]
        st.header("How it works")
        st.markdown(
            f"Your question goes to the **{chosen.label} API**. The model decides to search, "
            f"and **{chosen.label}'s servers** call the **AgentCore Gateway** over MCP with "
            "the short-lived JWT this app obtained from Cognito. The Gateway checks the token "
            "and queries the **Managed KB** with its own IAM role."
        )
        st.table(
            [
                {"Hop": hop, "Signed with": signed, "Checked by": checked}
                for hop, signed, checked in identity_rows(chosen)
            ]
        )
        st.caption(DATA_NOTES[chosen.name])
        st.subheader("Deployment")
        st.markdown(
            f"- Region: `{region(outputs)}`\n"
            f"- Knowledge base: `{outputs['KnowledgeBaseId']}`\n"
            f"- Tool: `{outputs['ToolName']}`\n"
            f"- Cognito client: `{outputs[chosen.client_id_output]}`\n"
            f"- Model: `{model(chosen)}`"
        )
    return chosen


def run_question(outputs: dict[str, str], chosen: Provider, question: str) -> None:
    # Imported here so the page renders even before dependencies or keys are in place.
    from pattern import ask_model, fetch_token

    with st.status("Getting a token from Cognito", expanded=True) as status:
        token = fetch_token(outputs, chosen)
        st.write(f"Token scope `{token.scope}`, valid {token.expires_in} s. Value not shown.")
        status.update(label=f"Asking {chosen.label} ({chosen.label} calls the Gateway)")
        result = ask_model(outputs, chosen, question, token.value)
        status.update(label=f"Done in {result.duration_ms / 1000:.1f} s", state="complete")

    if result.grounded:
        st.success("Grounded: the model called the retrieval tool and got sources back.")
    else:
        st.warning("Not grounded: no successful tool call returned sources.")
    st.markdown(result.answer or "_No answer text._")

    st.subheader("Sources")
    st.write(", ".join(result.sources) if result.sources else "None")

    st.subheader(f"MCP calls made by {chosen.label}")
    rows: list[dict[str, Any]] = [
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
        st.write("The model answered without calling the tool.")
    st.caption(
        f"Model {result.model}, {result.input_tokens} input and "
        f"{result.output_tokens} output tokens."
    )


def main() -> None:
    st.set_page_config(page_title="Pattern 3: hosted MCP connector", layout="wide")
    st.title("Pattern 3: model provider → AgentCore Gateway (JWT) → Managed KB")

    outputs = load_outputs()
    if outputs is None:
        st.error("build/stack-outputs.json not found. Run ./deploy.sh first.")
        st.stop()
        return
    chosen = sidebar(outputs)

    if not api_key_configured(chosen):
        st.warning(f"{chosen.api_key_env} is not set. Add it to .env and restart ./run-ui.sh.")
        st.stop()
        return

    questions = load_questions()
    labels = {q.prompt: q.id for q in questions}
    choice = st.selectbox("Suggested question", ["", *labels], index=0)
    custom = st.text_input("Or ask your own question")
    question = custom.strip() or choice
    if st.button(f"Ask {chosen.label}", type="primary", disabled=not question):
        try:
            run_question(outputs, chosen, question)
        except Exception as error:
            st.error(f"{type(error).__name__}: {error}")


main()
