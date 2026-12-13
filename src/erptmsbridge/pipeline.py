"""End-to-end reconciliation pipeline over one Dataset (pure: no database access)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .config import BridgeConfig
from .dataset import Dataset
from .exceptions import BridgeException, finalize
from .integrity import date_exceptions, duplicate_exceptions, duplicate_receipts, duplicate_shipments
from .inventory import Position, compute_positions, drift_exceptions
from .matching import Match, match_shipments
from .milestones import ShipmentStatus, derive_all
from .reconciliation import ReconLine, reconcile


@dataclass
class PipelineResult:
    matches: list[Match]
    statuses: dict[str, ShipmentStatus]
    recon_lines: list[ReconLine]
    positions: list[Position]
    exceptions: list[BridgeException]
    duplicate_shipments: dict[str, str]
    duplicate_receipts: dict[str, str]
    summary: dict[str, int]

    def applicable_receipts(self, dataset: Dataset) -> list[dict[str, Any]]:
        """Goods receipts that should reach inventory (business duplicates held back)."""
        return [r for r in dataset.goods_receipts if r["receipt_id"] not in self.duplicate_receipts]


def run_pipeline(dataset: Dataset, cfg: BridgeConfig) -> PipelineResult:
    pos, shipments, receipts = dataset.purchase_orders, dataset.shipments, dataset.goods_receipts
    dup_ships, dup_receipts = duplicate_shipments(shipments), duplicate_receipts(receipts)
    real_ships = [s for s in shipments if s["shipment_id"] not in dup_ships]
    real_receipts = [r for r in receipts if r["receipt_id"] not in dup_receipts]

    matches = match_shipments(pos, shipments, cfg, duplicate_of=dup_ships)
    po_of = {m.shipment_id: m.po_number for m in matches}
    statuses, orphan_ids = derive_all(shipments, dataset.carrier_milestones)
    recon_lines, found = reconcile(pos, real_ships, po_of, real_receipts, statuses, cfg)
    positions = compute_positions(dataset.inventory_balances, real_receipts)

    found += duplicate_exceptions(dup_ships, dup_receipts, shipments, receipts)
    found += date_exceptions(pos, real_ships, po_of, real_receipts, statuses)
    found += drift_exceptions(positions, cfg)
    for m in matches:
        if m.po_number is None and m.shipment_id not in dup_ships:
            ambiguous = "ambiguous" in m.reason
            found.append(BridgeException(
                "missing_in_erp", "medium" if ambiguous else "high", f"no purchase order matched: {m.reason}",
                entity_key=f"shipment:{m.shipment_id}", shipment_id=m.shipment_id))
    for sid in orphan_ids:
        found.append(BridgeException(
            "missing_in_tms", "medium", "carrier milestones reference a shipment that has no TMS shipment record",
            entity_key=f"shipment:{sid}", shipment_id=sid))
    exceptions = finalize(found)

    matched_pos = {m.po_number for m in matches if m.po_number}
    summary = {
        "purchase_orders": len(pos),
        "shipments": len(shipments),
        "matched": sum(1 for m in matches if m.po_number),
        "unmatched_pos": sum(1 for po in pos if po["po_number"] not in matched_pos),
        "unmatched_shipments": sum(1 for m in matches if m.po_number is None),
        "exceptions": len(exceptions),
    }
    return PipelineResult(matches, statuses, recon_lines, positions, exceptions, dup_ships, dup_receipts, summary)
