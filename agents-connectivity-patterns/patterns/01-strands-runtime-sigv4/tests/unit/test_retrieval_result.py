"""Unit tests for AgenticRetrieveStream result parsing."""

import json

from retrieval_result import source_name, summarize

AGENTIC_RESULT = {
    "result": {
        "results": [
            {
                "content": {"text": "Severity 1: 30 minutes", "mimeType": "text/plain"},
                "metadata": {"x-amz-bedrock-kb-source-uri": "s3://b/documents/support-policy.md"},
            },
            {
                "content": {"text": "Fleet Pro: Priority Support"},
                "metadata": {
                    "x-amz-bedrock-kb-source-uri": "s3://b/documents/product-and-plans.md"
                },
            },
            {
                "content": {"text": "duplicate chunk"},
                "metadata": {"x-amz-bedrock-kb-source-uri": "s3://b/documents/support-policy.md"},
            },
        ],
        "generatedResponse": {
            "answer": "The target is 30 minutes.",
            "citations": [{"startIndex": 0, "endIndex": 10, "references": [{"resultIndex": 0}]}],
        },
    }
}


def test_summarizes_raw_result() -> None:
    summary = summarize(AGENTIC_RESULT)
    assert summary.sources == ["support-policy.md", "product-and-plans.md"]
    assert summary.generated_answer == "The target is 30 minutes."
    assert summary.citation_count == 1
    assert summary.result_count == 3


def test_summarizes_mcp_text_envelope() -> None:
    mcp_result = {
        "content": [{"type": "text", "text": json.dumps(AGENTIC_RESULT)}],
        "isError": False,
    }
    assert summarize(mcp_result).sources == ["support-policy.md", "product-and-plans.md"]


def test_summarizes_strands_tool_result() -> None:
    tool_result = {
        "toolUseId": "t1",
        "status": "success",
        "content": [{"text": json.dumps(AGENTIC_RESULT)}],
    }
    assert summarize(tool_result).generated_answer == "The target is 30 minutes."


def test_summarizes_structured_content() -> None:
    mcp_result = {"content": [], "structuredContent": AGENTIC_RESULT}
    assert summarize(mcp_result).sources[0] == "support-policy.md"


def test_reads_retrieve_s3_location() -> None:
    retrieve = {
        "retrievalResults": [{"location": {"s3Location": {"uri": "s3://b/documents/a.md"}}}]
    }
    assert summarize(retrieve).sources == ["a.md"]


def test_reads_managed_kb_metadata_keys() -> None:
    """Shape observed from the Managed KB connector through Gateway."""
    managed = {
        "results": [
            {
                "content": {"text": "Severity 1: 30 minutes", "mimeType": "text/plain"},
                "metadata": {
                    "_document_title": "support-policy.md",
                    "_document_id": "s3://b/documents/support-policy.md",
                    "_source_uri": "https://b.s3.us-east-1.amazonaws.com/documents/support-policy.md",
                    "_data_source_type": "S3",
                },
                "sourceRetriever": {"identifier": "KB1"},
            },
            {
                "content": {"text": "Maintenance window"},
                "metadata": {
                    "_source_uri": "https://b.s3.us-east-1.amazonaws.com/documents/maintenance-windows.md"
                },
            },
        ],
        "generatedResponse": {"answer": "30 minutes.", "citations": [{"references": []}]},
    }
    mcp_result = {"content": [{"type": "text", "text": json.dumps(managed)}], "isError": False}
    summary = summarize(mcp_result)
    assert summary.sources == ["support-policy.md", "maintenance-windows.md"]
    assert summary.source_uris == [
        "s3://b/documents/support-policy.md",
        "https://b.s3.us-east-1.amazonaws.com/documents/maintenance-windows.md",
    ]
    assert summary.result_count == 2


def test_non_json_text_has_no_sources() -> None:
    summary = summarize({"content": [{"type": "text", "text": "Access denied"}]})
    assert summary.sources == []
    assert summary.generated_answer is None


def test_source_name_decodes_uri() -> None:
    assert source_name("s3://b/documents/my%20doc.md") == "my doc.md"
