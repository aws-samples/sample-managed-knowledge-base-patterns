# Northstar Fleet Services corpus

**Northstar Fleet Services is a fictional company.** It runs connected electric
delivery bicycle fleets for business customers. All of its policies are synthetic
sample data, made up so retrieval can be tested against known facts.

- Corpus version: `1.0.0`
- Generation seed: `20261005`. The seed only sets the example IDs; every policy fact is
  fixed in the generator.
- Generator: `corpus/generate_corpus.py`

This is the only copy of the corpus in the repository. All three patterns read it from
here, and each one uploads it into its own bucket and Managed Knowledge Base, so no
cloud resources are shared.

## Documents

| Document | Contents |
|---|---|
| `product-and-plans.md` | Starter, Dispatch, and Fleet Pro plan differences |
| `support-policy.md` | Severity levels, response targets, escalation process |
| `maintenance-windows.md` | EU, North America, and APAC maintenance schedules |
| `warranty-and-returns.md` | Battery coverage, exclusions, return process |
| `security-and-data.md` | Telemetry regions, retention, export, deletion |

## Suggested questions

Questions are in `suggested-questions.yaml`. The facts each answer must contain are in
`expected-answers.yaml`. Tests check facts and sources, never exact wording.

| Question ID | Kind | Expected sources |
|---|---|---|
| `severity-one` | Lookup | `support-policy.md` |
| `eu-maintenance` | Lookup | `maintenance-windows.md` |
| `water-damage` | Lookup | `warranty-and-returns.md` |
| `telemetry-export` | Cross-document | `product-and-plans.md`, `security-and-data.md` |
| `incident-during-maintenance` | Cross-document | `support-policy.md`, `maintenance-windows.md`, `product-and-plans.md` |

## Regenerating

Run these from any pattern directory; the pattern provides the Python environment:

```bash
scripts/generate-corpus.sh            # validate the committed corpus
scripts/generate-corpus.sh --update   # rewrite documents and manifest.yaml
```

To change a fact, edit `FACTS` in the generator, run with `--update`, and commit
everything. A corpus change affects every pattern: each one picks it up on its next
`./deploy.sh`, which reingests because the manifest hash changed. Validation fails
when:

- a committed document or `manifest.yaml` differs from the generator output,
- a question cites a document that doesn't exist, or
- a required fact doesn't appear in that question's expected sources.

## Verifying the ingested version

Each pattern's `scripts/ingest.sh` writes the SHA-256 of `manifest.yaml` to that
pattern's `build/ingestion.json`.
`./deploy.sh` skips ingestion when that hash matches the current manifest. The smoke
test checks the ingested documents against the manifest.
