"""Deterministic generator and validator for the Northstar Fleet Services corpus.

Every policy fact lives in FACTS below and is rendered into the documents, so the
documents, suggested questions, and expected answers cannot drift apart silently.

The corpus lives once at the repository root and is shared by every pattern. Each
pattern still uploads it into its own bucket and Managed KB.

Usage (from any pattern, which supplies the Python environment):
    scripts/generate-corpus.sh            # validate committed corpus
    scripts/generate-corpus.sh --update   # rewrite documents and manifest
"""

from __future__ import annotations

import argparse
import hashlib
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

CORPUS_VERSION = "1.0.0"
CORPUS_SEED = 20261005
COMPANY = "Northstar Fleet Services"

CORPUS_DIR = Path(__file__).resolve().parent
DOCUMENTS_DIR = CORPUS_DIR / "documents"
MANIFEST_PATH = CORPUS_DIR / "manifest.yaml"
QUESTIONS_PATH = CORPUS_DIR / "suggested-questions.yaml"
ANSWERS_PATH = CORPUS_DIR / "expected-answers.yaml"

FACTS: dict[str, Any] = {
    "plans": {
        "starter": {"name": "Starter", "max_bikes": 25, "dashboard_history_days": 30},
        "dispatch": {"name": "Dispatch", "max_bikes": 150, "dashboard_history_days": 90},
        "fleet_pro": {"name": "Fleet Pro", "dashboard_history_days": 365},
    },
    "support": {
        "standard": {"sev1": "30 minutes", "sev2": "2 hours"},
        "priority": {"sev1": "15 minutes", "sev2": "1 hour"},
        "sev3": "1 business day",
        "sev4": "2 business days",
        "sev1_update_interval": "30 minutes",
        "escalate_manager_after": "2 hours",
        "escalate_vp_after": "4 hours",
        "sev1_unlock_failure_threshold": "25%",
    },
    "maintenance": {
        "eu": {"region": "EU", "day": "Tuesday", "start": "01:00", "end": "03:00"},
        "na": {"region": "North America", "day": "Wednesday", "start": "07:00", "end": "09:00"},
        "apac": {"region": "APAC", "day": "Sunday", "start": "16:00", "end": "18:00"},
        "notice_days": 7,
        "emergency_notice_hours": 4,
        "fleet_pro_deferrals_per_quarter": 1,
    },
    "warranty": {
        "months": 24,
        "cycles": 800,
        "min_capacity_pct": 70,
        "ingress_rating": "IP54",
        "replacement_business_days": 10,
        "unused_return_days": 30,
    },
    "data": {
        "raw_retention": "13 months",
        "location_trail_retention": "90 days",
        "aggregate_retention": "5 years",
        "termination_deletion_days": 30,
        "rider_deletion_days": 14,
        "residency": {
            "EU": "Frankfurt, Germany",
            "North America": "Virginia, United States",
            "APAC": "Singapore",
        },
    },
}


@dataclass(frozen=True)
class Document:
    name: str
    title: str
    body: str

    def render(self) -> str:
        header = (
            f"# {self.title}\n\n"
            f"_{COMPANY} is a fictional company. This document is synthetic sample data "
            f"(corpus version {CORPUS_VERSION})._\n\n"
        )
        return header + self.body.strip() + "\n"


def _sample_ids(rng: random.Random) -> dict[str, str]:
    """Example identifiers used in worked examples; fixed by CORPUS_SEED."""
    return {
        "fleet_eu": f"FLT-EU-{rng.randint(1000, 9999)}",
        "fleet_na": f"FLT-NA-{rng.randint(1000, 9999)}",
        "incident": f"INC-{rng.randint(100000, 999999)}",
        "rma": f"RMA-{rng.randint(10000, 99999)}",
    }


