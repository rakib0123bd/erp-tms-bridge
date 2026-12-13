from conftest import make_receipt
from sqlalchemy.orm import Session

from erptmsbridge.inventory import apply_sync, compute_positions, drift_exceptions, ledger_totals
from erptmsbridge.pipeline import run_pipeline


def balance(qty, snapshot, sku="SKU-0001"):
    return {"sku": sku, "location_code": "WH-01", "quantity_on_hand": qty, "as_of": "2026-11-30", "snapshot": snapshot}


def test_expected_balance_is_opening_plus_receipts_and_drift_is_detected(cfg):
    receipts = [make_receipt("GR-1", qty=100), make_receipt("GR-2", qty=50)]
    in_sync = compute_positions([balance(200, "opening"), balance(350, "current")], receipts)[0]
    assert (in_sync.opening, in_sync.receipts, in_sync.expected, in_sync.drift) == (200, 150, 350, 0)
    assert drift_exceptions([in_sync], cfg) == []
    drifted = compute_positions([balance(200, "opening"), balance(320, "current")], receipts)
    found = drift_exceptions(drifted, cfg)
    assert len(found) == 1 and found[0].type == "inventory_drift" and found[0].sku == "SKU-0001" and "-30" in found[0].detail


def test_position_without_erp_balance_has_no_drift(cfg):
    position = compute_positions([balance(10, "opening")], [make_receipt(qty=5)])[0]
    assert position.erp is None and position.drift is None and drift_exceptions([position], cfg) == []


def test_sync_is_idempotent_and_handles_adjustments_and_reversals(engine):
    receipts = [make_receipt("GR-1", qty=100), make_receipt("GR-2", qty=50), make_receipt("GR-3", sku="SKU-0002", qty=7)]
    with Session(engine) as session:
        first = apply_sync(session, receipts)
        assert (first.inserted, first.changed) == (3, 3) and first.deltas == {"SKU-0001@WH-01": 150.0, "SKU-0002@WH-01": 7.0}
        again = apply_sync(session, receipts)
        assert (again.unchanged, again.changed, again.deltas) == (3, 0, {})
        assert ledger_totals(session) == {"SKU-0001@WH-01": 150.0, "SKU-0002@WH-01": 7.0}
        corrected = apply_sync(session, [make_receipt("GR-1", qty=90), receipts[1], receipts[2]])
        assert (corrected.adjusted, corrected.deltas) == (1, {"SKU-0001@WH-01": -10.0})
        withdrawn = apply_sync(session, receipts[:2])
        assert (withdrawn.reversed, withdrawn.adjusted) == (1, 1)
        assert ledger_totals(session) == {"SKU-0001@WH-01": 150.0}


def test_duplicate_receipts_are_held_back_from_inventory(synth, cfg):
    result = run_pipeline(synth.dataset, cfg)
    applicable = result.applicable_receipts(synth.dataset)
    assert result.duplicate_receipts and len(applicable) == len(synth.dataset.goods_receipts) - len(result.duplicate_receipts)
    drift_truth = {e["entity_key"] for e in synth.truth["exceptions"] if e["type"] == "inventory_drift"}
    assert {e.entity_key for e in result.exceptions if e.type == "inventory_drift"} == drift_truth
