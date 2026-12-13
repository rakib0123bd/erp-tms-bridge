"""Runtime configuration: tolerances, time windows and resource locations."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class BridgeConfig:
    """Tolerances used by matching, reconciliation and inventory synchronization."""

    as_of: date                      # "today" for grace-period logic (explicit => reproducible)
    qty_tolerance_pct: float = 0.02  # relative quantity tolerance
    qty_tolerance_abs: float = 1.0   # absolute quantity tolerance (units)
    date_window_days: int = 14       # slack around the order..promised window for fuzzy matching
    receipt_grace_days: int = 7      # days after delivery before a missing receipt is an exception
    overdue_po_grace_days: int = 14  # days past promised date before an unshipped PO is an exception
    drift_tolerance: float = 0.5     # units of ERP-vs-expected inventory difference tolerated
    fuzzy_min_score: float = 0.75    # minimum score to accept a fuzzy match when no reference is given
    typo_min_score: float = 0.85     # stricter minimum when a reference is present but does not resolve
    fuzzy_min_margin: float = 0.05   # minimum lead over the runner-up candidate

    def within_tolerance(self, actual: float, expected: float) -> bool:
        return abs(actual - expected) <= max(self.qty_tolerance_pct * abs(expected), self.qty_tolerance_abs)


def parse_date(value: str | date) -> date:
    return value if isinstance(value, date) else date.fromisoformat(value)


def parse_datetime(value: str | datetime) -> datetime:
    """Parse an ISO 8601 timestamp to a naive UTC datetime."""
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def format_datetime(value: datetime) -> str:
    return value.replace(microsecond=0).isoformat() + "Z"


def resource_dir(name: str) -> Path:
    """Locate a repo resource directory (``schemas``, ``mappings``, ``data/sample`` ...).

    Order: ``ERPTMS_BRIDGE_HOME`` env var, the source checkout, then (for ``schemas`` and
    ``mappings`` only) the copies packaged into an installed wheel.
    """
    here = Path(__file__).resolve()
    candidates = [here.parents[2] / name, here.parent / f"_{name}"]  # source checkout, then installed wheel
    if os.environ.get("ERPTMS_BRIDGE_HOME"):
        candidates.insert(0, Path(os.environ["ERPTMS_BRIDGE_HOME"]) / name)
    for path in candidates:
        if path.is_dir():
            return path
    raise FileNotFoundError(f"resource directory '{name}' not found; set ERPTMS_BRIDGE_HOME to a source checkout")
