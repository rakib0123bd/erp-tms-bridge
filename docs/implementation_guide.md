# Implementation guide

How to put your own ERP and TMS data through ERP-TMS Bridge. Read `docs/limitations.md` first:
this is a research prototype validated on synthetic data only.

## 1. Data flow

```
ERP export / API payload ──┐                       ┌─> matches (method, confidence, reason)
                           ├─> mapping or CSV ──>  │   reconciliation lines (ordered / shipped / received)
TMS export / carrier feed ─┘   canonical records   │   shipment status + ETA variance
                               (JSON Schema)   ──> │   inventory positions + idempotent ledger sync
                               stored via          └─> typed exceptions ──> reconciliation.json export
                               SQLAlchemy
```

1. Get records into canonical form: fill the CSV templates, **or** write a mapping file that
   translates your system's JSON into canonical records.
2. Validate and store them (`erptms-bridge import-csv`, `POST /v1/records/{kind}`,
   `POST /v1/import/csv/{kind}` or `POST /v1/map/{mapping}/{entity}?store=true`).
3. Read results (`erptms-bridge run`, the `GET /v1/...` endpoints, or the JSON export) and
   apply inventory deltas (`erptms-bridge sync`, `POST /v1/inventory/sync`).

## 2. Canonical records

Schemas are in `schemas/*.schema.json` (JSON Schema draft 2020-12, `additionalProperties: false`).

| Kind | Key | Required fields | Notes |
|---|---|---|---|
| `purchase_order` | `po_number` | `vendor_id`, `order_date`, `lines[]` (`line_number`, `sku`, `quantity_ordered`) | optional `status`, `currency`, per line `unit_of_measure`, `promised_date` |
| `shipment` | `shipment_id` | `ship_date`, `lines[]` (`sku`, `quantity_shipped`) | `po_reference` is free text and may be noisy or null; one line per SKU per shipment |
| `goods_receipt` | `receipt_id` | `po_number`, `sku`, `quantity_received`, `receipt_date`, `location_code` | one record per received line; `shipment_id` optional but improves reconciliation |
| `inventory_balance` | `sku` + `location_code` + `snapshot` | `quantity_on_hand`, `as_of` | `snapshot` = `opening` (baseline) or `current` (what the ERP reports now) |
| `carrier_milestone` | `event_id` | `shipment_id`, `event_code`, `event_time` | codes: `BOOKED`, `DEPARTED_ORIGIN`, `VESSEL_ARRIVED`, `DISCHARGED`, `GATE_OUT`, `DELIVERED` |
| `vendor` | `vendor_id` | `name` | reference data only |

Dates are `YYYY-MM-DD`; timestamps are ISO 8601 and are stored as UTC. Quantities are in one
unit of measure per SKU - the bridge does not convert units. Suggested ID conventions (shared
with the sibling repositories, not enforced by the schemas): `PO-10001`, `SHP-000123`,
`SKU-0001`, containers like `DEMU1234567`, UN/LOCODE ports like `USLAX`.

Re-sending a record with the same key is an idempotent upsert. The same business content under
a *different* key is reported as a `duplicate` exception.

## 3. CSV templates

`templates/csv/<kind plural>.csv` holds the header row for each kind; filled synthetic examples
are in `templates/csv/examples/`. Column layouts are derived from the JSON Schemas
(`erptms-bridge templates --out DIR` regenerates them). Purchase orders and shipments use one
row per line, repeating the header columns; rows are grouped by the first column. Leave a cell
empty for "no value". Check a file before importing it:

```bash
erptms-bridge validate-file shipment my_shipments.csv
erptms-bridge import-csv my_data_dir --database-url sqlite:///bridge.db
```

`import-csv` expects the file names `purchase_orders.csv`, `shipments.csv`, `goods_receipts.csv`,
`inventory_balances.csv`, `carrier_milestones.csv`, `vendors.csv` (any subset). Invalid records
are counted and skipped (use `validate-file` to see why); valid records are stored.

## 4. Mapping files

A mapping file (YAML or JSON, see the header of `src/erptmsbridge/mapping.py` for the full rule
reference) declares for each source entity the canonical kind it produces and a rule per
canonical field: `source` (dotted path, `parent.` for the enclosing record), `const`,
`context`, `template`, `transform`, `map`, `default`, `skip_unmapped`, `required`.
`children` builds nested lines; `explode` emits one canonical record per child line.

