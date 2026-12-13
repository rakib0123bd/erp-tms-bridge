import json
from datetime import date

from conftest import REPO

from erptmsbridge import csvio, schemas
from erptmsbridge.config import BridgeConfig
from erptmsbridge.dataset import FIELD_BY_KIND
from erptmsbridge.pipeline import run_pipeline


def test_header_templates_match_the_schemas():
    for kind, name in FIELD_BY_KIND.items():
        header = (REPO / "templates" / "csv" / f"{name}.csv").read_text(encoding="utf-8").strip()
        assert header.split(",") == csvio.columns(kind), kind


def test_filled_template_examples_are_valid():
    for kind, name in FIELD_BY_KIND.items():
        text = (REPO / "templates" / "csv" / "examples" / f"{name}.csv").read_text(encoding="utf-8")
        records = csvio.parse_csv(kind, text)
        assert records and schemas.split_valid(kind, records)[1] == [], kind


def test_csv_round_trip_groups_lines_and_keeps_nulls(synth):
    for kind in FIELD_BY_KIND:
        records = synth.dataset.records(kind)
        assert csvio.parse_csv(kind, csvio.to_csv(kind, records)) == records, kind


def test_bad_cells_are_reported_by_validation_not_by_a_crash():
    text = "receipt_id,po_number,shipment_id,sku,quantity_received,receipt_date,location_code\n" \
           "GR-1,PO-10001,,SKU-0001,lots,2026-10-12,WH-01\nGR-2,PO-10001,,SKU-0001,5,12/10/2026,WH-01\n" \
           "GR-3,PO-10001,,SKU-0001,5,2026-10-12,WH-01\n"
    valid, rejected = schemas.split_valid("goods_receipt", csvio.parse_csv("goods_receipt", text))
    assert [r["receipt_id"] for r in valid] == ["GR-3"] and [r["index"] for r in rejected] == [0, 1]
    assert valid[0]["shipment_id"] is None and valid[0]["quantity_received"] == 5.0


def test_committed_sample_dataset_loads_validates_and_matches_its_manifest():
    sample = REPO / "data" / "sample"
    dataset = csvio.load_dataset(sample)
    manifest = json.loads((sample / "manifest.json").read_text(encoding="utf-8"))
    truth = json.loads((sample / "ground_truth.json").read_text(encoding="utf-8"))
    assert manifest["data_label"] == truth["data_label"] == "synthetic"
    assert dataset.counts() == manifest["record_counts"]
    for kind in FIELD_BY_KIND:
        assert schemas.split_valid(kind, dataset.records(kind))[1] == [], kind
    result = run_pipeline(dataset, BridgeConfig(as_of=date.fromisoformat(manifest["as_of"])))
    assert set(truth["matches"]) == {m.shipment_id for m in result.matches}
