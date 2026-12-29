from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest
from fastapi import HTTPException
from openpyxl import Workbook


def _seed_job(li, db, tmp_path, name: str = "links.xlsx"):
    upload_dir = li.LINK_UPLOADS_DIR / f"upload-{name}"
    upload_dir.mkdir(parents=True, exist_ok=True)
    xlsx = upload_dir / name
    xlsx.write_bytes(b"original-upload")
    created = li.create_link_job(xlsx)
    job_id = int(created["job_id"])
    conn = db.get_conn()
    try:
        db.link_row_upsert(
            conn,
            job_id,
            1,
            "SKU-1",
            "https://shop.test/p/1",
            None,
            {"name_en": "Name"},
            "ok",
        )
        conn.execute(
            "INSERT INTO link_failures(job_id,row_id,row_index,sku,stage,target,target_key,reason_code,status,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (job_id, None, 1, "SKU-1", "price", "page", "page", "price_missing", "open", db.utc_now(), db.utc_now()),
        )
        db.link_retry_event_create(conn, job_id, "job", None)
        conn.commit()
    finally:
        conn.close()
    return job_id, xlsx, upload_dir


def _count(db, table: str) -> int:
    conn = db.get_conn()
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        conn.close()


def test_delete_single_job_removes_db_rows_and_files(tmp_db, tmp_path, monkeypatch):
    import app.main as main
    from app import link_import as li

    monkeypatch.setattr(li, "LINK_JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(li, "LINK_UPLOADS_DIR", tmp_path / "uploads")

    job_id, xlsx, upload_dir = _seed_job(li, tmp_db, tmp_path, "a.xlsx")
    keep_id, keep_xlsx, _ = _seed_job(li, tmp_db, tmp_path, "b.xlsx")
    job_dir = li.LINK_JOBS_DIR / str(job_id)
    assert job_dir.exists()
    marker = job_dir / "images" / "x.jpg"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_bytes(b"img")

    assert main.delete_link_job_api(job_id) == {"deleted": job_id}
    assert li.get_link_job(job_id) is None
    assert not job_dir.exists()
    assert not xlsx.exists()
    assert not upload_dir.exists()

    conn = tmp_db.get_conn()
    try:
        for table in ("link_rows", "link_failures", "link_retry_events"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE job_id=?", (job_id,)).fetchone()[0] == 0
    finally:
        conn.close()

    # Other jobs and files stay untouched.
    assert li.get_link_job(keep_id) is not None
    assert keep_xlsx.exists()
    assert (li.LINK_JOBS_DIR / str(keep_id)).exists()

    with pytest.raises(HTTPException) as exc:
        main.delete_link_job_api(job_id)
    assert exc.value.status_code == 404


def test_delete_active_job_requests_cancel(tmp_db, tmp_path, monkeypatch):
    import app.main as main
    from app import link_import as li

    monkeypatch.setattr(li, "LINK_JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(li, "LINK_UPLOADS_DIR", tmp_path / "uploads")
    job_id, _, _ = _seed_job(li, tmp_db, tmp_path, "active.xlsx")
    conn = tmp_db.get_conn()
    try:
        tmp_db.link_job_update(conn, job_id, status="running")
        conn.commit()
    finally:
        conn.close()

    assert main.delete_link_job_api(job_id) == {"deleted": job_id}
    assert li._job_control(job_id) == "cancel"
    assert li.get_link_job(job_id) is None
    li._clear_control(job_id)


def test_delete_website_job_endpoint_validates_job_type(tmp_db, tmp_path, monkeypatch):
    import app.main as main
    from app import link_import as li

    monkeypatch.setattr(li, "LINK_JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(li, "LINK_UPLOADS_DIR", tmp_path / "uploads")

    link_id, _, _ = _seed_job(li, tmp_db, tmp_path, "link.xlsx")
    web_dir = "web-1"
    conn = tmp_db.get_conn()
    try:
        web_id = tmp_db.link_job_create(
            conn,
            "site.test (website import)",
            "",
            {"job_type": "website", "site_url": "https://site.test/", "dir": web_dir},
        )
        conn.commit()
    finally:
        conn.close()
    (li.LINK_JOBS_DIR / web_dir).mkdir(parents=True, exist_ok=True)

    with pytest.raises(HTTPException) as exc:
        main.delete_website_import_job_api(link_id)
    assert exc.value.status_code == 404
    assert li.get_link_job(link_id) is not None

    assert main.delete_website_import_job_api(web_id) == {"deleted": web_id}
    assert li.get_link_job(web_id) is None
    assert not (li.LINK_JOBS_DIR / web_dir).exists()


def test_delete_all_jobs_clears_db_files_and_sequence(tmp_db, tmp_path, monkeypatch):
    import app.main as main
    from app import link_import as li

    jobs_dir = tmp_path / "jobs"
    uploads_dir = tmp_path / "uploads"
    jobs_dir.mkdir()
    uploads_dir.mkdir()
    monkeypatch.setattr(li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(li, "LINK_UPLOADS_DIR", uploads_dir)

    job_a, xlsx_a, up_a = _seed_job(li, tmp_db, tmp_path, "a.xlsx")
    job_b, xlsx_b, up_b = _seed_job(li, tmp_db, tmp_path, "b.xlsx")
    # Orphan artifacts from earlier runs are cleaned as well.
    (jobs_dir / "orphan").mkdir()
    (jobs_dir / "orphan" / "x.txt").write_text("x")
    (uploads_dir / "orphan-upload").mkdir()

    res = main.delete_all_link_jobs_api()
    assert res["deleted"] == 2
    assert sorted(res["deleted_ids"]) == sorted([job_a, job_b])
    assert li.list_link_jobs() == []
    for table in ("link_jobs", "link_rows", "link_failures", "link_retry_events"):
        assert _count(tmp_db, table) == 0
    assert list(jobs_dir.iterdir()) == []
    assert list(uploads_dir.iterdir()) == []
    assert not xlsx_a.exists() and not xlsx_b.exists()
    assert not up_a.exists() and not up_b.exists()

    # Sequence is reset so the next job starts at #1 again.
    fresh_created = li.create_link_job(tmp_path / "fresh.xlsx")
    assert int(fresh_created["job_id"]) == 1


def test_worker_stops_cleanly_when_job_deleted_mid_run(tmp_db, tmp_path, monkeypatch):
    """Deleting a running job must not leak a SQLite lock or recreate artifacts."""
    from app import link_import as li

    jobs_dir = tmp_path / "jobs"
    uploads_dir = tmp_path / "uploads"
    jobs_dir.mkdir()
    uploads_dir.mkdir()
    monkeypatch.setattr(li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(li, "LINK_UPLOADS_DIR", uploads_dir)

    wb = Workbook()
    ws = wb.active
    ws.title = "Links"
    ws.append(["SKU", "Product URL", "Name"])
    ws.append(["SKU-1", "https://shop.test/p/1", "Item"])
    xlsx = uploads_dir / "run.xlsx"
    wb.save(xlsx)
    job = li.create_link_job(xlsx)
    job_id = int(job["job_id"])
    monkeypatch.setattr(li, "read_link_rows", lambda path: {
        "sheet_name": "Links",
        "columns": {"sku": 0, "url": 1, "name": 2},
        "headers": ["SKU", "Product URL", "Name"],
        "items": [{"row_index": 1, "sku": "SKU-1", "source_url": "https://shop.test/p/1", "source_name": "Item"}],
    })

    def fake_prepare(job_dir, row, use_ai):
        assert li.delete_link_job(job_id) is True
        raise RuntimeError("job vanished during scrape")

    monkeypatch.setattr(li, "_prepare_link_row", fake_prepare)
    result = li.run_link_job(job_id, limit=1, use_ai=False)
    assert result["status"] == "deleted"
    assert li.get_link_job(job_id) is None
    assert li._job_control(job_id) is None
    assert not (jobs_dir / str(job_id)).exists()

    # The database must still be writable immediately (no leaked write lock).
    conn = sqlite3.connect(tmp_db.DB_PATH, timeout=1)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS _lock_probe(x INTEGER)")
        conn.execute("INSERT INTO _lock_probe(x) VALUES(1)")
        conn.commit()
        conn.execute("DROP TABLE _lock_probe")
        conn.commit()
    finally:
        conn.close()


def test_save_row_progress_refuses_deleted_job(tmp_db, tmp_path, monkeypatch):
    from app import link_import as li

    monkeypatch.setattr(li, "LINK_JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(li, "LINK_UPLOADS_DIR", tmp_path / "uploads")
    job_id, _, _ = _seed_job(li, tmp_db, tmp_path, "gone.xlsx")
    assert li.delete_link_job(job_id) is True
    li._clear_control(job_id)

    conn = tmp_db.get_conn()
    try:
        state = {"processed": 0, "ok": 0, "errors": 0, "durations": []}
        with pytest.raises(ValueError, match="job_deleted"):
            li._save_row_progress(
                conn, job_id,
                {"row_index": 1, "sku": "SKU-1", "source_url": "https://shop.test/p/1"},
                {"row_index": 1}, "ok", None, state, 1, use_ai=False,
            )
    finally:
        conn.close()


def test_recover_interrupted_jobs_marks_only_dead_workers(tmp_db, tmp_path, monkeypatch):
    from app import link_import as li

    monkeypatch.setattr(li, "LINK_JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(li, "LINK_UPLOADS_DIR", tmp_path / "uploads")

    dead_id, _, _ = _seed_job(li, tmp_db, tmp_path, "dead.xlsx")
    live_id, _, _ = _seed_job(li, tmp_db, tmp_path, "live.xlsx")
    legacy_id, _, _ = _seed_job(li, tmp_db, tmp_path, "legacy.xlsx")
    conn = tmp_db.get_conn()
    dead_event = None
    try:
        tmp_db.link_job_update(
            conn, dead_id, status="running",
            summary={"phase": "processing", "worker_pid": 2147483646, "started_at": "2020-01-01T00:00:00+00:00"},
        )
        tmp_db.link_job_update(
            conn, live_id, status="running",
            summary={"phase": "processing", "worker_pid": os.getpid(), "started_at": "2020-01-01T00:00:00+00:00"},
        )
        tmp_db.link_job_update(
            conn, legacy_id, status="running",
            summary={"phase": "processing", "started_at": "2020-01-01T00:00:00+00:00"},
        )
        dead_event = tmp_db.link_retry_event_create(conn, dead_id, "job", None, status="running")
        conn.commit()
    finally:
        conn.close()

    recovered = li.recover_interrupted_jobs(max_age_seconds=60)
    assert dead_id in recovered
    assert legacy_id in recovered
    assert live_id not in recovered

    dead_job = li.get_link_job(dead_id)
    assert dead_job["status"] == "error"
    assert dead_job["summary"]["phase"] == "interrupted"
    legacy_job = li.get_link_job(legacy_id)
    assert legacy_job["status"] == "error"
    live_job = li.get_link_job(live_id)
    assert live_job["status"] == "running"
    conn = tmp_db.get_conn()
    try:
        rows = tmp_db.q(conn, "SELECT status,error FROM link_retry_events WHERE id=?", (dead_event,))
    finally:
        conn.close()
    assert rows and rows[0]["status"] == "error"
    # Live job keeps its normal active state and can still be deleted afterwards.
    assert li.delete_link_job(live_id) is True
    li._clear_control(live_id)
