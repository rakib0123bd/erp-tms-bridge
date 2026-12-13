# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses semantic versioning.

## [Unreleased]

Nothing yet. Planned work is listed in the README roadmap.

## [0.1.0] - 2026-12-12

First tagged release. Initial prototype. No package upload or DOI exists yet.

### Added
- Canonical JSON Schemas (draft 2020-12): purchase order, shipment, goods receipt, inventory
  balance, carrier milestone, vendor; schema for the `erptmsbridge.reconciliation/v1` export.
- Declarative mapping engine with two example mappings: Business Central API v2.0 (illustrative,
  from public documentation, synthetic payloads) and a fictional generic TMS.
- Purchase-order to shipment matching (exact, normalized, fuzzy item + quantity + date window).
- Goods-receipt reconciliation with configurable tolerances; unreceipted-delivery detection.
- Inventory synchronization with an idempotent ledger and drift detection.
- Carrier milestone processing (duplicates, out-of-order arrival, status, ETA variance).
- Typed exceptions with severity; JSON export for downstream consumers.
- SQLAlchemy persistence (SQLite tested locally; PostgreSQL targeted, exercised only in CI).
- FastAPI REST API, CSV templates and import, command-line interface.
- Deterministic synthetic data generator with injected defects and ground truth.
- Validation protocol, validation script, generated PDF report and metrics file.

### Validation result recorded for this version
- Baseline scenario (synthetic, seeds 101-105): 9 of 9 predefined acceptance criteria passed.
  See `reports/validation_report.pdf` and `docs/limitations.md` for what this does and does not show.

### Known gaps
- PostgreSQL path and Docker image not run in the development environment.
- Business Central mapping not tested against a live tenant.
- No authentication on the REST API.
