from __future__ import annotations

from pathlib import Path

from app.ingest import read_excel, safe_eval_formula

ROOT = Path(__file__).resolve().parents[1]


def test_scabali_mapping_and_rows():
    ingest = read_excel(ROOT / "tests" / "fixtures" / "Scabali_Store.xlsx")
    assert len(ingest["products"]) == 28
    mapping = ingest["mapping"]
    assert mapping["name_ar"] is not None
    assert mapping["price"] is not None
    assert all(p["name_ar"] for p in ingest["products"]), "Arabic name must be populated for all rows"
    assert all(p["name_en"] for p in ingest["products"])


def test_scabali_formula_prices_are_evaluated():
    ingest = read_excel(ROOT / "tests" / "fixtures" / "Scabali_Store.xlsx")
    by_sku = {p["sku"]: p for p in ingest["products"]}
    # price stored as a formula in the source must resolve to a number
    assert by_sku["SCST1007"]["price"] == 9935.0
    assert by_sku["SCST1008"]["price"] == 7830.0
    assert by_sku["SCST1008"]["sale_price"] == 3915.0
    assert by_sku["SCST1018"]["price"] == 454.6


def test_cosmo_headerless_from_row_501():
    path = ROOT / "data" / "uploads" / "incoming" / "1115d03a332746758b511ccee814ef07" / "Cosmo1155.xlsx"
    if not path.exists():
        import pytest

        pytest.skip("Cosmo fixture not present")
    ingest = read_excel(path)
    assert len(ingest["products"]) == 655
    mapping = ingest["mapping"]
    for field in ("sku", "name_en", "name_ar", "price"):
        assert mapping[field] is not None, field
    assert sum(1 for p in ingest["products"] if p["name_ar"]) > 600


def test_safe_formula_evaluation():
    assert safe_eval_formula("=19870/2") == 9935.0
    assert safe_eval_formula("=22730/50") == 454.6
    assert safe_eval_formula("=SUM(A1:A2)") is None
    assert safe_eval_formula("=A1+1") is None
    assert safe_eval_formula("10+5") is None


def test_mapping_override(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Code", "English Name", "Arabic Name", "Price", "Sale", "On Sale"])
    ws.append(["AB123", "Test Shirt", "قميص تجريبي", 100, 80, 1])
    path = tmp_path / "sample.xlsx"
    wb.save(path)

    auto = read_excel(path)
    assert len(auto["products"]) == 1
    overridden = read_excel(path, mapping_override={"name_ar": 2, "desc_ar": 2})
    assert overridden["mapping"]["name_ar"] == 2
    assert overridden["products"][0]["name_ar"] == "قميص تجريبي"
