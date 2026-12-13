# Data dictionary

**Everything under `data/` is SYNTHETIC.** `data/sample/` was produced by
`erptms-bridge generate --out data/sample --seed 42 --n-pos 120` (`erptmsbridge.synth`). Company,
vendor and carrier names are invented; container numbers use invented owner prefixes and do not
carry valid check digits. Regenerating with the same seed reproduces the files exactly.

## Files in `data/sample/`

CSV layouts equal the integration templates in `templates/csv/` and are derived from the JSON
Schemas in `schemas/`.

### `purchase_orders.csv` (ERP) - one row per PO line
| Column | Type | Description |
|---|---|---|
| `po_number` | string | purchase order number, `PO-10001` convention |
| `vendor_id` | string | vendor key, e.g. `V-1003` |
| `order_date` | date | date the order was placed |
| `status` | enum | `draft`, `in_review`, `open`, `closed`, `cancelled` |
| `currency` | string | ISO 4217 code |
| `line_number` | integer | line number within the PO |
| `sku` | string | item key, `SKU-0001` convention |
| `quantity_ordered` | number | ordered quantity |
| `unit_of_measure` | string | unit code |
| `promised_date` | date or empty | promised receipt date |

### `shipments.csv` (TMS) - one row per shipment line
| Column | Type | Description |
|---|---|---|
| `shipment_id` | string | TMS shipment key, `SHP-000123` convention |
| `po_reference` | string or empty | PO reference as keyed in the TMS; deliberately noisy (re-formatted, missing, or with a typo) |
| `carrier` | string | invented carrier label |
| `container_number` | string | four letters + seven digits |
| `origin_port`, `destination_port` | string | UN/LOCODE (destinations: USLAX, USLGB, USNYC, USSAV, USHOU) |
| `mode` | enum | `ocean`, `air`, `truck`, `rail`, `intermodal` |
| `ship_date` | date | departure date |
| `planned_eta` | date or empty | planned arrival date |
| `sku`, `quantity_shipped` | string, number | shipped line |

### `goods_receipts.csv` (ERP) - one row per received line
`receipt_id` (`GR-000001`), `po_number`, `shipment_id` (empty for about 30 % of shipments),
`sku`, `quantity_received`, `receipt_date`, `location_code` (`WH-01`, `WH-02`).

### `inventory_balances.csv` (ERP)
`sku`, `location_code`, `quantity_on_hand`, `as_of`, `snapshot` (`opening` = balance at the start
of the period, `current` = balance the ERP reports on the reference date).

### `carrier_milestones.csv` (carrier feed, in arrival order)
`event_id` (`EVT-0000001`), `shipment_id`, `event_code` (`BOOKED`, `DEPARTED_ORIGIN`,
`VESSEL_ARRIVED`, `DISCHARGED`, `GATE_OUT`, `DELIVERED`), `event_time` (UTC), `location`
(UN/LOCODE), `source`, `estimated_delivery` (on in-transit events). The feed contains exact
re-sends (same `event_id`), re-keyed repeats (new `event_id`) and late arrivals.

### `vendors.csv`
`vendor_id`, `name`, `country`, `blocked`.

### `manifest.json`
`data_label` (`synthetic`), generator settings (seed, rates), `as_of` reference date
(2026-11-30), record counts and the number of injected defects per exception type.

### `ground_truth.json`
| Key | Content |
|---|---|
| `matches` | shipment ID -> true PO number, or `null` when the PO does not exist in the ERP |
| `reference_noise` | shipment ID -> `clean`, `format`, `null` or `typo` |
| `exceptions` | injected defects as `{type, entity_key}`; `entity_key` names the offending record: `shipment:SHP-...`, `receipt:GR-...`, `po:PO-...`, `po_line:PO-.../SKU-...`, `inventory:SKU-...@WH-..` |
| `line_status` | per PO line the true `ship_status` and `receipt_status` |
| `shipment_status` | shipment ID -> furthest milestone actually emitted |

## Injected defects (labelled)

| Defect | Exception type | How it is injected |
|---|---|---|
| PO removed from the ERP while its shipment is in transit | `missing_in_erp` | PO deleted |
| Shipment never created in the TMS although goods were received | `missing_in_tms` | shipment and its events deleted |
| Carrier events for a shipment unknown to the TMS | `missing_in_tms` | events for `SHP-9xxxxx` added |
| Shipment keyed twice | `duplicate` | copy under a new shipment ID |
| Receipt transmitted twice | `duplicate` | copy under a new receipt ID (not counted in ERP stock) |
| Shipped quantity differs from ordered | `quantity_mismatch` | one line changed by 10-40 % |
| Received quantity differs from shipped | `quantity_mismatch` | one receipt changed by 10-40 % |
| Ship date before order date | `date_mismatch` | ship date moved 2-10 days before the order |
| Receipt date before ship date | `date_mismatch` | receipt date moved 1-5 days before shipping |
| Milestone timestamps swapped | `date_mismatch` | `VESSEL_ARRIVED` and `DISCHARGED` times exchanged |
| Delivered, never receipted | `unreceipted_delivery` | receipts deleted for a delivery at least 10 days old |
| ERP balance off | `inventory_drift` | current balance changed by 5-50 units |

Non-defect noise (must **not** be flagged): re-formatted PO references, about 1 % quantity
deviations inside tolerance, purchase orders not shipped yet, deliveries inside the receipt
grace period, re-sent and late milestone events.
