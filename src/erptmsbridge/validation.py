"""Validation metrics against synthetic ground truth (see docs/validation_protocol.md).

Measures: record-matching precision/recall/F1, reconciliation accuracy (line status and
exception detection), milestone status accuracy, data integrity (idempotency, no lost or
duplicated records, referential checks) and local synchronization latency on SQLite.
"""
from __future__ import annotations

import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import db
from .config import BridgeConfig
from .dataset import FIELD_BY_KIND
from .exceptions import EXCEPTION_TYPES
from .inventory import apply_sync, ledger_totals
from .pipeline import run_pipeline
from .schemas import split_valid
from .synth import SynthResult


def prf(tp: int, fp: int, fn: int) -> dict[str, Any]:
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * precision * recall / (precision + recall) if precision and recall else (0.0 if tp + fp + fn else None)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1}


def evaluate_accuracy(synth: SynthResult, cfg: BridgeConfig) -> dict[str, Any]:
    """Raw counts for one synthetic dataset (counts, not ratios, so that seeds can be pooled)."""
    result = run_pipeline(synth.dataset, cfg)
    truth = synth.truth
    predicted = {m.shipment_id: m.po_number for m in result.matches}
    method = {m.shipment_id: m.method for m in result.matches}
    matching = Counter()
    by_noise: dict[str, Counter] = defaultdict(Counter)
    for sid, true_po in truth["matches"].items():
        got = predicted.get(sid)
        outcome = ("tp" if got == true_po else "fn") if true_po else ("true_unmatched" if got is None else "false_match")
        matching[outcome] += 1
        matching["fp"] += bool(got) and got != true_po          # a wrong PO is both a false positive ...
        by_noise[truth["reference_noise"][sid]][outcome] += 1  # ... and (via "fn") a missed true pair
    truth_exc = {(e["type"], e["entity_key"]) for e in truth["exceptions"]}
    found_exc = {(e.type, e.entity_key) for e in result.exceptions}
    exceptions = {kind: {"tp": len({k for k in truth_exc & found_exc if k[0] == kind}),
                         "fp": len({k for k in found_exc - truth_exc if k[0] == kind}),
                         "fn": len({k for k in truth_exc - found_exc if k[0] == kind})} for kind in EXCEPTION_TYPES}
    line_truth = {(l["po_number"], l["sku"]): (l["ship_status"], l["receipt_status"]) for l in truth["line_status"]}
    lines_ok = sum(1 for l in result.recon_lines if line_truth.get((l.po_number, l.sku)) == (l.ship_status, l.receipt_status))
    status_ok = sum(1 for sid, status in truth["shipment_status"].items() if result.statuses[sid].status == status)
    return {
        "matching": dict(matching), "matching_by_reference_noise": {k: dict(v) for k, v in by_noise.items()},
        "match_methods": dict(Counter(method.values())),
        "exceptions": exceptions,
        "lines": {"correct": lines_ok, "total": len(line_truth)},
        "milestone_status": {"correct": status_ok, "total": len(truth["shipment_status"])},
    }


