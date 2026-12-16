"""Extract sources and the generated answer from an AgenticRetrieveStream tool result.

The exact MCP envelope Gateway uses for the connector result is not pinned down in the
docs (JSON text in content, structuredContent, or both), so this walks any nested
JSON-like value and decodes JSON strings it finds along the way.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

# Metadata keys that carry a result's source document, in order of preference. Managed
# KBs return `_document_id` (s3:// URI) and `_source_uri` (HTTPS object URL); classic KBs
# return `x-amz-bedrock-kb-source-uri`. Only the first one present is used per result.
SOURCE_URI_KEYS = ("x-amz-bedrock-kb-source-uri", "_document_id", "_source_uri")


@dataclass
class RetrievalSummary:
    sources: list[str] = field(default_factory=list)
    source_uris: list[str] = field(default_factory=list)
    generated_answer: str | None = None
    citation_count: int = 0
    result_count: int = 0

    def merge(self, other: RetrievalSummary) -> None:
        for uri in other.source_uris:
            _append_source(self, uri)
        if other.generated_answer and not self.generated_answer:
            self.generated_answer = other.generated_answer
        self.citation_count += other.citation_count
        self.result_count += other.result_count


def source_name(uri: str) -> str:
    """s3://bucket/documents/support-policy.md -> support-policy.md"""
    return unquote(uri.rstrip("/").rsplit("/", 1)[-1])


def _append_source(summary: RetrievalSummary, uri: str) -> None:
    if uri not in summary.source_uris:
        summary.source_uris.append(uri)
    name = source_name(uri)
    if name not in summary.sources:
        summary.sources.append(name)


def _decode(value: Any) -> Any:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped[:1] in "{[":
            try:
                return json.loads(stripped)
            except json.JSONDecodeError:
                return value
    return value


def _walk(value: Any, summary: RetrievalSummary, depth: int = 0) -> None:
    if depth > 20:
        return
    value = _decode(value)
    if isinstance(value, list):
        for item in value:
            _walk(item, summary, depth + 1)
        return
    if not isinstance(value, dict):
        return

    for key in SOURCE_URI_KEYS:
        uri = value.get(key)
        if isinstance(uri, str) and uri:
            _append_source(summary, uri)
            break
    s3_location = value.get("s3Location")
    if isinstance(s3_location, dict) and isinstance(s3_location.get("uri"), str):
        _append_source(summary, s3_location["uri"])

    generated = value.get("generatedResponse")
    if isinstance(generated, dict):
        answer = generated.get("answer")
        if isinstance(answer, str) and answer and not summary.generated_answer:
            summary.generated_answer = answer
        citations = generated.get("citations")
        if isinstance(citations, list):
            summary.citation_count += len(citations)

    results = value.get("results")
    if isinstance(results, list) and any(isinstance(r, dict) and "content" in r for r in results):
        summary.result_count += len(results)

    for key, child in value.items():
        if key != "generatedResponse":
            _walk(child, summary, depth + 1)


def summarize(value: Any) -> RetrievalSummary:
    """Summarize a tool result (MCP CallToolResult dict, Claude mcp_tool_result, or raw JSON)."""
    summary = RetrievalSummary()
    _walk(value, summary)
    return summary
