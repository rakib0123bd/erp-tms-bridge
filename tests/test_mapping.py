import json

import pytest
from conftest import REPO

from erptmsbridge import schemas
from erptmsbridge.mapping import MappingError, load_mapping, map_entity

BC = REPO / "examples" / "business_central"
TMS = REPO / "examples" / "generic_tms"

# Property names read from the public Microsoft Learn API v2.0 resource pages on 2026-12-12
# (URLs in docs/implementation_guide.md). Only the properties the mapping uses are listed.
BC_DOCUMENTED = {
    "purchaseOrders": {"number", "vendorNumber", "orderDate", "status", "currencyCode", "purchaseOrderLines"},
    "purchaseOrderLines": {"sequence", "lineType", "lineObjectNumber", "quantity", "unitOfMeasureCode", "expectedReceiptDate"},
    "purchaseReceipts": {"number", "orderNumber", "postingDate", "purchaseReceiptLines"},
    "purchaseReceiptLines": {"sequence", "lineType", "lineObjectNumber", "quantity"},
    "items": {"number", "type", "inventory"},
    "vendors": {"number", "displayName", "country", "blocked"},
}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def bc():
    return load_mapping("business_central_v2")


def test_bc_purchase_orders_map_to_valid_canonical_records(bc):
    kind, records = map_entity(bc, "purchaseOrders", load(BC / "purchaseOrders.json"))
    assert kind == "purchase_order" and [r["po_number"] for r in records] == ["PO-10001", "PO-10002"]
    first, second = records
    assert [l["sku"] for l in first["lines"]] == ["SKU-0007", "SKU-0019"]  # the Comment line is filtered out
    assert "promised_date" not in first["lines"][1]                         # 0001-01-01 placeholder -> omitted
    assert first["status"] == "open" and second["status"] == "in_review"
    assert second["currency"] == "USD"                                      # blank currency code -> default
    assert schemas.split_valid(kind, records)[1] == []


def test_bc_purchase_receipts_explode_to_one_receipt_per_line(bc):
    kind, records = map_entity(bc, "purchaseReceipts", load(BC / "purchaseReceipts.json"))
    assert kind == "goods_receipt" and len(records) == 2
    assert records[0] == {"receipt_id": "107001-10000", "po_number": "PO-10001", "sku": "SKU-0007",
                          "quantity_received": 240.0, "receipt_date": "2026-10-28", "location_code": "MAIN"}
    assert schemas.split_valid(kind, records)[1] == []


def test_bc_items_and_vendors(bc):
    kind, balances = map_entity(bc, "items", load(BC / "items.json"), {"extracted_on": "2026-11-30"})
    assert kind == "inventory_balance" and [b["sku"] for b in balances] == ["SKU-0007", "SKU-0019"]  # Service item skipped
    assert balances[0]["as_of"] == "2026-11-30" and balances[0]["snapshot"] == "current"
    assert schemas.split_valid(kind, balances)[1] == []
    kind, vendors = map_entity(bc, "vendors", load(BC / "vendors.json"))
    assert [v["blocked"] for v in vendors] == [False, True] and schemas.split_valid(kind, vendors)[1] == []


def test_bc_mapping_uses_only_documented_api_v2_property_names(bc):
    def sources(fields):
        found = set()
        for rule in fields.values():
            rule = {"source": rule} if isinstance(rule, str) else rule
            if "source" in rule:
                found.add(rule["source"])
            if "template" in rule:
                found.update(part.strip("{}") for part in rule["template"].replace("}-{", "} {").split())
        return found

    for entity, spec in bc["entities"].items():
        child_name = spec.get("explode") or next(iter(c["source"] for c in spec.get("children", {}).values()), None)
        used = sources(spec["fields"])
        parent_used = {s.removeprefix("parent.") for s in used if s.startswith("parent.")} if "explode" in spec else used
        child_used = {s for s in used if not s.startswith("parent.")} if "explode" in spec else set()
        for child in spec.get("children", {}).values():
            child_used |= sources(child["fields"]) | {child["filter"]["field"]}
        for rule in (spec.get("filter"), spec.get("child_filter")):
            if rule:
                (child_used if rule is spec.get("child_filter") else parent_used).add(rule["field"])
        assert parent_used | ({child_name} if child_name else set()) <= BC_DOCUMENTED[entity], entity
        if child_name:
            assert child_used <= BC_DOCUMENTED[child_name], child_name


def test_generic_tms_mapping():
    tms = load_mapping("generic_tms")
    kind, shipments = map_entity(tms, "loads", load(TMS / "loads.json"))
    assert kind == "shipment" and shipments[0]["container_number"] == "DEMU1234567" and shipments[0]["mode"] == "ocean"
    assert shipments[0]["po_reference"] == "po 10001" and shipments[0]["ship_date"] == "2026-09-22"
    assert schemas.split_valid(kind, shipments)[1] == []
    kind, events = map_entity(tms, "trackingEvents", load(TMS / "trackingEvents.json"))
    assert [e["event_code"] for e in events] == ["BOOKED", "DEPARTED_ORIGIN", "VESSEL_ARRIVED", "DELIVERED"]  # hold skipped
    assert events[2]["event_time"] == "2026-10-21T13:00:00Z"  # -07:00 offset normalized to UTC
    assert events[0]["location"] == "CNSHA" and schemas.split_valid(kind, events)[1] == []


def test_engine_errors_and_json_mapping_files(tmp_path, bc):
    with pytest.raises(MappingError, match="po_number"):
        map_entity(bc, "purchaseOrders", [{"vendorNumber": "V-1", "orderDate": "2026-01-01"}])
    with pytest.raises(MappingError, match="not defined"):
        map_entity(bc, "salesOrders", [])
    with pytest.raises(MappingError, match="not found"):
        load_mapping("no_such_mapping")
    path = tmp_path / "custom.json"
    path.write_text(json.dumps({"entities": {"rows": {"canonical": "vendor", "fields": {
        "vendor_id": {"source": "code", "transform": "upper"}, "name": {"template": "{code} / {nested.label}"},
        "blocked": {"const": False}}}}}), encoding="utf-8")
    kind, records = map_entity(load_mapping(path), "rows", {"code": "v-9", "nested": {"label": "Acme"}})
    assert (kind, records) == ("vendor", [{"vendor_id": "V-9", "name": "v-9 / Acme", "blocked": False}])
