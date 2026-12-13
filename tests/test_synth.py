import re

from erptmsbridge.synth import SynthConfig, generate


def test_generator_is_deterministic_per_seed():
    a, b, c = generate(SynthConfig(seed=3, n_pos=40)), generate(SynthConfig(seed=3, n_pos=40)), generate(SynthConfig(seed=4, n_pos=40))
    assert a.dataset == b.dataset and a.truth == b.truth
    assert a.dataset != c.dataset


def test_ids_follow_the_shared_conventions(synth):
    data = synth.dataset
    assert all(re.fullmatch(r"PO-\d{5}", po["po_number"]) for po in data.purchase_orders)
    assert all(re.fullmatch(r"SHP-\d{6}", s["shipment_id"]) for s in data.shipments)
    assert all(re.fullmatch(r"[A-Z]{4}\d{7}", s["container_number"]) for s in data.shipments)
    assert all(re.fullmatch(r"SKU-\d{4}", l["sku"]) for po in data.purchase_orders for l in po["lines"])
    assert {s["destination_port"] for s in data.shipments} <= {"USLAX", "USLGB", "USNYC", "USSAV", "USHOU"}


def test_every_defect_class_is_injected_and_labelled(synth):
    kinds = {e["type"] for e in synth.truth["exceptions"]}
    assert kinds == {"missing_in_erp", "missing_in_tms", "duplicate", "quantity_mismatch", "date_mismatch",
                     "unreceipted_delivery", "inventory_drift"}
    assert set(synth.truth["reference_noise"].values()) == {"clean", "format", "null", "typo"}
    assert synth.truth["data_label"] == synth.manifest["data_label"] == "synthetic"
    po_numbers = {po["po_number"] for po in synth.dataset.purchase_orders}
    assert all(po is None or po in po_numbers for po in synth.truth["matches"].values())
    assert any(po is None for po in synth.truth["matches"].values())


def test_milestone_feed_contains_resends_and_late_arrivals(synth):
    events = synth.dataset.carrier_milestones
    assert len({e["event_id"] for e in events}) < len(events)                     # exact re-sends
    times = [e["event_time"] for e in events]
    assert any(later < earlier for earlier, later in zip(times, times[1:]))       # not in chronological order
