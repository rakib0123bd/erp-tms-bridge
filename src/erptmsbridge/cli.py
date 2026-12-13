"""Command-line interface:  python -m erptmsbridge.cli <command>  (or the ``erptms-bridge`` script)."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import date
from pathlib import Path

from sqlalchemy.orm import Session

from . import csvio, db, export
from .config import BridgeConfig
from .dataset import FIELD_BY_KIND
from .inventory import apply_sync
from .mapping import load_mapping, map_entity
from .pipeline import run_pipeline
from .schemas import KINDS, split_valid
from .synth import SynthConfig, generate, write_dataset


def _generate(args: argparse.Namespace) -> int:
    result = generate(SynthConfig(seed=args.seed, n_pos=args.n_pos, as_of=date.fromisoformat(args.as_of)))
    write_dataset(result, args.out)
    print(f"wrote SYNTHETIC dataset to {args.out}: {result.manifest['record_counts']}")
    return 0


def _templates(args: argparse.Namespace) -> int:
    Path(args.out).mkdir(parents=True, exist_ok=True)
    for kind, name in FIELD_BY_KIND.items():
        (Path(args.out) / f"{name}.csv").write_text(",".join(csvio.columns(kind)) + "\n", encoding="utf-8", newline="")
    print(f"wrote {len(FIELD_BY_KIND)} header templates to {args.out}")
    return 0


def _validate_file(args: argparse.Namespace) -> int:
    text = Path(args.file).read_text(encoding="utf-8-sig")
    records = csvio.parse_csv(args.kind, text) if args.file.lower().endswith(".csv") else json.loads(text)
    valid, rejected = split_valid(args.kind, records if isinstance(records, list) else [records])
    print(f"{args.kind}: {len(valid)} valid, {len(rejected)} rejected")
    for item in rejected[:20]:
        print(f"  record {item['index']}: {'; '.join(item['errors'])}")
    return 1 if rejected else 0


def _map(args: argparse.Namespace) -> int:
    payload = json.loads(Path(args.file).read_text(encoding="utf-8"))
    kind, records = map_entity(load_mapping(args.mapping), args.entity, payload,
                               {"extracted_on": args.extracted_on or date.today().isoformat()})
    _, rejected = split_valid(kind, records)
    print(json.dumps({"kind": kind, "records": records, "rejected": rejected}, indent=2))
    return 1 if rejected else 0


def _import_csv(args: argparse.Namespace) -> int:
    dataset = csvio.load_dataset(args.directory)
    failed = 0
    with Session(db.make_engine(args.database_url)) as session:
        for kind in FIELD_BY_KIND:
            valid, rejected = split_valid(kind, dataset.records(kind))
            counts = db.upsert(session, kind, valid)
            failed += len(rejected)
            print(f"{kind}: {counts}, rejected {len(rejected)}")
        session.commit()
    return 1 if failed else 0


def _run(args: argparse.Namespace) -> int:
    dataset, manifest = export.load_source(args.data_dir, args.database_url)
    result = run_pipeline(dataset, BridgeConfig(as_of=export.resolve_as_of(args.as_of, manifest)))
    print(json.dumps({"summary": result.summary, "match_methods": Counter(m.method for m in result.matches),
                      "exceptions_by_type": Counter(e.type for e in result.exceptions),
                      "exceptions_by_severity": Counter(e.severity for e in result.exceptions)}, indent=2))
    return 0


def _sync(args: argparse.Namespace) -> int:
    with Session(db.make_engine(args.database_url)) as session:
        dataset = db.load_dataset(session)
        result = run_pipeline(dataset, BridgeConfig(as_of=export.resolve_as_of(args.as_of, {})))
        outcome = apply_sync(session, result.applicable_receipts(dataset))
        session.commit()
    print(f"inventory sync: inserted={outcome.inserted} adjusted={outcome.adjusted} reversed={outcome.reversed} "
          f"unchanged={outcome.unchanged}; {len(outcome.deltas)} SKU/location deltas")
    return 0


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .api import create_app
    uvicorn.run(create_app(args.database_url), host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="erptms-bridge", description="ERP-TMS Bridge command-line interface")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("generate", help="generate a SYNTHETIC dataset with injected defects and ground truth")
    p.add_argument("--out", required=True)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--n-pos", type=int, default=120)
    p.add_argument("--as-of", default="2026-11-30")
    p.set_defaults(func=_generate)

    p = sub.add_parser("templates", help="write empty CSV header templates derived from the JSON Schemas")
    p.add_argument("--out", required=True)
    p.set_defaults(func=_templates)

    p = sub.add_parser("validate-file", help="validate a JSON or CSV file against a canonical schema")
    p.add_argument("kind", choices=KINDS)
    p.add_argument("file")
    p.set_defaults(func=_validate_file)

    p = sub.add_parser("map", help="translate a source payload (JSON file) with a mapping file")
    p.add_argument("mapping", help="mapping name (e.g. business_central_v2) or path")
    p.add_argument("entity", help="source entity (e.g. purchaseOrders)")
    p.add_argument("file")
    p.add_argument("--extracted-on", help="YYYY-MM-DD used for the as_of of mapped inventory balances")
    p.set_defaults(func=_map)

    p = sub.add_parser("import-csv", help="validate and upsert a directory of CSV files into the database")
    p.add_argument("directory")
    p.add_argument("--database-url")
    p.set_defaults(func=_import_csv)

    for name, func, text in (("run", _run, "run matching + reconciliation and print a summary"),
                             ("sync", _sync, "apply goods receipts to the inventory ledger (idempotent)")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--database-url")
        p.add_argument("--as-of")
        if name == "run":
            p.add_argument("--data-dir", help="CSV directory (default: bundled synthetic sample)")
        p.set_defaults(func=func)

    p = sub.add_parser("export", help="write the erptmsbridge.reconciliation/v1 JSON export")
    export.add_arguments(p)
    p.set_defaults(func=export.run)

    p = sub.add_parser("serve", help="start the REST API")
    p.add_argument("--database-url")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=_serve)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
