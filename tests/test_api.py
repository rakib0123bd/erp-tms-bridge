import json

import pytest
from conftest import REPO, TEST_DB_URL, make_po, make_receipt, make_shipment, reset
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from erptmsbridge import csvio, db, schemas
from erptmsbridge.api import create_app
from erptmsbridge.dataset import FIELD_BY_KIND

AS_OF = {"as_of": "2026-11-30"}


@pytest.fixture()
def client():
    app = create_app(TEST_DB_URL)
    reset(app.state.engine)
    yield TestClient(app)
    app.state.engine.dispose()


@pytest.fixture()
def loaded(client, synth):
    """A client whose database already holds the synthetic dataset."""
    with Session(client.app.state.engine) as session:
        for kind in FIELD_BY_KIND:
            db.upsert(session, kind, synth.dataset.records(kind))
        session.commit()
    return client


def test_health_and_schema_endpoints(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/v1/schemas/shipment").json() == schemas.load_schema("shipment")
    assert client.get("/v1/schemas/invoice").status_code == 404


def test_whole_dataset_can_be_posted_kind_by_kind(client, synth):
    for kind in FIELD_BY_KIND:
        body = client.post(f"/v1/records/{kind}", json=synth.dataset.records(kind)).json()
        assert body["rejected"] == [] and body["inserted"] + body["unchanged"] == body["received"], kind


def test_post_records_validates_and_upserts(client):
    body = [make_po(), {"po_number": "PO-10002"}]
    first = client.post("/v1/records/purchase_order", json=body).json()
    assert (first["inserted"], first["rejected"][0]["index"]) == (1, 1)
    assert client.post("/v1/records/purchase_order", json=body).json()["unchanged"] == 1
    assert client.post("/v1/records/purchase_order", json=[{"po_number": "PO-10002"}]).status_code == 422
    assert client.post("/v1/records/unknown_kind", json=[]).status_code == 404


def test_csv_import_endpoint(client, synth):
    text = csvio.to_csv("shipment", synth.dataset.shipments)
    result = client.post("/v1/import/csv/shipment", content=text.encode("utf-8"), headers={"content-type": "text/csv"}).json()
    assert result["inserted"] == len(synth.dataset.shipments) and result["rejected"] == []
    bad = client.post("/v1/import/csv/goods_receipt", content=b"receipt_id,po_number\nGR-1,PO-10001\n")
    assert bad.status_code == 422


def test_mapping_endpoint_translates_and_optionally_stores(client):
    payload = json.loads((REPO / "examples" / "business_central" / "purchaseOrders.json").read_text(encoding="utf-8"))
    preview = client.post("/v1/map/business_central_v2/purchaseOrders", json=payload).json()
    assert preview["kind"] == "purchase_order" and len(preview["records"]) == 2 and preview["rejected"] == []
    assert client.get("/v1/reconciliation", params=AS_OF).json()["summary"]["purchase_orders"] == 0
    stored = client.post("/v1/map/business_central_v2/purchaseOrders", params={"store": "true"}, json=payload).json()
    assert stored["inserted"] == 2
    assert client.get("/v1/reconciliation", params=AS_OF).json()["summary"]["purchase_orders"] == 2
    assert client.post("/v1/map/business_central_v2/salesOrders", json=payload).status_code == 400
    assert client.post("/v1/map/nope/purchaseOrders", json=payload).status_code == 400


def test_matches_reconciliation_and_exceptions(loaded, synth):
    matches = loaded.get("/v1/matches", params=AS_OF).json()
    assert len(matches) == len(synth.dataset.shipments) and {"shipment_id", "po_number", "method", "confidence", "reason"} == set(matches[0])
    lines = loaded.get("/v1/reconciliation", params=AS_OF).json()["lines"]
    assert len(lines) == sum(len(po["lines"]) for po in synth.dataset.purchase_orders)
    everything = loaded.get("/v1/exceptions", params=AS_OF).json()
    drift = loaded.get("/v1/exceptions", params={**AS_OF, "type": "inventory_drift"}).json()
    assert drift and all(e["type"] == "inventory_drift" for e in drift) and len(drift) < len(everything)
    high = loaded.get("/v1/exceptions", params={**AS_OF, "severity": "high"}).json()
    assert high and all(e["severity"] == "high" for e in high)


def test_shipment_status_endpoint(loaded, synth):
    sid = next(s for s, status in synth.truth["shipment_status"].items() if status == "DELIVERED")
    body = loaded.get(f"/v1/shipments/{sid}/status").json()
    assert body["status"] == "DELIVERED" and body["eta_basis"] == "actual" and isinstance(body["eta_variance_days"], int)
    assert loaded.get("/v1/shipments/SHP-999999/status").status_code == 404


def test_inventory_sync_endpoint_is_idempotent(loaded):
    first = loaded.post("/v1/inventory/sync", params=AS_OF).json()
    second = loaded.post("/v1/inventory/sync", params=AS_OF).json()
    assert first["inserted"] > 0 and first["changed"] == first["inserted"]
    assert (second["changed"], second["unchanged"], second["deltas"]) == (0, first["inserted"], {})
    assert len(loaded.get("/v1/inventory/positions", params=AS_OF).json()) > 0


def test_export_endpoint_matches_the_contract(loaded):
    document = loaded.get("/v1/export/reconciliation", params={**AS_OF, "data_label": "synthetic"}).json()
    assert schemas.validate(schemas.EXPORT_SCHEMA, document) == [] and document["summary"]["exceptions"] > 0
    assert loaded.get("/v1/export/reconciliation", params={"data_label": "real"}).status_code == 422


def test_small_end_to_end_flow_through_the_api(client):
    client.post("/v1/records/purchase_order", json=[make_po()])
    client.post("/v1/records/shipment", json=[make_shipment(ref="po 10001")])
    client.post("/v1/records/goods_receipt", json=[make_receipt(qty=80)])
    assert client.get("/v1/matches", params=AS_OF).json()[0]["method"] == "normalized"
    found = client.get("/v1/exceptions", params=AS_OF).json()
    assert [e["type"] for e in found] == ["quantity_mismatch"] and found[0]["po_number"] == "PO-10001"
