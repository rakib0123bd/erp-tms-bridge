"""Goods-receipt reconciliation: ordered vs shipped vs received per purchase-order line.

Receipts are attributed to shipments by their ``shipment_id`` link when it is present and
consistent; un-linked receipts form a per-(PO, SKU) pool that covers delivered shipments in
delivery order. A delivered shipment with no linked receipt and no pool coverage is an
``unreceipted_delivery`` once the grace period has passed.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .config import BridgeConfig, parse_date
from .exceptions import BridgeException, severity_for_deviation
from .matching import po_qty, shipment_qty
from .milestones import ShipmentStatus

Record = dict[str, Any]
POOL_COVERAGE_FRACTION = 0.5  # pooled quantity must cover at least half a shipment line to count


@dataclass
class ReconLine:
    po_number: str
    sku: str
    quantity_ordered: float
    quantity_shipped: float
    quantity_expected_received: float
    quantity_received: float
    ship_status: str      # not_shipped | ok | short | over
    receipt_status: str   # pending | ok | short | over | unreceipted | received_without_shipment


def _compare(actual: float, expected: float, cfg: BridgeConfig) -> str:
    if cfg.within_tolerance(actual, expected):
        return "ok"
    return "over" if actual > expected else "short"


def _deviation(actual: float, expected: float) -> float:
    return (actual - expected) / expected if expected else 1.0


def reconcile(pos: list[Record], shipments: list[Record], po_of: dict[str, str | None], receipts: list[Record],
              statuses: dict[str, ShipmentStatus], cfg: BridgeConfig) -> tuple[list[ReconLine], list[BridgeException]]:
    """Reconcile every PO line. ``shipments`` and ``receipts`` must exclude business duplicates."""
    ships_by_po: dict[str, list[Record]] = defaultdict(list)
    for s in shipments:
        if po_of.get(s["shipment_id"]):
            ships_by_po[po_of[s["shipment_id"]]].append(s)
    direct: dict[tuple[str, str], float] = defaultdict(float)    # (shipment, sku) -> linked receipts
    pool: dict[tuple[str, str], float] = defaultdict(float)      # (po, sku) -> un-linked receipts
    received: dict[tuple[str, str], float] = defaultdict(float)  # (po, sku) -> all receipts
    for r in receipts:
        key, qty = (r["po_number"], r["sku"]), float(r["quantity_received"])
        received[key] += qty
        if r.get("shipment_id") and po_of.get(r["shipment_id"]) == r["po_number"]:
            direct[(r["shipment_id"], r["sku"])] += qty
        else:
            pool[key] += qty
    linked = {sid for sid, _ in direct}
    pos_with_receipts = {number for number, _ in received}
    due_before = datetime.combine(cfg.as_of, datetime.min.time()) - timedelta(days=cfg.receipt_grace_days)

    def delivered_at(s: Record) -> datetime | None:
        status = statuses.get(s["shipment_id"])
        return status.delivered_at if status else None

    lines: list[ReconLine] = []
    found: list[BridgeException] = []
    for po in pos:
        number = po["po_number"]
        ships = sorted(ships_by_po.get(number, []),
                       key=lambda s: (delivered_at(s) or datetime.max, s["ship_date"], s["shipment_id"]))
        if not ships:
            promised = [parse_date(l["promised_date"]) for l in po["lines"] if l.get("promised_date")]
            if number in pos_with_receipts:
                found.append(BridgeException(
                    "missing_in_tms", "high", "goods receipts are posted but no shipment record exists in the TMS",
                    entity_key=f"po:{number}", po_number=number))
            elif promised and max(promised) + timedelta(days=cfg.overdue_po_grace_days) < cfg.as_of:
                found.append(BridgeException(
                    "missing_in_tms", "medium",
                    f"promised date {max(promised).isoformat()} has passed and no shipment record exists in the TMS",
                    entity_key=f"po:{number}", po_number=number))
        # Which un-linked shipments do pooled receipts cover? Only arrived shipments are eligible
        # (all of them if milestones are lagging and none is marked delivered).
        eligible = [s for s in ships if delivered_at(s)] or ships
        remaining = {sku: pool[(number, sku)] for sku in po_qty(po)}
        covered: set[str] = set()
        for s in eligible:
            if s["shipment_id"] in linked:
                continue
            for sku, qty in shipment_qty(s).items():
                if remaining.get(sku, 0.0) >= POOL_COVERAGE_FRACTION * qty:
                    covered.add(s["shipment_id"])
                    remaining[sku] -= qty
        receipted = linked | covered
        unreceipted = {s["shipment_id"] for s in ships if s["shipment_id"] not in receipted
                       and delivered_at(s) and delivered_at(s) <= due_before}
        for s in ships:
            if s["shipment_id"] in unreceipted:
                days = (cfg.as_of - delivered_at(s).date()).days
                found.append(BridgeException(
                    "unreceipted_delivery", "high" if days > 2 * cfg.receipt_grace_days else "medium",
                    f"delivered {delivered_at(s).date().isoformat()} ({days} days ago) but no goods receipt is posted",
                    entity_key=f"shipment:{s['shipment_id']}", po_number=number, shipment_id=s["shipment_id"]))

        for sku, ordered in po_qty(po).items():
            line_ships = [(s, shipment_qty(s)[sku]) for s in ships if sku in shipment_qty(s)]
            shipped = sum(q for _, q in line_ships)
            expected = sum(q for s, q in line_ships if s["shipment_id"] in receipted)
            got = received[(number, sku)]
            ship_status = _compare(shipped, ordered, cfg) if line_ships else "not_shipped"
            if not line_ships:
                receipt_status = "received_without_shipment" if got > 0 else "pending"
            elif expected == 0 and got == 0:
                is_unreceipted = any(s["shipment_id"] in unreceipted for s, _ in line_ships)
                receipt_status = "unreceipted" if is_unreceipted else "pending"
            else:
                expected = expected or shipped  # receipts exist but cover no shipment: compare to all shipped
                receipt_status = _compare(got, expected, cfg)
            lines.append(ReconLine(number, sku, ordered, shipped, expected, got, ship_status, receipt_status))
            if ship_status in ("short", "over"):
                dev = _deviation(shipped, ordered)
                found.append(BridgeException(
                    "quantity_mismatch", severity_for_deviation(dev),
                    f"{ship_status}-shipped: shipped {shipped:g} vs ordered {ordered:g} ({dev:+.1%})",
                    entity_key=f"po_line:{number}/{sku}", po_number=number, sku=sku,
                    shipment_id=line_ships[0][0]["shipment_id"] if len(line_ships) == 1 else None))
            if receipt_status in ("short", "over"):
                dev = _deviation(got, expected)
                found.append(BridgeException(
                    "quantity_mismatch", severity_for_deviation(dev),
                    f"{receipt_status}-received: received {got:g} vs shipped {expected:g} ({dev:+.1%})",
                    entity_key=f"po_line:{number}/{sku}", po_number=number, sku=sku,
                    shipment_id=line_ships[0][0]["shipment_id"] if len(line_ships) == 1 else None))
    return lines, found
