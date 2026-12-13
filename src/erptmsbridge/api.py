"""REST API (FastAPI). Run with:  uvicorn erptmsbridge.api:create_app --factory

No authentication is implemented - see docs/limitations.md before exposing this anywhere.
"""
from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import asdict
from datetime import date
from typing import Any

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from sqlalchemy.orm import Session

from . import __version__, csvio, db
from .config import BridgeConfig
from .export import build_export
from .inventory import apply_sync
from .mapping import MappingError, load_mapping, map_entity
from .pipeline import PipelineResult, run_pipeline
from .schemas import KINDS, load_schema, split_valid

Record = dict[str, Any]


def create_app(database_url: str | None = None) -> FastAPI:
    engine = db.make_engine(database_url)
    app = FastAPI(title="ERP-TMS Bridge", version=__version__,
                  description="Vendor-neutral ERP <-> TMS integration framework (research prototype).")
    app.state.engine = engine

    def session() -> Iterator[Session]:
        with Session(engine) as s:
            yield s

    def config(as_of: date | None = Query(None, description="reference date; default ERPTMS_AS_OF or today")) -> BridgeConfig:
        fallback = os.environ.get("ERPTMS_AS_OF")
        return BridgeConfig(as_of=as_of or (date.fromisoformat(fallback) if fallback else date.today()))

    def pipeline(s: Session = Depends(session), cfg: BridgeConfig = Depends(config)) -> PipelineResult:
        return run_pipeline(db.load_dataset(s), cfg)

    def check_kind(kind: str) -> str:
        if kind not in KINDS:
            raise HTTPException(404, f"unknown record kind '{kind}'; expected one of {list(KINDS)}")
        return kind

    def ingest(s: Session, kind: str, records: list[Record]) -> Record:
        valid, rejected = split_valid(kind, records)
        if records and not valid:
            raise HTTPException(422, {"kind": kind, "rejected": rejected})
        counts = db.upsert(s, kind, valid)
        s.commit()
        return {"kind": kind, "received": len(records), **counts, "rejected": rejected}

    @app.get("/health")
    def health() -> Record:
        return {"status": "ok", "version": __version__, "database": engine.dialect.name}

    @app.get("/v1/schemas/{kind}")
    def schema(kind: str) -> Record:
        return load_schema(check_kind(kind))

    @app.post("/v1/records/{kind}")
    def post_records(kind: str, records: list[Record] = Body(...), s: Session = Depends(session)) -> Record:
        """Validate canonical JSON records against the schema and upsert the valid ones."""
        return ingest(s, check_kind(kind), records)

    @app.post("/v1/import/csv/{kind}")
    async def import_csv(kind: str, request: Request, s: Session = Depends(session)) -> Record:
        """Body: CSV text in the layout of templates/csv/<kind plural>.csv."""
        text = (await request.body()).decode("utf-8-sig")
        return ingest(s, check_kind(kind), csvio.parse_csv(kind, text))

    @app.post("/v1/map/{mapping_name}/{entity}")
    def map_payload(mapping_name: str, entity: str, payload: Any = Body(...), store: bool = False,
                    extracted_on: date | None = None, s: Session = Depends(session)) -> Record:
        """Translate a source-system payload with a mapping file; optionally store the result."""
        try:
            kind, records = map_entity(load_mapping(mapping_name), entity, payload,
                                       {"extracted_on": (extracted_on or date.today()).isoformat()})
        except MappingError as exc:
            raise HTTPException(400, str(exc)) from exc
        if store:
            return {**ingest(s, kind, records), "records": records}
        valid, rejected = split_valid(kind, records)
        return {"kind": kind, "records": records, "rejected": rejected}

    @app.get("/v1/matches")
    def matches(result: PipelineResult = Depends(pipeline)) -> list[Record]:
        return [asdict(m) for m in result.matches]

    @app.get("/v1/reconciliation")
    def reconciliation(result: PipelineResult = Depends(pipeline)) -> Record:
        return {"summary": result.summary, "lines": [asdict(line) for line in result.recon_lines]}

    @app.get("/v1/shipments/{shipment_id}/status")
    def shipment_status(shipment_id: str, result: PipelineResult = Depends(pipeline)) -> Record:
        if shipment_id not in result.statuses:
            raise HTTPException(404, f"shipment '{shipment_id}' not found")
        return asdict(result.statuses[shipment_id])

    @app.get("/v1/exceptions")
    def exceptions(type: str | None = None, severity: str | None = None,
                   result: PipelineResult = Depends(pipeline)) -> list[Record]:
        return [e.to_contract() for e in result.exceptions
                if (type is None or e.type == type) and (severity is None or e.severity == severity)]

    @app.get("/v1/inventory/positions")
    def positions(result: PipelineResult = Depends(pipeline)) -> list[Record]:
        return [asdict(p) for p in result.positions]

    @app.post("/v1/inventory/sync")
    def inventory_sync(s: Session = Depends(session), cfg: BridgeConfig = Depends(config)) -> Record:
        """Apply non-duplicate goods receipts to the inventory ledger (idempotent)."""
        dataset = db.load_dataset(s)
        outcome = apply_sync(s, run_pipeline(dataset, cfg).applicable_receipts(dataset))
        s.commit()
        return {**asdict(outcome), "changed": outcome.changed}

    @app.get("/v1/export/reconciliation")
    def export(data_label: str = Query("user_supplied", pattern="^(synthetic|user_supplied)$"),
               result: PipelineResult = Depends(pipeline)) -> Record:
        return build_export(result, data_label)

    return app
