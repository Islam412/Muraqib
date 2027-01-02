from __future__ import annotations

import asyncio
from io import BytesIO

import pytest
from fastapi import HTTPException, UploadFile
from openpyxl import Workbook, load_workbook

from app import cat_text
from app import categorization as cat


@pytest.fixture()
def cat_env(tmp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(cat, "DATA_DIR", tmp_path / "categorization")
    return cat


def _categories_bytes(rows=None) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Worksheet"
    headers = ["NUid", "id", "name_en", "name_ar", "description_en", "description_ar"]
    for col, value in enumerate(headers, start=1):
        ws.cell(row=1, column=col, value=value)
    data = rows if rows is not None else [
        [1, 101, "Skincare", "العناية بالبشرة", "Creams, serums and skin care", "كريمات وسيرومات"],
        [2, 102, "Makeup", "مكياج", "Lipstick, blush and cosmetics", "أحمر شفاه ومكياج"],
        [3, "103", "Shampoo", "شامبو", "Hair washing and hair care", "غسول شعر"],
        [4, 101, "Skincare duplicate", "مكرر", "", ""],
        [5, None, "No id", "بدون", "", ""],
    ]
    for r_idx, row in enumerate(data, start=2):
        for c_idx, value in enumerate(row, start=1):
            ws.cell(row=r_idx, column=c_idx, value=value)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _products_bytes(rows=None, *, headers=None) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Products"
    heads = headers or [
        "SKU", "Product Name EN", "Product Name AR", "Description EN", "Description AR",
        "Ref Collection ID", "Collection Name", "Tags", "Extra Fixed",
    ]
    for col, value in enumerate(heads, start=1):
        ws.cell(row=1, column=col, value=value)
    data = rows if rows is not None else [
        ["SKU-1", "Face Moisturizer", "مرطب وجه", "hydrating cream", "كريم مرطب", "101", "Skincare", "face", "FIXED-1"],
        ["SKU-2", "Lipstick Matte", "أحمر شفاه", "long lasting", "ثابت", None, "Makeup", "lips", "FIXED-2"],
        ["SKU-3", "Moisturizing Shampoo", "شامبو مرطب", "hair wash", "غسول شعر", None, None, "hair", "FIXED-3"],
        ["SKU-4", "Zzzqx Qqqwv", "زززز", "unrelated thing", "شيء", "999", None, "misc", "FIXED-4"],
        ["SKU-5", "Hair Shampoo Pro", "شامبو برو", "hair wash", "غسول شعر", "999", "Shampoo", "hair", "FIXED-5"],
        ["SKU-6", "Zzzqx Qqqwv Two", "زززز ٢", "nothing else", "لا شيء", None, "Unknown Collection", "misc", "FIXED-6"],
    ]
    for r_idx, row in enumerate(data, start=2):
        for c_idx, value in enumerate(row, start=1):
            ws.cell(row=r_idx, column=c_idx, value=value)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


PRODUCT_MAPPING = {
    "sku": 1, "name_en": 2, "name_ar": 3, "description_en": 4, "description_ar": 5,
    "category_id": 6, "category_name": 7, "extra_text": 8,
}
CATEGORY_MAPPING = {"id": 2, "name_en": 3, "name_ar": 4, "description_en": 5, "description_ar": 6}


def _collect(resp) -> bytes:
    async def _run():
        chunks = []
        async for chunk in resp.body_iterator:
            chunks.append(chunk)
        return b"".join(chunks)

    return asyncio.run(_run())


def _results_map(import_id: int) -> dict[str, dict]:
    data = cat.list_import_results(import_id, offset=0, limit=100)
    out = {}
    for row in data["rows"]:
        out[row["sku"]] = row
    return out


def test_inspect_mapping_and_catalog_import_validation(cat_env):
    cinfo = cat.inspect_categories_file(_categories_bytes(), "collection.xlsx")
    assert cinfo["sheet"] == "Worksheet"
    assert cinfo["total_rows"] == 5
    assert cinfo["mapping"]["id"] == 2
    assert cinfo["mapping"]["name_en"] == 3
    assert cinfo["mapping"]["name_ar"] == 4

    pinfo = cat.inspect_products_file(_products_bytes(), "products.xlsx")
    assert pinfo["sheet"] == "Products"
    assert pinfo["total_rows"] == 6
    assert pinfo["mapping"]["sku"] == 1
    assert pinfo["mapping"]["name_en"] == 2
    assert pinfo["mapping"]["name_ar"] == 3
    assert pinfo["mapping"]["category_id"] == 6
    assert pinfo["mapping"]["category_name"] == 7

    with pytest.raises(cat.CategorizationError) as e:
        cat.import_categories(_categories_bytes(), "collection.xlsx", mapping={"name_en": 3, "name_ar": 4})
    assert str(e.value) == "category_id_column_required"
    with pytest.raises(cat.CategorizationError) as e:
        cat.import_categories(_categories_bytes(), "collection.xlsx", mapping={"id": 2})
    assert str(e.value) == "category_name_column_required"
    with pytest.raises(cat.CategorizationError) as e:
        cat.inspect_categories_file(b"x", "collection.xls")
    assert str(e.value) == "unsupported_file"

    catalog = cat.import_categories(_categories_bytes(), "collection.xlsx", mapping=CATEGORY_MAPPING, name="Main")
    assert catalog["total_items"] == 3
    assert catalog["is_active"] is True
    warnings = " ".join(catalog["warnings"])
    assert "duplicate_ids_skipped:1" in warnings
    assert "rows_without_id_skipped:1" in warnings
    full = cat.get_catalog(catalog["id"])
    ids = [it["category_id"] for it in full["items"]]
    assert sorted(ids) == ["101", "102", "103"]
    assert all(isinstance(x, str) for x in ids)
    item_101 = next(it for it in full["items"] if it["category_id"] == "101")
    assert item_101["name_en"] == "Skincare"
    assert item_101["name_ar"] == "العناية بالبشرة"


def test_import_products_preserves_original_and_valid_ids_resolve(cat_env):
    cat.import_categories(_categories_bytes(), "collection.xlsx", mapping=CATEGORY_MAPPING)
    orig_bytes = _products_bytes()
    imp = cat.import_products(orig_bytes, "products.xlsx", mapping=PRODUCT_MAPPING, name="Batch 1")
    assert imp["total_rows"] == 6
    assert imp["name"] == "Batch 1"
    # Original upload is stored untouched.
    stored = cat.DATA_DIR / "products" / imp["source_path"].split("\\")[-1].split("/")[-1]
    assert stored.exists() and stored.read_bytes() == orig_bytes
    # Original headers/rows are preserved in DB untouched.
    conn = cat.get_conn()
    try:
        headers = cat._loads(conn.execute("SELECT headers_json FROM product_imports WHERE id=?", (imp["id"],)).fetchone()[0], [])
        row = cat.q1(conn, "SELECT * FROM product_import_rows WHERE import_id=? AND row_index=1", (imp["id"],))
    finally:
        conn.close()
    assert headers[0] == "SKU" and headers[-1] == "Extra Fixed"
    assert cat._loads(row["data_json"], [])[8] == "FIXED-1"
    assert row["category_id_raw"] == "101"

    run = cat.classify_products(imp["id"])
    by_sku = _results_map(imp["id"])
    r1 = by_sku["SKU-1"]
    assert r1["status"] == "AUTO_APPROVED"
    assert r1["method"] == "existing_catalog_id"
    assert r1["category_id"] == "101"
    assert r1["category_name_en"] == "Skincare"
    assert r1["category_name_ar"] == "العناية بالبشرة"
    assert r1["match_score"] == 1.0
    assert r1["review_required"] is False
    assert r1["original_category_id"] == "101"
    assert r1["original_status"] == "valid"
    assert run["summary"]["validated_existing"] >= 1


def test_classify_missing_and_invalid_ids_with_candidates(cat_env):
    cat.import_categories(_categories_bytes(), "collection.xlsx", mapping=CATEGORY_MAPPING)
    imp = cat.import_products(_products_bytes(), "products.xlsx", mapping=PRODUCT_MAPPING)
    cat.classify_products(imp["id"])
    by_sku = _results_map(imp["id"])

    # Exact collection-name match on a missing ID is auto-approved.
    r2 = by_sku["SKU-2"]
    assert r2["status"] == "AUTO_APPROVED"
    assert r2["category_id"] == "102"
    assert r2["method"] == "collection_name_match"
    assert r2["original_status"] == "missing"

    # Missing ID filled from local catalog evidence, needs review.
    r3 = by_sku["SKU-3"]
    assert r3["category_id"] == "103"
    assert r3["method"] in ("catalog_keyword", "keyword_plus_examples", "catalog_fuzzy")
    assert r3["status"] in ("PENDING_REVIEW", "AUTO_APPROVED")
    cands = r3["candidates"]
    assert 1 <= len(cands) <= 3
    assert cands[0]["category_id"] == "103"
    assert all(set(c) >= {"category_id", "name_en", "name_ar", "score"} for c in cands)

    # Invalid ID is never trusted; exact collection-name yields a pending suggestion.
    r5 = by_sku["SKU-5"]
    assert r5["original_status"] == "invalid"
    assert r5["original_category_id"] == "999"
    assert r5["status"] == "PENDING_REVIEW"
    assert r5["review_required"] is True
    assert r5["category_id"] == "103"
    assert "invalid_original_id" in r5["reason"]

    # Unrelated text cannot be matched.
    assert by_sku["SKU-4"]["status"] == "UNMATCHED"
    assert by_sku["SKU-4"]["review_required"] is True
    assert by_sku["SKU-4"]["category_id"] is None
    assert by_sku["SKU-6"]["status"] == "UNMATCHED"

    # No duplicate result rows per product row.
    conn = cat.get_conn()
    try:
        total, distinct = cat.q1(
            conn,
            "SELECT COUNT(*) AS n, COUNT(DISTINCT row_id) AS d FROM category_results WHERE import_id=?",
            (imp["id"],),
        ).values()
    finally:
        conn.close()
    assert total == distinct == 6


def test_review_audit_and_reclassify_preserves_manual(cat_env):
    cat.import_categories(_categories_bytes(), "collection.xlsx", mapping=CATEGORY_MAPPING)
    imp = cat.import_products(_products_bytes(), "products.xlsx", mapping=PRODUCT_MAPPING)
    cat.classify_products(imp["id"])
    by_sku = _results_map(imp["id"])
    r4 = by_sku["SKU-4"]
    r6 = by_sku["SKU-6"]
    user = {"id": 7, "username": "reviewer"}

    changed = cat.review_result(r4["id"], action="change", category_id="102", note="It is makeup", user=user)
    assert changed["status"] == "MANUALLY_APPROVED"
    assert changed["category_id"] == "102"
    assert changed["category_name_en"] == "Makeup"
    assert changed["method"] == "manual_change"
    assert changed["match_score"] == 1.0
    assert changed["review_required"] is False
    assert changed["reviewed_by"] == "reviewer"
    assert changed["reviewed_at"]
    assert changed["note"] == "It is makeup"

    approved = cat.review_result(r6["id"], action="approve", category_id="101", note="ok", user=user)
    assert approved["status"] == "MANUALLY_APPROVED"
    assert approved["method"] == "manual_approved"

    events = cat.list_import_audit(imp["id"], result_id=r4["id"])
    assert events and events[0]["action"] == "manual_change"
    assert events[0]["old_category_id"] is None
    assert events[0]["new_category_id"] == "102"
    assert events[0]["user_name"] == "reviewer"
    assert events[0]["note"] == "It is makeup"

    with pytest.raises(cat.CategorizationError) as e:
        cat.review_result(r4["id"], action="approve", category_id="555")
    assert str(e.value) == "category_not_found"
    with pytest.raises(cat.CategorizationError) as e:
        cat.review_result(r4["id"], action="bogus")
    assert str(e.value) == "invalid_review_action"

    # Rejecting clears the mapping and keeps it in review.
    rejected = cat.review_result(by_sku["SKU-5"]["id"], action="reject", note="Not a category", user=user)
    assert rejected["status"] == "UNMATCHED"
    assert rejected["category_id"] is None
    assert rejected["method"] == "manual_rejected"
    assert rejected["review_required"] is True
    # Approving a rejected row with no category requires an explicit category.
    with pytest.raises(cat.CategorizationError) as e:
        cat.review_result(rejected["id"], action="approve", category_id="")
    assert str(e.value) == "category_required"
    with pytest.raises(cat.CategorizationError) as e:
        cat.review_result(rejected["id"], action="change", category_id="")
    assert str(e.value) == "category_required"

    # Bulk approve specific rows.
    bulk = cat.bulk_review_results(
        imp["id"], [by_sku["SKU-3"]["id"], by_sku["SKU-5"]["id"]],
        action="approve", category_id="103", note="bulk", user=user,
    )
    assert bulk["updated"] == 2 and not bulk["errors"]
    assert _results_map(imp["id"])["SKU-5"]["status"] == "MANUALLY_APPROVED"

    # Re-running classification never overwrites manual approvals.
    cat.classify_products(imp["id"])
    after = _results_map(imp["id"])
    assert after["SKU-4"]["status"] == "MANUALLY_APPROVED"
    assert after["SKU-4"]["category_id"] == "102"
    assert after["SKU-4"]["note"] == "It is makeup"
    assert after["SKU-5"]["status"] == "MANUALLY_APPROVED"
    assert after["SKU-5"]["category_id"] == "103"


def test_revalidation_flags_approved_missing_category(cat_env):
    cat_a = cat.import_categories(_categories_bytes(), "collection.xlsx", mapping=CATEGORY_MAPPING)
    imp = cat.import_products(_products_bytes(), "products.xlsx", mapping=PRODUCT_MAPPING)
    cat.classify_products(imp["id"], cat_a["id"])
    by_sku = _results_map(imp["id"])
    cat.review_result(by_sku["SKU-4"]["id"], action="change", category_id="103", note="manual 103", user={"username": "u"})

    # New catalog no longer has category 103 (and drops 102 too).
    new_rows = [
        [1, 101, "Skincare", "العناية بالبشرة", "", ""],
        [2, 104, "Fragrance", "عطور", "", ""],
    ]
    cat_b = cat.import_categories(_categories_bytes(new_rows), "collection_v2.xlsx", mapping=CATEGORY_MAPPING)
    assert cat_b["is_active"] is True
    assert cat.get_catalog(cat_a["id"])["is_active"] is False

    run = cat.classify_products(imp["id"], cat_b["id"])
    after = _results_map(imp["id"])
    # Existing valid original ID survives in the new catalog.
    assert after["SKU-1"]["status"] == "AUTO_APPROVED"
    assert after["SKU-1"]["category_id"] == "101"
    # Approved mapping whose category vanished is flagged for re-review, not kept.
    flagged = after["SKU-4"]
    assert flagged["status"] == "PENDING_REVIEW"
    assert flagged["method"] == "revalidation_required"
    assert flagged["category_id"] is None
    assert flagged["review_required"] is True
    assert flagged["reviewed_at"] is None
    assert "approved_category_missing_in_catalog:103" in flagged["reason"]
    audit = cat.list_import_audit(imp["id"], result_id=flagged["id"])
    assert any(a["action"] == "flagged_for_revalidation" for a in audit)
    assert run["summary"]["flagged_revalidation"] >= 1

    # Running revalidation again keeps the flag pending (no silent auto-resolution).
    cat.classify_products(imp["id"], cat_b["id"])
    again = _results_map(imp["id"])["SKU-4"]
    assert again["status"] == "PENDING_REVIEW"
    assert again["method"] == "revalidation_required"
    assert again["category_id"] is None

    # Auto-approved row pointing at a category removed from the catalog is re-evaluated.
    assert after["SKU-2"]["category_id"] != "102"


def test_export_preserves_original_columns_and_appends_new_columns(cat_env):
    cat.import_categories(_categories_bytes(), "collection.xlsx", mapping=CATEGORY_MAPPING)
    imp = cat.import_products(_products_bytes(), "products.xlsx", mapping=PRODUCT_MAPPING)
    cat.classify_products(imp["id"])
    by_sku = _results_map(imp["id"])
    cat.review_result(by_sku["SKU-5"]["id"], action="change", category_id="103", note="confirmed", user={"username": "rev"})

    data_en, fname = cat.export_import_excel(imp["id"], lang="en")
    assert fname == f"category_results_{imp['id']}.xlsx"
    wb = load_workbook(BytesIO(data_en), data_only=False)
    try:
        ws = wb.active
        assert ws.title == "Products"
        headers = [c.value for c in ws[1]]
        assert headers == [
            "SKU", "Product Name EN", "Product Name AR", "Description EN", "Description AR",
            "Ref Collection ID", "Collection Name", "Tags", "Extra Fixed",
            "Category ID", "Category Name", "Match Score", "Method", "Mapping Status",
            "Review Required", "Original Category ID", "Original Category Name",
            "Top Candidates", "Reason / Note", "Reviewed At",
        ]
        assert "Category Path" not in headers
        assert ws.max_row == 7
        # Original columns preserved verbatim for row 1 (SKU-1).
        assert [ws.cell(row=2, column=i).value for i in range(1, 10)] == [
            "SKU-1", "Face Moisturizer", "مرطب وجه", "hydrating cream", "كريم مرطب",
            "101", "Skincare", "face", "FIXED-1",
        ]
        base = 10
        row1 = [ws.cell(row=2, column=base + i).value for i in range(0, 11)]
        assert row1[0] == "101"
        assert ws.cell(row=2, column=base).number_format == "@"
        assert row1[1] == "Skincare"
        assert row1[2] == 1.0
        assert row1[3] == "existing_catalog_id"
        assert row1[4] == "AUTO_APPROVED"
        assert row1[5] == "No"
        assert row1[6] == "101"
        assert row1[7] == "Skincare"
        # Reviewed row (SKU-5 is row 6).
        row5 = [ws.cell(row=6, column=base + i).value for i in range(0, 11)]
        assert row5[0] == "103"
        assert row5[4] == "MANUALLY_APPROVED"
        assert row5[5] == "No"
        assert row5[6] == "999"
        assert "103" in row5[8]
        assert "confirmed" in row5[9]
        assert row5[10]
        # Unmatched row exposes original text and empty category.
        row4 = [ws.cell(row=5, column=base + i).value for i in range(0, 11)]
        assert row4[0] in ("", None)
        assert row4[4] == "UNMATCHED"
        assert row4[5] == "Yes"
        assert row4[6] == "999"
    finally:
        wb.close()

    data_ar, _ = cat.export_import_excel(imp["id"], lang="ar")
    wb = load_workbook(BytesIO(data_ar), data_only=False)
    try:
        ws = wb.active
        assert ws.cell(row=2, column=11).value == "العناية بالبشرة"
        assert ws.cell(row=6, column=11).value == "شامبو"
    finally:
        wb.close()


def test_categorization_api_endpoints(cat_env):
    import app.main as main

    def upload(name: str, data: bytes) -> UploadFile:
        return UploadFile(BytesIO(data), filename=name)

    cinfo = asyncio.run(main.categorization_categories_inspect_api(
        file=upload("collection.xlsx", _categories_bytes()), sheet="", header_row="",
    ))
    assert cinfo["total_rows"] == 5
    catalog = asyncio.run(main.categorization_categories_import_api(
        file=upload("collection.xlsx", _categories_bytes()), sheet="Worksheet", header_row="1",
        mapping='{"id":2,"name_en":3,"name_ar":4}', name="API Catalog",
    ))
    assert catalog["id"] and catalog["is_active"] is True
    listed = main.categorization_categories_list_api(limit=10)
    assert listed["catalogs"][0]["id"] == catalog["id"]
    fetched = main.categorization_categories_get_api(catalog["id"])
    assert len(fetched["items"]) == 3
    assert main.categorization_categories_activate_api(catalog["id"])["is_active"] is True

    pinfo = asyncio.run(main.categorization_products_inspect_api(
        file=upload("products.xlsx", _products_bytes()), sheet="", header_row="",
    ))
    assert pinfo["total_rows"] == 6
    imp = asyncio.run(main.categorization_products_import_api(
        file=upload("products.xlsx", _products_bytes()), sheet="Products", header_row="1",
        mapping=cat._dumps(PRODUCT_MAPPING), name="API Import",
    ))
    import_id = imp["id"]
    assert main.categorization_products_get_api(import_id)["total_rows"] == 6
    assert main.categorization_products_list_api()["imports"][0]["id"] == import_id

    run = main.categorization_products_classify_api(import_id, request=None, body={"catalog_id": catalog["id"]})
    assert run["status"] == "done" and run["total"] == 6
    # Revalidate endpoint delegates to the same classification.
    again = main.categorization_products_revalidate_api(import_id, None, {"catalog_id": catalog["id"]})
    assert again["total"] == 6

    res = main.categorization_products_results_api(import_id, offset=0, limit=20, status="UNMATCHED", search="", review_only=False)
    assert res["total"] == 2
    assert all(r["status"] == "UNMATCHED" for r in res["rows"])
    res_review = main.categorization_products_results_api(import_id, offset=0, limit=20, status="", search="SKU-4", review_only=True)
    assert res_review["total"] == 1
    target = res_review["rows"][0]

    one = main.categorization_result_get_api(target["id"])
    assert one["id"] == target["id"]

    reviewed = main.categorization_result_review_api(
        target["id"], None, {"action": "change", "category_id": "102", "note": "api review"},
    )
    assert reviewed["status"] == "MANUALLY_APPROVED"
    assert reviewed["category_id"] == "102"
    bulk = main.categorization_products_bulk_review_api(
        import_id, None, {"result_ids": [r["id"] for r in res["rows"]], "action": "approve", "category_id": "103"},
    )
    assert bulk["updated"] == 2
    audit = main.categorization_products_audit_api(import_id, result_id=target["id"], limit=50)
    assert any(a["action"] == "manual_change" for a in audit["events"])

    resp = main.categorization_products_export_api(import_id, lang="en")
    assert resp.media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    wb = load_workbook(BytesIO(_collect(resp)), data_only=False)
    try:
        ws = wb.active
        assert ws.max_row == 7
        assert [c.value for c in ws[1]][-11:] == cat.OUTPUT_COLUMNS
    finally:
        wb.close()

    with pytest.raises(HTTPException) as e:
        main.categorization_products_get_api(99999)
    assert e.value.status_code == 404 and e.value.detail == "import_not_found"
    with pytest.raises(HTTPException) as e:
        main.categorization_result_get_api(99999)
    assert e.value.status_code == 404 and e.value.detail == "result_not_found"
    with pytest.raises(HTTPException) as e:
        asyncio.run(main.categorization_products_inspect_api(
            file=upload("bad.xls", b"abc"), sheet="", header_row="",
        ))
    assert e.value.status_code == 400 and e.value.detail == "unsupported_file"
    with pytest.raises(HTTPException) as e:
        main.categorization_result_review_api(target["id"], None, {"action": "approve", "category_id": "nope"})
    assert e.value.status_code == 400 and e.value.detail == "category_not_found"

    assert main.categorization_products_delete_api(import_id) == {"deleted": import_id}
    with pytest.raises(HTTPException) as e:
        main.categorization_products_get_api(import_id)
    assert e.value.status_code == 404
    assert main.categorization_categories_delete_api(catalog["id"]) == {"deleted": catalog["id"]}
    with pytest.raises(HTTPException) as e:
        main.categorization_categories_get_api(catalog["id"])
    assert e.value.status_code == 404


def test_text_normalization_handles_nbsp_and_arabic_variants():
    assert cat_text.normalize_text("  Skin\u00a0 Care \t ") == "Skin Care"
    assert cat_text.normalize_text("Skin\u202fCare") == "Skin Care"
    assert cat_text.normalize_name_key("العِنَايَةُ") == cat_text.normalize_name_key("العنايه")
    assert cat_text.tokenize("Lipstick & Blush 2 pcs") == ["lipstick", "blush"]
    assert cat_text.CategoryClassifier([
        {"category_id": "5", "name_en": "Shampoo", "name_ar": "شامبو"},
    ]).classify({"name_en": "Shampoo bottle"})["category_id"] == "5"
