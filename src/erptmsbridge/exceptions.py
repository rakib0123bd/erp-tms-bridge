"""Typed integration exceptions (data findings, not Python errors) with severity."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

EXCEPTION_TYPES = (
    "missing_in_erp", "missing_in_tms", "duplicate", "quantity_mismatch",
    "date_mismatch", "unreceipted_delivery", "inventory_drift",
)
SEVERITIES = ("low", "medium", "high")


@dataclass
class BridgeException:
    """One finding. ``entity_key`` identifies the offending record (e.g. ``shipment:SHP-000012``)
    and is used internally for de-duplication and for scoring against ground truth."""

    type: str
    severity: str
    detail: str
    entity_key: str
    po_number: str | None = None
    shipment_id: str | None = None
    sku: str | None = None
    exception_id: str = ""

    def __post_init__(self) -> None:
        if self.type not in EXCEPTION_TYPES:
            raise ValueError(f"unknown exception type: {self.type}")
        if self.severity not in SEVERITIES:
            raise ValueError(f"unknown severity: {self.severity}")

    def to_contract(self) -> dict[str, Any]:
        """Shape required by the ``erptmsbridge.reconciliation/v1`` export contract."""
        return {"exception_id": self.exception_id, "type": self.type, "severity": self.severity,
                "po_number": self.po_number, "shipment_id": self.shipment_id, "sku": self.sku,
                "detail": self.detail}


def severity_for_deviation(fraction: float) -> str:
    """Map a relative deviation (0.12 == 12 %) to a severity."""
    fraction = abs(fraction)
    return "high" if fraction >= 0.25 else "medium" if fraction >= 0.10 else "low"


def finalize(exceptions: list[BridgeException]) -> list[BridgeException]:
    """Drop exact repeats, sort deterministically and assign sequential ``EXC-000001`` IDs."""
    unique = {(e.type, e.entity_key, e.detail): e for e in exceptions}
    ordered = [unique[key] for key in sorted(unique)]
    for number, exc in enumerate(ordered, start=1):
        exc.exception_id = f"EXC-{number:06d}"
    return ordered
