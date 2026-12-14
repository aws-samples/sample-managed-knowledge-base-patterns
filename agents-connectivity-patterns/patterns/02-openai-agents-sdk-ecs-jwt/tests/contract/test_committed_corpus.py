"""Contract: the committed corpus is exactly what the generator produces."""

import generate_corpus as gc


def test_committed_corpus_matches_generator() -> None:
    assert gc.main([]) == 0


def test_manifest_hash_is_stable() -> None:
    manifest_text = gc.MANIFEST_PATH.read_text(encoding="utf-8")
    assert gc.manifest_hash(manifest_text) == gc.manifest_hash(
        gc.build_manifest(gc.build_documents())
    )


def test_suggested_questions_include_lookup_and_cross_document() -> None:
    kinds = {q["kind"] for q in gc.load_yaml(gc.QUESTIONS_PATH)["questions"]}
    assert kinds == {"lookup", "cross-document"}
