"""SQLAlchemy persistence. The same models run on PostgreSQL (production target) and SQLite (tests).

NOTE: only the SQLite path has been exercised in the development environment; PostgreSQL is
covered by the CI service-container job (see docs/limitations.md).
"""
from __future__ import annotations

import os
from datetime import date, datetime
from typing import Any

from sqlalchemy import Date, DateTime, Engine, ForeignKey, String, create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship
from sqlalchemy.pool import StaticPool

from .config import format_datetime, parse_date, parse_datetime
from .dataset import FIELD_BY_KIND, Dataset
from .schemas import load_schema

Record = dict[str, Any]
DEFAULT_URL = "sqlite:///erptms_bridge.db"


class Base(DeclarativeBase):
    pass


class PurchaseOrderLineRow(Base):
    __tablename__ = "purchase_order_lines"
    po_number: Mapped[str] = mapped_column(ForeignKey("purchase_orders.po_number", ondelete="CASCADE"), primary_key=True)
    line_number: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(64), index=True)
    quantity_ordered: Mapped[float]
    unit_of_measure: Mapped[str | None] = mapped_column(String(16))
    promised_date: Mapped[date | None] = mapped_column(Date)


class PurchaseOrderRow(Base):
    __tablename__ = "purchase_orders"
    po_number: Mapped[str] = mapped_column(String(64), primary_key=True)
    vendor_id: Mapped[str] = mapped_column(String(64))
    order_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str | None] = mapped_column(String(16))
    currency: Mapped[str | None] = mapped_column(String(3))
    lines: Mapped[list[PurchaseOrderLineRow]] = relationship(
        cascade="all, delete-orphan", order_by=PurchaseOrderLineRow.line_number, lazy="selectin")


class ShipmentLineRow(Base):
    __tablename__ = "shipment_lines"
    shipment_id: Mapped[str] = mapped_column(ForeignKey("shipments.shipment_id", ondelete="CASCADE"), primary_key=True)
    sku: Mapped[str] = mapped_column(String(64), primary_key=True)
    quantity_shipped: Mapped[float]


class ShipmentRow(Base):
    __tablename__ = "shipments"
    shipment_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    po_reference: Mapped[str | None] = mapped_column(String(64), index=True)
    carrier: Mapped[str | None] = mapped_column(String(64))
    container_number: Mapped[str | None] = mapped_column(String(11))
    origin_port: Mapped[str | None] = mapped_column(String(5))
    destination_port: Mapped[str | None] = mapped_column(String(5))
    mode: Mapped[str | None] = mapped_column(String(16))
    ship_date: Mapped[date] = mapped_column(Date)
    planned_eta: Mapped[date | None] = mapped_column(Date)
    lines: Mapped[list[ShipmentLineRow]] = relationship(
        cascade="all, delete-orphan", order_by=ShipmentLineRow.sku, lazy="selectin")


class GoodsReceiptRow(Base):
    __tablename__ = "goods_receipts"
    receipt_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    po_number: Mapped[str] = mapped_column(String(64), index=True)
    shipment_id: Mapped[str | None] = mapped_column(String(64))
    sku: Mapped[str] = mapped_column(String(64))
    quantity_received: Mapped[float]
    receipt_date: Mapped[date] = mapped_column(Date)
    location_code: Mapped[str] = mapped_column(String(32))


class InventoryBalanceRow(Base):
    __tablename__ = "inventory_balances"
    sku: Mapped[str] = mapped_column(String(64), primary_key=True)
    location_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    snapshot: Mapped[str] = mapped_column(String(8), primary_key=True)
    quantity_on_hand: Mapped[float]
    as_of: Mapped[date] = mapped_column(Date)


class MilestoneRow(Base):
    __tablename__ = "carrier_milestones"
    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    shipment_id: Mapped[str] = mapped_column(String(64), index=True)
    event_code: Mapped[str] = mapped_column(String(24))
    event_time: Mapped[datetime] = mapped_column(DateTime)
    location: Mapped[str | None] = mapped_column(String(5))
    source: Mapped[str | None] = mapped_column(String(64))
    estimated_delivery: Mapped[datetime | None] = mapped_column(DateTime)
    arrival_seq: Mapped[int | None] = mapped_column(index=True)  # ingestion order, not part of the canonical record


class VendorRow(Base):
    __tablename__ = "vendors"
    vendor_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    country: Mapped[str | None] = mapped_column(String(64))
    blocked: Mapped[bool | None]


class InventoryLedgerRow(Base):
    """One row per goods receipt applied to expected inventory (makes sync idempotent)."""
    __tablename__ = "inventory_ledger"
    receipt_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sku: Mapped[str] = mapped_column(String(64))
    location_code: Mapped[str] = mapped_column(String(32))
    quantity: Mapped[float]
    applied_at: Mapped[datetime] = mapped_column(DateTime)