```bash
erptms-bridge map generic_tms loads examples/generic_tms/loads.json
```

`mappings/generic_tms.yaml` maps a **fictional** "example TMS" whose field names were invented
for illustration - copy it and rename the source fields for your system.

### 4.1 Business Central API v2.0 example (`mappings/business_central_v2.yaml`)

**Scope and disclaimers.** This mapping is an illustrative example built only from Microsoft's
public Business Central API (v2.0) documentation and exercised only with the synthetic sample
payloads in `examples/business_central/`. It has **not** been tested against a live Business
Central tenant. The project is not affiliated with, sponsored by, or endorsed by Microsoft, and
no proprietary or employer data was used. ERP-TMS Bridge contains no Business Central HTTP
client: you fetch the payloads (authentication, paging and rate limits are your
responsibility) and the mapping translates them.

Property names used by the mapping were checked on 2026-12-12 against these public Microsoft
Learn resource pages (each page carried an `updated_at` of 2026-08-24):

| Entity (resource page) | Properties used by the mapping | Checked |
|---|---|---|
| purchaseOrder - https://learn.microsoft.com/en-us/dynamics365/business-central/dev-itpro/api-reference/v2.0/resources/dynamics_purchaseorder | `number`, `vendorNumber`, `orderDate`, `status` (documented values "Draft", "In Review", "Open"), `currencyCode`; navigation `purchaseOrderLines` | yes |
| purchaseOrderLine - https://learn.microsoft.com/en-us/dynamics365/business-central/dev-itpro/api-reference/v2.0/resources/dynamics_purchaseorderline | `sequence`, `lineType` (value "Item"), `lineObjectNumber`, `quantity`, `unitOfMeasureCode`, `expectedReceiptDate` | yes |
| purchaseReceipt - https://learn.microsoft.com/en-us/dynamics365/business-central/dev-itpro/api-reference/v2.0/resources/dynamics_purchasereceipt | `number`, `postingDate`, `orderNumber`; navigation `purchaseReceiptLines` | yes |
| purchaseReceiptLine - https://learn.microsoft.com/en-us/dynamics365/business-central/dev-itpro/api-reference/v2.0/resources/dynamics_purchasereceiptline | `sequence`, `lineType` (value "Item"), `lineObjectNumber`, `quantity` | yes |
| item - https://learn.microsoft.com/en-us/dynamics365/business-central/dev-itpro/api-reference/v2.0/resources/dynamics_item | `number`, `type` (value "Inventory"), `inventory` | yes |
| vendor - https://learn.microsoft.com/en-us/dynamics365/business-central/dev-itpro/api-reference/v2.0/resources/dynamics_vendor | `number`, `displayName`, `country`, `blocked` (documented values " ", "Payment", "All") | yes |

A unit test (`tests/test_mapping.py::test_bc_mapping_uses_only_documented_api_v2_property_names`)
fails if the mapping starts using a property name outside this list.

**Not verified - assumptions you must check on your own tenant:**

* The response shape of `?$expand=purchaseOrderLines` / `?$expand=purchaseReceiptLines` (lines
  nested under the navigation-property name inside each `value[]` item). This is standard OData
  behaviour and the sample payloads are written that way, but it was not observed on a tenant.
* `0001-01-01` as the placeholder for an empty date (treated as "no value").
* A blank `currencyCode` meaning local currency, mapped here to `USD`.
* How your number series formats `number`; the samples use `PO-10001` to match the sibling
  repositories.
* `sequence` values are used as `line_number` unchanged (the samples use 10000, 20000, ...).

**Known gaps of the documented API for this use case** (as read from the pages above):

* `purchaseReceiptLine` exposes no location and no TMS shipment reference, so mapped receipts
  get the placeholder location `MAIN` and no `shipment_id`.
* `item.inventory` is a single company-wide quantity, so mapped balances are not per location.
* A purchase order with the same item on two lines maps to two canonical lines; reconciliation
  then aggregates them per SKU.

## 5. REST API

Start with `erptms-bridge serve` (or `uvicorn erptmsbridge.api:create_app --factory`).
OpenAPI docs are served at `/docs`. **There is no authentication** - do not expose it.