def evaluate_integrity(synth: SynthResult, cfg: BridgeConfig, database_url: str | None = None) -> dict[str, Any]:
    """Load the dataset into a database twice, sync twice, and check integrity and timings.

    Uses a throw-away SQLite file unless ``database_url`` is given (CI passes PostgreSQL).
    """
    data = synth.dataset
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        engine = db.make_engine(database_url or f"sqlite:///{Path(tmp, 'validation.db').as_posix()}")
        db.Base.metadata.drop_all(engine)
        db.Base.metadata.create_all(engine)
        try:
            with Session(engine) as session:
                started = time.perf_counter()
                first = {}
                for kind in FIELD_BY_KIND:
                    valid, rejected = split_valid(kind, data.records(kind))
                    first[kind] = {**db.upsert(session, kind, valid), "rejected": len(rejected)}
                session.commit()
                ingested = time.perf_counter()
                stored = db.load_dataset(session)
                result = run_pipeline(stored, cfg)
                reconciled = time.perf_counter()
                receipts = result.applicable_receipts(stored)
                sync1 = apply_sync(session, receipts)
                session.commit()
                synced = time.perf_counter()
                totals1 = ledger_totals(session)

                second = {kind: db.upsert(session, kind, data.records(kind)) for kind in FIELD_BY_KIND}
                sync2 = apply_sync(session, result.applicable_receipts(db.load_dataset(session)))
                session.commit()
                rows = {kind: session.scalar(select(func.count()).select_from(db.MODELS[kind][0])) for kind in FIELD_BY_KIND}

                def ids(kind: str, records: list[dict[str, Any]]) -> set[tuple[Any, ...]]:
                    names = db.MODELS[kind][0].__table__.primary_key.columns.keys()
                    return {tuple(r[n] for n in names) for r in records}

                def by_id(kind: str, records: list[dict[str, Any]]) -> dict[tuple[Any, ...], dict[str, Any]]:
                    names = db.MODELS[kind][0].__table__.primary_key.columns.keys()
                    return {tuple(r[n] for n in names): db.normalize(kind, r) for r in records}

                unique_in = {kind: len(ids(kind, data.records(kind))) for kind in FIELD_BY_KIND}
                expected_totals: dict[str, float] = defaultdict(float)
                for r in receipts:
                    expected_totals[f"{r['sku']}@{r['location_code']}"] += float(r["quantity_received"])
                receipt_ids = {r["receipt_id"] for r in stored.goods_receipts}
                po_numbers = {po["po_number"] for po in stored.purchase_orders}
                ledger_ids = set(session.scalars(select(db.InventoryLedgerRow.receipt_id)))
                checks = {
                    "no_rejected_records": all(v["rejected"] == 0 for v in first.values()),
                    "no_lost_or_duplicated_records": rows == unique_in and all(
                        ids(kind, stored.records(kind)) == ids(kind, data.records(kind)) for kind in FIELD_BY_KIND),
                    "stored_content_equals_input": all(
                        by_id(kind, stored.records(kind)) == by_id(kind, data.records(kind)) for kind in FIELD_BY_KIND),
                    "reingest_is_noop": all(v["inserted"] == 0 and v["updated"] == 0 for v in second.values()),
                    "resync_is_noop": sync2.changed == 0 and ledger_totals(session) == totals1,
                    "ledger_matches_receipts": totals1 == dict(expected_totals) and sync1.inserted == len(receipts),
                    "ledger_references_existing_receipts": ledger_ids <= receipt_ids,
                    "ledger_excludes_duplicate_receipts": not (ledger_ids & set(result.duplicate_receipts)),
                    "matches_reference_existing_pos": all(m.po_number in po_numbers for m in result.matches if m.po_number),
                }
        finally:
            engine.dispose()
    total_records = sum(unique_in.values())
    return {
        "checks": checks,
        "records": total_records, "receipts_synced": sync1.inserted,
        "seconds": {"ingest": ingested - started, "reconcile": reconciled - ingested, "inventory_sync": synced - reconciled,
                    "end_to_end": synced - started},
        "ms_per_receipt_synced": 1000 * (synced - reconciled) / max(sync1.inserted, 1),
        "records_per_second_end_to_end": total_records / (synced - started),
    }


def pool(per_seed: list[dict[str, Any]]) -> dict[str, Any]:
    """Pool raw counts across seeds into the headline metrics."""
    matching: Counter = Counter()
    by_noise: dict[str, Counter] = defaultdict(Counter)
    exc: dict[str, Counter] = {kind: Counter() for kind in EXCEPTION_TYPES}
    lines, status = Counter(), Counter()
    for run in per_seed:
        matching.update(run["matching"])
        for noise, counts in run["matching_by_reference_noise"].items():
            by_noise[noise].update(counts)
        for kind in EXCEPTION_TYPES:
            exc[kind].update(run["exceptions"][kind])
        lines.update(run["lines"])
        status.update(run["milestone_status"])
    per_type = {kind: prf(c["tp"], c["fp"], c["fn"]) for kind, c in exc.items()}
    f1s = [v["f1"] for v in per_type.values() if v["f1"] is not None]
    recalls = [v["recall"] for v in per_type.values() if v["recall"] is not None]
    return {
        "matching": {**prf(matching["tp"], matching["fp"], matching["fn"]),
                     "true_unmatched": matching["true_unmatched"], "false_match_of_orphan_shipment": matching["false_match"]},
        "matching_recall_by_reference_noise": {
            noise: {"pairs": c["tp"] + c["fn"], "recall": c["tp"] / (c["tp"] + c["fn"]) if c["tp"] + c["fn"] else None}
            for noise, c in sorted(by_noise.items())},
        "exceptions_by_type": per_type,
        "exceptions_micro": prf(*(sum(c[k] for c in exc.values()) for k in ("tp", "fp", "fn"))),
        "exceptions_macro_f1": sum(f1s) / len(f1s) if f1s else None,
        "exceptions_min_recall": min(recalls) if recalls else None,
        "line_status_accuracy": lines["correct"] / lines["total"] if lines["total"] else None,
        "line_status_counts": dict(lines),
        "milestone_status_accuracy": status["correct"] / status["total"] if status["total"] else None,
        "milestone_status_counts": dict(status),
    }
