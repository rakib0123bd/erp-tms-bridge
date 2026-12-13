"""Purchase-order <-> shipment matching.

Strategy, in order of decreasing confidence:
1. ``exact``      - shipment.po_reference equals a PO number (confidence 1.00)
2. ``normalized`` - equal after stripping case, punctuation, a "PO" prefix and leading zeros (0.90)
3. ``fuzzy``      - item + quantity + date-window scoring (confidence = score, capped at 0.89)

A reference that resolves to a PO whose items disagree with the shipment is not trusted; it
falls through to the fuzzy stage. When a reference is present, fuzzy candidates are limited to
POs whose number is within one edit of it (typo recovery) and must clear a stricter score, so a
well-formed reference to a PO that does not exist is reported as unmatched rather than
re-pointed to a look-alike order.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from .config import BridgeConfig, parse_date

Record = dict[str, Any]


@dataclass(frozen=True)
class Match:
    shipment_id: str
    po_number: str | None
    method: str          # exact | normalized | fuzzy | unmatched
    confidence: float
    reason: str


def normalize_po_number(value: str | None) -> str | None:
    """``'po 010001'``, ``'PO#10001'`` and ``'Po-10001'`` all normalize to ``'10001'``."""
    if not value:
        return None
    token = re.sub(r"[^A-Z0-9]", "", value.upper())
    token = re.sub(r"^PO", "", token).lstrip("0")
    return token or None


def within_one_edit(a: str, b: str) -> bool:
    """True if ``a`` and ``b`` differ by at most one substitution, insertion or deletion."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = next((k for k in range(len(a)) if a[k] != b[k]), len(a))
    return a[i + 1:] == b[i + 1:] if len(a) == len(b) else a[i:] == b[i + 1:]


def _line_qty(record: Record, field: str) -> dict[str, float]:
    """Quantity per SKU, summing lines that repeat a SKU."""
    qty: dict[str, float] = defaultdict(float)
    for line in record["lines"]:
        qty[line["sku"]] += float(line[field])
    return dict(qty)


def po_qty(po: Record) -> dict[str, float]:
    return _line_qty(po, "quantity_ordered")


def shipment_qty(shipment: Record) -> dict[str, float]:
    return _line_qty(shipment, "quantity_shipped")


def _date_score(shipment: Record, po: Record, window: int) -> float:
    ship = parse_date(shipment["ship_date"])
    start = parse_date(po["order_date"])
    promised = [parse_date(l["promised_date"]) for l in po["lines"] if l.get("promised_date")]
    end = max(promised) if promised else start
    outside = max((start - ship).days, (ship - end).days - window, 0)
    return max(0.0, 1.0 - outside / max(window, 1))


def _fuzzy_candidates(shipment: Record, pos: list[Record], open_qty: dict[tuple[str, str], float],
                      cfg: BridgeConfig) -> list[tuple[float, str]]:
    shipped = shipment_qty(shipment)
    ref = normalize_po_number(shipment.get("po_reference"))
    scored = []
    for po in pos:
        ordered = po_qty(po)
        if not shipped.keys() <= ordered.keys():
            continue
        if ref and not within_one_edit(ref, normalize_po_number(po["po_number"]) or ""):
            continue
        sku_score = len(shipped) / len(ordered)
        qty_score = sum(
            max(0.0, 1.0 - abs(q - open_qty[(po["po_number"], sku)]) / ordered[sku]) for sku, q in shipped.items()
        ) / len(shipped)
        score = 0.3 * sku_score + 0.5 * qty_score + 0.2 * _date_score(shipment, po, cfg.date_window_days)
        scored.append((round(score, 4), po["po_number"]))
    return sorted(scored, key=lambda item: (-item[0], item[1]))


def match_shipments(pos: list[Record], shipments: list[Record], cfg: BridgeConfig,
                    duplicate_of: dict[str, str] | None = None) -> list[Match]:
    """Match every shipment to at most one purchase order.

    ``duplicate_of`` maps duplicate shipment IDs to the record they repeat; duplicates inherit
    the original's match and do not consume open order quantity.
    """
    duplicate_of = duplicate_of or {}
    by_number = {po["po_number"]: po for po in pos}
    by_norm: dict[str, list[Record]] = defaultdict(list)
    for po in pos:
        by_norm[normalize_po_number(po["po_number"]) or ""].append(po)
    open_qty = {(po["po_number"], sku): qty for po in pos for sku, qty in po_qty(po).items()}
    results: dict[str, Match] = {}
    pending: list[tuple[Record, str]] = []

    def accept(shipment: Record, po: Record, method: str, confidence: float, reason: str) -> None:
        results[shipment["shipment_id"]] = Match(shipment["shipment_id"], po["po_number"], method, confidence, reason)
        for sku, qty in shipment_qty(shipment).items():
            if (po["po_number"], sku) in open_qty:
                open_qty[(po["po_number"], sku)] -= qty

    originals = sorted((s for s in shipments if s["shipment_id"] not in duplicate_of), key=lambda s: s["shipment_id"])
    for shipment in originals:
        ref = shipment.get("po_reference")
        if not ref or not ref.strip():
            pending.append((shipment, "no PO reference on shipment"))
            continue
        po, method, confidence = by_number.get(ref), "exact", 1.0
        if po is None:
            candidates = by_norm.get(normalize_po_number(ref) or "", [])
            po, method, confidence = (candidates[0] if len(candidates) == 1 else None), "normalized", 0.9
        if po is None:
            pending.append((shipment, f"reference '{ref}' not found in ERP"))
        elif not shipment_qty(shipment).keys() <= po_qty(po).keys():
            pending.append((shipment, f"reference '{ref}' resolves to {po['po_number']} but line items disagree"))
        else:
            reason = "PO reference equals PO number" if method == "exact" else f"reference '{ref}' normalized to {po['po_number']}"
            accept(shipment, po, method, confidence, reason)

    for shipment, why in pending:
        scored = _fuzzy_candidates(shipment, pos, open_qty, cfg)
        sid = shipment["shipment_id"]
        has_reference = bool(normalize_po_number(shipment.get("po_reference")))
        if not scored or scored[0][0] < (cfg.typo_min_score if has_reference else cfg.fuzzy_min_score):
            results[sid] = Match(sid, None, "unmatched", 0.0, f"{why}; no purchase order fits item/quantity/date")
        elif len(scored) > 1 and scored[0][0] - scored[1][0] < cfg.fuzzy_min_margin:
            names = ", ".join(number for _, number in scored[:3])
            results[sid] = Match(sid, None, "unmatched", 0.0, f"{why}; ambiguous candidates: {names}")
        else:
            score, number = scored[0]
            accept(shipment, by_number[number], "fuzzy", min(0.89, round(score, 2)),
                   f"{why}; matched on item + quantity + date window (score {score:.2f})")

    for dup_id, original_id in duplicate_of.items():
        base = results.get(original_id)
        if base is not None:
            results[dup_id] = Match(dup_id, base.po_number, base.method, base.confidence,
                                    f"duplicate of {original_id}: {base.reason}")
    return [results[s["shipment_id"]] for s in shipments if s["shipment_id"] in results]
