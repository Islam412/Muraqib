from __future__ import annotations

import copy
import json

import pytest


def _complete_result(row_index: int, sku: str) -> dict:
    return {
        "row_index": row_index,
        "sku": sku,
        "source_url": f"https://www.noon.com/egypt-ar/x/{sku}/p/",
        "image_url": None,
        "url_type": "product_page",
        "domain": "www.noon.com",
        "source_name": "Name",
        "source_price": 100.0,
        "scraped_name": "Name",
        "scraped_description": "Desc",
        "scraped_images": [f"https://cdn.example/{sku}.jpg"],
        "downloaded_images": [{
            "url": f"https://cdn.example/{sku}.jpg",
            "path": f"/tmp/{sku}.jpg",
            "name": f"{sku}.jpg",
        }],
        "name_ar": "اسم",
        "name_en": "Name",
        "desc_ar": "وصف",
        "desc_en": "Desc",
        "marketing_name_ar": "اسم تسويقي",
        "marketing_name_en": "Promo Name",
        "marketing_desc_ar": "وصف تسويقي",
        "marketing_desc_en": "Promo desc",
        "price": 50.0,
        "page_price": 50.0,
        "currency": "EGP",
        "notes": None,
    }


def _insert_job(tmp_db, tmp_path, rows: list[dict], *, summary: dict | None = None, status: str = "done") -> int:
    conn = tmp_db.get_conn()
    job_id = tmp_db.link_job_create(
        conn,
        "links.xlsx",
        str(tmp_path / "links.xlsx"),
        summary or {
            "use_ai": False,
            "total_rows": len(rows),
            "processed": len(rows),
            "ok": len(rows),
            "errors": 0,
        },
    )
    conn.commit()
    for row in rows:
        tmp_db.link_row_upsert(
            conn,
            job_id,
            int(row["row_index"]),
            row.get("sku"),
            row.get("source_url"),
            row.get("image_url"),
            row.get("result") or {},
            row.get("status") or "ok",
            row.get("error"),
        )
    if status != "pending":
        conn.execute("UPDATE link_jobs SET status=? WHERE id=?", (status, job_id))
    conn.commit()
    conn.close()
    return job_id


def test_detect_row_failures_classifies_incomplete_items():
    from app import link_import as li

    result = {
        "row_index": 1,
        "sku": "SKU1",
        "source_url": "https://www.noon.com/egypt-ar/x/N1/p/",
        "url_type": "product_page",
        "page_price": None,
        "price": 953.0,
        "source_price": 953.0,
        "name_ar": "اسم",
        "name_en": "",
        "desc_ar": "",
        "desc_en": "Desc",
        "marketing_name_ar": "",
        "marketing_name_en": "",
        "marketing_desc_ar": "",
        "marketing_desc_en": "",
        "scraped_images": ["https://cdn.example/a.jpg", "https://cdn.example/b.jpg"],
        "downloaded_images": [{"url": "https://cdn.example/a.jpg", "path": "/tmp/a.jpg", "name": "a.jpg"}],
        "page_warning": "html_fetch_failed:ReadTimeout",
        "notes": "html_fetch_failed:ReadTimeout | missing:name_en,desc_ar",
    }
    failures = li.detect_row_failures(result, status="ok", use_ai=True)
    by_stage = {}
    for f in failures:
        by_stage.setdefault(f["stage"], []).append(f)
    assert by_stage["price"][0]["target_key"] == "price:page_price"
    assert by_stage["price"][0]["reason_code"] == "html_fetch_failed"
    assert {f["target"] for f in by_stage["translation"]} == {"name_en", "desc_ar"}
    assert {f["target"] for f in by_stage["marketing"]} == {
        "marketing_name_ar", "marketing_name_en", "marketing_desc_ar", "marketing_desc_en",
    }
    assert len(by_stage["images"]) == 1
    assert by_stage["images"][0]["target"] == "https://cdn.example/b.jpg"
    assert by_stage["images"][0]["reason_code"] == "images_partial"

    no_ai = li.detect_row_failures(result, status="ok", use_ai=False)
    assert all(f["stage"] != "marketing" for f in no_ai)

    image_row = {
        "row_index": 2, "sku": "IMG1", "source_url": "https://cdn.example/x.jpg",
        "url_type": "image_url", "page_price": None,
        "name_ar": "اسم", "name_en": "Name", "desc_ar": "وصف", "desc_en": "Desc",
    }
    assert all(f["stage"] != "price" for f in li.detect_row_failures(image_row, use_ai=False))


