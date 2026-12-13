"""Shared fixtures. All test data is synthetic or hand-written for the test."""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import pytest

from erptmsbridge import db
from erptmsbridge.config import BridgeConfig
from erptmsbridge.synth import SynthConfig, generate

REPO = Path(__file__).resolve().parents[1]
AS_OF = date(2026, 11, 30)
# SQLite in memory by default; the CI PostgreSQL job sets ERPTMS_TEST_DATABASE_URL.
TEST_DB_URL = os.environ.get("ERPTMS_TEST_DATABASE_URL", "sqlite://")


def reset(engine):
    """Give the test an empty schema (matters when every test shares one PostgreSQL database)."""
    db.Base.metadata.drop_all(engine)
    db.Base.metadata.create_all(engine)
    return engine


@pytest.fixture()
def engine():
    engine = reset(db.make_engine(TEST_DB_URL))
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def synth():
    return generate(SynthConfig(seed=7, n_pos=80, as_of=AS_OF))


@pytest.fixture()
def cfg() -> BridgeConfig:
    return BridgeConfig(as_of=AS_OF)


def make_po(number="PO-10001", order_date="2026-09-01", promised="2026-10-15", **qty):
    qty = qty or {"SKU-0001": 100}
    return {"po_number": number, "vendor_id": "V-1001", "order_date": order_date,
            "lines": [{"line_number": i, "sku": sku, "quantity_ordered": q, "promised_date": promised}
                      for i, (sku, q) in enumerate(qty.items(), start=1)]}


def make_shipment(sid="SHP-000001", ref="PO-10001", ship_date="2026-09-10", eta="2026-10-10", container="DEMU1234567", **qty):
    qty = qty or {"SKU-0001": 100}
    return {"shipment_id": sid, "po_reference": ref, "container_number": container, "ship_date": ship_date,
            "planned_eta": eta, "lines": [{"sku": sku, "quantity_shipped": q} for sku, q in qty.items()]}


def make_receipt(rid="GR-000001", po="PO-10001", sku="SKU-0001", qty=100, day="2026-10-12", shipment=None):
    return {"receipt_id": rid, "po_number": po, "shipment_id": shipment, "sku": sku, "quantity_received": qty,
            "receipt_date": day, "location_code": "WH-01"}


def make_event(eid, sid, code, when, estimate=None):
    return {"event_id": eid, "shipment_id": sid, "event_code": code, "event_time": when, "location": "USLAX",
            "source": "test", "estimated_delivery": estimate}
