import pytest
from conftest import make_event, make_po, make_shipment
from sqlalchemy.orm import Session

from erptmsbridge import db
from erptmsbridge.dataset import FIELD_BY_KIND


@pytest.fixture()
def session(engine):
    with Session(engine) as s:
        yield s


def test_upsert_is_idempotent_and_detects_changes(session):
    po = make_po(**{"SKU-0001": 100, "SKU-0002": 40})
    assert db.upsert(session, "purchase_order", [po]) == {"inserted": 1, "updated": 0, "unchanged": 0}
    assert db.upsert(session, "purchase_order", [po]) == {"inserted": 0, "updated": 0, "unchanged": 1}
    changed = make_po(**{"SKU-0001": 120})  # quantity changed, second line removed
    assert db.upsert(session, "purchase_order", [changed])["updated"] == 1
    stored = db.load_dataset(session).purchase_orders
    assert len(stored) == 1 and [(l["sku"], l["quantity_ordered"]) for l in stored[0]["lines"]] == [("SKU-0001", 120)]


def test_same_id_twice_in_one_batch_is_stored_once(session):
    counts = db.upsert(session, "shipment", [make_shipment(), make_shipment()])
    assert counts == {"inserted": 1, "updated": 0, "unchanged": 1}


def test_round_trip_preserves_canonical_records_and_nulls(session):
    shipment = {**make_shipment(ref=None), "carrier": None, "origin_port": "CNSHA", "destination_port": "USLAX", "mode": "ocean"}
    db.upsert(session, "shipment", [shipment])
    assert db.load_dataset(session).shipments == [db.normalize("shipment", shipment)]
    assert db.normalize("shipment", shipment)["po_reference"] is None


def test_milestones_keep_arrival_order_and_normalize_timestamps(session):
    events = [make_event("E2", "SHP-000001", "DEPARTED_ORIGIN", "2026-09-10T10:00:00+02:00"),
              make_event("E1", "SHP-000001", "BOOKED", "2026-09-08T09:00:00Z")]
    db.upsert(session, "carrier_milestone", events[:1])
    db.upsert(session, "carrier_milestone", events[1:])
    stored = db.load_dataset(session).carrier_milestones
    assert [e["event_id"] for e in stored] == ["E2", "E1"] and stored[0]["event_time"] == "2026-09-10T08:00:00Z"


def test_full_synthetic_dataset_round_trips(session, synth):
    for kind in FIELD_BY_KIND:
        db.upsert(session, kind, synth.dataset.records(kind))
    session.commit()
    stored = db.load_dataset(session)
    for kind in ("purchase_order", "shipment", "goods_receipt", "inventory_balance", "vendor"):
        key = lambda r: str(sorted(r.items(), key=str))  # noqa: E731
        expected = sorted((db.normalize(kind, r) for r in synth.dataset.records(kind)), key=key)
        assert sorted(stored.records(kind), key=key) == expected, kind
    assert len(stored.carrier_milestones) == len({e["event_id"] for e in synth.dataset.carrier_milestones})


def test_postgres_urls_are_routed_to_the_psycopg3_driver(monkeypatch):
    captured = {}

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        return object()

    monkeypatch.setattr(db, "create_engine", fake_create_engine)
    monkeypatch.setattr(db.Base.metadata, "create_all", lambda engine: None)
    db.make_engine("postgresql://user:pw@localhost:5432/erptms")
    assert captured["url"] == "postgresql+psycopg://user:pw@localhost:5432/erptms"