def test_sync_link_job_failures_persists_and_resolves_ledger(tmp_db, tmp_path):
    from app import link_import as li
    from app.db import link_failures_list

    incomplete = _complete_result(2, "SKU-BAD")
    incomplete["page_price"] = None
    incomplete["price"] = 900.0
    incomplete["source_price"] = 900.0
    incomplete["name_en"] = ""
    incomplete["notes"] = "html_fetch_failed:ReadTimeout | missing:name_en"
    job_id = _insert_job(
        tmp_db,
        tmp_path,
        [
            {"row_index": 1, "sku": "SKU-OK", "source_url": "https://www.noon.com/x/SKU-OK/p/", "result": _complete_result(1, "SKU-OK")},
            {"row_index": 2, "sku": "SKU-BAD", "source_url": "https://www.noon.com/x/SKU-BAD/p/", "result": incomplete},
        ],
    )

    counts = li.sync_link_job_failures(job_id)
    assert counts["open"] >= 2
    assert counts["rows"] == 1

    conn = tmp_db.get_conn()
    open_rows = link_failures_list(conn, job_id, status="open")
    assert open_rows
    price_fail = next(f for f in open_rows if f["stage"] == "price")
    assert price_fail["row_index"] == 2
    assert price_fail["sku"] == "SKU-BAD"
    assert price_fail["reason_code"] == "html_fetch_failed"
    assert price_fail["attempts"] == 0
    assert price_fail["created_at"]
    conn.close()

    job = li.get_link_job(job_id)
    assert job["summary"]["failed_items_total"] == counts["open"]
    assert job["summary"]["failed_prices"] == 1
    assert job["summary"]["failed_translations"] == 1
    assert job["summary"]["failures_synced"] is True

    # Fix the row and resync: failures are resolved in DB, not deleted.
    fixed = _complete_result(2, "SKU-BAD")
    conn = tmp_db.get_conn()
    tmp_db.link_row_upsert(conn, job_id, 2, "SKU-BAD", fixed["source_url"], None, fixed, "ok", None)
    conn.commit()
    conn.close()
    counts2 = li.sync_link_job_failures(job_id)
    assert counts2["open"] == 0
    assert counts2["resolved"] >= len(open_rows)
    conn = tmp_db.get_conn()
    resolved_rows = link_failures_list(conn, job_id, status="resolved")
    assert len(resolved_rows) >= len(open_rows)
    assert all(r["resolved_at"] for r in resolved_rows)
    conn.close()
    job2 = li.get_link_job(job_id)
    assert job2["summary"]["failed_items_total"] == 0
    assert job2["summary"]["resolved_failures"] == counts2["resolved"]


def test_retry_specific_row_only_fetches_missing_price_and_persists_state(tmp_db, tmp_path, monkeypatch):
    from openpyxl import load_workbook

    from app import link_import as li
    from app.db import link_failures_list

    monkeypatch.setattr(li, "_job_dir", lambda job_id: tmp_path / f"job_{job_id}")
    incomplete = _complete_result(2, "SKU-NOPRICE")
    incomplete["source_price"] = 953.0
    incomplete["price"] = 953.0
    incomplete["page_price"] = None
    incomplete["note_placeholder"] = "keep-me"
    incomplete["page_warning"] = "html_fetch_failed:ReadTimeout"
    incomplete["notes"] = "html_fetch_failed:ReadTimeout | missing:name_en"
    job_id = _insert_job(
        tmp_db,
        tmp_path,
        [
            {"row_index": 1, "sku": "SKU-OK", "source_url": "https://www.noon.com/x/SKU-OK/p/", "result": _complete_result(1, "SKU-OK")},
            {"row_index": 2, "sku": "SKU-NOPRICE", "source_url": "https://www.noon.com/x/SKU-NOPRICE/p/", "result": incomplete},
        ],
        summary={"use_ai": False, "total_rows": 2, "processed": 2, "ok": 2, "errors": 0},
    )
    li.sync_link_job_failures(job_id)
    conn = tmp_db.get_conn()
    row1_before = tmp_db.q1(conn, "SELECT result_json FROM link_rows WHERE job_id=? AND row_index=1", (job_id,))["result_json"]
    conn.close()

    scraped_calls = []
    download_calls = []

    def fake_scrape(url):
        scraped_calls.append(url)
        return {
            "source_url": url,
            "url_type": "product_page",
            "domain": "www.noon.com",
            "scraped_name": "Name",
            "scraped_description": "Desc",
            "scraped_images": [],
            "scraped_price": 95.0,
            "currency": "EGP",
            "extraction_source": "noon_api+html",
            "warning": None,
        }

    monkeypatch.setattr(li, "scrape_product_page", fake_scrape)
    monkeypatch.setattr(li, "download_images", lambda *a, **k: download_calls.append(a) or [])

    result = li.retry_link_job(job_id, only_row_index=2, use_ai=False)
    assert result["status"] == "done"
    assert result["scope"] == "row"
    assert result["retried_rows"] == 1
    assert result["open"] == 0
    assert scraped_calls == ["https://www.noon.com/egypt-ar/x/SKU-NOPRICE/p/"]
    assert download_calls == []

    job = li.get_link_job(job_id)
    rows = {int(r["row_index"]): r for r in job["rows"]}
    assert rows[1]["result_json"] == row1_before
    res2 = rows[2]["result"]
    assert res2["page_price"] == 95.0
    assert res2["price"] == 95.0
    assert res2["currency"] == "EGP"
    assert res2["note_placeholder"] == "keep-me"
    assert res2["notes"] is None
    assert rows[2]["status"] == "ok"
    assert rows[2]["error"] is None

    conn = tmp_db.get_conn()
    resolved = link_failures_list(conn, job_id, status="resolved")
    open_rows = link_failures_list(conn, job_id, status="open")
    assert open_rows == []
    assert len(resolved) == 1
    assert resolved[0]["stage"] == "price"
    assert resolved[0]["attempts"] == 1
    assert resolved[0]["last_attempt_at"]
    assert resolved[0]["resolved_at"]
    conn.close()

    summary = job["summary"]
    assert summary["failed_items_total"] == 0
    assert summary["resolved_failures"] == 1
    assert summary["failures_synced"] is True
    assert summary["retry_count"] == 1
    assert summary["last_retry_scope"] == "row"
    assert summary["last_retry_row"] == 2
    assert summary["phase"] == "completed"
    assert summary["output_xlsx"]
    assert (tmp_path / f"job_{job_id}").exists()

    wb = load_workbook(summary["output_xlsx"], read_only=True)
    ws = wb["Results"]
    rows_ws = list(ws.values)
    headers = list(rows_ws[0])
    out = {dict(zip(headers, r))["sku"]: dict(zip(headers, r)) for r in rows_ws[1:]}
    assert out["SKU-NOPRICE"]["page_price"] == 95.0
    assert out["SKU-NOPRICE"]["price"] == 95.0
    wb.close()

    # A complete row has nothing to retry; no failure attempts are touched.
    with pytest.raises(ValueError, match="no_incomplete_items_for_row"):
        li.retry_link_job(job_id, only_row_index=1, use_ai=False)


