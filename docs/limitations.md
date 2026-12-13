# Limitations

Stated plainly so that nobody over-reads the results.

## Evidence

* **Synthetic data only.** No real ERP, TMS, carrier, company or employer data has been used
  or tested. Real data has failure modes the generator does not produce: consolidated shipments
  covering several POs, partial-line shipments, substitutions, unit-of-measure differences,
  free-text references containing several numbers, time-zone and calendar problems, returns.
* **The generator and the detection rules share an author.** Injected defects are 10-40 %
  quantity deviations and multi-day date errors, far from the 2 % / 1 unit tolerances. High
  scores on this data show the implementation behaves as designed; they are not an estimate of
  field accuracy. The noisier stress scenario already shows precision for `missing_in_erp`
  falling to 0.63.
* **Acceptance thresholds are regression gates.** They were fixed before the validation seeds
  were generated but after development on other seeds, where the pipeline already exceeded them.
* **Protocol ordering is self-asserted.** The protocol was written before the validation run and
  its hash is stored with the results, but there was no version-control history at the time to
  prove the ordering independently.
* **No independent review, no users, no pilots.** See `docs/reviews/README.md`.

## Environment

* **PostgreSQL has been run only in CI.** Local tests and the whole validation ran on SQLite.
  The CI job that runs the test suite against a PostgreSQL 16 service container passed on its
  first run (2026-12-13 (UTC)). No validation, load or concurrency testing has been done on PostgreSQL.
* **Docker has been run only in CI.** The image was written without a Docker daemon available;
  the CI job that builds it and checks `/health` passed on its first run (2026-12-13 (UTC)).
  `docker-compose.yml` has not been run anywhere.
* **CI has run once.** The first GitHub Actions run (2026-12-13 (UTC)) passed all five jobs.
* **Only Python 3.12 on Windows 11 was run locally.** Python 3.11 and Linux are covered by CI only.
* **Latency figures are local.** One machine, SQLite, single process, one measurement per seed,
  with other workloads running on the machine. They are not a benchmark and say nothing about
  PostgreSQL, network latency or concurrent load. Ingestion uses row-by-row upserts and
  dominates the time.

## Business Central mapping

* Built from public Microsoft Learn documentation; property names were checked against the
  resource pages listed in `docs/implementation_guide.md`.
* Exercised only with hand-written synthetic payloads. **Not tested against a live tenant.**
* The `$expand` response shape, the `0001-01-01` empty-date placeholder and the blank currency
  code convention are assumptions.
* No HTTP client, OAuth, paging, delta sync or write-back is implemented. The mapping is
  read-only translation of payloads you supply.
* Not affiliated with or endorsed by Microsoft.

## Functional scope

* One shipment maps to at most one purchase order; a shipment consolidating several POs is not
  supported and would be reported as a mismatch or left unmatched.
* One line per SKU per shipment; no unit-of-measure conversion; no lot/serial tracking.
* Inventory covers inbound receipts only - no issues, consumption, transfers, adjustments or
  returns - so "expected balance" is only meaningful against an opening snapshot taken at the
  start of the period with no other movements. Real ERP balances will show drift for ordinary
  reasons.
* Un-linked receipts are attributed to shipments by a greedy heuristic (see methodology); with
  split shipments and missing shipment IDs it can misattribute.
* Duplicate detection uses exact fingerprints; two genuine receipts of the same quantity for
  the same PO line on the same day would be flagged.
* Fuzzy matching is rule-based with hand-set weights and thresholds, not learned or calibrated;
  "confidence" is a score, not a probability.
* A shipment the matcher declines to match is reported as `missing_in_erp` even when the PO
  exists (the detail text says why). Downstream, its PO can then appear as `missing_in_tms`.
* Exception IDs are not stable between runs; there is no exception workflow (acknowledge,
  resolve) and exceptions are not persisted.
* The six milestone codes are a simplification; other carrier events are dropped by the example
  mapping.
* Tolerances are configurable in Python only, not yet through the CLI or API.

## Security and operations

* The REST API has **no authentication, authorization, rate limiting or audit log**.
* No database migrations; tables are created on start.
* The development database password in `docker-compose.yml` is a placeholder.
* Not load-tested; the pipeline recomputes everything on each request.
