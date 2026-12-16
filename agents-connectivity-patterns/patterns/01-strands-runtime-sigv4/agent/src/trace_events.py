"""Trace events streamed to the UI so it can show each hop as it happens.

Every event is JSON-safe and carries no credentials, headers, or tokens:

    {"type": "trace", "stage": <stage>, "status": <status>, "t_ms": <int>, "detail": {...}}

Stages, in order: runtime, gateway, model, tool, retrieval (progress inside a tool
call), answer. Status is running, progress, done, or failed.
"""

from __future__ import annotations

import json
import time
from typing import Any

MAX_TEXT = 300


def clip(value: Any, limit: int = MAX_TEXT) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= limit else text[: limit - 1] + "…"


class Tracer:
    def __init__(self) -> None:
        self._started = time.monotonic()

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self._started) * 1000)

    def event(self, stage: str, status: str, /, **detail: Any) -> dict[str, Any]:
        return {
            "type": "trace",
            "stage": stage,
            "status": status,
            "t_ms": self.elapsed_ms(),
            "detail": detail,
        }


def tool_query(tool_input: Any) -> str | None:
    """The question the model sent to AgenticRetrieveStream (messages[-1].content.text)."""
    if not isinstance(tool_input, dict):
        return None
    messages = tool_input.get("messages")
    if not isinstance(messages, list) or not messages:
        return None
    content = messages[-1].get("content") if isinstance(messages[-1], dict) else None
    text = content.get("text") if isinstance(content, dict) else None
    return clip(text) if isinstance(text, str) else None


def _decode(value: Any) -> Any:
    if isinstance(value, str) and value.strip()[:1] in "{[":
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _trace_attributes(data: Any) -> dict[str, Any] | None:
    """Find the trace fields in {traceEvent: {attributes: {...}}}, {attributes: ...}, or flat."""
    if not isinstance(data, dict):
        return None
    trace = data.get("traceEvent", data)
    if not isinstance(trace, dict):
        return None
    attributes = trace.get("attributes", trace)
    if isinstance(attributes, dict) and (attributes.get("step") or attributes.get("status")):
        return attributes
    return None


def _actions(attributes: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Sub-queries the planner ran, and documents it expanded."""
    queries: list[str] = []
    documents: list[str] = []
    for action in attributes.get("actions") or []:
        if not isinstance(action, dict):
            continue
        retrieve = action.get("retrieve")
        if isinstance(retrieve, dict):
            text = (retrieve.get("inputQuery") or {}).get("text")
            if isinstance(text, str):
                queries.append(clip(text, 160))
        expansion = action.get("fullDocumentExpansion")
        if isinstance(expansion, dict) and isinstance(expansion.get("documentId"), str):
            documents.append(clip(expansion["documentId"], 160))
    return queries[:5], documents[:5]


def retrieval_progress(method: str, params: Any) -> dict[str, Any] | None:
    """Normalize a Gateway MCP notification from the Managed KB connector.

    The connector streams AgenticRetrieveStream trace events as `notifications/message`;
    `params.data` may be a dict or a JSON string, so both are accepted. Returns a small,
    content-free dict for the UI (no retrieved text), or None if nothing to show.
    """
    if not isinstance(params, dict):
        return None
    if method == "notifications/progress":
        return {
            "kind": "progress",
            "message": clip(params.get("message") or ""),
            "progress": params.get("progress"),
            "total": params.get("total"),
        }
    if method != "notifications/message":
        return None

    data = _decode(params.get("data"))
    if isinstance(data, dict) and "responseEvent" in data:
        return {"kind": "answer_chunk"}
    attributes = _trace_attributes(data)
    if attributes is None:
        return {"kind": "log", "level": params.get("level"), "message": clip(data or "")}

    queries, documents = _actions(attributes)
    failures = [
        clip(f.get("message", ""), 160)
        for f in attributes.get("failures") or []
        if isinstance(f, dict)
    ]
    return {
        "kind": "step",
        "step": str(attributes.get("step") or ""),
        "status": str(attributes.get("status") or ""),
        "message": clip(attributes.get("message") or ""),
        "queries": queries,
        "documents": documents,
        "results": len(attributes.get("retrievalResponse") or []),
        "warnings": len(attributes.get("warnings") or []),
        "failures": failures,
    }
