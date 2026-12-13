from datetime import date

import pytest
from conftest import make_event, make_po, make_receipt, make_shipment

from erptmsbridge.config import BridgeConfig
from erptmsbridge.dataset import Dataset
from erptmsbridge.pipeline import run_pipeline


def run(pos, shipments, receipts=(), events=(), balances=(), as_of=date(2026, 11, 30), **overrides):
    dataset = Dataset(purchase_orders=list(pos), shipments=list(shipments), goods_receipts=list(receipts),
                      carrier_milestones=list(events), inventory_balances=list(balances))
    return run_pipeline(dataset, BridgeConfig(as_of=as_of, **overrides))


def delivered(sid="SHP-000001", when="2026-10-10T12:00:00Z"):
    return make_event(f"E-{sid}", sid, "DELIVERED", when)


def types(result):
    return sorted(e.type for e in result.exceptions)


@pytest.mark.parametrize("shipped, ship_status", [(100, "ok"), (98, "ok"), (102, "ok"), (97, "short"), (103, "over")])
def test_shipped_vs_ordered_tolerance_boundaries(shipped, ship_status):
    result = run([make_po()], [make_shipment(**{"SKU-0001": shipped})])
    assert result.recon_lines[0].ship_status == ship_status
    assert types(result) == ([] if ship_status == "ok" else ["quantity_mismatch"])


@pytest.mark.parametrize("received, receipt_status", [(100, "ok"), (99, "ok"), (90, "short"), (115, "over")])
def test_received_vs_shipped(received, receipt_status):
    result = run([make_po()], [make_shipment()], [make_receipt(qty=received)], [delivered()])
    line = result.recon_lines[0]
    assert (line.ship_status, line.receipt_status, line.quantity_received) == ("ok", receipt_status, received)
    assert types(result) == ([] if receipt_status == "ok" else ["quantity_mismatch"])


def test_tolerances_are_configurable():
    args = ([make_po()], [make_shipment()], [make_receipt(qty=90)], [delivered()])
    assert types(run(*args)) == ["quantity_mismatch"]
    assert types(run(*args, qty_tolerance_pct=0.15)) == []


def test_small_quantities_use_the_absolute_tolerance():
    result = run([make_po(**{"SKU-0001": 10})], [make_shipment(**{"SKU-0001": 9})])
    assert result.recon_lines[0].ship_status == "ok"  # 10 % off but within 1 unit


def test_unreceipted_delivery_only_after_the_grace_period():
    args = ([make_po()], [make_shipment()], [], [delivered(when="2026-11-20T12:00:00Z")])
    late = run(*args)
    assert types(late) == ["unreceipted_delivery"] and late.recon_lines[0].receipt_status == "unreceipted"
    assert late.exceptions[0].shipment_id == "SHP-000001" and late.exceptions[0].severity == "medium"
    recent = run(*args, as_of=date(2026, 11, 24))
    assert types(recent) == [] and recent.recon_lines[0].receipt_status == "pending"
    assert run(*args, as_of=date(2026, 12, 20)).exceptions[0].severity == "high"


def test_in_transit_shipment_is_pending_not_an_exception():
    result = run([make_po()], [make_shipment()], [], [make_event("E1", "SHP-000001", "DEPARTED_ORIGIN", "2026-09-10T10:00:00Z")])
    assert types(result) == [] and result.recon_lines[0].receipt_status == "pending"


def test_missing_in_tms_when_receipts_exist_without_a_shipment():
    result = run([make_po()], [], [make_receipt()])
    assert types(result) == ["missing_in_tms"] and result.exceptions[0].severity == "high"
    assert (result.recon_lines[0].ship_status, result.recon_lines[0].receipt_status) == ("not_shipped", "received_without_shipment")


def test_overdue_po_without_shipment_is_missing_in_tms_but_a_fresh_po_is_not():
    assert types(run([make_po(promised="2026-10-15")], [])) == ["missing_in_tms"]
    assert types(run([make_po(order_date="2026-11-20", promised="2026-12-20")], [])) == []


