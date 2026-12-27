from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest


def _write_links_xlsx(path: Path, count: int = 4) -> None:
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


class _FakeBackground:
    def __init__(self):
        self.tasks = []

    def add_task(self, fn, *args, **kwargs):
        self.tasks.append((fn, args, kwargs))


def _patch_pipeline(monkeypatch, tmp_path, li, scrape_calls):
    monkeypatch.setattr(li, "LINK_JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setenv("LINK_CONCURRENCY", "4")

    def fake_scrape(url):
        scrape_calls.append(url)
        idx = url.rsplit("SKU-", 1)[-1].split("/", 1)[0] if "SKU-" in url else "x"
        return {
            "source_url": url,
            "url_type": "product_page",
            "domain": "www.noon.com",
            "scraped_name": f"New Name {idx}",
            "scraped_description": f"New description {idx}",
            "scraped_images": [],
            "scraped_price": 100.0 + int(idx) * 10.0 if idx.isdigit() else 50.0,
            "currency": "EGP",
            "extraction_source": "noon_api+html",
            "warning": None,
        }

    monkeypatch.setattr(li, "scrape_product_page", fake_scrape)
    monkeypatch.setattr(li, "download_images", lambda *a, **k: [])
    monkeypatch.setattr(li, "has_llm", lambda: False)
    monkeypatch.setattr(li, "_translate_name", lambda name: {"name_en": "English Name", "name_ar": "اسم عربي"})
    import app.free_translate as free_translate

    monkeypatch.setattr(
        free_translate,
        "translate_long_text",
        lambda text, src, dst: "وصف مترجم" if dst == "ar" else "Translated desc",
    )


def _wait_rows(li, job_id: int, minimum: int, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    job = li.get_link_job(job_id) or {}
    while time.time() < deadline:
        job = li.get_link_job(job_id) or {}
        if len(job.get("rows") or []) >= minimum:
            return job
        time.sleep(0.02)
    return job


def test_pause_cancel_paused_and_resume_run_job(tmp_db, tmp_path, monkeypatch):
    import app.main as main
    from app import link_import as li

    scrape_calls = []
    _patch_pipeline(monkeypatch, tmp_path, li, scrape_calls)

    xlsx = tmp_path / "links.xlsx"
    _write_links_xlsx(xlsx, 4)
    created = li.create_link_job(xlsx)
    job_id = int(created["job_id"])

    gate = threading.Event()
    blocked_lock = threading.Lock()
    blocked = {"n": 0, "ready": threading.Event()}
    orig_prepare = li._prepare_link_row

    def gated_prepare(job_dir, row, use_ai):
        sku = str(row.get("sku") or "")
        if sku in {"SKU-3", "SKU-4"}:
            with blocked_lock:
                blocked["n"] += 1
                if blocked["n"] >= 2:
                    blocked["ready"].set()
            gate.wait(5)
        return orig_prepare(job_dir, row, use_ai)

    monkeypatch.setattr(li, "_prepare_link_row", gated_prepare)

    result_box = {}

    def worker():
        try:
            result_box["result"] = li.run_link_job(job_id, None, False, None)
        except Exception as e:  # pragma: no cover - surfaced via assertion
            result_box["error"] = e

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    assert blocked["ready"].wait(5), "blocked rows did not start"
    job = _wait_rows(li, job_id, 2)
    assert len(job["rows"]) == 2
    first_results = {int(r["row_index"]): r["result"] for r in job["rows"]}

    paused = main.pause_link_job_api(job_id)
    assert paused["status"] == "pausing"
    gate.set()
    t.join(5)
    assert not t.is_alive()
    assert "error" not in result_box, result_box.get("error")
    assert result_box["result"]["status"] == "paused"

    job = li.get_link_job(job_id)
    assert job["status"] == "paused"
    summary = job["summary"]
    assert summary["phase"] == "paused"
    assert summary["paused_from"] == "run"
    assert summary["paused_at"]
    assert summary["processed"] == 2
    assert summary["ok"] == 2
    assert len(job["rows"]) == 2
    assert summary["output_xlsx"] and Path(summary["output_xlsx"]).exists()
    # The two already-processed rows keep their original saved results.
    assert {int(r["row_index"]): r["result"] for r in job["rows"]} == first_results

    # Pausing again is idempotent; retries are blocked while paused.
    assert main.pause_link_job_api(job_id)["status"] == "paused"
    with pytest.raises(ValueError, match="job_paused"):
        li.queue_link_retry(job_id)

    # Cancel on a paused job finalizes immediately (no worker is running).
    cancelled = main.cancel_link_job_api(job_id)
    assert cancelled["status"] == "cancelled"
    job = li.get_link_job(job_id)
    assert job["status"] == "cancelled"
    assert job["summary"]["phase"] == "cancelled"
    assert job["summary"]["cancelled_at"]
    assert job["summary"]["processed"] == 2
    assert {int(r["row_index"]): r["result"] for r in job["rows"]} == first_results

    # Resume from cancelled: only remaining rows run, existing rows are kept.
    bg = _FakeBackground()
    resp = main.resume_link_job_api(job_id, bg)
    assert resp["status"] == "running"
    assert resp["job_type"] is None
    assert len(bg.tasks) == 1
    fn, args, kwargs = bg.tasks[0]
    assert fn is li.resume_link_job
    assert args == (job_id, None)
    done = fn(*args, **kwargs)
    assert done["status"] == "done"

    job = li.get_link_job(job_id)
    assert job["status"] == "done"
    summary = job["summary"]
    assert summary["phase"] == "completed"
    assert summary["processed"] == 4
    assert summary["ok"] == 4
    assert summary["paused_from"] is None
    assert len(job["rows"]) == 4
    after = {int(r["row_index"]): r["result"] for r in job["rows"]}
    for ri, prev in first_results.items():
        assert after[ri] == prev
    # Every row is scraped at least once; in-flight futures blocked during the
    # pause may finish their scrape after release, but their results are discarded
    # and the resumed run re-scrapes them.
    assert set(scrape_calls) == {
        f"https://www.noon.com/egypt-ar/x/SKU-{i}/p/" for i in range(1, 5)
    }
    assert len(scrape_calls) <= 6
    assert summary["output_xlsx"] and Path(summary["output_xlsx"]).exists()


def test_cancel_running_job_stops_early_and_resumes(tmp_db, tmp_path, monkeypatch):
    import app.main as main
    from app import link_import as li

    scrape_calls = []
    _patch_pipeline(monkeypatch, tmp_path, li, scrape_calls)

    xlsx = tmp_path / "links.xlsx"
    _write_links_xlsx(xlsx, 4)
    job_id = int(li.create_link_job(xlsx)["job_id"])

    gate = threading.Event()
    blocked_lock = threading.Lock()
    blocked = {"n": 0, "ready": threading.Event()}
    orig_prepare = li._prepare_link_row

    def gated_prepare(job_dir, row, use_ai):
        sku = str(row.get("sku") or "")
        if sku in {"SKU-3", "SKU-4"}:
            with blocked_lock:
                blocked["n"] += 1
                if blocked["n"] >= 2:
                    blocked["ready"].set()
            gate.wait(5)
        return orig_prepare(job_dir, row, use_ai)

    monkeypatch.setattr(li, "_prepare_link_row", gated_prepare)
    result_box = {}

    def worker():
        try:
            result_box["result"] = li.run_link_job(job_id, None, False, None)
        except Exception as e:  # pragma: no cover
            result_box["error"] = e

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    assert blocked["ready"].wait(5)
    job = _wait_rows(li, job_id, 2)
    assert len(job["rows"]) == 2

    resp = main.cancel_link_job_api(job_id)
    assert resp["status"] == "cancelling"
    gate.set()
    t.join(5)
    assert not t.is_alive()
    assert "error" not in result_box, result_box.get("error")
    assert result_box["result"]["status"] == "cancelled"

    job = li.get_link_job(job_id)
    assert job["status"] == "cancelled"
    assert job["summary"]["phase"] == "cancelled"
    assert job["summary"]["processed"] == 2
    assert len(job["rows"]) == 2

    # Cancelled jobs can be resumed later (missing rows continue).
    done = li.queue_link_resume(job_id)
    assert done["status"] == "running"
    res = li.resume_link_job(job_id)
    assert res["status"] == "done"
    job = li.get_link_job(job_id)
    assert job["status"] == "done"
    assert job["summary"]["processed"] == 4
    assert len(job["rows"]) == 4


def test_retry_pause_and_resume_keeps_progress_and_event(tmp_db, tmp_path, monkeypatch):
    import app.main as main
    from app import link_import as li
    from app.db import link_failures_list, link_retry_events_list

    monkeypatch.setattr(li, "LINK_JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(li, "download_images", lambda *a, **k: [])
    monkeypatch.setattr(li, "_translate_name", lambda name: {"name_en": "English Name", "name_ar": "اسم عربي"})
    import app.free_translate as free_translate
    import app.main as main

    monkeypatch.setattr(free_translate, "translate_long_text", lambda text, src, dst: "وصف مترجم" if dst == "ar" else "Translated desc")

    xlsx = tmp_path / "links.xlsx"
    _write_links_xlsx(xlsx, 3)
    conn = tmp_db.get_conn()
    job_id = tmp_db.link_job_create(conn, "links.xlsx", str(xlsx), {
        "use_ai": False, "total_rows": 3, "processed": 3, "ok": 3, "errors": 0, "dir": "retry-job",
    })
    conn.commit()
    for i in range(1, 4):
        ri = i + 1
        res = {
            "row_index": ri,
            "sku": f"SKU-{i}",
            "source_url": f"https://www.noon.com/egypt-ar/x/SKU-{i}/p/",
            "image_url": None,
            "url_type": "product_page",
            "domain": "www.noon.com",
            "source_name": f"Old Name {i}",
            "source_price": 10.0 * i,
            "scraped_name": f"Old Name {i}",
            "scraped_description": "Old description",
            "scraped_images": [],
            "downloaded_images": [],
            "name_ar": "اسم",
            "name_en": "Name",
            "desc_ar": "وصف",
            "desc_en": "Desc",
            "price": 10.0 * i,
            "page_price": None,
            "notes": "html_fetch_failed:ReadTimeout",
            "page_warning": "html_fetch_failed:ReadTimeout",
        }
        tmp_db.link_row_upsert(conn, job_id, ri, f"SKU-{i}", res["source_url"], None, res, "ok", None)
    conn.execute("UPDATE link_jobs SET status='done' WHERE id=?", (job_id,))
    conn.commit()
    conn.close()
    li.sync_link_job_failures(job_id)

    scrape_calls = []

    def fake_scrape(url):
        scrape_calls.append(url)
        idx = int(url.split("SKU-")[1].split("/")[0])
        # Pause right after the second retried row is scraped; it still finishes
        # and persists, then the retry loop stops before the third row.
        if idx == 2:
            li.pause_link_job(job_id)
        return {
            "source_url": url,
            "url_type": "product_page",
            "domain": "www.noon.com",
            "scraped_name": f"New Name {idx}",
            "scraped_description": "New description",
            "scraped_images": [],
            "scraped_price": 100.0 + idx,
            "currency": "EGP",
            "extraction_source": "noon_html",
            "warning": None,
        }

    monkeypatch.setattr(li, "scrape_product_page", fake_scrape)

    paused = li.retry_link_job(job_id, None, use_ai=False)
    assert paused["status"] == "paused"
    assert paused["retried_rows"] == 2
    job = li.get_link_job(job_id)
    assert job["status"] == "paused"
    summary = job["summary"]
    assert summary["phase"] == "paused"
    assert summary["paused_from"] == "retry"
    assert summary["retry_scope"] == "job"
    assert summary["retry_total"] == 3
    assert summary["retry_processed"] == 2
    assert summary["retry_partial"]["rows"] == 2
    assert len(scrape_calls) == 2
    rows = {int(r["row_index"]): r for r in job["rows"]}
    assert rows[2]["result"]["page_price"] == 101.0
    assert rows[3]["result"]["page_price"] == 102.0
    assert rows[4]["result"]["page_price"] is None
    conn = tmp_db.get_conn()
    open_failures = link_failures_list(conn, job_id, status="open")
    conn.close()
    assert len(open_failures) == 1 and open_failures[0]["row_index"] == 4

    bg = _FakeBackground()
    resp = main.resume_link_job_api(job_id, bg)
    assert resp["status"] == "running"
    assert len(bg.tasks) == 1
    fn, args, kwargs = bg.tasks[0]
    assert fn is li.resume_link_job
    done = fn(*args, **kwargs)
    assert done["status"] == "done"

    job = li.get_link_job(job_id)
    assert job["status"] == "done"
    summary = job["summary"]
    assert summary["phase"] == "completed"
    assert summary["retry_count"] == 1
    assert summary["retry_total"] == 3
    assert summary["retry_processed"] == 3
    assert summary["last_retry_rows"] == 1
    assert summary["last_retry_scope"] == "job"
    assert summary["paused_from"] is None
    assert summary["retry_partial"] is None
    rows = {int(r["row_index"]): r for r in job["rows"]}
    assert rows[4]["result"]["page_price"] == 103.0
    assert len(scrape_calls) == 3
    conn = tmp_db.get_conn()
    assert link_failures_list(conn, job_id, status="open") == []
    events = link_retry_events_list(conn, job_id)
    conn.close()
    assert len(events) == 1
    assert events[0]["status"] == "done"
    assert events[0]["retried_rows"] == 3
    assert events[0]["failures_after"] == 0


def test_pause_and_resume_website_job_preserves_job_type(tmp_db, tmp_path, monkeypatch):
    import app.main as main
    from app import link_import as li
    from app import website_import as wi

    scrape_calls = []
    monkeypatch.setattr(li, "LINK_JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setenv("LINK_CONCURRENCY", "4")

    def fake_scrape(url):
        scrape_calls.append(url)
        idx = url.rsplit("p-", 1)[-1]
        return {
            "source_url": url,
            "url_type": "product_page",
            "domain": "shop.test",
            "scraped_name": f"Product {idx}",
            "scraped_description": f"Nice product {idx}",
            "scraped_images": [],
            "scraped_price": 20.0 + float(idx),
            "currency": "USD",
            "extraction_source": "html",
            "warning": None,
        }

    monkeypatch.setattr(li, "scrape_product_page", fake_scrape)
    monkeypatch.setattr(li, "download_images", lambda *a, **k: [])
    monkeypatch.setattr(li, "has_llm", lambda: False)
    monkeypatch.setattr(li, "_translate_name", lambda name: {"name_en": name, "name_ar": "اسم عربي"})
    import app.free_translate as free_translate

    monkeypatch.setattr(free_translate, "translate_long_text", lambda text, src, dst: "وصف مترجم" if dst == "ar" else "Translated desc")

    products = [
        {"url": f"https://shop.test/products/p-{i}", "name": f"Product {i}", "price": 20.0 + i, "currency": "USD", "sku": f"WEB-{i}"}
        for i in range(1, 5)
    ]
    created = wi.create_website_job("https://shop.test/", products=products, platform="generic", use_ai=False)
    job_id = int(created["job_id"])

    gate = threading.Event()
    blocked_lock = threading.Lock()
    blocked = {"n": 0, "ready": threading.Event()}
    orig_prepare = li._prepare_link_row

    def gated_prepare(job_dir, row, use_ai):
        url = str(row.get("source_url") or "")
        if url.endswith("p-3") or url.endswith("p-4"):
            with blocked_lock:
                blocked["n"] += 1
                if blocked["n"] >= 2:
                    blocked["ready"].set()
            gate.wait(5)
        return orig_prepare(job_dir, row, use_ai)

    monkeypatch.setattr(li, "_prepare_link_row", gated_prepare)
    result_box = {}

    def worker():
        try:
            result_box["result"] = wi.run_website_job(job_id)
        except Exception as e:  # pragma: no cover
            result_box["error"] = e

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    assert blocked["ready"].wait(5)
    job = _wait_rows(li, job_id, 2)
    assert len(job["rows"]) == 2

    assert main.pause_link_job_api(job_id)["status"] == "pausing"
    gate.set()
    t.join(5)
    assert not t.is_alive()
    assert "error" not in result_box, result_box.get("error")
    assert result_box["result"]["status"] == "paused"

    job = li.get_link_job(job_id)
    assert job["status"] == "paused"
    assert job["summary"]["job_type"] == "website"
    assert job["summary"]["site_url"] == "https://shop.test/"
    assert job["summary"]["processed"] == 2

    bg = _FakeBackground()
    resp = main.resume_link_job_api(job_id, bg)
    assert resp["job_type"] == "website"
    assert resp["status"] == "running"
    fn, args, kwargs = bg.tasks[0]
    assert fn is li.resume_link_job
    done = fn(*args, **kwargs)
    assert done["status"] == "done"

    job = li.get_link_job(job_id)
    assert job["status"] == "done"
    summary = job["summary"]
    assert summary["job_type"] == "website"
    assert summary["platform"] == "generic"
    assert summary["processed"] == 4
    assert len(job["rows"]) == 4
    assert set(scrape_calls) == {
        f"https://shop.test/products/p-{i}" for i in range(1, 5)
    }
    assert len(scrape_calls) <= 6
    assert summary["output_xlsx"] and Path(summary["output_xlsx"]).exists()


def test_job_control_endpoints_validation(tmp_db, tmp_path, monkeypatch):
    from fastapi import HTTPException

    import app.main as main
    from app import link_import as li

    monkeypatch.setattr(li, "LINK_JOBS_DIR", tmp_path / "jobs")
    xlsx = tmp_path / "links.xlsx"
    _write_links_xlsx(xlsx, 1)
    conn = tmp_db.get_conn()
    job_id = tmp_db.link_job_create(conn, "links.xlsx", str(xlsx), {"use_ai": False})
    conn.commit()
    conn.close()

    # pending/running jobs can be asked to pause.
    p = main.pause_link_job_api(job_id)
    assert p["status"] == "pausing"
    job = li.get_link_job(job_id)
    assert job["summary"]["phase"] == "pausing"

    # Cancel on pending/running request sets cancelling.
    c = main.cancel_link_job_api(job_id)
    assert c["status"] == "cancelling"

    # Simulate the worker having stopped in paused state.
    li._clear_control(job_id)
    conn = tmp_db.get_conn()
    tmp_db.link_job_update(conn, job_id, status="paused", summary={"phase": "paused", "paused_from": "run"})
    conn.commit()
    conn.close()

    with pytest.raises(HTTPException) as exc:
        main.retry_link_job_api(job_id, _FakeBackground())
    assert exc.value.status_code == 409

    with pytest.raises(HTTPException) as exc2:
        main.pause_link_job_api(999999)
    assert exc2.value.status_code == 404
    with pytest.raises(HTTPException) as exc3:
        main.resume_link_job_api(999999, _FakeBackground())
    assert exc3.value.status_code == 404

    # Paused job can be cancelled immediately through the endpoint.
    cancel_resp = main.cancel_link_job_api(job_id)
    assert cancel_resp["status"] == "cancelled"
    assert li.get_link_job(job_id)["status"] == "cancelled"

    # Cancel is idempotent on an already-cancelled job; pause is rejected.
    assert main.cancel_link_job_api(job_id)["status"] == "cancelled"
    with pytest.raises(HTTPException) as exc5:
        main.pause_link_job_api(job_id)
    assert exc5.value.status_code == 409

    # Resume is only valid for stopped jobs; already cancelled job is accepted,
    # then a second resume while it is running is rejected.
    bg = _FakeBackground()
    r = main.resume_link_job_api(job_id, bg)
    assert r["status"] == "running"
    assert bg.tasks[0][0] is li.resume_link_job
    with pytest.raises(HTTPException) as exc6:
        main.resume_link_job_api(job_id, _FakeBackground())
    assert exc6.value.status_code == 409
    li._clear_control(job_id)
