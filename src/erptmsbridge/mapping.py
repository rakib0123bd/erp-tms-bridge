"""Generic declarative mapping engine: source-system payloads -> canonical records.

A mapping file (YAML or JSON) declares, per source entity, which canonical kind it produces and
how each canonical field is derived. Field rules:

    target: sourceField                 # shorthand for {source: sourceField}
    target:
      source: a.b | parent.x            # dotted path; ``parent.`` reaches the enclosing record
      const: value                      # literal
      context: name                     # value supplied by the caller (e.g. extraction date)
      template: "{parent.number}-{sequence}"
      transform: str|int|float|upper|strip|date|datetime|bool
      map: {Source: canonical}          # value lookup
      default: value                    # used when the source is missing/null or not in ``map``
      skip_unmapped: true               # drop the whole record when ``map`` has no entry
      required: true                    # raise MappingError when still null
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

from .config import format_datetime, parse_datetime, resource_dir

Record = dict[str, Any]

TRANSFORMS = {
    "str": str,
    "int": lambda v: int(float(v)),
    "float": float,
    "upper": lambda v: str(v).upper(),
    "strip": lambda v: str(v).strip(),
    "date": lambda v: str(v)[:10],
    "datetime": lambda v: format_datetime(parse_datetime(str(v))),
    "bool": bool,
}


class MappingError(ValueError):
    """The mapping file is invalid or a required source value is missing."""


class _SkipRecord(Exception):
    pass


def load_mapping(name_or_path: str | Path) -> dict[str, Any]:
    """Load a mapping by file path, or by bare name from the repo's ``mappings/`` directory."""
    path = Path(name_or_path)
    if not path.exists():
        matches = [p for p in resource_dir("mappings").iterdir() if p.stem == str(name_or_path)]
        if not matches:
            raise MappingError(f"mapping '{name_or_path}' not found")
        path = matches[0]
    text = path.read_text(encoding="utf-8")
    mapping = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    if not isinstance(mapping, dict) or "entities" not in mapping:
        raise MappingError(f"{path.name}: a mapping needs an 'entities' section")
    return mapping


def _get(record: Record, path: str, parent: Record | None, null_values: list[Any]) -> Any:
    if path.startswith("parent."):
        record, path = parent or {}, path[len("parent."):]
    value: Any = record
    for part in path.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return None if value in null_values else value


def _resolve(rule: Any, record: Record, parent: Record | None, context: Record, null_values: list[Any]) -> Any:
    rule = {"source": rule} if isinstance(rule, str) else rule
    if "const" in rule:
        return rule["const"]
    if "context" in rule:
        value = context.get(rule["context"])
    elif "template" in rule:
        parts = {path: _get(record, path, parent, null_values) for path in re.findall(r"\{([^}]+)\}", rule["template"])}
        value = None if any(v is None for v in parts.values()) else re.sub(
            r"\{([^}]+)\}", lambda m: str(parts[m.group(1)]), rule["template"])
    else:
        value = _get(record, rule["source"], parent, null_values)
    if value is not None and "map" in rule:
        if value not in rule["map"] and rule.get("skip_unmapped"):
            raise _SkipRecord
        value = rule["map"].get(value, rule.get("default", value))
    if value is not None and "transform" in rule:
        if rule["transform"] not in TRANSFORMS:
            raise MappingError(f"unknown transform '{rule['transform']}'")
        value = TRANSFORMS[rule["transform"]](value)
    return rule.get("default") if value is None else value


def _build(fields: dict[str, Any], record: Record, parent: Record | None, context: Record,
           null_values: list[Any]) -> Record:
    out: Record = {}
    for target, rule in fields.items():
        value = _resolve(rule, record, parent, context, null_values)
        if value is None and isinstance(rule, dict) and rule.get("required"):
            raise MappingError(f"required canonical field '{target}' has no source value")
        if value is not None:
            out[target] = value
    return out


def _passes(record: Record, rule: dict[str, Any] | None) -> bool:
    if not rule:
        return True
    value = record.get(rule["field"])
    return value == rule["equals"] if "equals" in rule else value in rule.get("in", [value])


def map_entity(mapping: dict[str, Any], entity: str, payload: Any,
               context: Record | None = None) -> tuple[str, list[Record]]:
    """Translate a source payload (``{"value": [...]}``, a list, or one object) to canonical records.

    Returns ``(canonical_kind, records)``. Null canonical values are omitted from the output.
    """
    if entity not in mapping["entities"]:
        raise MappingError(f"entity '{entity}' is not defined; known: {sorted(mapping['entities'])}")
    spec, context = mapping["entities"][entity], context or {}
    null_values = mapping.get("null_values", [])
    sources = payload.get("value", [payload]) if isinstance(payload, dict) else payload
    out: list[Record] = []
    for source in sources:
        if not _passes(source, spec.get("filter")):
            continue
        # "explode" emits one canonical record per child line; otherwise one per source record
        units = [(c, source) for c in source.get(spec["explode"], []) if _passes(c, spec.get("child_filter"))] \
            if "explode" in spec else [(source, None)]
        for unit, parent in units:
            try:
                record = _build(spec["fields"], unit, parent, context, null_values)
                for target, child_spec in spec.get("children", {}).items():
                    record[target] = [
                        _build(child_spec["fields"], child, unit, context, null_values)
                        for child in unit.get(child_spec["source"], []) if _passes(child, child_spec.get("filter"))
                    ]
                out.append(record)
            except _SkipRecord:
                continue
    return spec["canonical"], out
