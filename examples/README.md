# Examples

Everything in this directory is **synthetic**.

| Path | What it is |
|---|---|
| `reconciliation.json` | Output of `python -m erptmsbridge.export --out examples/reconciliation.json` on the bundled sample (`data/sample/`, seed 42). Contract: `erptmsbridge.reconciliation/v1`. |
| `business_central/*.json` | Hand-written sample payloads shaped like Microsoft Dynamics 365 Business Central API v2.0 responses (`purchaseOrders` and `purchaseReceipts` with expanded lines, `items`, `vendors`). Not exported from any tenant. Used with `mappings/business_central_v2.yaml`. |
| `generic_tms/*.json` | Sample payloads for the fictional "example TMS" of `mappings/generic_tms.yaml`. |

Try them:

```bash
erptms-bridge map business_central_v2 purchaseOrders   examples/business_central/purchaseOrders.json
erptms-bridge map business_central_v2 purchaseReceipts examples/business_central/purchaseReceipts.json
erptms-bridge map business_central_v2 items            examples/business_central/items.json --extracted-on 2026-11-30
erptms-bridge map business_central_v2 vendors          examples/business_central/vendors.json
erptms-bridge map generic_tms loads                    examples/generic_tms/loads.json
erptms-bridge map generic_tms trackingEvents           examples/generic_tms/trackingEvents.json
```

The Business Central mapping is illustrative, built from public documentation, and has not been
tested against a live tenant. This project is not affiliated with or endorsed by Microsoft.
