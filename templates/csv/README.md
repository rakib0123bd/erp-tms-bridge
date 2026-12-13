# CSV integration templates

One header-only template per canonical record kind, plus filled **synthetic** examples in
`examples/`. Column layouts are derived from the JSON Schemas in `schemas/`
(`erptms-bridge templates --out templates/csv` regenerates the headers).

* `purchase_orders.csv` and `shipments.csv`: one row per line; repeat the header columns on
  every row. Rows are grouped by the first column (`po_number`, `shipment_id`).
* Leave a cell empty for "no value". Dates are `YYYY-MM-DD`; timestamps are ISO 8601 (UTC, `Z`).
* Validate before importing: `erptms-bridge validate-file goods_receipt goods_receipts.csv`.
* Import a directory of these files: `erptms-bridge import-csv <dir> --database-url <url>`, or
  post one file to `POST /v1/import/csv/{kind}`.

Field meanings: `data/data_dictionary.md` and `docs/implementation_guide.md`.