def test_job_retry_refreshes_only_incomplete_row_marketing_translation_images(tmp_db, tmp_path, monkeypatch):
    from app import free_translate
    from app import link_import as li
    from app.db import link_failures_list

    monkeypatch.setattr(li, "_job_dir", lambda job_id: tmp_path / f"job_{job_id}")
    bad = _complete_result(2, "SKU-MKT")
    bad["desc_ar"] = ""
    bad["marketing_name_ar"] = ""
    bad["marketing_name_en"] = ""
    bad["marketing_desc_ar"] = ""
    bad["marketing_desc_en"] = ""
    bad["scraped_images"] = ["https://cdn.example/SKU-MKT.jpg", "https://cdn.example/SKU-MKT-2.jpg"]
    bad["notes"] = "ai_error:deepseek:quota | missing:desc_ar,marketing_name_ar,marketing_name_en,marketing_desc_ar,marketing_desc_en"
    job_id = _insert_job(
        tmp_db,
        tmp_path,
        [
            {"row_index": 1, "sku": "SKU-OK", "source_url": "https://www.noon.com/x/SKU-OK/p/", "result": _complete_result(1, "SKU-OK")},
            {"row_index": 2, "sku": "SKU-MKT", "source_url": "https://www.noon.com/x/SKU-MKT/p/", "result": bad},
        ],
        summary={"use_ai": True, "total_rows": 2, "processed": 2, "ok": 2, "errors": 0},
    )
    li.sync_link_job_failures(job_id)
    conn = tmp_db.get_conn()
    row1_before = tmp_db.q1(conn, "SELECT result_json FROM link_rows WHERE job_id=? AND row_index=1", (job_id,))["result_json"]
    conn.close()

    scrape_calls = []
    monkeypatch.setattr(li, "scrape_product_page", lambda url: scrape_calls.append(url) or {"error": "should_not_scrape"})
    monkeypatch.setattr(li, "has_llm", lambda: True)
    llm_calls = []

    def fake_llm(system, payload, image_path=None, purpose=None):
        llm_calls.append(payload)
        return {
            "ai": "ok",
            "provider": "fake",
            "name_ar": "اسم جديد",
            "name_en": "New Name",
            "desc_ar": "وصف من AI",
            "desc_en": "AI desc",
            "marketing_name_ar": "تسويق AR",
            "marketing_name_en": "Promo EN",
            "marketing_desc_ar": "وصف تسويقي AR",
            "marketing_desc_en": "Promo desc EN",
            "confidence": 0.9,
            "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
        }

    monkeypatch.setattr(li, "llm_generate", fake_llm)
    monkeypatch.setattr(free_translate, "translate_long_text", lambda text, src, dst: "وصف مترجم" if dst == "ar" else "Translated desc")

    download_calls = []

    def fake_download(urls, dest_dir, sku, max_images=None):
        download_calls.append(list(urls))
        return [{"url": urls[0], "path": str(tmp_path / "new.jpg"), "name": "new.jpg"}]

    monkeypatch.setattr(li, "download_images", fake_download)

    result = li.retry_link_job(job_id)
    assert result["status"] == "done"
    assert result["scope"] == "job"
    assert result["retried_rows"] == 1
    assert scrape_calls == []
    assert download_calls == [["https://cdn.example/SKU-MKT-2.jpg"]]
    assert len(llm_calls) == 1
    assert llm_calls[0]["source_name"] == "Name"
    assert llm_calls[0]["source_description"] == "Desc"

    job = li.get_link_job(job_id)
    rows = {int(r["row_index"]): r for r in job["rows"]}
    assert rows[1]["result_json"] == row1_before
    res = rows[2]["result"]
    assert res["desc_ar"] == "وصف مترجم"
    assert res["name_ar"] == "اسم"             # existing good values untouched
    assert res["name_en"] == "Name"
    assert res["desc_en"] == "Desc"
    assert res["marketing_name_ar"] == "تسويق AR"
    assert res["marketing_name_en"] == "Promo EN"
    assert res["marketing_desc_ar"] == "وصف تسويقي AR"
    assert res["marketing_desc_en"] == "Promo desc EN"
    assert len(res["downloaded_images"]) == 2
    assert res["downloaded_images"][1]["url"] == "https://cdn.example/SKU-MKT-2.jpg"
    assert res["ai_provider"] == "fake"
    assert res["notes"] is None
    assert rows[2]["status"] == "ok"

    conn = tmp_db.get_conn()
    open_rows = link_failures_list(conn, job_id, status="open")
    resolved = link_failures_list(conn, job_id, status="resolved")
    conn.close()
    assert open_rows == []
    assert len(resolved) == 6  # translation desc_ar + 4 marketing + 1 missing image
    assert all(r["attempts"] == 1 for r in resolved)

    summary = job["summary"]
    assert summary["failed_items_total"] == 0
    assert summary["resolved_failures"] == 6
    assert summary["retry_count"] == 1
    assert summary["last_retry_scope"] == "job"
    assert summary["last_retry_ai_calls"] == 1
    assert summary["last_retry_tokens"]["total_tokens"] == 30
    assert summary["total_tokens"] == 30