def _product_and_plans(ids: dict[str, str]) -> Document:
    p = FACTS["plans"]
    s, d = p["starter"], p["dispatch"]
    fp = p["fleet_pro"]
    body = f"""
{COMPANY} operates connected electric delivery bicycles for business customers. Every
plan includes the bikes, swappable batteries, the rider app, and the fleet console.

## Plan comparison

| Capability | {s["name"]} | {d["name"]} | {fp["name"]} |
|---|---|---|---|
| Maximum fleet size | {s["max_bikes"]} bikes | {d["max_bikes"]} bikes | No limit |
| Live fleet map | Yes | Yes | Yes |
| Battery health dashboard | Yes | Yes | Yes |
| Dashboard telemetry history | {s["dashboard_history_days"]} days | \
{d["dashboard_history_days"]} days | {fp["dashboard_history_days"]} days |
| Route planning and geofencing | No | Yes | Yes |
| Fleet API | No | Read-only | Read and write |
| Raw telemetry export | No | No | Yes, daily Parquet files |
| Single sign-on (SAML) | No | No | Yes |
| Support level | Standard Support | Standard Support | Priority Support |
| Named technical account manager | No | No | Yes |

## {s["name"]}

{s["name"]} is for pilots and small teams of up to {s["max_bikes"]} bikes. It includes the
live fleet map, battery health dashboard, and monthly summary reports. It does not
include API access or raw telemetry export.

## {d["name"]}

{d["name"]} supports up to {d["max_bikes"]} bikes and adds route planning, geofencing, and a
read-only Fleet API for integrating bike status into dispatch systems.

## {fp["name"]}

{fp["name"]} has no fleet size limit. It is the only plan that can export raw telemetry:
a daily Parquet export of per-bike sensor readings delivered to a customer-owned
storage location. {fp["name"]} also includes Priority Support, SAML single sign-on, a
read-write Fleet API, and a named technical account manager.

## Example

Fleet {ids["fleet_eu"]} runs 180 bikes in Amsterdam. Because it exceeds
{d["max_bikes"]} bikes it must be on {fp["name"]}, so it receives Priority Support and
daily raw telemetry exports.

## Changing plans

Upgrades take effect immediately. Downgrades take effect at the start of the next
billing month and require the fleet to be within the target plan's bike limit.
"""
    return Document("product-and-plans.md", "Product and Plans", body)


def _support_policy(ids: dict[str, str]) -> Document:
    sp = FACTS["support"]
    std, pri = sp["standard"], sp["priority"]
    body = f"""
This policy defines incident severity levels, initial response targets, and the
escalation process for all {COMPANY} customers.

## Severity levels

- **Severity 1:** a fleet-wide outage or a rider safety issue, for example more than
  {sp["sev1_unlock_failure_threshold"]} of a fleet's bikes cannot unlock, or a brake or
  battery safety alert.
- **Severity 2:** a major feature is degraded for many riders, such as route planning
  or the rider app failing in one city.
- **Severity 3:** a minor defect with a workaround.
- **Severity 4:** a question or feature request.

## Initial response targets

The initial response target is the time from a customer raising an incident to a
{COMPANY} engineer acknowledging it and starting work.

| Severity | Standard Support | Priority Support |
|---|---|---|
| Severity 1 | {std["sev1"]}, 24x7 | {pri["sev1"]}, 24x7 |
| Severity 2 | {std["sev2"]}, 24x7 | {pri["sev2"]}, 24x7 |
| Severity 3 | {sp["sev3"]} | {sp["sev3"]} |
| Severity 4 | {sp["sev4"]} | {sp["sev4"]} |

Priority Support is included with the Fleet Pro plan. All other plans receive Standard
Support.

## Raising a Severity 1 incident

Severity 1 incidents must be raised by phone through the support hotline or with the
urgent button in the fleet console. Email is not accepted for Severity 1 incidents.

## Escalation

- Severity 1 customers receive status updates every {sp["sev1_update_interval"]}.
- A Severity 1 incident unresolved after {sp["escalate_manager_after"]} escalates to the
  duty engineering manager.
- A Severity 1 incident unresolved after {sp["escalate_vp_after"]} escalates to the vice
  president of operations.

## Example

Incident {ids["incident"]} was raised as Severity 1 by a Standard Support customer at
09:00. The initial response target was 09:30, and an unresolved incident would have
escalated to the duty engineering manager at 11:00.
"""
    return Document("support-policy.md", "Support Policy", body)


