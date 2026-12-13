# Validation protocol

**Status:** frozen on 2026-12-12, *before* the validation run described here was executed.
The run records the SHA-256 of this file in `reports/validation_metrics.json`
(`protocol_sha256`) so that later edits to the protocol are detectable. The repository had no
version-control history at the time, so the "written before the run" ordering is asserted by
the author and cannot be independently verified from the files alone.

**Data:** 100 % synthetic, produced by `erptmsbridge.synth` (deterministic, seeded). No real
ERP, TMS, company, carrier or employer data is used anywhere in this project.

## 1. What is being validated

The reference pipeline (`erptmsbridge.pipeline.run_pipeline`) with the default `BridgeConfig`:

| Parameter | Value |
|---|---|
| `qty_tolerance_pct` / `qty_tolerance_abs` | 0.02 / 1.0 unit |
| `date_window_days` | 14 |
| `receipt_grace_days` | 7 |
| `overdue_po_grace_days` | 14 |
| `drift_tolerance` | 0.5 unit |
| `fuzzy_min_score` / `typo_min_score` / `fuzzy_min_margin` | 0.75 / 0.85 / 0.05 |
| `as_of` | 2026-11-30 |

## 2. Datasets

| Scenario | Seeds | Purchase orders per seed | Generator settings | Role |
|---|---|---|---|---|
| **Baseline** | 101, 102, 103, 104, 105 | 400 | `SynthConfig` defaults: 20 % re-formatted PO references, 5 % missing, 3 % one-digit typos, 10 % split shipments, 70 % of shipments have receipts that carry the shipment ID, each defect class injected into 2.5 % of POs | Acceptance criteria apply |
| **Stress** | 201, 202, 203 | 400 | 30 % re-formatted, 15 % missing, 10 % typos, 25 % split shipments, 30 % linked receipts, each defect class in 4 % of POs | Descriptive only - no acceptance criteria |

Seeds used during development (and therefore **excluded** from validation): 42 (the committed
sample in `data/sample/`), 7, 3, 4, 5 (unit tests) and 1, 2, 3 at 400 POs (development check
of the metrics code). The validation seeds above were not generated or inspected before this
protocol was frozen.

Injected defect classes and their ground-truth labels: shipments whose PO is absent from the
ERP (`missing_in_erp`); POs with receipts but no TMS shipment, and carrier events for unknown
shipments (`missing_in_tms`); shipments and goods receipts repeated under a new ID
(`duplicate`); shipped-vs-ordered and received-vs-shipped quantity deviations of 10-40 %
(`quantity_mismatch`); ship date before order date, receipt date before ship date, swapped
milestone timestamps (`date_mismatch`); delivered shipments with no receipt after the grace
period (`unreceipted_delivery`); ERP balances offset by 5-50 units (`inventory_drift`).
Non-defect noise: PO-reference formatting, in-tolerance (about 1 %) quantity deviations,
re-sent and late-arriving milestone events.

Ground truth comes from the generator's own bookkeeping of which shipment and receipt belong
to which PO, never from the bridge's matching code.

## 3. Metrics

Counts are pooled over the seeds of a scenario before ratios are computed.

1. **Record-matching accuracy.** A *true pair* is (shipment, PO) per ground truth.
   TP = shipment matched to its true PO; FP = shipment matched to any other PO (including a
   shipment whose PO does not exist in the ERP); FN = true pair not produced (unmatched or
   matched elsewhere). Precision = TP/(TP+FP), recall = TP/(TP+FN), F1 = harmonic mean.
   Recall is also reported per reference-noise class (clean / format / null / typo).
2. **Reconciliation accuracy.**
   (a) *Line-status accuracy*: share of PO lines whose (`ship_status`, `receipt_status`) pair
   equals ground truth.
   (b) *Exception detection*: precision / recall / F1 per exception type on the set of
   (type, offending record) keys; macro-F1 is the unweighted mean of the seven per-type F1s.
3. **Milestone status accuracy.** Share of shipments whose derived status equals the furthest
   milestone actually emitted, despite re-sent, re-keyed and late-arriving events.
4. **Data integrity** (per baseline seed, against a fresh SQLite database file): every input
   record accepted by schema validation; row count per table equals the number of distinct
   input IDs and stored content equals input content (no lost or duplicated records);
   re-ingesting the whole dataset inserts and updates nothing; re-running inventory sync
   changes nothing; ledger totals equal the sum of non-duplicate receipts; every ledger row
   references an existing receipt; no duplicate receipt reaches the ledger; every match
   references an existing PO.
5. **Synchronization latency.** Wall-clock seconds, single process, for (i) validating and
   upserting all records, (ii) loading them back and running matching + reconciliation,
   (iii) applying the inventory sync - measured once per baseline seed on a SQLite file in a
   temporary directory. Reported as median / min / max. **This is a local measurement on one
   development machine; it depends on hardware and on SQLite, and is not a production or
   PostgreSQL benchmark.**

## 4. Acceptance criteria (baseline scenario)

| ID | Criterion | Threshold |
|---|---|---|
| AC1 | Matching precision | >= 0.98 |
| AC2 | Matching recall | >= 0.95 |
| AC3 | Matching F1 | >= 0.96 |
| AC4 | Line-status accuracy | >= 0.97 |
| AC5 | Exception-detection macro-F1 | >= 0.90 |
| AC6 | Lowest per-type exception recall | >= 0.85 |
| AC7 | Milestone status accuracy | >= 0.99 |
| AC8 | All data-integrity checks pass on every baseline seed | 100 % |
| AC9 | Median end-to-end latency (ingest + reconcile + sync, about 4,000 records) | <= 30 s |

**How to read these thresholds.** They were chosen after development on the development
seeds, where the pipeline scored above them, so they act as *regression gates*: passing is
expected. Because the generator and the detection rules were written by the same author and
the injected defects are deliberately well separated from the tolerances, passing them shows
that the implementation does what it was designed to do on this synthetic distribution. It is
**not** evidence of accuracy on real ERP/TMS data. AC9 is a loose sanity bound, not a
performance claim.

## 5. Rules for the run

* Command: `python scripts/run_validation.py` then `python scripts/build_validation_report.py`.
* No change to matching, reconciliation, milestone or inventory code between the protocol
  freeze and the run.
* Results are reported as produced, including failed criteria. If the run exposes a defect in
  the code, the original result stays in the report and any fix is reported as a separately
  labelled re-run in section "Deviations" of the report and in `CHANGELOG.md`.
* PostgreSQL is not part of this run (not available in the development environment); the
  integrity checks run against PostgreSQL only in CI.