def test_retry_keeps_failure_open_and_increments_attempts_until_resolved(tmp_db, tmp_path, monkeypatch):
    from app import link_import as li
    from app.db import link_failures_list

    monkeypatch.setattr(li, "_job_dir", lambda job_id: tmp_path / f"job_{job_id}")
    bad = _complete_result(1, "SKU-FAIL")
    bad["page_price"] = None
    bad["price"] = 953.0
    bad["source_price"] = 953.0
    bad["page_warning"] = "html_fetch_failed:ReadTimeout"
    bad["notes"] = "html_fetch_failed:ReadTimeout"
    job_id = _insert_job(
        tmp_db,
        tmp_path,
        [{"row_index": 1, "sku": "SKU-FAIL", "source_url": "https://www.noon.com/x/SKU-FAIL/p/", "result": bad}],
        summary={"use_ai": False, "total_rows": 1, "processed": 1, "ok": 1, "errors": 0},
    )
    li.sync_link_job_failures(job_id)

    calls = []

    def failing_scrape(url):
        calls.append(url)
        return {"source_url": url, "url_type": "product_page", "error": "fetch_failed:ReadTimeout"}

    monkeypatch.setattr(li, "scrape_product_page", failing_scrape)
    r1 = li.retry_link_job(job_id, only_row_index=1, use_ai=False)
    r2 = li.retry_link_job(job_id, only_row_index=1, use_ai=False)
    assert r1["retried_rows"] == 1 and r2["retried_rows"] == 1
    assert len(calls) == 2

    conn = tmp_db.get_conn()
    open_rows = link_failures_list(conn, job_id, status="open")
    assert len(open_rows) == 1
    assert open_rows[0]["stage"] == "price"
    assert open_rows[0]["attempts"] == 2
    assert open_rows[0]["last_attempt_at"]
    conn.close()
    job = li.get_link_job(job_id)
    row = job["rows"][0]
    assert row["result"]["page_price"] is None
    assert row["result"]["price"] == 953.0
    assert row["result"]["scrape_error"] == "fetch_failed:ReadTimeout"
    assert "fetch_failed:ReadTimeout" in (row["result"]["notes"] or "")
    assert job["summary"]["failed_items_total"] == 1
    assert job["summary"]["failed_prices"] == 1

    monkeypatch.setattr(li, "scrape_product_page", lambda url: {
        "source_url": url, "url_type": "product_page", "scraped_price": 129.0,
        "currency": "EGP", "extraction_source": "noon_html", "warning": None,
    })
    r3 = li.retry_link_job(job_id, only_row_index=1, use_ai=False)
    assert r3["open"] == 0
    conn = tmp_db.get_conn()
    resolved = link_failures_list(conn, job_id, status="resolved")
    conn.close()
    assert len(resolved) == 1 and resolved[0]["attempts"] == 3
    row = li.get_link_job(job_id)["rows"][0]
    assert row["result"]["page_price"] == 129.0
    assert row["result"]["price"] == 129.0


