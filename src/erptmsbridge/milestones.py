"""Carrier milestone processing: de-duplication, out-of-order tolerance, status and ETA variance."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .config import parse_date, parse_datetime

Record = dict[str, Any]

EVENT_ORDER = ("BOOKED", "DEPARTED_ORIGIN", "VESSEL_ARRIVED", "DISCHARGED", "GATE_OUT", "DELIVERED")
RANK = {code: rank for rank, code in enumerate(EVENT_ORDER)}


@dataclass
class ShipmentStatus:
    shipment_id: str
    status: str                       # furthest milestone reached, or NO_EVENTS
    last_event_time: datetime | None = None
    delivered_at: datetime | None = None
    eta_variance_days: int | None = None   # positive == later than planned ETA
    eta_basis: str | None = None           # "actual" (delivered) or "estimated" (carrier estimate)
    events: int = 0
    duplicates_dropped: int = 0
    out_of_order_arrivals: int = 0
    sequence_anomaly: bool = False         # timestamps contradict the logical milestone order
    missing_milestones: list[str] = field(default_factory=list)


def dedupe_events(events: list[Record]) -> tuple[list[Record], int]:
    """Keep one event per (shipment, milestone). ``events`` is in arrival order; a later arrival
    for the same milestone replaces the earlier one (re-send or carrier correction)."""
    latest: dict[tuple[str, str], Record] = {}
    for event in events:
        latest[(event["shipment_id"], event["event_code"])] = event
    return list(latest.values()), len(events) - len(latest)


def derive_status(shipment_id: str, events: list[Record], planned_eta: str | None = None) -> ShipmentStatus:
    """Derive the current status of one shipment from its events (given in arrival order)."""
    if not events:
        return ShipmentStatus(shipment_id, "NO_EVENTS")
    late_arrivals, newest = 0, datetime.min
    for event in events:
        moment = parse_datetime(event["event_time"])
        late_arrivals += moment < newest
        newest = max(newest, moment)
    unique, dropped = dedupe_events(events)
    timeline = sorted(unique, key=lambda e: (parse_datetime(e["event_time"]), RANK[e["event_code"]]))
    ranks = [RANK[e["event_code"]] for e in timeline]
    furthest = max(ranks)
    seen = {e["event_code"]: e for e in timeline}
    status = ShipmentStatus(
        shipment_id=shipment_id,
        status=EVENT_ORDER[furthest],
        last_event_time=parse_datetime(timeline[-1]["event_time"]),
        events=len(unique),
        duplicates_dropped=dropped,
        out_of_order_arrivals=late_arrivals,
        sequence_anomaly=ranks != sorted(ranks),
        missing_milestones=[code for code in EVENT_ORDER[:furthest] if code not in seen],
    )
    planned = parse_date(planned_eta) if planned_eta else None
    if "DELIVERED" in seen:
        status.delivered_at = parse_datetime(seen["DELIVERED"]["event_time"])
        if planned:
            status.eta_variance_days, status.eta_basis = (status.delivered_at.date() - planned).days, "actual"
    elif planned:
        estimates = [e for e in timeline if e.get("estimated_delivery")]
        if estimates:
            estimate = parse_datetime(estimates[-1]["estimated_delivery"])
            status.eta_variance_days, status.eta_basis = (estimate.date() - planned).days, "estimated"
    return status


def derive_all(shipments: list[Record], events: list[Record]) -> tuple[dict[str, ShipmentStatus], list[str]]:
    """Statuses for every known shipment plus the IDs of shipments that only exist in events."""
    by_shipment: dict[str, list[Record]] = defaultdict(list)
    for event in events:
        by_shipment[event["shipment_id"]].append(event)
    statuses = {
        s["shipment_id"]: derive_status(s["shipment_id"], by_shipment.get(s["shipment_id"], []), s.get("planned_eta"))
        for s in shipments
    }
    orphans = sorted(set(by_shipment) - set(statuses))
    return statuses, orphans
