import shutil
import threading
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.formparsers import MultiPartParser
from starlette.requests import Request as StarletteRequest

# Allow large Excel files and many product images/folders.
# Starlette Request.form() defaults to max_files=1000,max_fields=1000,max_part_size=1MB
# and passes them explicitly, so we must override Request.form (not only parser defaults).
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

from .db import get_conn, init_db, q1, utc_now
from .service import UPLOADS, analyze_batch, create_batch, export_batch_excel, get_batch_summary

load_dotenv()

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"

app = FastAPI(title="Muraqib")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.on_event("startup")
def _startup() -> None:
    UPLOADS.mkdir(parents=True, exist_ok=True)
    init_db()


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "name": "Muraqib"}


@app.post("/api/batches")
async def upload_batch(excel: UploadFile = File(...), images: list[UploadFile] = File(default=[])) -> dict[str, Any]:
    if not excel.filename:
        raise HTTPException(400, "Excel file is required")
    batch_dir = UPLOADS / "incoming" / uuid.uuid4().hex
    batch_dir.mkdir(parents=True, exist_ok=True)
    excel_path = batch_dir / Path(excel.filename).name
    with excel_path.open("wb") as f:
        shutil.copyfileobj(excel.file, f)

    image_paths: list[Path] = []
    images_dir = batch_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    for idx, img in enumerate(images):
        if not img.filename:
            continue
        safe_name = Path(img.filename).name
        dest = images_dir / safe_name
        # avoid collisions when two folders contain same filename
        if dest.exists():
            stem, suf = dest.stem, dest.suffix
            dest = images_dir / f"{stem}_{idx}{suf}"
        with dest.open("wb") as f:
            shutil.copyfileobj(img.file, f)
        image_paths.append(dest)

    batch_id = create_batch(excel_path, image_paths)
    return {"batch_id": batch_id}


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
            JOBS[job_id].update({"status": "done", "progress": 100, "message": "done", "result": {"open_issues": sum(c['c'] for c in result.get('issue_counts', []))}})
    except Exception as e:
        with JOBS_LOCK:
            JOBS[job_id].update({"status": "error", "progress": 100, "message": str(e)})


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


@app.get("/api/batches/{batch_id}")
def batch_detail(batch_id: int) -> dict[str, Any]:
    data = get_batch_summary(batch_id)
    if not data:
        raise HTTPException(404, "Batch not found")
    # lighten payload / hide local paths
    for p in data["products"]:
        p.pop("meta_json", None)
        if p.get("image_path"):
            p["image_file"] = Path(p["image_path"]).name
            p["image_path"] = None
    for i in data["issues"]:
        i.pop("meta_json", None)
    return data


@app.get("/api/batches/{batch_id}/export")
def export_batch(batch_id: int):
    data = get_batch_summary(batch_id)
    if not data:
        raise HTTPException(404, "Batch not found")
    path = export_batch_excel(batch_id)
    return FileResponse(path, filename=path.name, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")