def test_retry_queue_api_and_rows_expose_failures(tmp_db, tmp_path, monkeypatch):
    from fastapi import HTTPException

    import app.main as main
    from app import link_import as li

    monkeypatch.setattr(li, "_job_dir", lambda job_id: tmp_path / f"job_{job_id}")
    bad = _complete_result(2, "SKU-API")
    bad["page_price"] = None
    bad["price"] = 500.0
    bad["source_price"] = 500.0
    bad["page_warning"] = "html_fetch_failed:ReadTimeout"
    bad["notes"] = "html_fetch_failed:ReadTimeout"
    job_id = _insert_job(
        tmp_db,
        tmp_path,
        [
            {"row_index": 1, "sku": "SKU-OK", "source_url": "https://www.noon.com/x/SKU-OK/p/", "result": _complete_result(1, "SKU-OK")},
            {"row_index": 2, "sku": "SKU-API", "source_url": "https://www.noon.com/x/SKU-API/p/", "result": bad},
        ],
        summary={"use_ai": False, "total_rows": 2, "processed": 2, "ok": 2, "errors": 0},
    )
    li.sync_link_job_failures(job_id)

    rows_api = main.get_link_job_rows(job_id, 0, 10)
    by_idx = {r["row_index"]: r for r in rows_api["rows"]}
    assert by_idx[1]["failed_items"] == 0 and by_idx[1]["retryable"] is False
    assert by_idx[2]["failed_items"] == 1 and by_idx[2]["retryable"] is True
    assert by_idx[2]["failures"][0]["stage"] == "price"
    assert by_idx[2]["failures"][0]["reason_code"] == "html_fetch_failed"

    failures_api = main.get_link_job_failures(job_id)
    assert failures_api["counts"]["open"] == 1
    assert failures_api["failures"][0]["stage"] == "price"

    class FakeBackground:
        def __init__(self):
            self.tasks = []

        def add_task(self, fn, *args, **kwargs):
            self.tasks.append((fn, args, kwargs))

    bg = FakeBackground()
    with pytest.raises(HTTPException) as exc:
        main.retry_link_row_api(job_id, 1, bg)
    assert exc.value.status_code == 400

    bg_row = FakeBackground()
    resp = main.retry_link_row_api(job_id, 2, bg_row)
    assert resp["status"] == "queued" and resp["scope"] == "row" and resp["row_index"] == 2
    assert bg_row.tasks[0][0] is li.retry_link_job
    assert bg_row.tasks[0][1] == (job_id, 2, None, None)
    queued_job = li.get_link_job(job_id)
    assert queued_job["status"] == "running"
    assert queued_job["summary"]["phase"] == "retry_queued"
    assert queued_job["summary"]["retry_total"] == 1
    assert queued_job["summary"]["retry_processed"] == 0

    # While queued/running, a second retry is rejected both by helper and API.
    with pytest.raises(ValueError, match="job_running"):
        li.queue_link_retry(job_id)
    with pytest.raises(HTTPException) as exc2:
        main.retry_link_job_api(job_id, FakeBackground())
    assert exc2.value.status_code == 409

    # The queued retry can run (as the background task would).
    monkeypatch.setattr(li, "scrape_product_page", lambda url: {
        "source_url": url, "url_type": "product_page", "scraped_price": 77.0,
        "currency": "EGP", "extraction_source": "noon_html", "warning": None,
    })
    done = li.retry_link_job(job_id, 2, None, None)
    assert done["open"] == 0
    job = li.get_link_job(job_id)
    assert job["status"] == "done"
    assert job["summary"]["last_retry_row"] == 2
    assert job["summary"]["retry_total"] == 1
    assert job["summary"]["retry_processed"] == 1

    # Nothing left to retry.
    with pytest.raises(ValueError, match="no_incomplete_items"):
        li.queue_link_retry(job_id)
    with pytest.raises(HTTPException) as exc3:
        main.retry_link_job_api(job_id, FakeBackground())
    assert exc3.value.status_code == 400


