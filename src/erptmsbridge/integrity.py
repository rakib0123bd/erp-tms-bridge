"""Record-level integrity checks: business duplicates and date consistency.

A re-send of the *same* ID is absorbed by idempotent upserts and is not a finding. A business
duplicate is the same content arriving under a *different* ID.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from .config import parse_date
from .exceptions import BridgeException
from .matching import normalize_po_number, shipment_qty
from .milestones import ShipmentStatus

Record = dict[str, Any]


def _duplicates(records: list[Record], id_field: str, fingerprint: Any) -> dict[str, str]:
    """Map each duplicate ID to the lowest ID carrying the same fingerprint."""
    groups: dict[Any, list[str]] = defaultdict(list)
    for record in records:
        groups[fingerprint(record)].append(record[id_field])
    return {dup: min(ids) for ids in groups.values() if len(ids) > 1 for dup in ids if dup != min(ids)}


def duplicate_shipments(shipments: list[Record]) -> dict[str, str]:
    """Same PO reference, container, ship date and line quantities under a different shipment ID."""
    return _duplicates(shipments, "shipment_id", lambda s: (
        normalize_po_number(s.get("po_reference")), s.get("container_number"), s["ship_date"],
        tuple(sorted(shipment_qty(s).items()))))


def duplicate_receipts(receipts: list[Record]) -> dict[str, str]:
    """Same PO, SKU, quantity, date and location under a different receipt ID."""
    return _duplicates(receipts, "receipt_id", lambda r: (
        r["po_number"], r["sku"], float(r["quantity_received"]), r["receipt_date"], r["location_code"]))


def duplicate_exceptions(dup_shipments: dict[str, str], dup_receipts: dict[str, str],
                         shipments: list[Record], receipts: list[Record]) -> list[BridgeException]:
    by_receipt = {r["receipt_id"]: r for r in receipts}
    found = [
        BridgeException("duplicate", "medium", f"shipment {dup} repeats {original} (same reference, container, date, lines)",
                        entity_key=f"shipment:{dup}", shipment_id=dup)
        for dup, original in dup_shipments.items()
    ]
    for dup, original in dup_receipts.items():
        r = by_receipt[dup]
        found.append(BridgeException(
            "duplicate", "medium", f"goods receipt {dup} repeats {original} (same PO, SKU, quantity, date, location)",
            entity_key=f"receipt:{dup}", po_number=r["po_number"], shipment_id=r.get("shipment_id"), sku=r["sku"]))
    return found


def date_exceptions(pos: list[Record], shipments: list[Record], po_of: dict[str, str | None],
                    receipts: list[Record], statuses: dict[str, ShipmentStatus]) -> list[BridgeException]:
    """Shipped before ordered, received before shipped, and milestone timestamps out of sequence.

    ``shipments`` and ``receipts`` must already exclude business duplicates.
    """
    po_by_number = {po["po_number"]: po for po in pos}
    ship_by_id = {s["shipment_id"]: s for s in shipments}
    ships_by_po_sku: dict[tuple[str, str], list[Record]] = defaultdict(list)
    found: list[BridgeException] = []
    for s in shipments:
        sid, number = s["shipment_id"], po_of.get(s["shipment_id"])
        if number:
            for sku in shipment_qty(s):
                ships_by_po_sku[(number, sku)].append(s)
            if parse_date(s["ship_date"]) < parse_date(po_by_number[number]["order_date"]):
                found.append(BridgeException(
                    "date_mismatch", "medium",
                    f"ship date {s['ship_date']} precedes PO order date {po_by_number[number]['order_date']}",
                    entity_key=f"shipment:{sid}", po_number=number, shipment_id=sid))
        if sid in statuses and statuses[sid].sequence_anomaly:
            found.append(BridgeException(
                "date_mismatch", "low", "carrier milestone timestamps contradict the logical milestone order",
                entity_key=f"shipment:{sid}", po_number=number, shipment_id=sid))
    for r in receipts:
        linked = ship_by_id.get(r.get("shipment_id") or "")
        if linked is None or po_of.get(linked["shipment_id"]) != r["po_number"]:
            candidates = ships_by_po_sku.get((r["po_number"], r["sku"]), [])
            linked = min(candidates, key=lambda s: s["ship_date"]) if candidates else None
        if linked and parse_date(r["receipt_date"]) < parse_date(linked["ship_date"]):
            found.append(BridgeException(
                "date_mismatch", "medium",
                f"goods receipt {r['receipt_id']} dated {r['receipt_date']} precedes ship date {linked['ship_date']}",
                entity_key=f"receipt:{r['receipt_id']}", po_number=r["po_number"],
                shipment_id=linked["shipment_id"], sku=r["sku"]))
    return found