def test_missing_in_erp_for_shipment_without_purchase_order():
    result = run([], [make_shipment()])
    assert types(result) == ["missing_in_erp"] and result.exceptions[0].severity == "high"
    assert result.summary["unmatched_shipments"] == 1


def test_split_shipments_with_linked_and_pooled_receipts():
    shipments = [make_shipment("SHP-000001", **{"SKU-0001": 60}), make_shipment("SHP-000002", container="DEMU7654321", **{"SKU-0001": 40})]
    events = [delivered("SHP-000001", "2026-10-10T12:00:00Z"), delivered("SHP-000002", "2026-10-20T12:00:00Z")]
    linked = [make_receipt("GR-1", qty=60, shipment="SHP-000001"), make_receipt("GR-2", qty=40, shipment="SHP-000002")]
    pooled = [make_receipt("GR-1", qty=60), make_receipt("GR-2", qty=40, day="2026-10-21")]
    for receipts in (linked, pooled):
        result = run([make_po()], shipments, receipts, events)
        assert types(result) == [] and result.recon_lines[0].receipt_status == "ok"
    one_missing = run([make_po()], shipments, linked[:1], events)  # second shipment delivered, never receipted
    assert types(one_missing) == ["unreceipted_delivery"] and one_missing.exceptions[0].shipment_id == "SHP-000002"
    assert one_missing.recon_lines[0].receipt_status == "ok"       # the receipted part reconciles


def test_duplicates_are_flagged_and_do_not_distort_quantities():
    shipments = [make_shipment("SHP-000001"), make_shipment("SHP-000002")]
    receipts = [make_receipt("GR-000001"), make_receipt("GR-000002")]
    result = run([make_po()], shipments, receipts, [delivered()])
    assert types(result) == ["duplicate", "duplicate"]
    assert {e.shipment_id for e in result.exceptions if "shipment SHP" in e.detail} == {"SHP-000002"}
    line = result.recon_lines[0]
    assert (line.quantity_shipped, line.quantity_received, line.ship_status, line.receipt_status) == (100, 100, "ok", "ok")


def test_date_mismatches():
    early_ship = run([make_po(order_date="2026-09-15")], [make_shipment(ship_date="2026-09-10")])
    assert types(early_ship) == ["date_mismatch"] and "precedes PO order date" in early_ship.exceptions[0].detail
    early_receipt = run([make_po()], [make_shipment()], [make_receipt(day="2026-09-05")], [delivered()])
    assert types(early_receipt) == ["date_mismatch"] and "precedes ship date" in early_receipt.exceptions[0].detail
    swapped = [make_event("E1", "SHP-000001", "VESSEL_ARRIVED", "2026-10-09T00:00:00Z"),
               make_event("E2", "SHP-000001", "DISCHARGED", "2026-10-08T00:00:00Z")]
    assert types(run([make_po()], [make_shipment()], [], swapped)) == ["date_mismatch"]


def test_orphan_milestones_are_reported_as_missing_in_tms():
    result = run([], [], [], [make_event("E1", "SHP-900001", "BOOKED", "2026-09-01T00:00:00Z")])
    assert [(e.type, e.shipment_id) for e in result.exceptions] == [("missing_in_tms", "SHP-900001")]


def test_exception_ids_are_sequential_and_deterministic(synth, cfg):
    first, second = run_pipeline(synth.dataset, cfg), run_pipeline(synth.dataset, cfg)
    assert [e.to_contract() for e in first.exceptions] == [e.to_contract() for e in second.exceptions]
    assert [e.exception_id for e in first.exceptions] == [f"EXC-{i:06d}" for i in range(1, len(first.exceptions) + 1)]
    assert {e.severity for e in first.exceptions} <= {"low", "medium", "high"}