def test_retry_propagates_to_dedup_duplicate_row_and_keeps_counts(tmp_db, tmp_path, monkeypatch):
    from app import link_import as li

    monkeypatch.setattr(li, "_job_dir", lambda job_id: tmp_path / f"job_{job_id}")
    primary = _complete_result(1, "SKU-DUP")
    primary["page_price"] = None
    primary["price"] = 300.0
    primary["source_price"] = 300.0
    primary["notes"] = "html_fetch_failed:ReadTimeout"
    dup = copy.deepcopy(primary)
    dup["row_index"] = 2
    dup["dedup_of_row_index"] = 1
    dup["notes"] = "html_fetch_failed:ReadTimeout | dedup:copied_from_row:1"
    job_id = _insert_job(
        tmp_db,
        tmp_path,
        [
            {"row_index": 1, "sku": "SKU-DUP", "source_url": "https://www.noon.com/x/SKU-DUP/p/", "result": primary},
            {"row_index": 2, "sku": "SKU-DUP", "source_url": "https://www.noon.com/x/SKU-DUP/p/", "result": dup},
        ],
        summary={"use_ai": False, "total_rows": 2, "processed": 2, "ok": 2, "errors": 0, "deduped": 1},
    )
    counts = li.sync_link_job_failures(job_id)
    assert counts["open"] == 1
    assert counts["rows"] == 1

    monkeypatch.setattr(li, "scrape_product_page", lambda url: {
        "source_url": url, "url_type": "product_page", "scraped_price": 88.0,
        "currency": "EGP", "extraction_source": "noon_html", "warning": None,
    })
    result = li.retry_link_job(job_id, only_row_index=2, use_ai=False)
    assert result["retried_rows"] == 1
    job = li.get_link_job(job_id)
    rows = {int(r["row_index"]): r for r in job["rows"]}
    assert rows[1]["result"]["page_price"] == 88.0
    assert rows[2]["result"]["page_price"] == 88.0
    assert rows[2]["result"]["row_index"] == 2
    assert rows[2]["result"]["dedup_of_row_index"] == 1
    assert "dedup:copied_from_row:1" in (rows[2]["result"]["notes"] or "")
    assert job["summary"]["failed_items_total"] == 0


def _write_links_xlsx(path, count: int = 2) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["SKU", "Product URL", "Product Name", "Price"])
    for i in range(1, count + 1):
        ws.append([
            f"SKU-{i}",
            f"https://www.noon.com/egypt-ar/x/SKU-{i}/p/",
            f"Old Name {i}",
            10 * i,
        ])
    wb.save(path)


def _patch_full_retry_env(monkeypatch, tmp_path, li, scrape_calls):
    monkeypatch.setattr(li, "_job_dir", lambda job_id: tmp_path / f"job_{job_id}")

    def fake_scrape(url):
        scrape_calls.append(url)
        idx = 1 if "SKU-1" in url else 2
        return {
            "source_url": url,
            "url_type": "product_page",
            "domain": "www.noon.com",
            "scraped_name": f"New Name {idx}",
            "scraped_description": f"New description {idx}",
            "scraped_images": [],
            "scraped_price": 100.0 + idx * 55.0,
            "currency": "EGP",
            "extraction_source": "noon_api+html",
            "warning": None,
        }

    monkeypatch.setattr(li, "scrape_product_page", fake_scrape)
    monkeypatch.setattr(li, "download_images", lambda *a, **k: [])
    monkeypatch.setattr(li, "has_llm", lambda: False)
    monkeypatch.setattr(li, "_translate_name", lambda name: {"name_en": "English Name", "name_ar": "اسم عربي"})
    import app.free_translate as free_translate
    monkeypatch.setattr(free_translate, "translate_long_text", lambda text, src, dst: "وصف مترجم" if dst == "ar" else "Translated desc")


