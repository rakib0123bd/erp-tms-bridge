"""In-memory container for one set of canonical records."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

Record = dict[str, Any]

# canonical kind -> Dataset attribute
FIELD_BY_KIND = {
    "purchase_order": "purchase_orders",
    "shipment": "shipments",
    "goods_receipt": "goods_receipts",
    "inventory_balance": "inventory_balances",
    "carrier_milestone": "carrier_milestones",
    "vendor": "vendors",
}


@dataclass
class Dataset:
    purchase_orders: list[Record] = field(default_factory=list)
    shipments: list[Record] = field(default_factory=list)
    goods_receipts: list[Record] = field(default_factory=list)
    inventory_balances: list[Record] = field(default_factory=list)
    carrier_milestones: list[Record] = field(default_factory=list)  # in arrival order
    vendors: list[Record] = field(default_factory=list)

    def records(self, kind: str) -> list[Record]:
        return getattr(self, FIELD_BY_KIND[kind])

    def counts(self) -> dict[str, int]:
        return {kind: len(self.records(kind)) for kind in FIELD_BY_KIND}
