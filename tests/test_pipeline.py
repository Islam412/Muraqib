from __future__ import annotations

import csv
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]


def _sheet_values(path: Path, name: str):
    wb = load_workbook(path, read_only=True)
    try:
        ws = wb[name]
        return ws.max_row, ws.max_column, list(ws.iter_rows(values_only=True))
    finally:
        wb.close()


def test_scabali_end_to_end(tmp_db, scabali, tmp_path, monkeypatch):
    import app.evaluate as evaluate
    import app.service as service

    monkeypatch.setattr(service, "EXPORTS", tmp_path / "exports")
    xlsx, images = scabali
    assert xlsx.exists() and len(images) == 23

    batch_id = service.create_batch(xlsx, images)
    data = service.get_batch_summary(batch_id)
    products = data["products"]

    # Phase B gate
    assert len(products) == 28
    assert all(p["name_ar"] for p in products)
    assert sum(1 for p in products if p["image_files"]) == 23
    assert sum(1 for p in products if not p["image_files"]) == 5
    assert not [f for f in data["findings"] if f["type"] == "IMG_ORPHAN"]

    # Phase C: no keys -> technical checks are Not checked, never invented issues
    result = service.analyze_batch(batch_id, use_ai=True, do_price=True)
    assert "IMG_MATCH_UNVERIFIED" not in result["by_type"]
    assert "PRICE_UNKNOWN" not in result["by_type"]
    assert result["not_checked"], "missing-key checks must be recorded as Not checked"

    data = service.get_batch_summary(batch_id)
    assert all(f["evidence"] for f in data["findings"])
    assert all(f["confidence"] is not None for f in data["findings"])
    assert all(p["status"] in ("OK", "Fix", "Needs review", "Not checked") for p in data["products"])

    # Phase E: exports
    xlsx_out = service.export_batch_excel(batch_id)
    csv_out = service.export_findings_csv(batch_id)
    assert xlsx_out.exists() and csv_out.exists()

    wb = load_workbook(xlsx_out, read_only=True)
    try:
        sheets = set(wb.sheetnames)
    finally:
        wb.close()
    assert {"Summary", "Products", "Issues", "Prices", "Orphans-Missing", "Sheet1"} <= sheets

    # Per-product Excel export (button beside each product row).
    product = data["products"][0]
    product_out = service.export_product_excel(batch_id, product["id"])
    assert product_out.exists()
    wb = load_workbook(product_out, read_only=True)
    try:
        assert {"Product", "Issues"} <= set(wb.sheetnames)
        assert wb["Product"].cell(row=2, column=2).value == product["sku"]
    finally:
        wb.close()

    # One-file "all errors beside each product" export.
    all_out = service.export_all_products_excel(batch_id)
    assert all_out.exists()
    wb = load_workbook(all_out, read_only=True)
    try:
        assert {"Products & Errors", "Issues"} <= set(wb.sheetnames)
        ws = wb["Products & Errors"]
        assert ws.max_row == len(products) + 1
        headers = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
        assert "All errors" in headers
        error_col = headers.index("All errors") + 1
        assert any(ws.cell(row=r, column=error_col).value for r in range(2, ws.max_row + 1))
        assert wb["Issues"].max_row > 1
    finally:
        wb.close()

    # Original sheet is untouched (same dimensions and cell values).
    assert _sheet_values(xlsx, "Sheet1") == _sheet_values(xlsx_out, "Sheet1")

    raw = csv_out.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "findings.csv must be UTF-8 with BOM"
    text = raw.decode("utf-8-sig")
    rows = list(csv.reader(text.splitlines()))
    assert rows[0] == ["sku", "field", "type", "severity", "description", "evidence", "confidence", "source", "status"]
    open_findings = [f for f in data["findings"] if f["status"] != "rejected"]
    assert len(rows) - 1 == len(open_findings)

    # Phase F: golden recall
    report = evaluate.evaluate_batch(batch_id, "golden_scabali.csv")
    assert report["recall"] >= 0.8, report["recall"]
    assert report["golden_count"] > 0
    assert report["per_type_recall"]
