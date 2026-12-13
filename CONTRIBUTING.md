# Contributing

Thank you for considering a contribution. This is an early research prototype; issues that
report where it breaks on realistic data are as valuable as code.

## Ground rules

* **No real or proprietary data** in issues, tests, examples or commits - no employer data, no
  customer names, no real PO or container numbers. Use the synthetic generator
  (`erptms-bridge generate`) or hand-written synthetic records, and label them as synthetic.
* **No fabricated evidence.** Every number in the docs or reports must be produced by code in
  this repository. If you change matching, reconciliation, milestone or inventory logic, re-run
  `python scripts/run_validation.py` and `python scripts/build_validation_report.py`, commit
  the regenerated `reports/`, update the README results table from the new metrics file, and
  report criteria that fail as failed.
* **Do not tune on the validation seeds.** Seeds 101-105 and 201-203 are reserved by
  `docs/validation_protocol.md`. Develop on other seeds. Changing the protocol or its thresholds
  requires its own pull request with a rationale.
* Mapping examples for commercial systems must be based on publicly available documentation,
  cite it, and state clearly what was and was not verified.

## Development

```bash
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt && pip install -e .
pytest -q
```

To run the database-backed tests against PostgreSQL:

```bash
export ERPTMS_TEST_DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/erptms_test
pytest -q        # the tests drop and recreate the tables in that database
```

* Python 3.11+, type hints on public functions, small pure functions where possible.
* Add or update a test with every behaviour change; keep the suite deterministic (fixed seeds,
  explicit `as_of` dates - never "today").
* Schema changes: update `schemas/`, regenerate the CSV header templates
  (`erptms-bridge templates --out templates/csv`), update `data/data_dictionary.md` and
  `docs/implementation_guide.md`. A change to `schemas/reconciliation_export.schema.json` is a
  breaking change for the sibling control-tower project and needs a new schema version.
* Record user-visible changes under "Unreleased" in `CHANGELOG.md`.

## Reporting problems

Open an issue with the smallest synthetic input that reproduces the problem, the command you
ran, what you expected and what happened. Security-relevant findings: note that the API has no
authentication by design at this stage (see `docs/limitations.md`).
