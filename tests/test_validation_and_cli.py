import json

from conftest import REPO, TEST_DB_URL

from erptmsbridge.cli import main as cli_main
from erptmsbridge.validation import evaluate_accuracy, evaluate_integrity, pool, prf


def test_prf_arithmetic():
    assert prf(8, 2, 2) == {"tp": 8, "fp": 2, "fn": 2, "precision": 0.8, "recall": 0.8, "f1": 0.8000000000000002}
    assert prf(0, 0, 0)["f1"] is None and prf(0, 3, 0)["f1"] == 0.0


def test_accuracy_evaluation_counts_are_consistent(synth, cfg):
    run = evaluate_accuracy(synth, cfg)
    m = run["matching"]
    assert m["tp"] + m.get("fn", 0) == sum(1 for po in synth.truth["matches"].values() if po)
    assert run["lines"]["total"] == len(synth.truth["line_status"])
    pooled = pool([run, run])
    assert pooled["matching"]["tp"] == 2 * m["tp"] and 0 <= pooled["line_status_accuracy"] <= 1
    assert set(pooled["exceptions_by_type"]) == {"missing_in_erp", "missing_in_tms", "duplicate", "quantity_mismatch",
                                                 "date_mismatch", "unreceipted_delivery", "inventory_drift"}


def test_integrity_evaluation_passes(synth, cfg):
    report = evaluate_integrity(synth, cfg, None if TEST_DB_URL.startswith("sqlite") else TEST_DB_URL)
    assert all(report["checks"].values()), report["checks"]
    assert report["seconds"]["end_to_end"] > 0 and report["receipts_synced"] > 0


def test_cli_generate_validate_import_run_sync(tmp_path, capsys):
    data, database = tmp_path / "data", f"sqlite:///{(tmp_path / 'bridge.db').as_posix()}"
    assert cli_main(["generate", "--out", str(data), "--seed", "5", "--n-pos", "30"]) == 0
    assert json.loads((data / "manifest.json").read_text(encoding="utf-8"))["data_label"] == "synthetic"
    assert cli_main(["validate-file", "shipment", str(data / "shipments.csv")]) == 0
    assert cli_main(["import-csv", str(data), "--database-url", database]) == 0
    assert cli_main(["run", "--database-url", database, "--as-of", "2026-11-30"]) == 0
    assert cli_main(["sync", "--database-url", database, "--as-of", "2026-11-30"]) == 0
    assert cli_main(["sync", "--database-url", database, "--as-of", "2026-11-30"]) == 0
    assert "inserted=0" in capsys.readouterr().out.strip().splitlines()[-1]


def test_cli_map_and_validate_file_report_problems(tmp_path, capsys):
    assert cli_main(["map", "business_central_v2", "vendors", str(REPO / "examples" / "business_central" / "vendors.json")]) == 0
    assert json.loads(capsys.readouterr().out)["kind"] == "vendor"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{"vendor_id": "V-1"}]), encoding="utf-8")
    assert cli_main(["validate-file", "vendor", str(bad)]) == 1
    assert cli_main(["templates", "--out", str(tmp_path / "t")]) == 0
    assert (tmp_path / "t" / "purchase_orders.csv").read_text(encoding="utf-8").startswith("po_number,vendor_id")
