"""Run the validation defined in docs/validation_protocol.md and write reports/validation_metrics.json.

    python scripts/run_validation.py [--database-url URL]

All data is SYNTHETIC. Constants below mirror the protocol; change the protocol first.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sqlite3
import statistics
import sys
from dataclasses import asdict
from datetime import date, datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

import sqlalchemy  # noqa: E402

from erptmsbridge import __version__  # noqa: E402
from erptmsbridge.config import BridgeConfig  # noqa: E402
from erptmsbridge.synth import SynthConfig, generate  # noqa: E402
from erptmsbridge.validation import evaluate_accuracy, evaluate_integrity, pool  # noqa: E402

AS_OF = date(2026, 11, 30)
N_POS = 400
BASELINE_SEEDS = (101, 102, 103, 104, 105)
STRESS_SEEDS = (201, 202, 203)
STRESS = dict(ref_format_rate=0.30, ref_null_rate=0.15, ref_typo_rate=0.10, split_rate=0.25, link_rate=0.30, defect_rate=0.04)
# (id, description, key into the measured values, comparison, threshold)
CRITERIA = (
    ("AC1", "Matching precision", "matching_precision", ">=", 0.98),
    ("AC2", "Matching recall", "matching_recall", ">=", 0.95),
    ("AC3", "Matching F1", "matching_f1", ">=", 0.96),
    ("AC4", "Line-status accuracy", "line_status_accuracy", ">=", 0.97),
    ("AC5", "Exception-detection macro-F1", "exceptions_macro_f1", ">=", 0.90),
    ("AC6", "Lowest per-type exception recall", "exceptions_min_recall", ">=", 0.85),
    ("AC7", "Milestone status accuracy", "milestone_status_accuracy", ">=", 0.99),
    ("AC8", "Share of baseline seeds passing all data-integrity checks", "integrity_pass_rate", ">=", 1.0),
    ("AC9", "Median end-to-end latency in seconds (SQLite, local)", "latency_end_to_end_median_s", "<=", 30.0),
)


def spread(values: list[float]) -> dict[str, float]:
    return {"median": statistics.median(values), "min": min(values), "max": max(values)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database-url", help="run the integrity checks against this database instead of SQLite")
    parser.add_argument("--out", default=str(REPO / "reports" / "validation_metrics.json"))
    args = parser.parse_args()
    cfg = BridgeConfig(as_of=AS_OF)

    baseline, integrity, datasets = [], [], []
    for seed in BASELINE_SEEDS:
        synth = generate(SynthConfig(seed=seed, n_pos=N_POS, as_of=AS_OF))
        baseline.append({"seed": seed, **evaluate_accuracy(synth, cfg)})
        integrity.append({"seed": seed, **evaluate_integrity(synth, cfg, args.database_url)})
        datasets.append({"seed": seed, "record_counts": synth.manifest["record_counts"],
                         "injected_defects": synth.manifest["injected_defects"]})
        print(f"baseline seed {seed}: done")
    stress = []
    for seed in STRESS_SEEDS:
        synth = generate(SynthConfig(seed=seed, n_pos=N_POS, as_of=AS_OF, **STRESS))
        stress.append({"seed": seed, **evaluate_accuracy(synth, cfg)})
        print(f"stress seed {seed}: done")

    pooled = pool(baseline)
    latency = {phase: spread([run["seconds"][phase] for run in integrity]) for phase in integrity[0]["seconds"]}
    measured = {
        "matching_precision": pooled["matching"]["precision"],
        "matching_recall": pooled["matching"]["recall"],
        "matching_f1": pooled["matching"]["f1"],
        "line_status_accuracy": pooled["line_status_accuracy"],
        "exceptions_macro_f1": pooled["exceptions_macro_f1"],
        "exceptions_min_recall": pooled["exceptions_min_recall"],
        "milestone_status_accuracy": pooled["milestone_status_accuracy"],
        "integrity_pass_rate": sum(all(run["checks"].values()) for run in integrity) / len(integrity),
        "latency_end_to_end_median_s": latency["end_to_end"]["median"],
    }
    criteria = [{"id": cid, "criterion": text, "comparison": op, "threshold": threshold, "value": measured[key],
                 "passed": measured[key] is not None and (measured[key] >= threshold if op == ">=" else measured[key] <= threshold)}
                for cid, text, key, op, threshold in CRITERIA]
    protocol = (REPO / "docs" / "validation_protocol.md").read_bytes().replace(b"\r\n", b"\n")
    document = {
        "schema": "erptmsbridge.validation/v1",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "data_label": "synthetic",
        "package_version": __version__,
        "protocol_sha256": hashlib.sha256(protocol).hexdigest(),
        "environment": {
            "python": platform.python_version(), "os": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(), "logical_cpus": os.cpu_count(),
            "sqlalchemy": sqlalchemy.__version__, "sqlite": sqlite3.sqlite_version,
            "database": (args.database_url or "sqlite (temporary file)").split("://")[0],
            "note": "Timings are local, single-process and hardware-dependent; not a production benchmark.",
        },
        "bridge_config": {**asdict(cfg), "as_of": AS_OF.isoformat()},
        "scenarios": {"baseline": {"seeds": BASELINE_SEEDS, "n_pos": N_POS, "generator": "SynthConfig defaults"},
                      "stress": {"seeds": STRESS_SEEDS, "n_pos": N_POS, "generator": STRESS}},
        "datasets": datasets,
        "baseline": {"pooled": pooled, "per_seed": baseline},
        "stress": {"pooled": pool(stress), "per_seed": stress},
        "integrity": {"per_seed": integrity,
                      "records_per_second_end_to_end": spread([run["records_per_second_end_to_end"] for run in integrity]),
                      "ms_per_receipt_synced": spread([run["ms_per_receipt_synced"] for run in integrity])},
        "latency_seconds": latency,
        "acceptance_criteria": criteria,
        "all_criteria_passed": all(c["passed"] for c in criteria),
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    for c in criteria:
        print(f"{c['id']} {'PASS' if c['passed'] else 'FAIL'}  {c['criterion']}: {c['value']:.4f} ({c['comparison']} {c['threshold']})")
    print(f"wrote {args.out}")
    return 0 if document["all_criteria_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
