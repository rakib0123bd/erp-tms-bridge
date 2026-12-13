"""CSV integration templates. Column layouts are derived from the canonical JSON Schemas:
header fields first, then (for purchase orders and shipments) the line fields, one row per line.
"""
from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from .dataset import FIELD_BY_KIND, Dataset
from .schemas import load_schema

Record = dict[str, Any]


def _specs(kind: str) -> tuple[dict[str, Any], dict[str, Any]]:
    properties = load_schema(kind)["properties"]
    header = {name: spec for name, spec in properties.items() if name != "lines"}
    lines = properties["lines"]["items"]["properties"] if "lines" in properties else {}
    return header, lines


def columns(kind: str) -> list[str]:
    header, lines = _specs(kind)
    return list(header) + list(lines)


def _coerce(raw: str | None, spec: dict[str, Any]) -> Any:
    """Convert one CSV cell to its JSON type. Unparseable cells are left as text so that schema
    validation reports them instead of the import crashing."""
    types = spec.get("type", "string")
    types = types if isinstance(types, list) else [types]
    if raw is None or raw == "":
        return None
    try:
        if "integer" in types:
            return int(raw)
        if "number" in types:
            return float(raw)
    except ValueError:
        return raw
    if "boolean" in types:
        return {"true": True, "false": False}.get(raw.strip().lower(), raw)
    return raw


def _fields(row: dict[str, str], specs: dict[str, Any]) -> Record:
    record: Record = {}
    for name, spec in specs.items():
        value = _coerce(row.get(name), spec)
        nullable = isinstance(spec.get("type"), list) and "null" in spec["type"]
        if value is not None or nullable:
            record[name] = value
    return record


def parse_csv(kind: str, text: str) -> list[Record]:
    """Parse CSV text into canonical records (rows sharing the first column are grouped into lines)."""
    header, lines = _specs(kind)
    key = next(iter(header))
    records: dict[Any, Record] = {}
    for number, row in enumerate(csv.DictReader(io.StringIO(text, newline=""))):
        if not lines:
            records[number] = _fields(row, header)
            continue
        record = records.setdefault(row.get(key), {**_fields(row, header), "lines": []})
        record["lines"].append(_fields(row, lines))
    return list(records.values())


def _cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def to_csv(kind: str, records: list[Record]) -> str:
    header, lines = _specs(kind)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns(kind))
    for record in records:
        head = [_cell(record.get(name)) for name in header]
        if not lines:
            writer.writerow(head)
        for line in record.get("lines", []):
            writer.writerow(head + [_cell(line.get(name)) for name in lines])
    return buffer.getvalue()


def load_dataset(directory: str | Path) -> Dataset:
    """Load ``<directory>/<kind plural>.csv`` for every canonical kind that has a file."""
    dataset = Dataset()
    for kind, attr in FIELD_BY_KIND.items():
        path = Path(directory) / f"{attr}.csv"
        if path.exists():
            setattr(dataset, attr, parse_csv(kind, path.read_text(encoding="utf-8")))
    return dataset


def write_dataset(dataset: Dataset, directory: str | Path) -> None:
    Path(directory).mkdir(parents=True, exist_ok=True)
    for kind, attr in FIELD_BY_KIND.items():
        if dataset.records(kind):
            (Path(directory) / f"{attr}.csv").write_text(to_csv(kind, dataset.records(kind)), encoding="utf-8", newline="")
