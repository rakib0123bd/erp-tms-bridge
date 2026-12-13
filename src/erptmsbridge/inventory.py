"""Inventory synchronization: expected balances from receipts, idempotent ledger sync, drift detection.

expected balance = opening snapshot + goods receipts applied by the bridge
drift            = balance the ERP reports now (current snapshot) - expected balance
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import BridgeConfig
from .db import InventoryLedgerRow
from .exceptions import BridgeException, severity_for_deviation

Record = dict[str, Any]


@dataclass
class Position:
    sku: str
    location_code: str
    opening: float
    receipts: float
    expected: float
    erp: float | None     # None when the ERP reported no current balance
    drift: float | None


def compute_positions(balances: list[Record], receipts: list[Record]) -> list[Position]:
    """Expected balance per (SKU, location). ``receipts`` must exclude business duplicates."""
    opening: dict[tuple[str, str], float] = defaultdict(float)
    current: dict[tuple[str, str], float] = {}
    inbound: dict[tuple[str, str], float] = defaultdict(float)
    for b in balances:
        key = (b["sku"], b["location_code"])
        if b["snapshot"] == "opening":
            opening[key] = float(b["quantity_on_hand"])
        else:
            current[key] = float(b["quantity_on_hand"])
    for r in receipts:
        inbound[(r["sku"], r["location_code"])] += float(r["quantity_received"])
    positions = []
    for key in sorted(set(opening) | set(current) | set(inbound)):
        expected = opening[key] + inbound[key]
        erp = current.get(key)
        positions.append(Position(key[0], key[1], opening[key], inbound[key], expected, erp,
                                  None if erp is None else erp - expected))
    return positions


def drift_exceptions(positions: list[Position], cfg: BridgeConfig) -> list[BridgeException]:
    found = []
    for p in positions:
        if p.drift is not None and abs(p.drift) > cfg.drift_tolerance:
            found.append(BridgeException(
                "inventory_drift", severity_for_deviation(p.drift / max(p.expected, 1.0)),
                f"{p.location_code}: ERP balance {p.erp:g} vs expected {p.expected:g} (drift {p.drift:+g})",
                entity_key=f"inventory:{p.sku}@{p.location_code}", sku=p.sku))
    return found


@dataclass
class SyncResult:
    inserted: int = 0
    adjusted: int = 0
    reversed: int = 0
    unchanged: int = 0
    deltas: dict[str, float] = field(default_factory=dict)  # "SKU@LOCATION" -> quantity delta of this run

    @property
    def changed(self) -> int:
        return self.inserted + self.adjusted + self.reversed


def apply_sync(session: Session, receipts: list[Record], now: datetime | None = None) -> SyncResult:
    """Bring the inventory ledger in line with ``receipts`` (non-duplicate goods receipts).

    Idempotent: each receipt is keyed by ``receipt_id``; re-running with the same input changes
    nothing. A receipt whose quantity changed is adjusted; one that disappeared (for example because
    it is now recognised as a duplicate) is reversed. ``deltas`` is the net change this run asks the
    ERP-side expected balance to reflect.
    """
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    result = SyncResult()
    deltas: dict[str, float] = defaultdict(float)
    existing = {row.receipt_id: row for row in session.scalars(select(InventoryLedgerRow))}
    for r in receipts:
        rid, qty, key = r["receipt_id"], float(r["quantity_received"]), f"{r['sku']}@{r['location_code']}"
        row = existing.pop(rid, None)
        if row is None:
            session.add(InventoryLedgerRow(receipt_id=rid, sku=r["sku"], location_code=r["location_code"],
                                           quantity=qty, applied_at=now))
            deltas[key] += qty
            result.inserted += 1
        elif (row.sku, row.location_code, row.quantity) != (r["sku"], r["location_code"], qty):
            deltas[f"{row.sku}@{row.location_code}"] -= row.quantity
            deltas[key] += qty
            row.sku, row.location_code, row.quantity, row.applied_at = r["sku"], r["location_code"], qty, now
            result.adjusted += 1
        else:
            result.unchanged += 1
    for row in existing.values():
        deltas[f"{row.sku}@{row.location_code}"] -= row.quantity
        session.delete(row)
        result.reversed += 1
    session.flush()
    result.deltas = {key: value for key, value in sorted(deltas.items()) if value}
    return result


def ledger_totals(session: Session) -> dict[str, float]:
    """Total quantity applied per "SKU@LOCATION" according to the persisted ledger."""
    totals: dict[str, float] = defaultdict(float)
    for row in session.scalars(select(InventoryLedgerRow)):
        totals[f"{row.sku}@{row.location_code}"] += row.quantity
    return dict(totals)