def test_full_job_retry_reruns_all_rows_and_logs_history(tmp_db, tmp_path, monkeypatch):
    from app import link_import as li
    from app.db import link_failures_list, link_retry_events_list

    xlsx = tmp_path / "links.xlsx"
    _write_links_xlsx(xlsx, 2)
    scrape_calls = []
    _patch_full_retry_env(monkeypatch, tmp_path, li, scrape_calls)

    old1 = _complete_result(2, "SKU-1")
    old1["page_price"] = None
    old1["price"] = 10.0
    old1["old_marker"] = "will-be-replaced"
    old1["notes"] = "missing_page_price"
    old2 = _complete_result(3, "SKU-2")
    old2["page_price"] = 20.0
    old2["price"] = 20.0
    job_id = _insert_job(
        tmp_db,
        tmp_path,
        [
            {"row_index": 2, "sku": "SKU-1", "source_url": "https://www.noon.com/egypt-ar/x/SKU-1/p/", "result": old1},
            {"row_index": 3, "sku": "SKU-2", "source_url": "https://www.noon.com/egypt-ar/x/SKU-2/p/", "result": old2},
        ],
        summary={
            "use_ai": False,
            "limit": None,
            "total_rows": 2,
            "processed": 2,
            "ok": 2,
            "errors": 0,
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
            "retry_count": 2,
            "phase": "completed",
        },
    )
    li.sync_link_job_failures(job_id)
    assert len(link_failures_list(tmp_db.get_conn(), job_id, status="open")) == 1

    queued = li.queue_link_retry(job_id, full=True)
    assert queued["scope"] == "full" and queued["full"] is True
    assert queued["event_id"]
    assert queued["target_rows"] == [2, 3]
    job_q = li.get_link_job(job_id)
    assert job_q["status"] == "running"
    assert job_q["summary"]["phase"] == "retry_queued"
    assert job_q["summary"]["retry_scope"] == "full"

    with pytest.raises(ValueError, match="job_running"):
        li.queue_link_retry(job_id, full=True)

    result = li.retry_link_job(job_id, full=True)
    assert result["scope"] == "full"
    assert result["status"] == "done"
    assert result["retried_rows"] == 2
    assert result["event_id"] == queued["event_id"]
    assert sorted(scrape_calls) == [
        "https://www.noon.com/egypt-ar/x/SKU-1/p/",
        "https://www.noon.com/egypt-ar/x/SKU-2/p/",
    ]

    job = li.get_link_job(job_id)
    rows = {int(r["row_index"]): r for r in job["rows"]}
    assert set(rows) == {2, 3}
    assert rows[2]["result"]["page_price"] == 155.0
    assert rows[2]["result"]["price"] == 155.0
    assert rows[2]["result"]["scraped_name"] == "New Name 1"
    assert rows[2]["result"]["name_ar"] == "اسم عربي"
    assert rows[2]["result"]["desc_ar"] == "وصف مترجم"
    assert "old_marker" not in rows[2]["result"]
    assert rows[3]["result"]["page_price"] == 210.0
    assert rows[3]["result"]["price"] == 210.0
    assert rows[2]["status"] == "ok" and rows[3]["status"] == "ok"

    summary = job["summary"]
    assert job["status"] == "done"
    assert summary["phase"] == "completed"
    assert summary["retry_count"] == 3
    assert summary["last_retry_scope"] == "full"
    assert summary["last_retry_rows"] == 2
    assert summary["total_tokens"] == 15  # previous accumulated tokens kept (run used 0 AI)
    assert summary["prompt_tokens"] == 10
    assert summary["failed_items_total"] == 0
    assert summary["output_xlsx"] and (tmp_path / f"job_{job_id}").exists()

    conn = tmp_db.get_conn()
    assert link_failures_list(conn, job_id, status="open") == []
    events = link_retry_events_list(conn, job_id)
    conn.close()
    assert len(events) == 1
    ev = events[0]
    assert ev["id"] == queued["event_id"]
    assert ev["scope"] == "full"
    assert ev["status"] == "done"
    assert ev["retried_rows"] == 2
    assert ev["failures_before"] == 1
    assert ev["failures_after"] == 0
    assert ev["requested_at"] and ev["finished_at"]


def test_full_job_retry_api_and_global_history_reopen(tmp_db, tmp_path, monkeypatch):
    from fastapi import HTTPException

    import app.main as main
    from app import link_import as li

    xlsx = tmp_path / "links.xlsx"
    _write_links_xlsx(xlsx, 2)
    scrape_calls = []
    _patch_full_retry_env(monkeypatch, tmp_path, li, scrape_calls)
    complete1 = _complete_result(2, "SKU-1")
    complete2 = _complete_result(3, "SKU-2")
    job_id = _insert_job(
        tmp_db,
        tmp_path,
        [
            {"row_index": 2, "sku": "SKU-1", "source_url": complete1["source_url"], "result": complete1},
            {"row_index": 3, "sku": "SKU-2", "source_url": complete2["source_url"], "result": complete2},
        ],
        summary={
            "use_ai": False,
            "limit": None,
            "total_rows": 2,
            "processed": 2,
            "ok": 2,
            "errors": 0,
        },
    )
    li.sync_link_job_failures(job_id)

    class FakeBackground:
        def __init__(self):
            self.tasks = []

        def add_task(self, fn, *args, **kwargs):
            self.tasks.append((fn, args, kwargs))

    # Normal "missing items" retry has nothing to do for a complete job.
    with pytest.raises(HTTPException) as exc0:
        main.retry_link_job_api(job_id, FakeBackground())
    assert exc0.value.status_code == 400

    # Full job retry is always available for a finished job.
    bg = FakeBackground()
    queued = main.retry_link_job_full_api(job_id, bg)
    assert queued["status"] == "queued"
    assert queued["scope"] == "full"
    assert queued["full"] is True
    assert queued["event_id"]
    assert bg.tasks[0][0] is li.retry_link_job
    assert bg.tasks[0][1] == (job_id, None, None, None, True)
    with pytest.raises(HTTPException) as exc1:
        main.retry_link_job_full_api(job_id, FakeBackground())
    assert exc1.value.status_code == 409

    done = li.retry_link_job(job_id, full=True)
    assert done["scope"] == "full" and done["open"] == 0

    # Reopen the retried job from the history/log: job API, rows API and retry events.
    job_api = main.get_link_job_api(job_id)
    assert job_api["status"] == "done"
    assert job_api["summary"]["last_retry_scope"] == "full"
    assert job_api["summary"]["retry_count"] == 1
    rows_api = main.get_link_job_rows(job_id, 0, 10)
    assert rows_api["total"] == 2
    assert {r["page_price"] for r in rows_api["rows"]} == {155.0, 210.0}

    retries = main.get_link_job_retries(job_id)
    assert len(retries["events"]) == 1
    assert retries["events"][0]["scope"] == "full"
    assert retries["events"][0]["status"] == "done"

    log = main.list_link_retries(limit=50)
    mine = [e for e in log["events"] if e["job_id"] == job_id]
    assert len(mine) == 1
    assert mine[0]["job"]["id"] == job_id
    assert mine[0]["job"]["status"] == "done"
    assert mine[0]["job"]["input_name"] == "links.xlsx"
    assert mine[0]["job"]["retry_count"] == 1

    # Missing original upload -> clear 400 error (cannot rerun the full job).
    conn = tmp_db.get_conn()
    missing_id = tmp_db.link_job_create(
        conn, "gone.xlsx", str(tmp_path / "does_not_exist.xlsx"),
        {"use_ai": False, "total_rows": 0},
    )
    conn.execute("UPDATE link_jobs SET status='done' WHERE id=?", (missing_id,))
    conn.commit()
    conn.close()
    with pytest.raises(HTTPException) as exc2:
        main.retry_link_job_full_api(missing_id, FakeBackground())
    assert exc2.value.status_code == 400
    assert "missing" in str(exc2.value.detail).lower()


