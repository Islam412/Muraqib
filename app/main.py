import asyncio
import json
import os
import shutil
import threading
import uuid
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import BackgroundTasks, Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.formparsers import MultiPartParser
from starlette.requests import Request as StarletteRequest

# Allow large Excel files and many product images/folders.
_orig_form = StarletteRequest.form


def _patched_form(self, *args, **kwargs):
    kwargs["max_files"] = max(kwargs.get("max_files", 100000), 100000)
    kwargs["max_fields"] = max(kwargs.get("max_fields", 100000), 100000)
    kwargs["max_part_size"] = max(kwargs.get("max_part_size", 10 * 1024 * 1024 * 1024), 10 * 1024 * 1024 * 1024)
    return _orig_form(self, *args, **kwargs)


StarletteRequest.form = _patched_form

_orig_multipart_init = MultiPartParser.__init__


def _patched_multipart_init(self, *args, **kwargs):
    kwargs["max_files"] = max(kwargs.get("max_files", 100000), 100000)
    kwargs["max_fields"] = max(kwargs.get("max_fields", 100000), 100000)
    kwargs["max_part_size"] = max(kwargs.get("max_part_size", 10 * 1024 * 1024 * 1024), 10 * 1024 * 1024 * 1024)
    return _orig_multipart_init(self, *args, **kwargs)


MultiPartParser.__init__ = _patched_multipart_init

from .findings import TAXONOMY
from .db import get_conn, init_db, link_failure_counts, link_failures_list, link_retry_events_list, q, q1
from .evaluate import evaluate_batch, list_golden, save_golden
from .providers import circuits_snapshot, has_llm, has_search, has_vision_llm, llm_health
from .link_import import (
    _is_placeholder_image_url,
    build_images_zip,
    cancel_link_job,
    create_link_job,
    delete_all_link_jobs,
    delete_link_job,
    get_link_job,
    list_link_jobs,
    pause_link_job,
    queue_link_resume,
    queue_link_retry,
    recover_interrupted_jobs,
    resume_link_job,
    retry_link_job,
    run_link_job,
    sync_link_job_failures,
)
from .website_import import (
    create_website_job as create_website_import_job,
    discover_products as discover_website_products,
    export_discovered_products as export_website_discovered_products,
    list_website_jobs as list_website_import_jobs,
    run_website_job,
)
from .lyvo_template import link_job_lyvo_bytes
from .template_transfer import (
    TemplateTransferError,
    delete_template_preset,
    export_transfer,
    inspect_transfer,
    list_template_presets,
    preview_transfer,
    save_template_preset,
)
from .auth import (
    MIN_PASSWORD_LENGTH, authenticate, create_session, delete_session, ensure_admin_seed, get_user_by_session,
    create_user, list_users, update_user, change_own_password, send_account_credentials_with_phone,
    get_user_public_by_id,
)
from .service import (
    UPLOADS,
    add_manual_finding,
    analyze_batch,
    create_batch,
    export_batch_excel,
    export_findings_csv,
    export_findings_excel,
    export_all_products_excel,
    export_product_excel,
    get_batch_summary,
    get_mapping,
    get_product_images,
    reingest_batch,
    update_finding,
)

load_dotenv()

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

app = FastAPI(title="Muraqib")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _session_token(request: Request) -> str:
    token = request.cookies.get("muraqib_session") or ""
    auth = (request.headers.get("authorization") or "").strip()
    if not token and auth.lower().startswith("bearer "):
        token = auth.split(" ", 1)[1].strip()
    return token


def _current_user(request: Request) -> dict[str, Any] | None:
    return get_user_by_session(_session_token(request))


def _require_user(request: Request) -> dict[str, Any]:
    user = _current_user(request)
    if not user:
        raise HTTPException(401, "Authentication required")
    return user


def _require_admin(request: Request) -> dict[str, Any]:
    user = _require_user(request)
    if not (user.get("is_admin") or user.get("is_super")):
        raise HTTPException(403, "Admin access required")
    return user


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    public = (
        path == "/"
        or path.startswith("/static")
        or path == "/api/health"
        or path == "/api/auth/login"
        or path == "/api/auth/me"
        or path == "/favicon.ico"
    )
    if not public and path.startswith("/api"):
        user = _current_user(request)
        if not user:
            return JSONResponse({"detail": "Authentication required"}, status_code=401)
        request.state.user = user
    return await call_next(request)


@app.on_event("startup")
def _startup() -> None:
    UPLOADS.mkdir(parents=True, exist_ok=True)
    init_db()
    seeded = ensure_admin_seed()
    if seeded.get("created"):
        print(f"[muraqib] seeded admin: {seeded['email']} (set ADMIN_PASSWORD in .env to override default)", flush=True)
    try:
        recovered = recover_interrupted_jobs()
        if recovered:
            print(f"[muraqib] marked interrupted job(s) as error: {recovered}", flush=True)
    except Exception as e:
        print(f"[muraqib] job recovery skipped: {e}", flush=True)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "name": "Muraqib"}


