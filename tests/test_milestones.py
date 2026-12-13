import random

from conftest import make_event

from erptmsbridge.milestones import dedupe_events, derive_all, derive_status

SID = "SHP-000001"
CHAIN = [
    make_event("E1", SID, "BOOKED", "2026-09-08T09:00:00Z"),
    make_event("E2", SID, "DEPARTED_ORIGIN", "2026-09-10T10:00:00Z", estimate="2026-10-14T12:00:00Z"),
    make_event("E3", SID, "VESSEL_ARRIVED", "2026-10-08T06:00:00Z", estimate="2026-10-13T12:00:00Z"),
    make_event("E4", SID, "DISCHARGED", "2026-10-09T06:00:00Z"),
    make_event("E5", SID, "GATE_OUT", "2026-10-11T06:00:00Z"),
    make_event("E6", SID, "DELIVERED", "2026-10-12T15:00:00Z"),
]


def test_in_order_chain_gives_delivered_and_actual_eta_variance():
    status = derive_status(SID, CHAIN, planned_eta="2026-10-10")
    assert status.status == "DELIVERED" and status.eta_variance_days == 2 and status.eta_basis == "actual"
    assert status.out_of_order_arrivals == 0 and not status.sequence_anomaly and status.missing_milestones == []


def test_out_of_order_arrival_does_not_change_the_derived_status():
    expected = derive_status(SID, CHAIN, "2026-10-10")
    for seed in range(5):
        shuffled = CHAIN[:]
        random.Random(seed).shuffle(shuffled)
        got = derive_status(SID, shuffled, "2026-10-10")
        assert (got.status, got.delivered_at, got.eta_variance_days, got.sequence_anomaly) == \
               (expected.status, expected.delivered_at, expected.eta_variance_days, False)
    late = derive_status(SID, [CHAIN[0], CHAIN[2], CHAIN[1]], "2026-10-10")  # DEPARTED arrives after VESSEL_ARRIVED
    assert late.status == "VESSEL_ARRIVED" and late.out_of_order_arrivals == 1


def test_duplicate_events_are_dropped():
    resent = CHAIN[:3] + [dict(CHAIN[1]), {**CHAIN[2], "event_id": "E3-again"}]
    unique, dropped = dedupe_events(resent)
    assert len(unique) == 3 and dropped == 2
    status = derive_status(SID, resent, "2026-10-10")
    assert status.events == 3 and status.duplicates_dropped == 2 and status.status == "VESSEL_ARRIVED"


def test_in_transit_shipment_uses_latest_carrier_estimate_for_eta_variance():
    status = derive_status(SID, CHAIN[:3], planned_eta="2026-10-10")
    assert status.delivered_at is None and (status.eta_variance_days, status.eta_basis) == (3, "estimated")
    assert derive_status(SID, CHAIN[:1], "2026-10-10").eta_variance_days is None


def test_sequence_anomaly_and_missing_milestones_are_flagged():
    swapped = [CHAIN[0], CHAIN[1], {**CHAIN[2], "event_time": CHAIN[3]["event_time"]},
               {**CHAIN[3], "event_time": CHAIN[2]["event_time"]}]
    assert derive_status(SID, swapped).sequence_anomaly
    gap = derive_status(SID, [CHAIN[0], CHAIN[5]])
    assert gap.status == "DELIVERED" and gap.missing_milestones == ["DEPARTED_ORIGIN", "VESSEL_ARRIVED", "DISCHARGED", "GATE_OUT"]


def test_derive_all_reports_orphan_events_and_shipments_without_events():
    shipments = [{"shipment_id": SID, "planned_eta": "2026-10-10"}, {"shipment_id": "SHP-000002", "planned_eta": None}]
    statuses, orphans = derive_all(shipments, CHAIN + [make_event("E9", "SHP-900001", "BOOKED", "2026-09-01T00:00:00Z")])
    assert statuses[SID].status == "DELIVERED" and statuses["SHP-000002"].status == "NO_EVENTS" and orphans == ["SHP-900001"]
