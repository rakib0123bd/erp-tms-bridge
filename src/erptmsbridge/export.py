"""Reconciliation export for downstream consumers (contract ``erptmsbridge.reconciliation/v1``).

    python -m erptmsbridge.export --out reconciliation.json

With no other arguments the bundled SYNTHETIC sample dataset (data/sample) is reconciled.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from . import csvio, db
from .config import BridgeConfig, resource_dir
from .dataset import Dataset
from .pipeline import PipelineResult, run_pipeline

SCHEMA_ID = "erptmsbridge.reconciliation/v1"


def build_export(result: PipelineResult, data_label: str, generated_at: datetime | None = None) -> dict[str, Any]:
    generated_at = generated_at or datetime.now(timezone.utc)
    return {
        "schema": SCHEMA_ID,
        "generated_at": generated_at.replace(microsecond=0).isoformat(),
        "data_label": data_label,
        "summary": result.summary,
        "exceptions": [e.to_contract() for e in result.exceptions],
    }


def load_source(data_dir: str | None, database_url: str | None) -> tuple[Dataset, dict[str, Any]]:
    """Return (dataset, manifest). Source: a database, a CSV directory, or the bundled sample."""
    if database_url:
        engine = db.make_engine(database_url)
        with Session(engine) as session:
            return db.load_dataset(session), {}
    directory = Path(data_dir) if data_dir else resource_dir("data/sample")
    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    return csvio.load_dataset(directory), manifest


def resolve_as_of(explicit: str | None, manifest: dict[str, Any]) -> date:
    return date.fromisoformat(explicit or manifest.get("as_of") or date.today().isoformat())


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out", required=True, help="path of the JSON file to write")
    parser.add_argument("--data-dir", help="directory of CSV files in the templates/csv layout (default: data/sample)")
    parser.add_argument("--database-url", help="read canonical records from this database instead of CSV files")
    parser.add_argument("--as-of", help="reference date YYYY-MM-DD (default: manifest.json as_of, else today)")
    parser.add_argument("--data-label", choices=["synthetic", "user_supplied"],
                        help="default: the manifest's data_label, else user_supplied")


def run(args: argparse.Namespace) -> int:
    dataset, manifest = load_source(args.data_dir, args.database_url)
    result = run_pipeline(dataset, BridgeConfig(as_of=resolve_as_of(args.as_of, manifest)))
    document = build_export(result, args.data_label or manifest.get("data_label") or "user_supplied")
    Path(args.out).write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out}: {document['summary']} (data_label={document['data_label']})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m erptmsbridge.export", description=__doc__.splitlines()[0])
    add_arguments(parser)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