| Method and path | Purpose |
|---|---|
| `GET /health` | liveness, version, database dialect |
| `GET /v1/schemas/{kind}` | the JSON Schema for a canonical kind |
| `POST /v1/records/{kind}` | body: JSON array of canonical records; validates, upserts valid ones, returns counts and rejected records (422 if none is valid) |
| `POST /v1/import/csv/{kind}` | body: CSV text in the template layout |
| `POST /v1/map/{mapping}/{entity}?store=false` | translate a source payload; `store=true` also upserts the result |
| `GET /v1/matches` | one match per shipment with method, confidence, reason |
| `GET /v1/reconciliation` | summary and per-PO-line ordered / shipped / received statuses |
| `GET /v1/shipments/{shipment_id}/status` | derived status, delivery time, ETA variance, event diagnostics |
| `GET /v1/exceptions?type=&severity=` | typed exceptions |
| `GET /v1/inventory/positions` | opening, receipts, expected, ERP balance, drift per SKU and location |
| `POST /v1/inventory/sync` | apply non-duplicate receipts to the inventory ledger (idempotent) |
| `GET /v1/export/reconciliation?data_label=` | the export contract below |

Endpoints that compute results accept `as_of=YYYY-MM-DD` (default: `ERPTMS_AS_OF` or today),
the reference date for grace periods.

## 6. Reconciliation export contract (`erptmsbridge.reconciliation/v1`)

```bash
python -m erptmsbridge.export --out reconciliation.json                    # bundled synthetic sample
python -m erptmsbridge.export --out out.json --data-dir my_data_dir --as-of 2026-11-30
python -m erptmsbridge.export --out out.json --database-url postgresql+psycopg://...
```

| Field | Type | Meaning |
|---|---|---|
| `schema` | string | always `erptmsbridge.reconciliation/v1` |
| `generated_at` | ISO 8601 timestamp (UTC) | when the export was written |
| `data_label` | `synthetic` or `user_supplied` | taken from `manifest.json` in the data directory, else `user_supplied`; override with `--data-label` |
| `summary.purchase_orders` | integer | purchase orders in the ERP data |
| `summary.shipments` | integer | shipment records in the TMS data (duplicates included) |
| `summary.matched` | integer | shipments matched to a purchase order |
| `summary.unmatched_pos` | integer | purchase orders with no matched shipment (includes orders not shipped yet) |
| `summary.unmatched_shipments` | integer | shipments with no purchase order (`matched + unmatched_shipments = shipments`) |
| `summary.exceptions` | integer | length of `exceptions` |
| `exceptions[].exception_id` | string | `EXC-000001`, sequential within one export; **not stable across exports** |
| `exceptions[].type` | string | `missing_in_erp`, `missing_in_tms`, `duplicate`, `quantity_mismatch`, `date_mismatch`, `unreceipted_delivery`, `inventory_drift` |
| `exceptions[].severity` | string | `low`, `medium`, `high` |
| `exceptions[].po_number`, `shipment_id`, `sku` | string or null | the records involved; always present, null when not applicable |
| `exceptions[].detail` | string | human-readable explanation |

Formal definition: `schemas/reconciliation_export.schema.json`. Example:
`examples/reconciliation.json`. `tests/test_export.py` validates the output against the schema
and checks that the committed example equals what the current code produces.

## 7. Configuration

| Setting | Where | Default |
|---|---|---|
| Database | `DATABASE_URL` env var or `--database-url` | `sqlite:///erptms_bridge.db` |
| Reference date | `--as-of`, `as_of` query parameter, `ERPTMS_AS_OF` | manifest date for the sample, else today |
| Resource directory | `ERPTMS_BRIDGE_HOME` | the source checkout (schemas and mappings are also packaged in the wheel) |
| Tolerances | `erptmsbridge.config.BridgeConfig` (Python API) | 2 % / 1 unit quantity, 7-day receipt grace, 14-day date window, 0.5 unit drift |

Tolerances are not yet configurable from the CLI or API; construct `BridgeConfig` in Python.

## 8. PostgreSQL and Docker (unverified)

The persistence layer is plain SQLAlchemy 2.x and the intended production database is
PostgreSQL (`postgresql://` URLs are routed to the `psycopg` 3 driver). `docker compose up`
is meant to start PostgreSQL and the API. **Neither PostgreSQL nor Docker was available in the
development environment, so neither path has been run.** They are covered by the
`postgres` and `docker` jobs of `.github/workflows/tests.yml` and should be treated as
unverified until that workflow has run successfully. Tables are created with
`metadata.create_all`; there are no migrations yet.
