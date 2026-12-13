import json

from conftest import REPO

from erptmsbridge import export, schemas
from erptmsbridge.cli import main as cli_main

CONTRACT_KEYS = ["schema", "generated_at", "data_label", "summary", "exceptions"]
EXCEPTION_KEYS = ["exception_id", "type", "severity", "po_number", "shipment_id", "sku", "detail"]
SUMMARY_KEYS = ["purchase_orders", "shipments", "matched", "unmatched_pos", "unmatched_shipments", "exceptions"]


def check_contract(document):
    assert schemas.validate(schemas.EXPORT_SCHEMA, document) == []
    assert list(document) == CONTRACT_KEYS and document["schema"] == "erptmsbridge.reconciliation/v1"
    assert list(document["summary"]) == SUMMARY_KEYS
    assert document["summary"]["exceptions"] == len(document["exceptions"]) > 0
    assert all(list(e) == EXCEPTION_KEYS for e in document["exceptions"])
    summary = document["summary"]
    assert summary["matched"] + summary["unmatched_shipments"] == summary["shipments"]


def test_export_module_writes_contract_shaped_json_from_the_bundled_sample(tmp_path):
    out = tmp_path / "reconciliation.json"
    assert export.main(["--out", str(out)]) == 0
    document = json.loads(out.read_text(encoding="utf-8"))
    check_contract(document)
    assert document["data_label"] == "synthetic"
    assert {e["type"] for e in document["exceptions"]} == {
        "missing_in_erp", "missing_in_tms", "duplicate", "quantity_mismatch", "date_mismatch",
        "unreceipted_delivery", "inventory_drift"}


def test_committed_example_matches_the_contract_and_the_current_code(tmp_path):
    example = json.loads((REPO / "examples" / "reconciliation.json").read_text(encoding="utf-8"))
    check_contract(example)
    out = tmp_path / "fresh.json"
    export.main(["--out", str(out)])
    fresh = json.loads(out.read_text(encoding="utf-8"))
    assert {k: v for k, v in fresh.items() if k != "generated_at"} == {k: v for k, v in example.items() if k != "generated_at"}


def test_user_data_is_not_labelled_synthetic_by_default(tmp_path):
    (tmp_path / "purchase_orders.csv").write_text(
        "po_number,vendor_id,order_date,status,currency,line_number,sku,quantity_ordered,unit_of_measure,promised_date\n"
        "PO-10001,V-1,2026-01-05,open,USD,1,SKU-0001,10,EA,2026-02-01\n", encoding="utf-8")
    out = tmp_path / "out.json"
    assert cli_main(["export", "--out", str(out), "--data-dir", str(tmp_path), "--as-of", "2026-06-01"]) == 0
    document = json.loads(out.read_text(encoding="utf-8"))
    assert document["data_label"] == "user_supplied" and document["summary"]["purchase_orders"] == 1
    assert [e["type"] for e in document["exceptions"]] == ["missing_in_tms"]
