"""Deterministic SYNTHETIC ERP + TMS data generator with injected defects and ground-truth labels.

Everything produced here is synthetic: no real company, shipment, vendor or carrier data.
Ground truth is computed from the generator's own knowledge of which shipment and receipt
belong to which purchase order - never by running the bridge's matching code.
"""
from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from .config import BridgeConfig, format_datetime
from .csvio import write_dataset as write_csv_dataset
from .dataset import Dataset
from .milestones import EVENT_ORDER

Record = dict[str, Any]
ORIGINS = ("CNSHA", "CNNGB", "VNSGN", "KRPUS", "DEHAM", "MXZLO")
DESTINATIONS = ("USLAX", "USLGB", "USNYC", "USSAV", "USHOU")
LOCATIONS = ("WH-01", "WH-02")
CONTAINER_PREFIXES = ("DEMU", "SYNU", "TSTU", "XMPU")  # invented owner prefixes; check digits are not valid


@dataclass(frozen=True)
class SynthConfig:
    seed: int = 42
    n_pos: int = 120
    as_of: date = date(2026, 11, 30)
    n_skus: int = 60
    split_rate: float = 0.10        # share of POs shipped in two shipments
    ref_format_rate: float = 0.20   # PO reference re-formatted on the TMS side
    ref_null_rate: float = 0.05     # PO reference missing on the TMS side
    ref_typo_rate: float = 0.03     # PO reference with one wrong digit
    link_rate: float = 0.70         # share of shipments whose receipts carry the shipment ID
    defect_rate: float = 0.025      # POs (as a share of n_pos) hit by EACH defect class
    grace_days: int = 7             # must match BridgeConfig.receipt_grace_days for unambiguous labels


@dataclass
class SynthResult:
    dataset: Dataset
    truth: dict[str, Any]
    manifest: dict[str, Any]


def _noisy_reference(rng: random.Random, number: str, cfg: SynthConfig) -> tuple[str | None, str]:
    digits = number.split("-")[1]
    roll = rng.random()
    if roll < cfg.ref_null_rate:
        return None, "null"
    if roll < cfg.ref_null_rate + cfg.ref_typo_rate:
        pos = rng.randrange(len(digits))
        wrong = rng.choice([d for d in "0123456789" if d != digits[pos]])
        return f"PO-{digits[:pos]}{wrong}{digits[pos + 1:]}", "typo"
    if roll < cfg.ref_null_rate + cfg.ref_typo_rate + cfg.ref_format_rate:
        variants = (f"PO{digits}", f"po-{digits}", f"PO {digits}", f"PO#{digits}", digits, f"PO-0{digits}", f"P.O. {digits}")
        return rng.choice(variants), "format"
    return number, "clean"


