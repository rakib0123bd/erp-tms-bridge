import pytest
from conftest import make_event, make_po, make_receipt, make_shipment
from jsonschema import Draft202012Validator

from erptmsbridge import schemas


@pytest.mark.parametrize("kind", schemas.KINDS + (schemas.EXPORT_SCHEMA,))
def test_schema_files_are_valid_json_schema(kind):
    Draft202012Validator.check_schema(schemas.load_schema(kind))


def test_valid_records_pass():
    assert schemas.validate("purchase_order", make_po()) == []
    assert schemas.validate("shipment", make_shipment()) == []
    assert schemas.validate("goods_receipt", make_receipt()) == []
    assert schemas.validate("carrier_milestone", make_event("E1", "SHP-000001", "BOOKED", "2026-09-08T09:00:00Z")) == []
    assert schemas.validate("inventory_balance", {"sku": "SKU-0001", "location_code": "WH-01", "quantity_on_hand": 5,
                                                  "as_of": "2026-11-30", "snapshot": "current"}) == []


@pytest.mark.parametrize("kind, record, fragment", [
    ("purchase_order", {**make_po(), "order_date": "2026-13-45"}, "order_date"),
    ("purchase_order", {**make_po(), "lines": []}, "lines"),
    ("purchase_order", {k: v for k, v in make_po().items() if k != "vendor_id"}, "vendor_id"),
    ("purchase_order", {**make_po(), "unexpected": 1}, "unexpected"),
    ("shipment", {**make_shipment(), "container_number": "BAD-123"}, "container_number"),
    ("shipment", {**make_shipment(), "destination_port": "Los Angeles"}, "destination_port"),
    ("goods_receipt", {**make_receipt(), "quantity_received": -1}, "quantity_received"),
    ("carrier_milestone", make_event("E1", "SHP-000001", "TELEPORTED", "2026-09-08T09:00:00Z"), "event_code"),
    ("carrier_milestone", make_event("E1", "SHP-000001", "BOOKED", "yesterday"), "event_time"),
    ("inventory_balance", {"sku": "S", "location_code": "L", "quantity_on_hand": "many", "as_of": "2026-11-30",
                           "snapshot": "current"}, "quantity_on_hand"),
])
def test_invalid_records_are_rejected_with_a_pointer_to_the_field(kind, record, fragment):
    errors = schemas.validate(kind, record)
    assert errors and any(fragment in e for e in errors)


def test_split_valid_reports_index_of_rejected_records():
    valid, rejected = schemas.split_valid("goods_receipt", [make_receipt(), {"receipt_id": "GR-2"}])
    assert len(valid) == 1 and rejected[0]["index"] == 1


def test_every_generated_synthetic_record_is_schema_valid(synth):
    for kind in schemas.KINDS:
        valid, rejected = schemas.split_valid(kind, synth.dataset.records(kind))
        assert valid and not rejected, (kind, rejected[:2])


def test_unknown_kind_raises():
    with pytest.raises(KeyError):
        schemas.load_schema("invoice")
