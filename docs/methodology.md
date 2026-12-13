# Methodology

This document describes how each component works and why. All parameters named here live in
`erptmsbridge.config.BridgeConfig`. Everything was developed against synthetic data.

## 1. Canonical schemas

Six JSON Schemas (draft 2020-12) define the neutral record shapes: purchase order (header +
lines), shipment, goods receipt, inventory balance, carrier milestone, vendor. Design choices:

* **Small and strict.** Only fields the reference logic uses; `additionalProperties: false` so
  that a misspelled column is an error, not silently ignored.
* **The shipment's PO reference is free text.** In practice it is keyed by a shipper or
  forwarder, so the schema does not force a format; cleaning it is the matcher's job.
* **Formats are checked.** `date` and `date-time` use a small custom format checker (the
  jsonschema library does not validate these by default); container numbers must look like four
  letters + seven digits (the ISO 6346 check digit is not verified); ports must look like
  UN/LOCODEs (not checked against the code list).

## 2. Purchase-order to shipment matching

Each shipment is matched to at most one purchase order, in three stages:

1. **Exact** - `po_reference` equals a `po_number`. Confidence 1.00.
2. **Normalized** - equal after upper-casing, removing non-alphanumerics, removing a leading
   `PO` and leading zeros (`po 010001`, `PO#10001`, `P.O. 10001` -> `10001`), and only if
   exactly one PO has that normalized number. Confidence 0.90.
3. **Fuzzy** - for shipments with no usable reference. Candidate POs must contain every SKU on
   the shipment. Score = 0.3 x SKU coverage (shipment SKUs / PO SKUs) + 0.5 x quantity
   agreement (1 - |shipped - open quantity| / ordered, averaged over SKUs, floored at 0)
   + 0.2 x date agreement (1 inside [order date, promised date + `date_window_days`], decaying
   linearly to 0 over `date_window_days` outside it). "Open quantity" is the ordered quantity
   minus what stage 1 and 2 matches already consumed, so the second half of a split shipment
   lines up with what is still open. A fuzzy match is accepted when the best score is at least
   `fuzzy_min_score` (0.75) and leads the runner-up by `fuzzy_min_margin` (0.05); otherwise the
   shipment stays unmatched with the reason ("ambiguous candidates: ..."). Confidence is the
   score, capped at 0.89 so a fuzzy match never outranks a normalized one.

Two safeguards:

* A reference that resolves to a PO **whose items disagree with the shipment** is not trusted
  (a typo can collide with another real PO number) and falls through to stage 3.
* When a reference is present but did not resolve, stage 3 only considers POs whose number is
  within one edit of it and requires the stricter `typo_min_score` (0.85). A well-formed
  reference to a PO that does not exist is therefore reported as unmatched instead of being
  re-pointed to a look-alike order. This stricter threshold was added during development after
  the development seed (42) showed exactly that false match; it was fixed before the validation
  seeds were generated.

Business duplicates (see section 6) inherit the match of the record they repeat and do not
consume open quantity.

## 3. Goods-receipt reconciliation

For each PO line the pipeline compares ordered, shipped and received quantity. Two quantities
agree when `|a - b| <= max(qty_tolerance_pct x b, qty_tolerance_abs)` (defaults 2 %, 1 unit).

* **Ship status**: `not_shipped`, `ok`, `short`, `over` (shipped vs ordered, over all matched
  non-duplicate shipments).
* **Attributing receipts to shipments.** A receipt carrying a `shipment_id` that is matched to
  the same PO is *linked* to that shipment. Other receipts form a per-(PO, SKU) *pool*. The pool
  covers un-linked shipments in delivery order; a shipment counts as covered when the pool still
  holds at least half of its line quantity (a fixed heuristic, `POOL_COVERAGE_FRACTION`). Only
  shipments with a `DELIVERED` milestone are eligible for pool coverage, unless none of the PO's
  shipments is marked delivered (milestones lagging).