def _maintenance_windows(ids: dict[str, str]) -> Document:
    m = FACTS["maintenance"]
    rows = "\n".join(
        f"| {w['region']} | {w['day']} | {w['start']}–{w['end']} UTC |"
        for w in (m["eu"], m["na"], m["apac"])
    )
    eu = m["eu"]
    body = f"""
{COMPANY} performs planned platform maintenance in a weekly standard window for each
region. Bikes keep riding during maintenance, but the fleet console and Fleet API may
be read-only for part of the window.

## Standard maintenance windows

All times are in UTC and do not change with daylight saving time.

| Region | Day | Window |
|---|---|---|
{rows}

## Notice

- Customers receive at least {m["notice_days"]} days' notice before planned work that
  uses a standard window.
- Emergency maintenance outside a standard window is announced at least
  {m["emergency_notice_hours"]} hours in advance unless a safety issue requires
  immediate action.
- Fleet Pro customers may defer {m["fleet_pro_deferrals_per_quarter"]} standard window
  per quarter by contacting their technical account manager.

## Incidents during maintenance

Support response targets are not paused during maintenance windows. A Severity 1
incident raised during a window is handled by the on-call maintenance lead, who can
halt or roll back the maintenance.

## Example

Fleet {ids["fleet_eu"]} is an EU fleet, so its standard window is every {eu["day"]}
from {eu["start"]} to {eu["end"]} UTC.
"""
    return Document("maintenance-windows.md", "Maintenance Windows", body)


def _warranty_and_returns(ids: dict[str, str]) -> Document:
    w = FACTS["warranty"]
    body = f"""
This document describes battery warranty coverage, exclusions, and the return
process for {COMPANY} bikes and batteries.

## Battery warranty

Batteries are covered for {w["months"]} months or {w["cycles"]} full charge cycles,
whichever comes first. A battery that falls below {w["min_capacity_pct"]}% of its rated
capacity within the warranty period is treated as defective and replaced.

## Exclusions

The battery warranty does not cover:

- Water damage caused by submersion. Batteries are rated {w["ingress_rating"]}, so
  riding in rain is normal use and rain exposure is covered, but damage from
  submersion, such as riding through flood water, is not covered.
- Physical impact damage, such as a dropped or crushed battery.
- Damage from third-party chargers.
- Batteries that have been opened or modified by anyone other than {COMPANY}.

## Warranty claims

1. Raise a claim in the fleet console with the battery serial number.
2. {COMPANY} issues a return merchandise authorization (RMA) and a prepaid shipping
   label.
3. A replacement battery ships within {w["replacement_business_days"]} business days of
   the defective battery being received.

## Returns of unused equipment

Unused bikes and batteries can be returned within {w["unused_return_days"]} days of
delivery for a full refund.

## Example

Return {ids["rma"]} covered a battery at 64% capacity after 14 months and 510 cycles.
It was within both the time and cycle limits and below the capacity threshold, so it
was replaced under warranty.
"""
    return Document("warranty-and-returns.md", "Warranty and Returns", body)


def _security_and_data(ids: dict[str, str]) -> Document:
    d = FACTS["data"]
    residency = "\n".join(f"| {region} | {loc} |" for region, loc in d["residency"].items())
    body = f"""
This document describes where {COMPANY} stores fleet telemetry, how long it is kept,
how customers export it, and how it is deleted.

## Data residency

Telemetry is stored in the region where the fleet is registered and is not moved
between regions.

| Fleet region | Storage location |
|---|---|
{residency}

## Retention

| Data | Retention |
|---|---|
| Raw telemetry (per-bike sensor readings) | {d["raw_retention"]} |
| Rider location trails | {d["location_trail_retention"]} |
| Aggregated fleet reports | {d["aggregate_retention"]} |

Data is deleted automatically at the end of its retention period.

## Export

- All plans can download monthly summary reports as CSV from the fleet console.
- Raw telemetry export is available only on the Fleet Pro plan, as daily Parquet files.
  Only telemetry still within the {d["raw_retention"]} retention period can be exported.

## Deletion

- When a contract ends, all fleet data is deleted within
  {d["termination_deletion_days"]} days.
- A customer can request deletion of an individual rider's data. Deletion completes
  within {d["rider_deletion_days"]} days.

## Security

Telemetry is encrypted at rest with AES-256 and in transit with TLS 1.2 or later.

## Example

Fleet {ids["fleet_na"]} is registered in North America, so its telemetry is stored in
Virginia, United States, and its raw telemetry is kept for {d["raw_retention"]}.
"""
    return Document("security-and-data.md", "Security and Data", body)


