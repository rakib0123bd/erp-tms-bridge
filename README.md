# ERP-TMS Bridge - Open-Source Enterprise Logistics Integration Framework

A reusable, vendor-neutral framework for connecting a Transportation Management System (TMS)
with an Enterprise Resource Planning (ERP) system: shared data schemas, purchase-order to
shipment matching, goods-receipt reconciliation, inventory synchronization, carrier-milestone
processing and typed exception detection, exposed through a REST API, CSV templates and a CLI.

> **Status: research prototype, version 0.1.0 (2026-12-12).**
> Everything here has been developed and validated on **synthetic data only**. It has not been
> deployed, piloted, or tested against a live ERP or TMS. Read [Honest status](#honest-status)
> before relying on any part of it.

ERP-TMS Bridge is one of five sibling repositories that together form an *Open-Source Logistics
Intelligence and Supply Chain Resilience Framework for U.S. Manufacturers*: `portwatch-early-warning`,
`freightcost-guard`, `inventory-shield`, `supplychain360-open` and this repository. They share ID
conventions (`SHP-000123`, `PO-10001`, `SKU-0001`, containers such as `DEMU1234567`, UN/LOCODE
ports such as `USLAX`) and this repository feeds the control-tower project through the
[reconciliation export](#integration-contract).

## Problem statement

In many manufacturing companies the purchase order lives in the ERP, while the physical
movement of the goods lives somewhere else: a TMS, a freight forwarder's portal, a carrier
tracking feed, or spreadsheets. Keeping the two views consistent - which shipment belongs to
which order, whether what was received is what was shipped and ordered, whether inventory
reflects the receipts - is integration work that is usually done with proprietary connectors,
consultant-built middleware, or by hand.

**Why this matters for U.S. manufacturing.** Large enterprises can fund custom ERP-TMS
integrations. Small and mid-size manufacturers often have less capacity to, which can mean slower
detection of late, short or missing inbound material. This project's aim is to lower that
barrier by publishing, under a permissive license, the parts that are generic: neutral data
schemas, reference matching and reconciliation logic, mapping examples for a widely used
mid-market ERP API, and test data to evaluate against. This is a motivation statement, not a
measured claim: the project has no adoption or impact data yet.

## What it does

| # | Capability | Where |
|---|---|---|
| 1 | Canonical JSON Schemas (purchase order with lines, shipment, goods receipt, inventory balance, carrier milestone, vendor) and payload validation | `schemas/`, `erptmsbridge.schemas` |
| 2 | PO to shipment matching: exact reference, normalized reference, fuzzy item + quantity + date window; every match carries a method, confidence and reason | `erptmsbridge.matching` |
| 3 | Goods-receipt reconciliation: ordered vs shipped vs received with configurable tolerances; over / short / unreceipted | `erptmsbridge.reconciliation` |
| 4 | Inventory synchronization: expected balance from receipts, idempotent ledger, drift between ERP balance and expected balance | `erptmsbridge.inventory` |
| 5 | Carrier milestones: duplicates and out-of-order events, current status, ETA variance | `erptmsbridge.milestones` |
| 6 | Missing / duplicate / inconsistent record detection as typed exceptions with severity | `erptmsbridge.integrity`, `erptmsbridge.exceptions` |
| 7 | REST API (FastAPI), CSV templates and import, CLI | `erptmsbridge.api`, `templates/csv/`, `erptmsbridge.cli` |
| 8 | Declarative mapping engine with a Business Central API v2.0 example and a generic TMS example | `erptmsbridge.mapping`, `mappings/` |

## Honest status

| Item | State |
|---|---|
| Unit and API tests (116 tests) | Pass locally on Windows 11, Python 3.12, SQLite |
| Validation on synthetic data | Run locally on 2026-12-12 (UTC timestamp in the report); 9 of 9 predefined criteria passed - see caveats below |
| `pip install -e .` and a wheel install | Verified in a throw-away virtual environment |
| PostgreSQL persistence | Not exercised in the development environment. The CI job that runs the test suite against a PostgreSQL service container passed on its first run (2026-12-13 (UTC), Python 3.11 and 3.12). The validation itself was run on SQLite only |
| Docker image / `docker-compose.yml` | Not built in the development environment. The CI job that builds the image and checks `/health` passed on its first run (2026-12-13 (UTC)). `docker-compose.yml` itself has **not** been run |
| GitHub Actions workflow | First run on 2026-12-13 (UTC): all five jobs passed (SQLite and PostgreSQL on Python 3.11 and 3.12, Docker build) |
| Python 3.11 | Run in CI only (Ubuntu); local development used 3.12 |
| Business Central mapping | Illustrative example from public documentation with synthetic payloads. **Not tested against a live Business Central tenant.** No HTTP connector, authentication or paging is implemented |
| Real ERP / TMS data | **None used, none tested** |
| Jupyter notebook | Valid notebook file; its code cells were run as a plain Python script, **not executed in Jupyter** (no saved outputs) |
| Zenodo DOI | Not yet available |
| Independent technical reviews | Not yet available - see `docs/reviews/README.md` |
| User feedback, pilots, adoption | Not yet available |
| Demo video, screenshots | Not yet available |
| Tagged releases / PyPI package | v0.1.0 is tagged and published as a GitHub release (December 2026). It is not archived and has no DOI yet. No PyPI package |

This project is not affiliated with, sponsored by, or endorsed by Microsoft. "Dynamics 365" and
"Business Central" are trademarks of Microsoft. No proprietary or employer data is used anywhere.

## Install

Requires Python 3.11 or newer.

```bash
git clone https://github.com/rakib0123bd/erp-tms-bridge.git
cd erp-tms-bridge
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
pytest -q
```

## Quickstart

All commands below use the bundled **synthetic** sample in `data/sample/`.

```bash
# 1. Reconcile the sample and print a summary
erptms-bridge run

# 2. Write the reconciliation export consumed by the control-tower project
python -m erptmsbridge.export --out reconciliation.json

# 3. Load the CSV files into a database, then synchronize inventory (idempotent: run it twice)
erptms-bridge import-csv data/sample --database-url sqlite:///bridge.db
erptms-bridge sync --database-url sqlite:///bridge.db --as-of 2026-11-30

# 4. Translate a (synthetic) Business Central API v2.0-style payload to canonical records
erptms-bridge map business_central_v2 purchaseOrders examples/business_central/purchaseOrders.json

# 5. Start the REST API (interactive docs at http://127.0.0.1:8000/docs)
erptms-bridge serve --database-url sqlite:///bridge.db

# 6. Generate your own synthetic dataset with injected defects and ground truth
erptms-bridge generate --out my_data --seed 7 --n-pos 200
```

To use your own data, fill the header templates in `templates/csv/` (filled examples are in
`templates/csv/examples/`) or write a mapping file; see `docs/implementation_guide.md`.

## Results summary (synthetic data)

Produced by `python scripts/run_validation.py` on 2026-12-13T03:35Z (2026-12-12 local time) and
rendered by `python scripts/build_validation_report.py`. Full detail:
[`reports/validation_report.pdf`](reports/validation_report.pdf),
[`reports/validation_metrics.json`](reports/validation_metrics.json); criteria:
[`docs/validation_protocol.md`](docs/validation_protocol.md).

**Baseline scenario** - 5 seeds, 400 generated purchase orders each (1,950 POs in the ERP after
defect injection, 2,128 shipments, 3,290 goods receipts); acceptance criteria apply:

| Metric | Result | Criterion | Pass |
|---|---|---|---|
| Matching precision | 1.0000 (2,069 TP, 0 FP) | >= 0.98 | yes |
| Matching recall | 0.9981 (4 of 2,073 true pairs missed) | >= 0.95 | yes |
| Matching F1 | 0.9990 | >= 0.96 | yes |
| Reconciliation line-status accuracy | 0.9977 (3,902 of 3,911 PO lines) | >= 0.97 | yes |
| Exception detection macro-F1 (7 types) | 0.9897 (micro: 564 TP, 8 FP, 1 FN) | >= 0.90 | yes |
| Lowest per-type exception recall | 0.9900 (`quantity_mismatch`) | >= 0.85 | yes |
| Milestone status accuracy | 1.0000 (2,128 of 2,128 shipments) | >= 0.99 | yes |
| Data-integrity checks (idempotent re-ingest and re-sync, no lost or duplicated records, referential checks) | 9 of 9 checks on 5 of 5 seeds | all | yes |
| End-to-end latency, about 3,900-4,000 records, SQLite | median 4.18 s (min 3.32, max 7.95); about 954 records/s median | <= 30 s | yes |

Weakest baseline results: recall for PO references containing a typo was 0.9365 (59 of 63), and
precision was 0.9322 for `missing_in_erp` and 0.9375 for `missing_in_tms` (4 false positives
each), because a shipment the matcher declines to match is reported as "no purchase order found".

**Stress scenario** - 3 seeds with much noisier references (15 % missing, 10 % typos), 25 % split
shipments and only 30 % of receipts linked to a shipment; descriptive only, no criteria:
matching precision 0.9963, recall 0.9742 (missing references 0.9109, typos 0.8696); line-status
accuracy 0.9823; exception micro-precision 0.8978 and micro-recall 0.9908; `missing_in_erp`
precision drops to 0.6279 and `missing_in_tms` to 0.7571.

**How to read these numbers.** The data is synthetic, and the generator and the detection rules
were written by the same author with defects deliberately separated from the tolerances. The
thresholds were fixed before the validation seeds were generated but after development on other
seeds, so they are regression gates that the implementation was expected to pass. The results
show that the code does what it was designed to do on this distribution; they are **not** an
estimate of accuracy on real ERP/TMS data. Latency was measured on one development machine with
SQLite and is hardware-dependent - it is not a production benchmark. See `docs/limitations.md`.

## Integration contract

`python -m erptmsbridge.export --out reconciliation.json` writes:

```json
{"schema": "erptmsbridge.reconciliation/v1", "generated_at": "<ISO8601>", "data_label": "synthetic",
 "summary": {"purchase_orders": 0, "shipments": 0, "matched": 0, "unmatched_pos": 0, "unmatched_shipments": 0, "exceptions": 0},
 "exceptions": [{"exception_id": "EXC-000001", "type": "quantity_mismatch", "severity": "medium",
                 "po_number": "PO-10001", "shipment_id": "SHP-000123", "sku": "SKU-0001", "detail": "human-readable text"}]}
```

`type` is one of `missing_in_erp`, `missing_in_tms`, `duplicate`, `quantity_mismatch`,
`date_mismatch`, `unreceipted_delivery`, `inventory_drift`; `severity` is `low`, `medium` or
`high`. The JSON Schema is `schemas/reconciliation_export.schema.json`, a committed example is
`examples/reconciliation.json`, and the fields are documented in `docs/implementation_guide.md`.

## Repository layout

```
src/erptmsbridge/   schemas, mapping, matching, reconciliation, inventory, milestones, integrity,
                    exceptions, pipeline, db, csvio, api, export, cli, synth, validation
schemas/            canonical JSON Schemas + export contract schema
mappings/           business_central_v2.yaml (illustrative), generic_tms.yaml (fictional TMS)
templates/csv/      header templates; examples/ holds filled synthetic examples
data/sample/        committed synthetic dataset (seed 42) with ground truth; data/data_dictionary.md
examples/           synthetic source payloads for the mappings; reconciliation.json
notebooks/          walkthrough notebook (not executed in Jupyter)
scripts/            run_validation.py, build_validation_report.py
reports/            validation_report.pdf, validation_metrics.json, figures/
docs/               methodology, validation protocol, limitations, implementation guide, reviews/
tests/              pytest suite
```

## Roadmap

Not commitments; none of this exists yet.

- Exercise `docker-compose.yml` and widen PostgreSQL testing beyond the CI suite.
- Archive a release on Zenodo and add the DOI to `CITATION.cff`.
- Obtain independent technical reviews and record them under `docs/reviews/`.
- Test the Business Central mapping against a sandbox tenant; add paging and authentication helpers.
- Evaluate on real (permissioned, anonymized) ERP/TMS extracts, where the current rules are expected to do worse.
- API authentication, persisted exception workflow (acknowledge / resolve), outbound webhooks.
- Units-of-measure conversion, partial-line and multi-PO shipments, inventory issues and transfers.
- EDI (X12 856 / 861) and additional ERP mapping examples.

## Contributing, license, citation

See `CONTRIBUTING.md`. Licensed under the MIT License (`LICENSE`). Citation metadata is in
`CITATION.cff`; no DOI has been minted yet.