* **Receipt status**: received vs the shipped quantity of the linked or covered shipments:
  `ok`, `short`, `over`; `pending` when nothing is due; `unreceipted` when the line's only
  arrivals are unreceipted deliveries; `received_without_shipment` when receipts exist but no
  shipment does.
* **Unreceipted delivery**: a delivered shipment with no linked receipt and no pool coverage,
  once `receipt_grace_days` (7) have passed since delivery.

## 4. Inventory synchronization

Expected balance per (SKU, location) = opening snapshot + non-duplicate goods receipts.
`apply_sync` reconciles a persisted ledger (one row per `receipt_id`) to that set of receipts:
new receipts are inserted, changed quantities adjusted, receipts that disappeared (for example
because they are now recognised as duplicates) reversed. The return value lists the net delta
per SKU/location for that run - the change the ERP-side expected balance should reflect.
Because the ledger is keyed by receipt, running the sync again with the same input changes
nothing. **Drift** = current ERP snapshot - expected balance; an `inventory_drift` exception is
raised when `|drift| > drift_tolerance`. Only inbound receipts are modelled (see limitations).

## 5. Carrier milestones

Events arrive in any order and may repeat. Per shipment the pipeline keeps the latest-arriving
event for each milestone code (a re-send or carrier correction replaces the earlier one), sorts
by event time, and reports: the **furthest milestone reached** as status (so a late-arriving
earlier event cannot move the status backwards), delivery time, **ETA variance** in days
(actual delivery vs planned ETA when delivered, otherwise the latest carrier estimate vs
planned ETA), the number of duplicates dropped, the number of events that arrived out of
chronological order, missing intermediate milestones, and a *sequence anomaly* flag when event
timestamps contradict the logical order (for example `DISCHARGED` stamped before
`VESSEL_ARRIVED`). Events for shipments unknown to the TMS are reported.

## 6. Missing, duplicate and inconsistent records

| Exception type | Raised when | Severity |
|---|---|---|
| `missing_in_erp` | a shipment has no matching purchase order | high; medium when candidates were ambiguous |
| `missing_in_tms` | a PO has receipts but no shipment (high); a PO is more than `overdue_po_grace_days` past its promised date with no shipment (medium); carrier events reference an unknown shipment (medium) | as stated |
| `duplicate` | same PO reference, container, ship date and line quantities under another shipment ID; same PO, SKU, quantity, date and location under another receipt ID (the lowest ID is kept as the original) | medium |
| `quantity_mismatch` | ship status or receipt status is `short` or `over` | by deviation: < 10 % low, < 25 % medium, otherwise high |
| `date_mismatch` | ship date before PO order date; receipt date before ship date (medium); milestone sequence anomaly (low) | as stated |
| `unreceipted_delivery` | see section 3 | medium; high after twice the grace period |
| `inventory_drift` | see section 4 | by drift relative to expected balance |

Exceptions are sorted deterministically and numbered `EXC-000001...` per run.

## 7. Persistence and idempotency

Records are stored with SQLAlchemy 2.x models keyed by their business IDs. `upsert` compares the
incoming record with the stored one in canonical form: identical records are left untouched,
changed records are updated (child lines replaced), new records inserted. Milestones keep an
ingestion sequence so arrival order survives storage.

## 8. Synthetic data and validation

`erptmsbridge.synth` builds a coherent ERP + TMS world from a seed (orders, split shipments,
milestones, receipts, inventory), then injects labelled defects into distinct purchase orders
and adds non-defect noise (reference formatting, in-tolerance quantity deviations, re-sent and
late events). Ground truth is derived from the generator's own bookkeeping. The validation
design, metric definitions and acceptance criteria are in `docs/validation_protocol.md`; the
results are in `reports/`. Development used seeds 42, 1-5 and 7; validation used seeds 101-105
(baseline) and 201-203 (stress).
