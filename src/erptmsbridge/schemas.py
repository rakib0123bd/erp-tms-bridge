"""Load the canonical JSON Schemas and validate payloads against them."""
from __future__ import annotations

import json
from datetime import date, datetime
from functools import lru_cache
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from .config import resource_dir

KINDS = ("purchase_order", "shipment", "goods_receipt", "inventory_balance", "carrier_milestone", "vendor")
EXPORT_SCHEMA = "reconciliation_export"  # the erptmsbridge.reconciliation/v1 integration contract

_formats = FormatChecker(formats=())


@_formats.checks("date", raises=ValueError)
def _is_date(value: Any) -> bool:
    if isinstance(value, str):
        if len(value) != 10:
            raise ValueError("expected YYYY-MM-DD")
        date.fromisoformat(value)
    return True


@_formats.checks("date-time", raises=ValueError)
def _is_datetime(value: Any) -> bool:
    if isinstance(value, str):
        if "T" not in value:
            raise ValueError("expected an ISO 8601 timestamp")
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    return True


@lru_cache(maxsize=None)
def load_schema(kind: str) -> dict[str, Any]:
    if kind not in KINDS and kind != EXPORT_SCHEMA:
        raise KeyError(f"unknown canonical kind '{kind}'; expected one of {KINDS}")
    path = resource_dir("schemas") / f"{kind}.schema.json"
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def _validator(kind: str) -> Draft202012Validator:
    schema = load_schema(kind)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=_formats)


def validate(kind: str, payload: Any) -> list[str]:
    """Return a list of human-readable validation errors (empty list == valid)."""
    errors = sorted(_validator(kind).iter_errors(payload), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}" for e in errors]


def split_valid(kind: str, records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Partition records into (valid, rejected); each rejected entry carries its index and errors."""
    valid, rejected = [], []
    for index, record in enumerate(records):
        errors = validate(kind, record)
        if errors:
            rejected.append({"index": index, "errors": errors})
        else:
            valid.append(record)
    return valid, rejected