# canonical kind -> (row model, child-line model or None)
MODELS: dict[str, tuple[type[Base], type[Base] | None]] = {
    "purchase_order": (PurchaseOrderRow, PurchaseOrderLineRow),
    "shipment": (ShipmentRow, ShipmentLineRow),
    "goods_receipt": (GoodsReceiptRow, None),
    "inventory_balance": (InventoryBalanceRow, None),
    "carrier_milestone": (MilestoneRow, None),
    "vendor": (VendorRow, None),
}
_INTERNAL = {"arrival_seq"}


def make_engine(url: str | None = None) -> Engine:
    """Create an engine from ``url`` / ``DATABASE_URL`` (default: a local SQLite file) and create tables."""
    url = url or os.environ.get("DATABASE_URL") or DEFAULT_URL
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix):]
    kwargs: dict[str, Any] = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool
    engine = create_engine(url, **kwargs)
    Base.metadata.create_all(engine)
    return engine


def _columns(model: type[Base], record: Record) -> dict[str, Any]:
    """Convert canonical JSON values to column values (ISO strings -> date / datetime)."""
    values: dict[str, Any] = {}
    for column in model.__table__.columns:
        value = record.get(column.name)
        if value is not None and isinstance(column.type, DateTime):
            value = parse_datetime(value)
        elif value is not None and isinstance(column.type, Date):
            value = parse_date(value)
        values[column.name] = value
    return values


def _to_row(kind: str, record: Record) -> Base:
    model, child = MODELS[kind]
    row = model(**{k: v for k, v in _columns(model, record).items() if k not in _INTERNAL})
    if child is not None:
        parent_key = model.__table__.primary_key.columns.keys()[0]
        row.lines = [child(**_columns(child, {**line, parent_key: record[parent_key]})) for line in record["lines"]]
    return row


def _plain(row: Base, properties: dict[str, Any]) -> Record:
    record: Record = {}
    for name, spec in properties.items():
        if name == "lines":
            continue
        value = getattr(row, name)
        if isinstance(value, datetime):
            value = format_datetime(value)
        elif isinstance(value, date):
            value = value.isoformat()
        nullable = "null" in spec.get("type", []) if isinstance(spec.get("type"), list) else False
        if value is not None or nullable:
            record[name] = value
    return record


def to_record(kind: str, row: Base) -> Record:
    """Convert a row back to its canonical (schema-valid) record."""
    properties = load_schema(kind)["properties"]
    record = _plain(row, properties)
    if "lines" in properties:
        line_properties = properties["lines"]["items"]["properties"]
        lines = [_plain(line, line_properties) for line in row.lines]  # type: ignore[attr-defined]
        record["lines"] = sorted(lines, key=lambda line: (line.get("line_number", 0), line["sku"]))
    return record


def normalize(kind: str, record: Record) -> Record:
    """The record exactly as it would be read back after storage (used for change detection)."""
    return to_record(kind, _to_row(kind, record))


def upsert(session: Session, kind: str, records: list[Record]) -> dict[str, int]:
    """Idempotently insert/update canonical records by primary key; unchanged records are not rewritten."""
    model, child = MODELS[kind]
    pk_names = model.__table__.primary_key.columns.keys()
    counts = {"inserted": 0, "updated": 0, "unchanged": 0}
    next_seq = None
    if kind == "carrier_milestone":
        next_seq = (session.scalar(select(func.max(MilestoneRow.arrival_seq))) or 0) + 1
    for record in records:
        fresh = _to_row(kind, record)
        existing = session.get(model, tuple(getattr(fresh, name) for name in pk_names))
        if existing is None:
            if next_seq is not None:
                fresh.arrival_seq, next_seq = next_seq, next_seq + 1  # type: ignore[attr-defined]
            session.add(fresh)
            counts["inserted"] += 1
        elif to_record(kind, existing) == to_record(kind, fresh):
            counts["unchanged"] += 1
        else:
            for column in model.__table__.columns:
                if column.name not in pk_names and column.name not in _INTERNAL:
                    setattr(existing, column.name, getattr(fresh, column.name))
            if child is not None:
                new_lines = [child(**_columns(child, {**line, pk_names[0]: record[pk_names[0]]})) for line in record["lines"]]
                existing.lines.clear()  # type: ignore[attr-defined]
                session.flush()
                existing.lines.extend(new_lines)  # type: ignore[attr-defined]
            counts["updated"] += 1
    session.flush()
    return counts


def load_dataset(session: Session) -> Dataset:
    """Read every canonical record back from the database (milestones in ingestion order)."""
    dataset = Dataset()
    for kind, attr in FIELD_BY_KIND.items():
        model, _ = MODELS[kind]
        order = [MilestoneRow.arrival_seq] if kind == "carrier_milestone" else list(model.__table__.primary_key.columns)
        rows = session.scalars(select(model).order_by(*order)).all()
        setattr(dataset, attr, [to_record(kind, row) for row in rows])
    return dataset