def build_documents() -> list[Document]:
    ids = _sample_ids(random.Random(CORPUS_SEED))  # noqa: S311 - deterministic sample IDs, not security
    return [
        _product_and_plans(ids),
        _support_policy(ids),
        _maintenance_windows(ids),
        _warranty_and_returns(ids),
        _security_and_data(ids),
    ]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_manifest(documents: list[Document]) -> str:
    manifest = {
        "corpus_version": CORPUS_VERSION,
        "seed": CORPUS_SEED,
        "generator": "corpus/generate_corpus.py",
        "documents": [
            {
                "name": doc.name,
                "sha256": sha256_text(doc.render()),
                "bytes": len(doc.render().encode("utf-8")),
            }
            for doc in documents
        ],
    }
    return yaml.safe_dump(manifest, sort_keys=False)


def manifest_hash(manifest_text: str) -> str:
    """Hash recorded in build/ingestion.json to identify the ingested corpus."""
    return sha256_text(manifest_text)


def load_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def validate_metadata(documents: dict[str, str], questions: Any, answers: Any) -> list[str]:
    """Check questions and expected answers against the rendered documents."""
    errors: list[str] = []
    question_ids: list[str] = []
    for question in questions.get("questions", []):
        qid = question.get("id")
        if not qid or not question.get("prompt"):
            errors.append(f"question missing id or prompt: {question!r}")
            continue
        question_ids.append(qid)
        sources = question.get("expected_sources") or []
        if not sources:
            errors.append(f"{qid}: no expected_sources")
        for source in sources:
            if source not in documents:
                errors.append(f"{qid}: expected source {source} does not exist")
    if len(set(question_ids)) != len(question_ids):
        errors.append("duplicate question ids")

    answer_map = {a.get("id"): a for a in answers.get("answers", [])}
    if set(answer_map) != set(question_ids):
        errors.append(
            "expected-answers ids do not match suggested-questions ids: "
            f"missing={sorted(set(question_ids) - set(answer_map))} "
            f"extra={sorted(set(answer_map) - set(question_ids))}"
        )

    for question in questions.get("questions", []):
        qid = question.get("id")
        answer = answer_map.get(qid)
        if answer is None:
            continue
        source_text = " ".join(
            documents[s] for s in question.get("expected_sources", []) if s in documents
        ).lower()
        facts = answer.get("required_facts") or []
        if not facts:
            errors.append(f"{qid}: no required_facts")
        for fact in facts:
            options = fact.get("any_of") or []
            if not options:
                errors.append(f"{qid}: fact {fact.get('id')} has no any_of options")
            elif not any(option.lower() in source_text for option in options):
                errors.append(
                    f"{qid}: fact {fact.get('id')} not found in expected sources {options}"
                )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--update", action="store_true", help="rewrite documents and manifest")
    args = parser.parse_args(argv)

    documents = build_documents()
    rendered = {doc.name: doc.render() for doc in documents}
    manifest_text = build_manifest(documents)

    if args.update:
        DOCUMENTS_DIR.mkdir(parents=True, exist_ok=True)
        for stale in DOCUMENTS_DIR.glob("*.md"):
            if stale.name not in rendered:
                stale.unlink()
        for name, text in rendered.items():
            (DOCUMENTS_DIR / name).write_text(text, encoding="utf-8")
        MANIFEST_PATH.write_text(manifest_text, encoding="utf-8")
        print(f"Wrote {len(rendered)} documents and manifest.yaml")

    errors: list[str] = []
    on_disk = {p.name for p in DOCUMENTS_DIR.glob("*.md")}
    for name in sorted(on_disk - set(rendered)):
        errors.append(f"unexpected document {name}")
    for name, text in rendered.items():
        path = DOCUMENTS_DIR / name
        if not path.exists():
            errors.append(f"missing document {name}")
        elif path.read_text(encoding="utf-8") != text:
            errors.append(f"document {name} differs from generator output")
    if not MANIFEST_PATH.exists() or MANIFEST_PATH.read_text(encoding="utf-8") != manifest_text:
        errors.append("manifest.yaml differs from generator output")

    errors += validate_metadata(rendered, load_yaml(QUESTIONS_PATH), load_yaml(ANSWERS_PATH))

    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        if not args.update:
            print("Run scripts/generate-corpus.sh --update to regenerate.", file=sys.stderr)
        return 1
    print(
        f"Corpus {CORPUS_VERSION} valid: {len(rendered)} documents, "
        f"manifest hash {manifest_hash(manifest_text)[:12]}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
