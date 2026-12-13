"""Build reports/validation_report.pdf from reports/validation_metrics.json.

    python scripts/build_validation_report.py

Every number in the PDF is read from the metrics file written by scripts/run_validation.py;
nothing is typed in by hand. Charts are also saved to reports/figures/.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from reportlab.lib import colors  # noqa: E402
from reportlab.lib.pagesizes import letter  # noqa: E402
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet  # noqa: E402
from reportlab.lib.units import inch  # noqa: E402
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
INK, MUTED, GRID = "#191919", "#666666", "#e6e6e6"
BASELINE_COLOR, STRESS_COLOR = "#257de0", "#f47230"  # categorical slots 1 and 2, fixed per scenario
LIMITATIONS = (
    "All data is synthetic. The generator and the detection rules were written by the same author, and injected "
    "defects are deliberately well separated from the tolerances; results show the implementation behaves as designed "
    "on this distribution and are not evidence of accuracy on real ERP/TMS data.",
    "Acceptance thresholds were set after development on separate development seeds, so they act as regression gates.",
    "Latency was measured once per seed on one development machine with SQLite, single process. It is hardware-dependent "
    "and is not a production or PostgreSQL benchmark.",
    "The PostgreSQL code path and the Docker image were not exercised in the development environment; they are verified "
    "only when the CI workflow runs.",
    "The Business Central mapping is an illustrative example built from public documentation and synthetic payloads; "
    "it has not been tested against a live tenant. The project is not affiliated with or endorsed by Microsoft.",
    "No independent technical review, user feedback, or real-data pilot exists yet.",
)


def fmt(value: float | None, digits: int = 4) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def grouped_bars(path: Path, title: str, labels: list[str], baseline: list[float | None], stress: list[float | None],
                 xlabel: str) -> None:
    fig, ax = plt.subplots(figsize=(6.4, 0.5 * len(labels) + 1.3), dpi=200, layout="constrained")
    rows = range(len(labels))
    for offset, values, color, name in ((-0.18, baseline, BASELINE_COLOR, "Baseline (acceptance)"),
                                        (0.18, stress, STRESS_COLOR, "Stress (descriptive)")):
        ax.barh([r + offset for r in rows], [v or 0 for v in values], height=0.3, color=color, label=name)
    ax.set_yticks(list(rows), labels, color=INK, fontsize=8)
    ax.invert_yaxis()
    ax.set_xlim(0, 1.0)
    ax.set_xlabel(xlabel, color=MUTED, fontsize=8)
    ax.set_title(title, color=INK, fontsize=10, loc="left")
    ax.xaxis.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    ax.tick_params(axis="x", colors=MUTED, labelsize=8, length=0)
    ax.tick_params(axis="y", length=0)
    for side in ("top", "right", "left", "bottom"):
        ax.spines[side].set_visible(False)
    fig.legend(loc="outside lower left", ncol=2, frameon=False, fontsize=8, labelcolor=MUTED)
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def latency_chart(path: Path, latency: dict[str, dict[str, float]]) -> None:
    phases = [("ingest", "Validate + upsert"), ("reconcile", "Load + match + reconcile"), ("inventory_sync", "Inventory sync")]
    fig, ax = plt.subplots(figsize=(6.4, 2.2), dpi=200)
    for row, (key, _) in enumerate(phases):
        ax.barh(row, latency[key]["median"], height=0.4, color=BASELINE_COLOR)
        ax.plot([latency[key]["min"], latency[key]["max"]], [row, row], color=INK, linewidth=1)
        ax.text(latency[key]["max"], row, f"  {latency[key]['median']:.2f} s", va="center", fontsize=8, color=INK)
    ax.set_yticks(range(len(phases)), [label for _, label in phases], color=INK, fontsize=8)
    ax.invert_yaxis()
    ax.set_xlim(0, max(v["max"] for v in latency.values()) * 1.25)
    ax.set_xlabel("seconds per baseline seed: bar = median, line = min to max (SQLite, local machine)", color=MUTED, fontsize=8)
    ax.set_title("Synchronization latency by phase", color=INK, fontsize=10, loc="left")
    ax.xaxis.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    ax.tick_params(axis="x", colors=MUTED, labelsize=8, length=0)
    ax.tick_params(axis="y", length=0)
    for side in ("top", "right", "left", "bottom"):
        ax.spines[side].set_visible(False)
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def table(rows: list[list[str]], widths: list[float] | None = None, status_column: int | None = None) -> Table:
    style = [("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8),
             ("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.HexColor(INK)), ("LINEBELOW", (0, 1), (-1, -1), 0.3, colors.HexColor(GRID)),
             ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    if status_column is not None:
        for index, row in enumerate(rows[1:], start=1):
            good = row[status_column] == "PASS"
            style.append(("TEXTCOLOR", (status_column, index), (status_column, index), colors.HexColor("#006c10" if good else "#dc3c3d")))
            style.append(("FONTNAME", (status_column, index), (status_column, index), "Helvetica-Bold"))
    return Table(rows, colWidths=widths, style=TableStyle(style), hAlign="LEFT", repeatRows=1)


def build(metrics: dict, out: Path, figures: Path, deviations: str) -> None:
    figures.mkdir(parents=True, exist_ok=True)
    base, stress = metrics["baseline"]["pooled"], metrics["stress"]["pooled"]
    types = list(base["exceptions_by_type"])
    noise = sorted(set(base["matching_recall_by_reference_noise"]) | set(stress["matching_recall_by_reference_noise"]))
    grouped_bars(figures / "exception_f1_by_type.png", "Exception detection F1 by type", types,
                 [base["exceptions_by_type"][t]["f1"] for t in types], [stress["exceptions_by_type"][t]["f1"] for t in types], "F1 (pooled over seeds)")
    grouped_bars(figures / "matching_recall_by_reference_noise.png", "Matching recall by PO-reference noise class", noise,
                 [base["matching_recall_by_reference_noise"].get(n, {}).get("recall") for n in noise],
                 [stress["matching_recall_by_reference_noise"].get(n, {}).get("recall") for n in noise], "recall (pooled over seeds)")
    latency_chart(figures / "latency_by_phase.png", metrics["latency_seconds"])

    styles = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=styles["BodyText"], fontSize=9, leading=12)
    small = ParagraphStyle("small", parent=body, fontSize=8, leading=10, textColor=colors.HexColor(MUTED))
    h1, h2 = styles["Title"], ParagraphStyle("h2", parent=styles["Heading2"], fontSize=12, spaceBefore=10)
    banner = ParagraphStyle("banner", parent=body, backColor=colors.HexColor("#fff4d6"), borderPadding=6, spaceAfter=10)
    passed = sum(c["passed"] for c in metrics["acceptance_criteria"])
    total = len(metrics["acceptance_criteria"])
    env = metrics["environment"]
    counts: dict[str, int] = {}
    defects: dict[str, int] = {}
    for d in metrics["datasets"]:
        for key, value in d["record_counts"].items():
            counts[key] = counts.get(key, 0) + value
        for key, value in d["injected_defects"].items():
            defects[key] = defects.get(key, 0) + value

    def image(name: str, width: float = 6.2) -> Image:
        img = Image(str(figures / name))
        img.drawHeight, img.drawWidth = img.drawHeight * width * inch / img.drawWidth, width * inch
        return img

    def prf_row(label: str, m: dict) -> list[str]:
        return [label, str(m["tp"]), str(m["fp"]), str(m["fn"]), fmt(m["precision"]), fmt(m["recall"]), fmt(m["f1"])]

    story = [
        Paragraph("ERP-TMS Bridge - Validation Report", h1),
        Paragraph(f"Package version {metrics['package_version']} | validation run {metrics['generated_at']} (UTC) | "
                  f"report built {datetime.now(timezone.utc).replace(microsecond=0).isoformat()} (UTC)", small),
        Spacer(1, 8),
        Paragraph("<b>ALL DATA IN THIS REPORT IS SYNTHETIC.</b> It was produced by the project's seeded generator "
                  "(erptmsbridge.synth). No real ERP, TMS, company or carrier data was used. The results describe behaviour "
                  "on that synthetic distribution only.", banner),
        Paragraph("1. Result against the predefined acceptance criteria", h2),
        Paragraph(f"<b>{passed} of {total} acceptance criteria passed.</b> Criteria and thresholds are defined in "
                  f"docs/validation_protocol.md (SHA-256 at run time: {metrics['protocol_sha256'][:16]}...). They apply to the "
                  "baseline scenario; counts are pooled over the baseline seeds.", body),
        Spacer(1, 4),
        table([["ID", "Criterion", "Threshold", "Measured", "Result"]] + [
            [c["id"], c["criterion"], f"{c['comparison']} {c['threshold']}", fmt(c["value"]), "PASS" if c["passed"] else "FAIL"]
            for c in metrics["acceptance_criteria"]], [0.5 * inch, 3.6 * inch, 0.9 * inch, 0.9 * inch, 0.7 * inch], status_column=4),
        Paragraph(f"Deviations from the protocol: {deviations}", body),
        Paragraph("2. Scope and data", h2),
        Paragraph(f"Baseline: seeds {metrics['scenarios']['baseline']['seeds']}, {metrics['scenarios']['baseline']['n_pos']} purchase "
                  f"orders generated per seed, default generator settings. Stress (descriptive only, no acceptance criteria): seeds "
                  f"{metrics['scenarios']['stress']['seeds']} with {metrics['scenarios']['stress']['generator']}. "
                  f"Reference date (as_of): {metrics['bridge_config']['as_of']}.", body),
        Spacer(1, 4),
        table([["Baseline records (all seeds)", "Count"]] + [[k, str(v)] for k, v in counts.items()], [3 * inch, 1 * inch]),
        Spacer(1, 6),
        table([["Injected, labelled defects (baseline, all seeds)", "Count"]] + [[k, str(v)] for k, v in defects.items()], [3 * inch, 1 * inch]),
        Paragraph("3. Record-matching accuracy (purchase order to shipment)", h2),
        table([["Scenario", "TP", "FP", "FN", "Precision", "Recall", "F1"], prf_row("Baseline", base["matching"]),
               prf_row("Stress", stress["matching"])]),
        Paragraph(f"Shipments whose PO does not exist in the ERP - baseline: {base['matching']['true_unmatched']} correctly left "
                  f"unmatched, {base['matching']['false_match_of_orphan_shipment']} wrongly matched; stress: "
                  f"{stress['matching']['true_unmatched']} / {stress['matching']['false_match_of_orphan_shipment']}.", body),
        Spacer(1, 4),
        table([["Reference noise class", "Baseline pairs", "Baseline recall", "Stress pairs", "Stress recall"]] + [
            [n, str(base["matching_recall_by_reference_noise"].get(n, {}).get("pairs", 0)),
             fmt(base["matching_recall_by_reference_noise"].get(n, {}).get("recall")),
             str(stress["matching_recall_by_reference_noise"].get(n, {}).get("pairs", 0)),
             fmt(stress["matching_recall_by_reference_noise"].get(n, {}).get("recall"))] for n in noise]),
        Spacer(1, 6), image("matching_recall_by_reference_noise.png"),
        Paragraph("4. Reconciliation accuracy", h2),
        Paragraph(f"Line-status accuracy (ship status and receipt status both correct) - baseline: "
                  f"{base['line_status_counts']['correct']} of {base['line_status_counts']['total']} PO lines = "
                  f"{fmt(base['line_status_accuracy'])}; stress: {stress['line_status_counts']['correct']} of "
                  f"{stress['line_status_counts']['total']} = {fmt(stress['line_status_accuracy'])}.", body),
        Spacer(1, 4),
        table([["Exception type (baseline)", "TP", "FP", "FN", "Precision", "Recall", "F1"]] +
              [prf_row(t, base["exceptions_by_type"][t]) for t in types] + [prf_row("all types (micro)", base["exceptions_micro"])]),
        Paragraph(f"Baseline macro-F1 {fmt(base['exceptions_macro_f1'])}, lowest per-type recall {fmt(base['exceptions_min_recall'])}.", body),
        Spacer(1, 4),
        table([["Exception type (stress)", "TP", "FP", "FN", "Precision", "Recall", "F1"]] +
              [prf_row(t, stress["exceptions_by_type"][t]) for t in types] + [prf_row("all types (micro)", stress["exceptions_micro"])]),
        Paragraph(f"Stress macro-F1 {fmt(stress['exceptions_macro_f1'])}, lowest per-type recall {fmt(stress['exceptions_min_recall'])}.", body),
        Spacer(1, 6), image("exception_f1_by_type.png"),
        Paragraph("5. Carrier milestone status", h2),
        Paragraph(f"Derived shipment status equals ground truth for {base['milestone_status_counts']['correct']} of "
                  f"{base['milestone_status_counts']['total']} baseline shipments ({fmt(base['milestone_status_accuracy'])}) and "
                  f"{stress['milestone_status_counts']['correct']} of {stress['milestone_status_counts']['total']} stress shipments "
                  f"({fmt(stress['milestone_status_accuracy'])}), with re-sent, re-keyed and late-arriving events in the feed.", body),
        Paragraph("6. Data integrity", h2),
        table([["Check", "Baseline seeds passing"]] + [
            [check, f"{sum(run['checks'][check] for run in metrics['integrity']['per_seed'])} of {len(metrics['integrity']['per_seed'])}"]
            for check in metrics["integrity"]["per_seed"][0]["checks"]], [3.6 * inch, 1.6 * inch]),
        Paragraph("7. Synchronization latency (local measurement)", h2),
        Paragraph(f"Environment: Python {env['python']}, {env['os']} ({env['machine']}, {env['logical_cpus']} logical CPUs), "
                  f"SQLAlchemy {env['sqlalchemy']}, database: {env['database']}, SQLite {env['sqlite']}. {env['note']}", body),
        Spacer(1, 4),
        table([["Phase", "Median s", "Min s", "Max s"]] + [
            [phase, fmt(v["median"], 3), fmt(v["min"], 3), fmt(v["max"], 3)] for phase, v in metrics["latency_seconds"].items()]),
        Paragraph(f"Throughput end to end: median {metrics['integrity']['records_per_second_end_to_end']['median']:.0f} records/s "
                  f"(min {metrics['integrity']['records_per_second_end_to_end']['min']:.0f}, max "
                  f"{metrics['integrity']['records_per_second_end_to_end']['max']:.0f}); inventory-sync step: median "
                  f"{metrics['integrity']['ms_per_receipt_synced']['median']:.3f} ms per receipt. About "
                  f"{metrics['integrity']['per_seed'][0]['records']} records per seed.", body),
        Spacer(1, 6), image("latency_by_phase.png"),
        Paragraph("8. Limitations", h2),
        *[Paragraph(f"- {text}", body) for text in LIMITATIONS],
        Paragraph("9. Reproduce", h2),
        Paragraph("python scripts/run_validation.py &nbsp;&nbsp;then&nbsp;&nbsp; python scripts/build_validation_report.py. "
                  "Accuracy and integrity results are deterministic for the fixed seeds; timings vary by machine and run. "
                  "Machine-readable results: reports/validation_metrics.json.", body),
    ]
    SimpleDocTemplate(str(out), pagesize=letter, leftMargin=0.8 * inch, rightMargin=0.8 * inch, topMargin=0.7 * inch,
                      bottomMargin=0.7 * inch, title="ERP-TMS Bridge - Validation Report (synthetic data)",
                      author="Molla Al Rakib Hasan").build(story)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--metrics", default=str(REPO / "reports" / "validation_metrics.json"))
    parser.add_argument("--out", default=str(REPO / "reports" / "validation_report.pdf"))
    args = parser.parse_args()
    metrics = json.loads(Path(args.metrics).read_text(encoding="utf-8"))
    deviations_file = Path(args.metrics).with_name("validation_deviations.txt")
    deviations = deviations_file.read_text(encoding="utf-8").strip() if deviations_file.exists() else "none recorded."
    build(metrics, Path(args.out), Path(args.out).parent / "figures", deviations)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