def generate(cfg: SynthConfig = SynthConfig()) -> SynthResult:
    rng = random.Random(cfg.seed)
    tol = BridgeConfig(as_of=cfg.as_of, receipt_grace_days=cfg.grace_days)
    as_of_end = datetime.combine(cfg.as_of, time(23, 59))
    skus = [f"SKU-{i:04d}" for i in range(1, cfg.n_skus + 1)]
    vendors = [{"vendor_id": f"V-{1000 + i}", "name": f"Synthetic Vendor {i:02d}", "country": rng.choice(["CN", "VN", "KR", "DE", "MX"]),
                "blocked": False} for i in range(1, 21)]
    pos: dict[str, Record] = {}
    ships: dict[str, Record] = {}          # shipment_id -> canonical record
    ship_po: dict[str, str] = {}           # true owner PO of every shipment
    delivered: dict[str, datetime] = {}    # true delivery time (may be after as_of)
    events: list[Record] = []
    receipts: dict[str, Record] = {}
    receipt_ship: dict[str, str] = {}      # true shipment of every receipt (hidden from the bridge)
    location_of: dict[str, str] = {}
    counters = {"ship": 0, "event": 0, "receipt": 0}

    def next_id(kind: str, prefix: str, width: int) -> str:
        counters[kind] += 1
        return f"{prefix}-{counters[kind]:0{width}d}"

    for i in range(cfg.n_pos):
        number = f"PO-{10001 + i}"
        order_date = cfg.as_of - timedelta(days=rng.randint(3, 150))
        promised = order_date + timedelta(days=rng.randint(30, 60))
        lines = [{"line_number": n, "sku": sku, "quantity_ordered": rng.randint(50, 600), "unit_of_measure": "EA",
                  "promised_date": promised.isoformat()}
                 for n, sku in enumerate(sorted(rng.sample(skus, rng.randint(1, 3))), start=1)]
        pos[number] = {"po_number": number, "vendor_id": rng.choice(vendors)["vendor_id"], "order_date": order_date.isoformat(),
                       "status": "open", "currency": "USD", "lines": lines}
        location_of[number] = rng.choice(LOCATIONS)
        first_ship = order_date + timedelta(days=rng.randint(3, 12))
        second_ship = first_ship + timedelta(days=rng.randint(3, 7))
        if first_ship > cfg.as_of:
            continue  # open PO, not shipped yet (not a defect)
        split = rng.random() < cfg.split_rate and second_ship <= cfg.as_of
        for part, ship_date in enumerate([first_ship, second_ship] if split else [first_ship]):
            sid = next_id("ship", "SHP", 6)
            qty = {l["sku"]: (l["quantity_ordered"] if not split else
                              round(l["quantity_ordered"] * 0.6) if part == 0 else
                              l["quantity_ordered"] - round(l["quantity_ordered"] * 0.6)) for l in lines}
            eta = ship_date + timedelta(days=rng.randint(18, 40))
            arrival = datetime.combine(eta + timedelta(days=rng.randint(-2, 7)), time(rng.randint(6, 18)))
            origin, destination = rng.choice(ORIGINS), rng.choice(DESTINATIONS)
            ships[sid] = {"shipment_id": sid, "po_reference": number, "carrier": f"SYNTH-CARRIER-{rng.randint(1, 6):02d}",
                          "container_number": f"{rng.choice(CONTAINER_PREFIXES)}{rng.randint(0, 9999999):07d}",
                          "origin_port": origin, "destination_port": destination, "mode": "ocean",
                          "ship_date": ship_date.isoformat(), "planned_eta": eta.isoformat(),
                          "lines": [{"sku": sku, "quantity_shipped": q} for sku, q in qty.items()]}
            ship_po[sid], delivered[sid] = number, arrival
            moments = [datetime.combine(ship_date - timedelta(days=rng.randint(1, 3)), time(9)),
                       datetime.combine(ship_date, time(10)), arrival - timedelta(days=4), arrival - timedelta(days=3),
                       arrival - timedelta(days=1), arrival]
            for code, moment in zip(EVENT_ORDER, moments):
                if moment <= as_of_end:
                    in_transit_estimate = code in ("DEPARTED_ORIGIN", "VESSEL_ARRIVED")
                    events.append({"event_id": next_id("event", "EVT", 7), "shipment_id": sid, "event_code": code,
                                   "event_time": format_datetime(moment),
                                   "location": origin if code in ("BOOKED", "DEPARTED_ORIGIN") else destination,
                                   "source": "synthetic-carrier-feed",
                                   "estimated_delivery": format_datetime(arrival) if in_transit_estimate else None})
            receipt_date = arrival.date() + timedelta(days=rng.randint(0, 3))
            linked = rng.random() < cfg.link_rate
            if receipt_date <= cfg.as_of:
                for sku, q in qty.items():
                    rid = next_id("receipt", "GR", 6)
                    receipts[rid] = {"receipt_id": rid, "po_number": number, "shipment_id": sid if linked else None,
                                     "sku": sku, "quantity_received": q, "receipt_date": receipt_date.isoformat(),
                                     "location_code": location_of[number]}
                    receipt_ship[rid] = sid

    # ---- reference noise (formatting, missing, typo) on the TMS side -------------------------
    noise: dict[str, str] = {}
    for sid, s in ships.items():
        s["po_reference"], noise[sid] = _noisy_reference(rng, ship_po[sid], cfg)

    # ---- defect injection: each class hits distinct purchase orders ---------------------------
    labels: list[tuple[str, str]] = []
    used: set[str] = set()
    per_class = max(2, round(cfg.defect_rate * cfg.n_pos))

    def ships_of(number: str) -> list[str]:
        return [sid for sid, owner in ship_po.items() if owner == number and sid in ships]

    def receipts_of(sid: str) -> list[str]:
        return [rid for rid, owner in receipt_ship.items() if owner == sid and rid in receipts]

    def has_receipts(number: str) -> bool:
        return any(receipts_of(sid) for sid in ships_of(number))

    def single(number: str) -> bool:
        return len(ships_of(number)) == 1

    def pick(condition: Any) -> list[str]:
        candidates = [n for n in pos if n not in used and condition(n)]
        chosen = rng.sample(candidates, min(per_class, len(candidates)))
        used.update(chosen)
        return chosen

    for number in pick(lambda n: ships_of(n) and not has_receipts(n) and all(delivered[s] > as_of_end for s in ships_of(n))):
        labels += [("missing_in_erp", f"shipment:{sid}") for sid in ships_of(number)]
        for sid in ships_of(number):
            ship_po[sid] = ""                       # truth: no purchase order exists in the ERP
        del pos[number]
    for number in pick(lambda n: single(n) and has_receipts(n)):  # shipment never created in the TMS
        sid = ships_of(number)[0]
        for rid in receipts_of(sid):
            receipts[rid]["shipment_id"] = None
        events[:] = [e for e in events if e["shipment_id"] != sid]
        del ships[sid], noise[sid]
        labels.append(("missing_in_tms", f"po:{number}"))
    for number in pick(lambda n: bool(ships_of(n))):          # shipment keyed twice under a new ID
        original = ships_of(number)[0]
        dup = next_id("ship", "SHP", 6)
        ships[dup] = {**ships[original], "shipment_id": dup, "lines": [dict(l) for l in ships[original]["lines"]]}
        ship_po[dup], noise[dup] = number, noise[original]
        labels.append(("duplicate", f"shipment:{dup}"))
    duplicate_ships = {key.split(":")[1] for kind, key in labels if kind == "duplicate"}
    duplicate_receipt_ids: set[str] = set()
    for number in pick(has_receipts):                          # receipt transmitted twice under a new ID
        original = receipts_of(next(s for s in ships_of(number) if receipts_of(s)))[0]
        dup = next_id("receipt", "GR", 6)
        receipts[dup] = {**receipts[original], "receipt_id": dup}
        duplicate_receipt_ids.add(dup)
        labels.append(("duplicate", f"receipt:{dup}"))
    for number in pick(single):                                # shipped quantity differs from ordered
        sid = ships_of(number)[0]
        line = rng.choice(ships[sid]["lines"])
        line["quantity_shipped"] = max(1, round(line["quantity_shipped"] * (1 + rng.choice([-1, 1]) * rng.uniform(0.10, 0.40))))
        for rid in receipts_of(sid):
            if receipts[rid]["sku"] == line["sku"]:
                receipts[rid]["quantity_received"] = line["quantity_shipped"]  # what shipped is what arrived
        labels.append(("quantity_mismatch", f"po_line:{number}/{line['sku']}"))
    for number in pick(lambda n: single(n) and has_receipts(n)):  # received quantity differs from shipped
        r = receipts[rng.choice(receipts_of(ships_of(number)[0]))]
        r["quantity_received"] = max(1, round(r["quantity_received"] * (1 + rng.choice([-1, 1]) * rng.uniform(0.10, 0.40))))
        labels.append(("quantity_mismatch", f"po_line:{number}/{r['sku']}"))
    for number in pick(single):                                # ship date keyed before the PO order date
        sid = ships_of(number)[0]
        ships[sid]["ship_date"] = (date.fromisoformat(pos[number]["order_date"]) - timedelta(days=rng.randint(2, 10))).isoformat()
        labels.append(("date_mismatch", f"shipment:{sid}"))
    for number in pick(lambda n: single(n) and has_receipts(n)):  # receipt dated before the ship date
        sid = ships_of(number)[0]
        r = receipts[rng.choice(receipts_of(sid))]
        r["receipt_date"] = (date.fromisoformat(ships[sid]["ship_date"]) - timedelta(days=rng.randint(1, 5))).isoformat()
        labels.append(("date_mismatch", f"receipt:{r['receipt_id']}"))
    unreceipted: set[str] = set()
    overdue = cfg.as_of - timedelta(days=cfg.grace_days + 3)
    for number in pick(lambda n: single(n) and has_receipts(n) and delivered[ships_of(n)[0]].date() <= overdue):
        sid = ships_of(number)[0]                              # delivered long ago, receipt never posted
        for rid in receipts_of(sid):
            del receipts[rid]
        unreceipted.add(sid)
        labels.append(("unreceipted_delivery", f"shipment:{sid}"))
    for number in pick(lambda n: single(n) and delivered[ships_of(n)[0]] - timedelta(days=3) <= as_of_end):
        sid = ships_of(number)[0]                              # two milestone timestamps swapped
        a, b = (next(e for e in events if e["shipment_id"] == sid and e["event_code"] == code)
                for code in ("VESSEL_ARRIVED", "DISCHARGED"))
        a["event_time"], b["event_time"] = b["event_time"], a["event_time"]
        labels.append(("date_mismatch", f"shipment:{sid}"))
    for number in pick(single):                                # in-tolerance deviation: must NOT be flagged
        sid = ships_of(number)[0]
        line = rng.choice(ships[sid]["lines"])
        line["quantity_shipped"] += rng.choice([-1, 1]) * max(1, int(line["quantity_shipped"] * 0.01))
        for rid in receipts_of(sid):
            if receipts[rid]["sku"] == line["sku"]:
                receipts[rid]["quantity_received"] = line["quantity_shipped"]
    for n in range(2):                                         # carrier events for a shipment unknown to the TMS
        ghost = f"SHP-9{n + 1:05d}"
        events.append({"event_id": next_id("event", "EVT", 7), "shipment_id": ghost, "event_code": "DEPARTED_ORIGIN",
                       "event_time": format_datetime(as_of_end - timedelta(days=9 + n)), "location": rng.choice(ORIGINS),
                       "source": "synthetic-carrier-feed", "estimated_delivery": None})
        labels.append(("missing_in_tms", f"shipment:{ghost}"))

    # ---- inventory: ERP balance = opening + every posted receipt (transmission duplicates excluded)
    opening = {(sku, loc): rng.randint(0, 2000) for sku in skus for loc in LOCATIONS}
    current = dict(opening)
    for rid, r in receipts.items():
        if rid not in duplicate_receipt_ids:
            current[(r["sku"], r["location_code"])] += r["quantity_received"]
    for key in rng.sample(sorted(current), per_class):         # ERP balance drifted from receipts
        current[key] += rng.choice([-1, 1]) * rng.randint(5, 50)
        labels.append(("inventory_drift", f"inventory:{key[0]}@{key[1]}"))
    opening_date = (cfg.as_of - timedelta(days=151)).isoformat()
    balances = [{"sku": sku, "location_code": loc, "quantity_on_hand": qty, "as_of": opening_date, "snapshot": "opening"}
                for (sku, loc), qty in opening.items()]
    balances += [{"sku": sku, "location_code": loc, "quantity_on_hand": qty, "as_of": cfg.as_of.isoformat(), "snapshot": "current"}
                 for (sku, loc), qty in current.items()]

    # ---- milestone feed noise: exact re-sends, re-keyed repeats, late arrivals ------------------
    furthest = {sid: -1 for sid in ships}
    for e in events:
        if e["shipment_id"] in furthest:
            furthest[e["shipment_id"]] = max(furthest[e["shipment_id"]], EVENT_ORDER.index(e["event_code"]))
    truth_status = {sid: EVENT_ORDER[rank] if rank >= 0 else "NO_EVENTS" for sid, rank in furthest.items()}
    feed = [(datetime.fromisoformat(e["event_time"][:-1]) + timedelta(hours=rng.randint(1, 96) if rng.random() < 0.15 else 0), e)
            for e in events]
    for moment, e in list(feed):
        roll = rng.random()
        if roll < 0.05:
            feed.append((moment + timedelta(hours=rng.randint(1, 48)), dict(e)))
        elif roll < 0.08:
            feed.append((moment + timedelta(hours=rng.randint(1, 48)), {**e, "event_id": next_id("event", "EVT", 7)}))
    feed.sort(key=lambda item: (item[0], item[1]["event_id"]))

    # ---- ground truth for line-level reconciliation --------------------------------------------
    def status(actual: float, expected: float) -> str:
        return "ok" if tol.within_tolerance(actual, expected) else "over" if actual > expected else "short"

    line_truth = []
    for number, po in pos.items():
        own = [sid for sid in ships_of(number) if sid not in duplicate_ships]
        for line in po["lines"]:
            sku, ordered = line["sku"], line["quantity_ordered"]
            shipped_by = {sid: sum(l["quantity_shipped"] for l in ships[sid]["lines"] if l["sku"] == sku) for sid in own}
            got = sum(r["quantity_received"] for rid, r in receipts.items()
                      if r["po_number"] == number and r["sku"] == sku and rid not in duplicate_receipt_ids)
            expected = sum(q for sid, q in shipped_by.items() if receipts_of(sid))
            if not own:
                receipt_status = "received_without_shipment" if got > 0 else "pending"
            elif expected == 0:
                receipt_status = "unreceipted" if any(sid in unreceipted for sid in own) else "pending"
            else:
                receipt_status = status(got, expected)
            line_truth.append({"po_number": number, "sku": sku,
                               "ship_status": status(sum(shipped_by.values()), ordered) if own else "not_shipped",
                               "receipt_status": receipt_status})

    dataset = Dataset(purchase_orders=list(pos.values()), shipments=list(ships.values()),
                      goods_receipts=list(receipts.values()), inventory_balances=balances,
                      carrier_milestones=[e for _, e in feed], vendors=vendors)
    truth = {
        "data_label": "synthetic",
        "matches": {sid: ship_po[sid] or None for sid in ships},
        "reference_noise": noise,
        "exceptions": [{"type": kind, "entity_key": key} for kind, key in sorted(set(labels))],
        "line_status": line_truth,
        "shipment_status": truth_status,
    }
    manifest = {"data_label": "synthetic", "generator": "erptmsbridge.synth", "config": {**asdict(cfg), "as_of": cfg.as_of.isoformat()},
                "as_of": cfg.as_of.isoformat(), "record_counts": dataset.counts(),
                "injected_defects": {kind: sum(1 for k, _ in set(labels) if k == kind) for kind in sorted({k for k, _ in labels})}}
    return SynthResult(dataset, truth, manifest)


def write_dataset(result: SynthResult, directory: str | Path) -> None:
    """Write the CSV files plus ``ground_truth.json`` and ``manifest.json``."""
    write_csv_dataset(result.dataset, directory)
    for name, content in (("ground_truth.json", result.truth), ("manifest.json", result.manifest)):
        (Path(directory) / name).write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")
