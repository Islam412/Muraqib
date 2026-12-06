from __future__ import annotations

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DETECTOR_FILES = ["detectors.py", "checks_images.py", "ingest.py", "providers.py"]


def test_detector_code_never_references_golden():
    for name in DETECTOR_FILES:
        text = (ROOT / "app" / name).read_text(encoding="utf-8").lower()
        assert "golden" not in text, f"{name} must not read or mention golden files"


def test_detectors_module_has_no_evaluate_import():
    import app.detectors as detectors

    assert not hasattr(detectors, "evaluate_batch")
    assert not hasattr(detectors, "GOLDEN_DIR")


def test_save_and_list_golden(tmp_db, monkeypatch, tmp_path):
    import app.evaluate as evaluate

    monkeypatch.setattr(evaluate, "GOLDEN_DIR", tmp_path / "golden")
    conn = tmp_db.get_conn()
    conn.execute(
        "INSERT INTO batches(created_at, excel_name, status, summary_json) VALUES('now','demo.xlsx','done','{}')"
    )
    conn.execute(
        """INSERT INTO findings(batch_id,product_id,sku,field,type,severity,description,evidence,confidence,source,status,created_at)
           VALUES(1,NULL,'ABC1','name','MISSING_SPACE','low','missing space','a-b',0.8,'rule','open','now')"""
    )
    conn.commit()
    conn.close()

    path = evaluate.save_golden(1, name="demo")
    assert path.exists()
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert rows and rows[0]["sku"] == "ABC1"
    assert rows[0]["type"] == "MISSING_SPACE"
    listed = evaluate.list_golden()
    assert any(item["name"] == "golden_demo.csv" for item in listed)