@app.post("/api/auth/login")
def auth_login(body: dict[str, Any] = Body(...)) -> JSONResponse:
    identifier = str(body.get("identifier") or body.get("username") or body.get("email") or "").strip()
    password = str(body.get("password") or "")
    user = authenticate(identifier, password)
    if not user:
        return JSONResponse({"detail": "Invalid username or password"}, status_code=401)
    token = create_session(user["id"])
    resp = JSONResponse({"ok": True, "user": user})
    secure = (os.environ.get("APP_SECURE_COOKIES") or "").strip().lower() in ("1", "true", "yes")
    resp.set_cookie(
        "muraqib_session",
        token,
        httponly=True,
        samesite="lax",
        secure=secure,
        max_age=60 * 60 * 24 * 14,
        path="/",
    )
    return resp


@app.post("/api/auth/logout")
def auth_logout(request: Request) -> JSONResponse:
    delete_session(_session_token(request))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("muraqib_session", path="/")
    return resp


@app.get("/api/auth/me")
def auth_me(request: Request) -> dict[str, Any]:
    user = _current_user(request)
    return {"authenticated": bool(user), "user": user}


@app.post("/api/auth/change-password")
def auth_change_password(request: Request, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    user = _require_user(request)
    old_password = str(body.get("old_password") or "")
    new_password = str(body.get("new_password") or "")
    try:
        ok = change_own_password(int(user["id"]), old_password, new_password)
    except ValueError as e:
        if str(e) == "weak_password":
            raise HTTPException(400, f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
        raise
    if not ok:
        raise HTTPException(400, "Current password is incorrect")
    return {"ok": True}


@app.get("/api/admin/users")
def admin_list_users(request: Request) -> dict[str, Any]:
    _require_admin(request)
    return {"users": list_users()}


@app.post("/api/admin/users")
def admin_create_user(request: Request, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    admin = _require_admin(request)
    email = str(body.get("email") or "").strip().lower()
    username = str(body.get("username") or "").strip().lower()
    name = str(body.get("name") or "").strip()
    phone = str(body.get("phone") or "").strip()
    password = str(body.get("password") or "")
    role = str(body.get("role") or "user").strip().lower()
    permissions = body.get("permissions") or []
    if not isinstance(permissions, list):
        permissions = []
    try:
        user = create_user(email=email, name=name, password=password, role=role, phone=phone, permissions=permissions, username=username)
    except ValueError as e:
        msg = str(e)
        if msg == "email_exists":
            raise HTTPException(409, "Email already exists")
        if msg == "username_exists":
            raise HTTPException(409, "Username already exists")
        if msg == "invalid_username":
            raise HTTPException(400, "Username must be 2-32 chars: letters, numbers, . _ -")
        if msg == "weak_password":
            raise HTTPException(400, f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
        if msg == "invalid_email":
            raise HTTPException(400, "Invalid email")
        raise
    login_url = str(body.get("login_url") or "").strip() or str(request.base_url).rstrip("/")
    notify = send_account_credentials_with_phone(email=email, password=password, name=name or email, login_url=login_url, phone=phone)
    return {"ok": True, "user": user, "notify": notify, "created_by": admin.get("email")}


@app.patch("/api/admin/users/{user_id}")
def admin_update_user(user_id: int, request: Request, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _require_admin(request)
    perms = body.get("permissions")
    if perms is not None and not isinstance(perms, list):
        raise HTTPException(400, "permissions must be a list")
    try:
        user = update_user(
            user_id,
            name=body.get("name"),
            username=body.get("username"),
            role=body.get("role"),
            is_active=body.get("is_active"),
            phone=body.get("phone"),
            permissions=perms,
            password=body.get("password") or None,
        )
    except ValueError as e:
        if str(e) == "weak_password":
            raise HTTPException(400, f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
        if str(e) == "username_exists":
            raise HTTPException(409, "Username already exists")
        if str(e) == "invalid_username":
            raise HTTPException(400, "Username must be 2-32 chars: letters, numbers, . _ -")
        raise
    if not user:
        raise HTTPException(404, "User not found")
    return {"ok": True, "user": user}


def _store_image(src, images_dir: Path, name: str, idx: int) -> Path | None:
    safe = Path(name).name
    if Path(safe).suffix.lower() not in IMG_EXTS:
        return None
    dest = images_dir / safe
    if dest.exists():
        dest = images_dir / f"{Path(safe).stem}_{idx}{Path(safe).suffix}"
    with dest.open("wb") as f:
        shutil.copyfileobj(src, f)
    return dest


def _extract_zip(zip_path: Path, images_dir: Path) -> list[Path]:
    out: list[Path] = []
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for i, info in enumerate(zf.infolist()):
                if info.is_dir():
                    continue
                name = info.filename
                if ".." in Path(name).parts:
                    continue
                suffix = Path(name).suffix.lower()
                if suffix not in IMG_EXTS:
                    continue
                safe = Path(name).name
                dest = images_dir / safe
                if dest.exists():
                    dest = images_dir / f"{Path(safe).stem}_{i}{Path(safe).suffix}"
                with zf.open(info) as src, dest.open("wb") as f:
                    shutil.copyfileobj(src, f)
                out.append(dest)
    except zipfile.BadZipFile:
        return []
    return out


@app.post("/api/batches")
async def upload_batch(excel: UploadFile = File(...), images: list[UploadFile] = File(default=[])) -> dict[str, Any]:
    if not excel.filename:
        raise HTTPException(400, "Excel file is required")
    batch_dir = UPLOADS / "incoming" / uuid.uuid4().hex
    images_dir = batch_dir / "images"
    batch_dir.mkdir(parents=True, exist_ok=True)
    images_dir.mkdir(parents=True, exist_ok=True)
    excel_path = batch_dir / Path(excel.filename).name
    with excel_path.open("wb") as f:
        shutil.copyfileobj(excel.file, f)

    image_paths: list[Path] = []
    for idx, img in enumerate(images):
        if not img.filename:
            continue
        if Path(img.filename).suffix.lower() == ".zip":
            tmp = batch_dir / f"_upload_{idx}.zip"
            with tmp.open("wb") as f:
                shutil.copyfileobj(img.file, f)
            image_paths.extend(_extract_zip(tmp, images_dir))
            tmp.unlink(missing_ok=True)
            continue
        saved = _store_image(img.file, images_dir, img.filename, idx)
        if saved:
            image_paths.append(saved)

    try:
        batch_id = create_batch(excel_path, image_paths)
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception:
        raise HTTPException(400, "Invalid or unreadable Excel file")
    mapping = get_mapping(batch_id) or {}
    conn = get_conn()
    orphan_count = q1(conn, "SELECT COUNT(*) c FROM findings WHERE batch_id=? AND type='IMG_ORPHAN'", (batch_id,))
    conn.close()
    mapping["orphans"] = (orphan_count or {}).get("c", 0)
    mapping["images_received"] = len(image_paths)
    return mapping


@app.get("/api/batches")
def list_batches(limit: int = 25) -> list[dict[str, Any]]:
    conn = get_conn()
    rows = q(
        conn,
        """SELECT b.id, b.created_at, b.excel_name, b.status,
                  (SELECT COUNT(*) FROM products p WHERE p.batch_id=b.id) products,
                  (SELECT COUNT(*) FROM findings f WHERE f.batch_id=b.id AND f.status!='rejected') findings
           FROM batches b ORDER BY b.id DESC LIMIT ?""",
        (max(1, min(limit, 100)),),
    )
    conn.close()
    return rows


@app.get("/api/batches/{batch_id}/mapping")
def batch_mapping(batch_id: int) -> dict[str, Any]:
    data = get_mapping(batch_id)
    if not data:
        raise HTTPException(404, "Batch not found")
    return data


@app.post("/api/batches/{batch_id}/mapping")
def set_batch_mapping(batch_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    mapping = body.get("mapping")
    if not isinstance(mapping, dict):
        raise HTTPException(400, "mapping object is required")
    try:
        return reingest_batch(batch_id, mapping)
    except ValueError as e:
        raise HTTPException(400, str(e))


JOBS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()


def _run_job(job_id: str, batch_id: int, use_ai: bool, do_price: bool) -> None:
    def _progress(pct: int, msg: str) -> None:
        with JOBS_LOCK:
            if job_id in JOBS:
                JOBS[job_id].update({"progress": pct, "message": msg})

    with JOBS_LOCK:
        JOBS[job_id] = {"job_id": job_id, "batch_id": batch_id, "status": "running", "progress": 5, "message": "starting"}
    try:
        result = analyze_batch(batch_id, use_ai=use_ai, do_price=do_price, progress_cb=_progress)
        with JOBS_LOCK:
            JOBS[job_id].update(
                {
                    "status": "done",
                    "progress": 100,
                    "message": "done",
                    "result": {
                        "findings_count": result.get("findings_count", 0),
                        "by_type": result.get("by_type", {}),
                        "status_counts": result.get("status_counts", {}),
                    },
                }
            )
    except Exception as e:
        # Never surface raw exception text (may contain provider internals).
        kind = type(e).__name__
        with JOBS_LOCK:
            JOBS[job_id].update({"status": "error", "progress": 100, "message": f"Analysis failed ({kind})"})


@app.post("/api/batches/{batch_id}/analyze")
def analyze(batch_id: int, background_tasks: BackgroundTasks, use_ai: bool = True, do_price: bool = True) -> dict[str, Any]:
    data = get_batch_summary(batch_id)
    if not data:
        raise HTTPException(404, "Batch not found")
    job_id = uuid.uuid4().hex[:12]
    with JOBS_LOCK:
        JOBS[job_id] = {"job_id": job_id, "batch_id": batch_id, "status": "queued", "progress": 1, "message": "queued"}
    background_tasks.add_task(_run_job, job_id, batch_id, use_ai, do_price)
    return {"job_id": job_id, "batch_id": batch_id, "status": "queued"}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str) -> dict[str, Any]:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return job


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str) -> StreamingResponse:
    async def gen():
        while True:
            with JOBS_LOCK:
                job = dict(JOBS.get(job_id) or {})
            if not job:
                yield "event: error\ndata: {\"error\":\"job not found\"}\n\n"
                return
            yield f"data: {json.dumps(job, ensure_ascii=False)}\n\n"
            if job.get("status") in ("done", "error"):
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/batches/{batch_id}")
def batch_detail(batch_id: int) -> dict[str, Any]:
    data = get_batch_summary(batch_id)
    if not data:
        raise HTTPException(404, "Batch not found")
    return data


@app.get("/api/batches/{batch_id}/products/{product_id}/images")
def product_images(batch_id: int, product_id: int) -> list[dict[str, Any]]:
    paths = get_product_images(batch_id, product_id)
    return [{"index": i, "name": p.name} for i, p in enumerate(paths)]


@app.get("/api/batches/{batch_id}/products/{product_id}/image/{index}")
def product_image(batch_id: int, product_id: int, index: int):
    paths = get_product_images(batch_id, product_id)
    if index < 0 or index >= len(paths):
        raise HTTPException(404, "Image not found")
    path = paths[index]
    media = "image/png" if path.suffix.lower() == ".png" else "image/webp" if path.suffix.lower() == ".webp" else "image/jpeg"
    return FileResponse(path, media_type=media)


@app.get("/api/batches/{batch_id}/export")
def export_batch(batch_id: int):
    if not get_batch_summary(batch_id):
        raise HTTPException(404, "Batch not found")
    path = export_batch_excel(batch_id)
    return FileResponse(path, filename=path.name, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/batches/{batch_id}/products/export")
def export_all_products(batch_id: int):
    try:
        path = export_all_products_excel(batch_id)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return FileResponse(path, filename=path.name, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/batches/{batch_id}/products/{product_id}/export")
def export_product(batch_id: int, product_id: int):
    try:
        path = export_product_excel(batch_id, product_id)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return FileResponse(path, filename=path.name, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/batches/{batch_id}/findings.csv")
def export_csv(batch_id: int):
    if not get_batch_summary(batch_id):
        raise HTTPException(404, "Batch not found")
    path = export_findings_csv(batch_id)
    return FileResponse(path, filename=path.name, media_type="text/csv; charset=utf-8")


@app.get("/api/batches/{batch_id}/errors.xlsx")
def export_errors_only(batch_id: int):
    """Separate Excel containing only the errors."""
    try:
        path = export_findings_excel(batch_id)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return FileResponse(path, filename=path.name, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.patch("/api/findings/{finding_id}")
def patch_finding(finding_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    row = update_finding(
        finding_id,
        status=body.get("status"),
        ftype=body.get("type"),
        description=body.get("description"),
        suggested_fix=body.get("suggested_fix"),
    )
    if not row:
        raise HTTPException(404, "Finding not found")
    return row


@app.post("/api/batches/{batch_id}/findings")
def create_finding(batch_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if not get_batch_summary(batch_id):
        raise HTTPException(404, "Batch not found")
    description = (body.get("description") or "").strip()
    if not description:
        raise HTTPException(400, "description is required")
    fid = add_manual_finding(
        batch_id,
        sku=body.get("sku"),
        field=body.get("field"),
        ftype=body.get("type") or "OTHER",
        severity=body.get("severity") or "medium",
        description=description,
        evidence=body.get("evidence"),
        suggested_fix=body.get("suggested_fix"),
        product_id=body.get("product_id"),
    )
    return {"id": fid}


@app.post("/api/batches/{batch_id}/golden")
def golden_save(batch_id: int, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    if not get_batch_summary(batch_id):
        raise HTTPException(404, "Batch not found")
    path = save_golden(batch_id, name=body.get("name"))
    return {"name": path.name, "path": str(path)}


@app.get("/api/golden")
def golden_list() -> list[dict[str, Any]]:
    return list_golden()


@app.post("/api/batches/{batch_id}/evaluate")
def evaluate(batch_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    golden = body.get("golden")
    if not golden:
        raise HTTPException(400, "golden is required")
    try:
        return evaluate_batch(batch_id, golden)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/types")
def types() -> dict[str, Any]:
    return {"types": TAXONOMY}


@app.get("/api/settings")
def settings() -> dict[str, Any]:
    health = {}
    try:
        health = llm_health()
    except Exception:
        health = {}
    return {
        "providers": {
            "text": has_llm(),
            "vision": has_vision_llm(),
            "search": has_search(),
        },
        "health": {
            k: {"configured": v.get("configured"), "ok": v.get("ok"),
                "error_kind": v.get("error_kind"), "error_code": v.get("error_code")}
            for k, v in (health or {}).items()
        },
        "circuits": circuits_snapshot(),
        "thresholds": {
            "circuit_failures": 3,
            "circuit_cooldown_s": 300,
            "min_confidence": 0.5,
            "low_resolution_px": 800,
            "price_market_diff_pct": 20,
            "high_discount_pct": 80,
        },
    }


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")

@app.post("/api/link-jobs")
async def create_link_job_api(
    background_tasks: BackgroundTasks,
    excel: UploadFile = File(...),
    limit: int = Form(0),
    use_ai: bool = Form(True),
) -> dict[str, Any]:
    if not excel.filename:
        raise HTTPException(400, "Excel file is required")
    job_dir = UPLOADS / "link_jobs" / uuid.uuid4().hex
    job_dir.mkdir(parents=True, exist_ok=True)
    excel_path = job_dir / Path(excel.filename).name
    # Stream to disk; parsing happens in background so the upload returns fast.
    with excel_path.open("wb") as f:
        shutil.copyfileobj(excel.file, f)
    job = create_link_job(excel_path)
    lim = int(limit) if int(limit) > 0 else None
    background_tasks.add_task(run_link_job, int(job["job_id"]), lim, bool(use_ai), None)
    return {"job_id": job["job_id"], "status": "queued", "total_rows": job.get("total_rows"), "limit": lim, "use_ai": bool(use_ai)}


@app.delete("/api/link-jobs")
def delete_all_link_jobs_api() -> dict[str, Any]:
    """Delete all Link Import / Website Import jobs and their files."""
    return delete_all_link_jobs()


@app.delete("/api/link-jobs/{job_id}")
def delete_link_job_api(job_id: int) -> dict[str, Any]:
    if not delete_link_job(job_id):
        raise HTTPException(404, "Link job not found")
    return {"deleted": int(job_id)}


@app.delete("/api/website-import/jobs/{job_id}")
def delete_website_import_job_api(job_id: int) -> dict[str, Any]:
    job = get_link_job(job_id)
    if not job or (job.get("summary") or {}).get("job_type") != "website":
        raise HTTPException(404, "Website job not found")
    if not delete_link_job(job_id):
        raise HTTPException(404, "Website job not found")
    return {"deleted": int(job_id)}


@app.post("/api/link-jobs/{job_id}/cancel")
def cancel_link_job_api(job_id: int) -> dict[str, Any]:
    job = get_link_job(job_id)
    if not job:
        raise HTTPException(404, "Link job not found")
    ok = cancel_link_job(job_id)
    if not ok:
        raise HTTPException(409, "Job is not running or paused")
    fresh = get_link_job(job_id) or job
    status = str(fresh.get("status") or "")
    return {"id": job_id, "status": status if status in ("cancelled", "paused") else "cancelling"}


@app.post("/api/link-jobs/{job_id}/pause")
def pause_link_job_api(job_id: int) -> dict[str, Any]:
    job = get_link_job(job_id)
    if not job:
        raise HTTPException(404, "Link job not found")
    try:
        return pause_link_job(job_id)
    except ValueError as e:
        code = str(e)
        if code == "job_not_found":
            raise HTTPException(404, "Link job not found")
        if code == "job_not_running":
            raise HTTPException(409, "Job is not running")
        raise HTTPException(400, code)


@app.post("/api/link-jobs/{job_id}/resume")
def resume_link_job_api(job_id: int, background_tasks: BackgroundTasks) -> dict[str, Any]:
    job = get_link_job(job_id)
    if not job:
        raise HTTPException(404, "Link job not found")
    try:
        queued = queue_link_resume(job_id)
    except ValueError as e:
        code = str(e)
        if code == "job_not_found":
            raise HTTPException(404, "Link job not found")
        if code == "job_running":
            raise HTTPException(409, "Job is already running")
        if code == "job_not_stopped":
            raise HTTPException(409, "Job is not paused or stopped")
        if code == "source_file_missing":
            raise HTTPException(400, "Original uploaded Excel file is missing")
        raise HTTPException(400, code)
    background_tasks.add_task(resume_link_job, job_id, None)
    return queued


@app.get("/api/link-jobs")
def list_link_jobs_api(limit: int = 200) -> dict[str, Any]:
    jobs = list_link_jobs(limit=limit)
    return {"jobs": jobs}





@app.get("/api/link-jobs/{job_id}")
def get_link_job_api(job_id: int) -> dict[str, Any]:
    job = get_link_job(job_id)
    if not job:
        raise HTTPException(404, "Link job not found")
    summary = job.get("summary") or {}
    if (
        str(job.get("status") or "") not in ("running", "pending", "queued")
        and not summary.get("failures_synced")
    ):
        try:
            sync_link_job_failures(job_id)
            job = get_link_job(job_id) or job
            summary = job.get("summary") or summary
        except Exception:
            pass
    return {"id": job.get("id"), "status": job.get("status"), "input_name": job.get("input_name"), "created_at": job.get("created_at"), "summary": summary, "row_count": len(job.get("rows") or [])}


@app.get("/api/link-jobs/{job_id}/rows")
def get_link_job_rows(job_id: int, offset: int = 0, limit: int = 50) -> dict[str, Any]:
    job = get_link_job(job_id)
    if not job:
        raise HTTPException(404, "Link job not found")
    summary = job.get("summary") or {}
    if (
        str(job.get("status") or "") not in ("running", "pending", "queued")
        and not summary.get("failures_synced")
    ):
        try:
            sync_link_job_failures(job_id)
            job = get_link_job(job_id) or job
        except Exception:
            pass
    conn = get_conn()
    try:
        open_failures = link_failures_list(conn, job_id, status="open")
    except Exception:
        open_failures = []
    finally:
        conn.close()
    failures_by_row_id: dict[int, list[dict[str, Any]]] = {}
    failures_by_row_index: dict[int, list[dict[str, Any]]] = {}
    for f in open_failures:
        item = {
            "stage": f.get("stage"),
            "target": f.get("target"),
            "reason_code": f.get("reason_code"),
            "message": f.get("message"),
            "attempts": f.get("attempts"),
            "last_attempt_at": f.get("last_attempt_at"),
        }
        if f.get("row_id") is not None:
            failures_by_row_id.setdefault(int(f["row_id"]), []).append(item)
        if f.get("row_index") is not None:
            failures_by_row_index.setdefault(int(f["row_index"]), []).append(item)
    all_rows = job.get("rows") or []
    total = len(all_rows)
    off = max(0, int(offset))
    lim = max(1, min(int(limit), 200))
    page_rows = all_rows[off: off + lim]
    rows = []
    for r in page_rows:
        res = r.get("result") or {}
        imgs_all = res.get("downloaded_images") or []
        # Ignore legacy placeholder downloads (e.g. old Noon media-placeholder.png)
        imgs = [
            it for it in imgs_all
            if not (
                isinstance(it, dict)
                and isinstance(it.get("url"), str)
                and it.get("url")
                and _is_placeholder_image_url(it.get("url"))
            )
        ]
        # expose a safe image URL for the first real local image
        first_img = None
        for it in imgs:
            p = (it.get("path") if isinstance(it, dict) else it)
            if p:
                name = Path(str(p)).name
                first_img = f"/api/link-jobs/{job_id}/image?name={name}"
                break
        row_failures = []
        rid = r.get("id")
        if rid is not None:
            row_failures = failures_by_row_id.get(int(rid), [])
        if not row_failures and r.get("row_index") is not None:
            row_failures = failures_by_row_index.get(int(r["row_index"]), [])
        rows.append({
            "row_index": r.get("row_index"),
            "sku": r.get("sku"),
            "source_url": r.get("source_url"),
            "status": r.get("status"),
            "error": r.get("error"),
            "name_ar": res.get("name_ar"),
            "name_en": res.get("name_en"),
            "desc_ar": res.get("desc_ar"),
            "desc_en": res.get("desc_en"),
            "marketing_name_ar": res.get("marketing_name_ar"),
            "marketing_name_en": res.get("marketing_name_en"),
            "marketing_desc_ar": res.get("marketing_desc_ar"),
            "marketing_desc_en": res.get("marketing_desc_en"),
            "price": res.get("price"),
            "sale_price": res.get("sale_price"),
            "page_price": res.get("page_price"),
            "quantity": res.get("quantity"),
            "stock_status": res.get("stock_status"),
            "image_url": first_img,
            "image_count": len(imgs),
            "extraction_source": res.get("extraction_source"),
            "confidence": res.get("confidence"),
            "notes": res.get("notes"),
            "duration_ms": res.get("duration_ms"),
            "failures": row_failures,
            "failed_items": len(row_failures),
            "retryable": bool(row_failures),
        })
    return {"rows": rows, "total": total, "offset": off, "limit": lim}


@app.get("/api/link-jobs/{job_id}/failures")
def get_link_job_failures(job_id: int, status: str = "open") -> dict[str, Any]:
    job = get_link_job(job_id)
    if not job:
        raise HTTPException(404, "Link job not found")
    status_filter = None if str(status).lower() == "all" else status
    conn = get_conn()
    try:
        counts = link_failure_counts(conn, job_id)
        failures = link_failures_list(conn, job_id, status=status_filter)
    finally:
        conn.close()
    return {"job_id": job_id, "counts": counts, "failures": failures}


def _queue_retry_or_http_error(job_id: int, row_index: int | None, full: bool = False) -> dict[str, Any]:
    try:
        return queue_link_retry(job_id, row_index, full=full)
    except ValueError as e:
        code = str(e)
        if code in ("job_not_found", "row_not_found"):
            raise HTTPException(404, code.replace("_", " ").title())
        if code == "job_running":
            raise HTTPException(409, "Link job is still running")
        if code == "job_paused":
            raise HTTPException(409, "Link job is paused; resume it first")
        if code.startswith("no_incomplete_items"):
            raise HTTPException(400, "No incomplete items to retry")
        if code == "source_file_missing":
            raise HTTPException(400, "Original uploaded Excel file is missing")
        raise HTTPException(400, code)


@app.post("/api/link-jobs/{job_id}/retry")
def retry_link_job_api(job_id: int, background_tasks: BackgroundTasks) -> dict[str, Any]:
    queued = _queue_retry_or_http_error(job_id, None)
    background_tasks.add_task(retry_link_job, job_id, None, None, None)
    return queued


@app.post("/api/link-jobs/{job_id}/retry-full")
def retry_link_job_full_api(job_id: int, background_tasks: BackgroundTasks) -> dict[str, Any]:
    """Rerun the complete job from the original uploaded Excel (all rows)."""
    queued = _queue_retry_or_http_error(job_id, None, full=True)
    background_tasks.add_task(retry_link_job, job_id, None, None, None, True)
    return queued


@app.post("/api/link-jobs/{job_id}/rows/{row_index}/retry")
def retry_link_row_api(job_id: int, row_index: int, background_tasks: BackgroundTasks) -> dict[str, Any]:
    queued = _queue_retry_or_http_error(job_id, int(row_index))
    background_tasks.add_task(retry_link_job, job_id, int(row_index), None, None)
    return queued


@app.get("/api/link-jobs/{job_id}/retries")
def get_link_job_retries(job_id: int, limit: int = 100) -> dict[str, Any]:
    job = get_link_job(job_id)
    if not job:
        raise HTTPException(404, "Link job not found")
    conn = get_conn()
    try:
        events = link_retry_events_list(conn, int(job_id), limit=limit)
        counts = link_failure_counts(conn, int(job_id))
    finally:
        conn.close()
    return {"job_id": int(job_id), "events": events, "counts": counts}


@app.get("/api/link-retries")
def list_link_retries(limit: int = 100) -> dict[str, Any]:
    """Global retry history log (latest first) so any retried job can be reopened."""
    init_db()
    conn = get_conn()
    try:
        events = link_retry_events_list(conn, None, limit=limit)
        job_ids = sorted({int(e["job_id"]) for e in events if e.get("job_id") is not None})
        jobs: dict[int, dict[str, Any]] = {}
        if job_ids:
            placeholders = ",".join("?" for _ in job_ids)
            for jr in q(
                conn,
                f"SELECT id, input_name, status, summary_json, created_at FROM link_jobs WHERE id IN ({placeholders})",
                tuple(job_ids),
            ):
                try:
                    job_summary = json.loads(jr.get("summary_json") or "{}")
                except Exception:
                    job_summary = {}
                jobs[int(jr["id"])] = {
                    "id": int(jr["id"]),
                    "input_name": jr.get("input_name"),
                    "status": jr.get("status"),
                    "created_at": jr.get("created_at"),
                    "job_type": job_summary.get("job_type"),
                    "site_url": job_summary.get("site_url"),
                    "retry_count": int(job_summary.get("retry_count") or 0),
                    "failed_items_total": int(job_summary.get("failed_items_total") or 0),
                }
    finally:
        conn.close()
    for e in events:
        e["job"] = jobs.get(int(e.get("job_id") or 0))
    return {"events": events}


@app.get("/api/link-jobs/{job_id}/export")
def export_link_job(job_id: int, template: str | None = None):
    job = get_link_job(job_id)
    if not job:
        raise HTTPException(404, "Link job not found")
    if str(template or "").strip().lower() in ("lyvo", "lyvo_template"):
        data = link_job_lyvo_bytes(job)
        return StreamingResponse(
            BytesIO(data),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="link_import_{job_id}_lyvo.xlsx"'},
        )
    summary = job.get("summary") or {}
    path = Path(summary.get("output_xlsx") or "")
    if not path.exists():
        from .link_import import _write_outputs
        out = _write_outputs(job_id)
        path = Path(out["xlsx"])
    return FileResponse(path, filename=path.name, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/link-jobs/{job_id}/log")
def export_link_job_log(job_id: int) -> FileResponse:
    job = get_link_job(job_id)
    if not job:
        raise HTTPException(404, "Link job not found")
    summary = job.get("summary") or {}
    path = Path(summary.get("output_log") or "")
    if not path.exists():
        from .link_import import _write_outputs
        out = _write_outputs(job_id)
        path = Path(out["log"])
    return FileResponse(path, filename=path.name, media_type="text/csv")


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except Exception:
        pass


@app.get("/api/link-jobs/{job_id}/images")
def export_link_job_images(job_id: int) -> FileResponse:
    job = get_link_job(job_id)
    if not job:
        raise HTTPException(404, "Link job not found")
    try:
        path = build_images_zip(job_id)
    except ValueError as e:
        raise HTTPException(404, str(e))
    # A concurrent download can force build_images_zip to return a unique
    # temporary file; delete it once this response finishes streaming.
    cleanup = None
    if path.name.endswith(".tmp"):
        cleanup = BackgroundTask(_unlink_quiet, path)
    return FileResponse(path, filename=f"link_import_{int(job_id)}_images.zip", media_type="application/zip", background=cleanup)


@app.get("/api/link-jobs/{job_id}/image")
def get_link_job_image(job_id: int, name: str) -> FileResponse:
    """Serve a downloaded image by file name (for table preview)."""
    job = get_link_job(job_id)
    if not job:
        raise HTTPException(404, "Link job not found")
    safe = Path(name).name
    # search inside job images dir
    from .link_import import _job_dir
    base = _job_dir(job_id) / "images"
    if not base.exists():
        raise HTTPException(404, "Image not found")
    # find the file (may be in sku subfolder)
    matches = list(base.rglob(safe))
    if not matches:
        raise HTTPException(404, "Image not found")
    p = matches[0]
    return FileResponse(p, filename=p.name)


# ---------------------------------------------------------------------------
# Website Import (URL -> discover all products -> no-AI scrape via Link Import)
# ---------------------------------------------------------------------------

def _website_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _website_error(exc: Exception) -> HTTPException:
    code = str(exc)
    if code == "url_required":
        return HTTPException(400, "Website URL is required")
    if code == "invalid_url":
        return HTTPException(400, "Invalid website URL")
    if code == "no_products_found":
        return HTTPException(400, "No products were discovered on this site")
    return HTTPException(400, code)


def _template_transfer_error(exc: TemplateTransferError) -> HTTPException:
    return HTTPException(400, str(exc))


async def _read_upload_pair(source_file: UploadFile, template_file: UploadFile) -> tuple[bytes, str, bytes, str]:
    source_data = await source_file.read()
    template_data = await template_file.read()
    return source_data, source_file.filename or "", template_data, template_file.filename or ""


@app.post("/api/template-transfer/inspect")
async def template_transfer_inspect_api(
    source_file: UploadFile = File(...),
    template_file: UploadFile = File(...),
    source_sheet: str = Form(""),
    source_header_row: str = Form(""),
    template_sheet: str = Form(""),
    template_header_row: str = Form(""),
) -> dict[str, Any]:
    source_data, source_name, template_data, template_name = await _read_upload_pair(source_file, template_file)
    try:
        return inspect_transfer(
            source_data,
            source_name,
            template_data,
            template_name,
            source_sheet=source_sheet or None,
            source_header_row=source_header_row or None,
            template_sheet=template_sheet or None,
            template_header_row=template_header_row or None,
        )
    except TemplateTransferError as exc:
        raise _template_transfer_error(exc)


@app.post("/api/template-transfer/preview")
async def template_transfer_preview_api(
    source_file: UploadFile = File(...),
    template_file: UploadFile = File(...),
    source_sheet: str = Form(""),
    template_sheet: str = Form(""),
    source_header_row: str = Form("1"),
    template_header_row: str = Form("1"),
    mapping: str = Form("[]"),
    preview_limit: int = Form(15),
) -> dict[str, Any]:
    source_data, source_name, template_data, template_name = await _read_upload_pair(source_file, template_file)
    try:
        return preview_transfer(
            source_data,
            source_name,
            template_data,
            template_name,
            source_sheet=source_sheet or None,
            source_header_row=source_header_row,
            template_sheet=template_sheet or None,
            template_header_row=template_header_row,
            mapping=mapping,
            preview_limit=preview_limit,
        )
    except TemplateTransferError as exc:
        raise _template_transfer_error(exc)


@app.post("/api/template-transfer/export")
async def template_transfer_export_api(
    source_file: UploadFile = File(...),
    template_file: UploadFile = File(...),
    source_sheet: str = Form(""),
    template_sheet: str = Form(""),
    source_header_row: str = Form("1"),
    template_header_row: str = Form("1"),
    mapping: str = Form("[]"),
) -> StreamingResponse:
    source_data, source_name, template_data, template_name = await _read_upload_pair(source_file, template_file)
    try:
        data, _meta = export_transfer(
            source_data,
            source_name,
            template_data,
            template_name,
            source_sheet=source_sheet or None,
            source_header_row=source_header_row,
            template_sheet=template_sheet or None,
            template_header_row=template_header_row,
            mapping=mapping,
        )
    except TemplateTransferError as exc:
        raise _template_transfer_error(exc)
    ext = ".xlsm" if template_name.lower().endswith(".xlsm") else ".xlsx"
    return StreamingResponse(
        BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="template_transfer{ext}"'},
    )


@app.get("/api/template-transfer/presets")
def template_transfer_presets_list_api() -> dict[str, Any]:
    return {"presets": list_template_presets()}


@app.post("/api/template-transfer/presets")
def template_transfer_presets_save_api(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    try:
        return save_template_preset(
            body.get("name"),
            body.get("template_headers"),
            body.get("entries"),
        )
    except TemplateTransferError as exc:
        raise _template_transfer_error(exc)


@app.delete("/api/template-transfer/presets/{preset_id}")
def template_transfer_presets_delete_api(preset_id: int) -> dict[str, Any]:
    if not delete_template_preset(preset_id):
        raise HTTPException(404, "preset_not_found")
    return {"deleted": preset_id}


@app.post("/api/website-import/discover")
def website_import_discover(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    url = str(body.get("url") or "").strip()
    if not url:
        raise HTTPException(400, "Website URL is required")
    limit = max(0, _website_int(body.get("limit"), 0))
    max_products = body.get("max_products")
    max_products = max(1, _website_int(max_products, 0)) if max_products not in (None, "", 0) else None
    try:
        return discover_website_products(url, limit=limit, max_products=max_products)
    except ValueError as e:
        raise _website_error(e)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"Discovery failed: {e}")


@app.post("/api/website-import/export")
def website_import_export_api(body: dict[str, Any] = Body(...)) -> StreamingResponse:
    products = body.get("products") if isinstance(body.get("products"), list) else []
    if not products:
        raise HTTPException(400, "No discovered products to export")
    if len(products) > 20000:
        raise HTTPException(400, "Too many products to export")
    template = str(body.get("template") or body.get("format") or "standard").strip().lower()
    filename = "discovered_products_lyvo.xlsx" if template in ("lyvo", "lyvo_template") else "discovered_products.xlsx"
    try:
        data = export_website_discovered_products(
            products,
            site_url=str(body.get("url") or "") or None,
            template=template,
        )
    except Exception as e:
        raise HTTPException(500, f"Export failed: {e}")
    return StreamingResponse(
        BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/website-import/jobs")
def create_website_import_job_api(
    background_tasks: BackgroundTasks,
    body: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    url = str(body.get("url") or "").strip() or None
    products = body.get("products") if isinstance(body.get("products"), list) else None
    product_urls = body.get("product_urls") if isinstance(body.get("product_urls"), list) else None
    if not url and not products and not product_urls:
        raise HTTPException(400, "Website URL is required")
    limit = max(0, _website_int(body.get("limit"), 0))
    use_ai = bool(body.get("use_ai"))
    mode_raw = str(body.get("website_mode") or body.get("mode") or "").strip().lower()
    discovered_only = bool(body.get("discovered_only")) or mode_raw in ("discovered", "direct", "discovered_only")
    platform = body.get("platform")
    try:
        job = create_website_import_job(
            url,
            limit=limit,
            use_ai=use_ai,
            discovered_only=discovered_only,
            product_urls=product_urls,
            products=products,
            platform=str(platform) if platform else None,
        )
    except ValueError as e:
        raise _website_error(e)
    background_tasks.add_task(run_website_job, int(job["job_id"]), None)
    job["status"] = "queued"
    return job


@app.get("/api/website-import/jobs")
def list_website_import_jobs_api(limit: int = 200) -> dict[str, Any]:
    return {"jobs": list_website_import_jobs(limit=limit)}


@app.post("/api/website-import/jobs/{job_id}/cancel")
def cancel_website_import_job_api(job_id: int) -> dict[str, Any]:
    job = get_link_job(job_id)
    if not job or (job.get("summary") or {}).get("job_type") != "website":
        raise HTTPException(404, "Website job not found")
    ok = cancel_link_job(job_id)
    if not ok:
        raise HTTPException(409, "Job is not running or paused")
    fresh = get_link_job(job_id) or job
    status = str(fresh.get("status") or "")
    return {"id": job_id, "status": status if status in ("cancelled", "paused") else "cancelling"}
