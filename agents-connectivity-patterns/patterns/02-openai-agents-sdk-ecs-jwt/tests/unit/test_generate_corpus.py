"""Unit tests for the deterministic corpus generator and metadata validator."""

import generate_corpus as gc


def test_generation_is_deterministic() -> None:
    first = {d.name: d.render() for d in gc.build_documents()}
    second = {d.name: d.render() for d in gc.build_documents()}
    assert first == second
    assert gc.build_manifest(gc.build_documents()) == gc.build_manifest(gc.build_documents())


def test_generates_the_five_documents() -> None:
    names = [d.name for d in gc.build_documents()]
    assert names == [
        "product-and-plans.md",
        "support-policy.md",
        "maintenance-windows.md",
        "warranty-and-returns.md",
        "security-and-data.md",
    ]


def test_every_document_is_marked_fictional() -> None:
    for doc in gc.build_documents():
        assert "fictional company" in doc.render()


def _docs() -> dict[str, str]:
    return {"a.md": "The window is Tuesday at 01:00 UTC.", "b.md": "Retained 13 months."}


def test_validator_accepts_consistent_metadata() -> None:
    questions = {"questions": [{"id": "q", "prompt": "When?", "expected_sources": ["a.md"]}]}
    answers = {"answers": [{"id": "q", "required_facts": [{"id": "d", "any_of": ["tuesday"]}]}]}
    assert gc.validate_metadata(_docs(), questions, answers) == []


def test_validator_rejects_missing_source_document() -> None:
    questions = {"questions": [{"id": "q", "prompt": "When?", "expected_sources": ["c.md"]}]}
    answers = {"answers": [{"id": "q", "required_facts": [{"id": "d", "any_of": ["x"]}]}]}
    errors = gc.validate_metadata(_docs(), questions, answers)
    assert any("c.md does not exist" in e for e in errors)


def test_validator_rejects_fact_absent_from_expected_sources() -> None:
    # The fact exists in b.md, but the question only cites a.md.
    questions = {"questions": [{"id": "q", "prompt": "How long?", "expected_sources": ["a.md"]}]}
    answers = {"answers": [{"id": "q", "required_facts": [{"id": "r", "any_of": ["13 months"]}]}]}
    errors = gc.validate_metadata(_docs(), questions, answers)
    assert any("not found in expected sources" in e for e in errors)


def test_validator_rejects_mismatched_answer_ids() -> None:
    questions = {"questions": [{"id": "q", "prompt": "When?", "expected_sources": ["a.md"]}]}
    answers = {"answers": [{"id": "other", "required_facts": [{"id": "d", "any_of": ["x"]}]}]}
    errors = gc.validate_metadata(_docs(), questions, answers)
    assert any("do not match" in e for e in errors)