def test_retry_events_log_records_normal_job_and_row_retries(tmp_db, tmp_path, monkeypatch):
    from fastapi import HTTPException

    import app.main as main
    from app import link_import as li

    monkeypatch.setattr(li, "_job_dir", lambda job_id: tmp_path / f"job_{job_id}")
    bad = _complete_result(1, "SKU-LOG")
    bad["page_price"] = None
    bad["price"] = 953.0
    bad["source_price"] = 953.0
    bad["notes"] = "html_fetch_failed:ReadTimeout"
    job_id = _insert_job(
        tmp_db,
        tmp_path,
        [{"row_index": 1, "sku": "SKU-LOG", "source_url": bad["source_url"], "result": bad}],
        summary={"use_ai": False, "total_rows": 1, "processed": 1, "ok": 1, "errors": 0},
    )
    li.sync_link_job_failures(job_id)
    monkeypatch.setattr(li, "scrape_product_page", lambda url: {
        "source_url": url, "url_type": "product_page", "scraped_price": 99.0,
        "currency": "EGP", "extraction_source": "noon_html", "warning": None,
    })

    # Row retry through the API queue (background task simulated directly).
    class FakeBackground:
        def __init__(self):
            self.tasks = []

        def add_task(self, fn, *args, **kwargs):
            self.tasks.append((fn, args, kwargs))

    bg = FakeBackground()
    resp = main.retry_link_row_api(job_id, 1, bg)
    assert resp["scope"] == "row" and resp["event_id"]
    fn, args, kwargs = bg.tasks[0]
    fn(*args, **kwargs)
    events = main.get_link_job_retries(job_id)["events"]
    assert len(events) == 1
    assert events[0]["scope"] == "row"
    assert events[0]["row_index"] == 1
    assert events[0]["status"] == "done"
    assert events[0]["failures_before"] == 1
    assert events[0]["failures_after"] == 0

    # Make it incomplete again and run a job-level missing-items retry.
    conn = tmp_db.get_conn()
    again = _complete_result(1, "SKU-LOG")
    again["page_price"] = None
    again["price"] = 953.0
    again["notes"] = "html_fetch_failed:ReadTimeout"
    tmp_db.link_row_upsert(conn, job_id, 1, "SKU-LOG", again["source_url"], None, again, "ok", None)
    conn.execute("UPDATE link_jobs SET status='done', summary_json=json_set(summary_json, '$.failures_synced', json('false')) WHERE id=?", (job_id,))
    conn.commit()
    conn.close()
    li.sync_link_job_failures(job_id)

    bg2 = FakeBackground()
    resp2 = main.retry_link_job_api(job_id, bg2)
    assert resp2["scope"] == "job" and resp2["event_id"]
    fn, args, kwargs = bg2.tasks[0]
    fn(*args, **kwargs)
    events = main.get_link_job_retries(job_id)["events"]
    assert len(events) == 2
    assert events[0]["scope"] == "job" and events[0]["status"] == "done"
    assert events[0]["failures_before"] == 1 and events[0]["failures_after"] == 0
    log = main.list_link_retries(limit=50)
    scopes = [e["scope"] for e in log["events"] if e["job_id"] == job_id]
    assert scopes == ["job", "row"]
