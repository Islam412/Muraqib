from __future__ import annotations

import copy
import csv
import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from html import unescape
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse

import httpx
from openpyxl import Workbook, load_workbook
from PIL import Image, ImageOps

from .db import (
    cache_get,
    cache_set,
    get_conn,
    init_db,
    link_failure_attempt,
    link_failure_counts,
    link_failure_get,
    link_failure_resolve,
    link_failure_resolve_stale,
    link_failure_upsert,
    link_failures_list,
    link_job_create,
    link_job_update,
    link_retry_event_create,
    link_retry_event_update,
    link_retry_events_list,
    link_row_upsert,
    q,
    q1,
    utc_now,
)
from .free_translate import clean_name as _clean_free_name, translate_name as _translate_name
from .providers import has_llm, has_vision_llm, llm_generate, reset_llm_circuits
from .utils import normalize_sku, parse_price, sha256_bytes

ROOT = Path(__file__).resolve().parent.parent
LINK_JOBS_DIR = ROOT / "data" / "link_jobs"
LINK_UPLOADS_DIR = ROOT / "data" / "uploads" / "link_jobs"

IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
}


# ---------------------------------------------------------------------------
# Runtime tuning (read lazily so .env loaded by main.py is honoured)
# ---------------------------------------------------------------------------
def _cfg_num(name: str, default: float, lo: float) -> float:
    try:
        return max(lo, float(os.environ.get(name, default)))
    except Exception:
        return default


def _http_timeout() -> float:
    return _cfg_num("LINK_HTTP_TIMEOUT", 10.0, 1.0)


def _image_timeout() -> float:
    return _cfg_num("LINK_IMAGE_TIMEOUT", 10.0, 1.0)


def _max_images() -> int:
    return int(_cfg_num("LINK_MAX_IMAGES", 5, 1))


def _row_concurrency() -> int:
    return int(_cfg_num("LINK_CONCURRENCY", 6, 1))


def _ai_batch_size() -> int:
    # Default 5 rows/request balances cost (fewer calls) vs latency (smaller prompts).
    # Clamp 1-20. Increase via LINK_AI_BATCH_SIZE for lower cost; decrease for speed.
    return max(1, min(20, int(_cfg_num("LINK_AI_BATCH_SIZE", 5, 1))))


def _ai_batch_concurrency() -> int:
    # Parallel AI batch requests (text-only). Keep modest to avoid rate limits.
    return max(1, min(8, int(_cfg_num("LINK_AI_CONCURRENCY", 3, 1))))


def _host_failure_limit() -> int:
    return int(_cfg_num("LINK_HOST_FAILURES", 4, 1))


def _host_cooldown_seconds() -> float:
    # A host blocked by transient failures is only skipped for this long, then
    # probed again (otherwise one flaky minute would hide page prices forever).
    return float(_cfg_num("LINK_HOST_COOLDOWN", 30.0, 1.0))


_WESERV_BASE = "https://images.weserv.nl/"


def _image_proxy() -> str:
    """Image proxy base URL used as a fallback when a host blocks direct fetches.

    Defaults to images.weserv.nl (free, keyless). Set ``LINK_IMAGE_PROXY=off`` to
    disable, or point it at another weserv-compatible endpoint.
    """
    raw = (os.environ.get("LINK_IMAGE_PROXY") or _WESERV_BASE).strip()
    if raw.lower() in ("0", "off", "none", "false", "no"):
        return ""
    return raw


def _proxy_url(url: str) -> str:
    base = _image_proxy()
    if not base:
        return url
    target = url.split("://", 1)[-1]
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}url={quote(target, safe='')}"


def _image_process_enabled() -> bool:
    raw = (os.environ.get("LINK_IMAGE_PROCESS") or "").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _image_max_dim() -> int:
    return int(_cfg_num("LINK_IMAGE_MAX_DIM", 1600, 0))


# ---------------------------------------------------------------------------
# Shared pooled HTTP client (one TLS handshake reused, huge speedup)
# ---------------------------------------------------------------------------
_client: httpx.Client | None = None
_client_lock = threading.Lock()


def _get_client() -> httpx.Client:
    global _client
    with _client_lock:
        if _client is None or _client.is_closed:
            _client = httpx.Client(
                follow_redirects=True,
                headers=HEADERS,
                timeout=_http_timeout(),
                limits=httpx.Limits(max_connections=64, max_keepalive_connections=32, keepalive_expiry=30.0),
            )
        return _client


# Hosts that keep timing out are skipped for the rest of the process so we do
# not pay the timeout on every row (e.g. www.noon.com is unreachable from some
# networks while f.nooncdn.com works fine).
_host_state: dict[str, dict[str, Any]] = {}
_host_lock = threading.Lock()

# Per-thread scrape context. Website Import fallback rows whose discovery data
# is complete set ``quick_only`` so a failed/blocked direct fetch returns fast
# instead of waiting on the reader proxy and headless browser (discovery will
# fill every field).
_scrape_ctx = threading.local()


def _set_scrape_quick_only(value: bool) -> None:
    _scrape_ctx.quick_only = bool(value)


def _scrape_quick_only() -> bool:
    return bool(getattr(_scrape_ctx, "quick_only", False))


def _host_of(url: str) -> str:
    try:
        return (urlparse(url).netloc or "").lower()
    except Exception:
        return ""


def _host_is_blocked(host: str) -> bool:
    if not host:
        return False
    with _host_lock:
        st = _host_state.get(host)
        if not st or not st.get("blocked"):
            return False
        until = float(st.get("blocked_until") or 0.0)
        if until and time.monotonic() >= until:
            # Cooldown elapsed: allow a fresh attempt (half-open circuit).
            st["blocked"] = False
            st["blocked_until"] = 0.0
            st["fails"] = 0
            return False
        return True


def _note_host_result(host: str, ok: bool) -> None:
    if not host:
        return
    with _host_lock:
        st = _host_state.setdefault(host, {"fails": 0, "blocked": False, "blocked_until": 0.0})
        if ok:
            st["fails"] = 0
            st["blocked"] = False
            st["blocked_until"] = 0.0
            return
        st["fails"] = int(st.get("fails", 0)) + 1
        if st["fails"] >= _host_failure_limit():
            st["blocked"] = True
            st["blocked_until"] = time.monotonic() + _host_cooldown_seconds()


def _reset_host_circuit(url: str | None) -> None:
    """Allow manual retries to reach hosts that were auto-blocked in-process."""
    host = _host_of(url or "")
    if not host:
        return
    with _host_lock:
        _host_state.pop(host, None)


def _safe_name(value: str) -> str:
    v = re.sub(r"[^A-Za-z0-9._-]+", "_", (value or "").strip()).strip("._")
    return v[:120] or "item"


_MIN_IMAGE_DIM = 40
_PLACEHOLDER_IMAGE_TOKENS = (
    "placeholder",
    "no-image",
    "noimage",
    "no_image",
    "spacer.",
    "transparent.",
    "blank.gif",
    "blank.png",
    "pixel.gif",
    "1x1.",
    "default-image",
    "default_image",
)


def _is_placeholder_image_url(url: Any) -> bool:
    """True for placeholder/SVG image URLs that must never be downloaded."""
    if not isinstance(url, str):
        return True
    raw = url.strip()
    if not raw:
        return True
    low = raw.lower()
    if low.startswith("data:"):
        return True
    try:
        path = unquote(urlparse(low).path or "")
    except Exception:
        path = low
    if path.endswith((".svg", ".svgz")):
        return True
    return any(tok in path for tok in _PLACEHOLDER_IMAGE_TOKENS)


def _split_image_cell(value: Any) -> list[str]:
    """Split a cell/list value that may carry several image URLs."""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        out: list[str] = []
        for item in value:
            out.extend(_split_image_cell(item))
        return out
    if isinstance(value, dict):
        return _split_image_cell(value.get("src") or value.get("url") or value.get("image") or "")
    text = str(value).strip()
    if not text:
        return []
    out: list[str] = []
    # Multiple URLs can be separated by newlines or pipes in the Excel cell;
    # whitespace is also accepted between URLs on the same line.
    for line in re.split(r"[\r\n|]+", text):
        for part in re.split(r"\s+", line.strip()):
            if part:
                out.append(part)
    return out


def _clean_image_urls(values: Any, limit: int | None = None) -> list[str]:
    """Return valid, deduplicated, non-placeholder http(s) image URLs."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in _split_image_cell(values):
        url = raw.strip()
        if not url.startswith(("http://", "https://")):
            continue
        if _is_placeholder_image_url(url):
            continue
        if url in seen:
            continue
        seen.add(url)
        out.append(url)
        if limit and len(out) >= limit:
            break
    return out


def _is_svg_payload(content: bytes) -> bool:
    head = (content or b"")[:1024].lstrip().lower()
    return head.startswith(b"<svg") or (head.startswith((b"<?xml", b"<!--")) and b"<svg" in head)


def build_images_zip(job_id: int) -> Path:
    """Build a ZIP of downloaded images named by SKU.

    Naming: first image <SKU>.<ext>, then <SKU>_1.<ext>, <SKU>_2.<ext>...
    This matches the files saved inside the job's images/<SKU>/ folder.
    """
    import zipfile

    job = get_link_job(job_id)
    if not job:
        raise ValueError("Link job not found")
    rows = job.get("rows") or []
    out = _job_dir(int(job_id)) / f"link_import_{int(job_id)}_images.zip"
    tmp = out.with_name(f"{out.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    used: dict[str, int] = {}
    added = 0
    # Images are already compressed (JPEG/PNG/WebP): store them as-is to make
    # the ZIP build fast instead of deflating hundreds of megabytes.
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as zf:
        for row in rows:
            result = row.get("result") or {}
            sku = _safe_name(str(row.get("sku") or result.get("sku") or f"row_{row.get('row_index') or ''}"))
            images = result.get("downloaded_images") or []
            if not isinstance(images, list):
                continue
            # normalize to local paths (supports list[str] or list[{path,...}])
            paths: list[Path] = []
            for item in images:
                if isinstance(item, dict):
                    src_url = item.get("url")
                    if isinstance(src_url, str) and src_url and _is_placeholder_image_url(src_url):
                        continue
                raw = item.get("path") if isinstance(item, dict) else item
                if not raw:
                    continue
                p = Path(str(raw))
                if p.exists() and p.is_file():
                    paths.append(p)
            for seq, p in enumerate(paths, start=1):
                ext = p.suffix.lower() or ".jpg"
                if ext not in IMG_EXTS:
                    ext = ".jpg"
                # First image: <SKU>.<ext>; additional images: <SKU>_1, <SKU>_2...
                base = sku if seq == 1 else f"{sku}_{seq - 1}"
                name = f"{base}{ext}"
                # guard against duplicate SKUs / collisions
                key = name.lower()
                n = used.get(key, 0)
                if n:
                    stem = Path(name).stem
                    name = f"{stem}__{n + 1}{ext}"
                used[key] = n + 1
                zf.write(p, arcname=name)
                added += 1
    if added == 0:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise ValueError("No downloaded images found for this job")
    try:
        os.replace(tmp, out)
        return out
    except Exception:
        # Another response may still be streaming the previous file (Windows).
        # Serve this request from its unique temp path instead.
        return tmp


def _url_kind(url: str) -> str:
    u = (url or "").strip().lower()
    if not u:
        return "empty"
    path = urlparse(u).path
    if any(path.endswith(ext) for ext in IMG_EXTS):
        return "image_url"
    host = urlparse(u).netloc.lower()
    if any(x in host for x in ("noon.com", "amazon.", "amzn.")):
        return "product_page"
    if any(x in u for x in ("/p/", "/dp/", "/gp/product", "product")):
        return "product_page"
    return "unknown"


def _domain(url: str) -> str:
    try:
        return urlparse(url).netloc.lower()
    except Exception:
        return ""


def _product_id_from_url(url: str) -> str | None:
    u = url or ""
    m = re.search(r"/([A-Z0-9]{6,})/p/?", u, re.I)
    if m:
        return m.group(1).upper()
    m = re.search(r"/dp/([A-Z0-9]{8,})", u, re.I)
    if m:
        return m.group(1).upper()
    m = re.search(r"/gp/product/([A-Z0-9]{8,})", u, re.I)
    if m:
        return m.group(1).upper()
    return None


def _norm_header(v: Any) -> str:
    s = "" if v is None else str(v).strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s


def _detect_columns(headers: list[Any]) -> dict[str, int]:
    norm = [_norm_header(h) for h in headers]
    out: dict[str, int] = {}

    def find(*keys: str, exclude: set[int] | None = None) -> int | None:
        for i, h in enumerate(norm):
            if exclude and i in exclude:
                continue
            if any(k in h for k in keys):
                return i
        return None

    sale_price = find(
        "sale price", "sale_price", "sale-price", "special price",
        "\u0633\u0639\u0631 \u0627\u0644\u062e\u0635\u0645", "\u0633\u0639\u0631 \u0627\u0644\u0639\u0631\u0636",
        "\u0633\u0639\u0631 \u0628\u0639\u062f \u0627\u0644\u062e\u0635\u0645", "\u0627\u0644\u0633\u0639\u0631 \u0628\u0639\u062f \u0627\u0644\u062e\u0635\u0645",
    )
    exclude_sale = {sale_price} if sale_price is not None else set()
    sku = find("sku", "\u0643\u0648\u062f", "\u0631\u0645\u0632", "code")
    name = find("\u0627\u0633\u0645 \u0627\u0644\u0645\u0646\u062a\u062c", "product name", "name", "\u0627\u0633\u0645")
    price = find("\u0627\u0644\u0633\u0639\u0631", "price", exclude=exclude_sale)
    currency = find("currency", "\u0639\u0645\u0644\u0629", "\u0627\u0644\u0639\u0645\u0644\u0629")
    url = find("\u0631\u0627\u0628\u0637 \u0627\u0644\u0645\u0646\u062a\u062c", "product url", "product link", "url", "link", "\u0631\u0627\u0628\u0637")
    image = find("\u0627\u0644\u0635\u0648\u0631\u0629", "image", "img", "photo", "main image")
    description = find("\u0627\u0644\u0648\u0635\u0641", "description", "desc", "details")
    quantity = find("quantity", "qty", "\u0627\u0644\u0643\u0645\u064a\u0629", "\u0643\u0645\u064a\u0629")
    stock_status = find(
        "stock status", "stock_status", "stock-status", "availability",
        "\u062d\u0627\u0644\u0629 \u0627\u0644\u0645\u062e\u0632\u0648\u0646", "\u0627\u0644\u0645\u062e\u0632\u0648\u0646", "\u0627\u0644\u0625\u062a\u0627\u062d\u0629",
    )
    used: set[int] = set()
    for key, idx in [
        ("sku", sku), ("name", name), ("price", price), ("sale_price", sale_price),
        ("currency", currency), ("url", url), ("image", image), ("description", description),
        ("quantity", quantity), ("stock_status", stock_status),
    ]:
        if idx is None or idx in used:
            continue
        out[key] = idx
        used.add(idx)
    return out


def read_link_rows(excel_path: Path) -> dict[str, Any]:
    # read_only+data_only makes large files much faster/lighter than full load.
    wb = load_workbook(excel_path, data_only=True, read_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        rows_iter = ws.iter_rows(values_only=True)
        first = next(rows_iter, None)
        if first is None:
            return {"headers": [], "columns": {}, "items": [], "sheet_name": ws.title}

        buffer: list[tuple[int, tuple[Any, ...]]] = [(1, tuple(first or ()))]
        for i, row in enumerate(rows_iter, start=2):
            buffer.append((i, tuple(row or ())))
            if len(buffer) >= 30:
                break

        header_idx = 0
        header_row: tuple[Any, ...] = tuple(first or ())
        for idx, row in buffer:
            non_empty = sum(1 for v in row if v not in (None, ""))
            if non_empty >= 2:
                header_idx = idx
                header_row = row
                break

        headers = list(header_row or [])
        columns = _detect_columns(headers)

        def _row_to_item(row_pos: int, row: tuple[Any, ...]) -> dict[str, Any] | None:
            if not row or all(v in (None, "") for v in row):
                return None

            def get(col: str) -> Any:
                cidx = columns.get(col)
                if cidx is None or cidx >= len(row):
                    return None
                return row[cidx]

            source_url = str(get("url") or "").strip() or None
            image_urls = _clean_image_urls(_split_image_cell(get("image")), limit=_max_images())
            image_url = image_urls[0] if image_urls else None
            if not source_url:
                for v in row:
                    s = str(v or "").strip()
                    if s.startswith("http") and _url_kind(s) != "image_url":
                        source_url = s
                        break
            if not image_urls:
                for v in row:
                    for s in _split_image_cell(v):
                        if not s.startswith("http"):
                            continue
                        if _url_kind(s) == "image_url" and not _is_placeholder_image_url(s):
                            image_urls = [s]
                            image_url = s
                            break
                    if image_urls:
                        break
            sku = normalize_sku(get("sku")) or normalize_sku(_product_id_from_url(source_url or "")) or f"ROW_{row_pos}"
            name = str(get("name") or "").strip() or None
            description = _clean_text(get("description"))
            price = parse_price(get("price"))
            sale_price = parse_price(get("sale_price"))
            quantity = _normalize_quantity(get("quantity"))
            stock_status = _normalize_stock_status(get("stock_status"))
            cur_raw = str(get("currency") or "").strip().upper()
            source_currency = cur_raw if re.fullmatch(r"[A-Z]{3}", cur_raw) else None
            if not source_url and not image_url and not name and not description:
                return None
            return {
                "row_index": row_pos,
                "sku": sku,
                "source_name": name,
                "source_description": description,
                "source_price": price,
                "source_sale_price": sale_price,
                "source_quantity": quantity,
                "source_stock_status": stock_status,
                "source_currency": source_currency,
                "has_currency_column": "currency" in columns,
                "source_url": source_url,
                "image_url": image_url,
                "image_urls": image_urls,
            }

        items: list[dict[str, Any]] = []
        # rows already buffered after the header
        for row_pos, row in buffer:
            if row_pos <= header_idx:
                continue
            item = _row_to_item(row_pos, row)
            if item:
                items.append(item)
        # stream the rest (no full materialization)
        for row_pos, row in enumerate(rows_iter, start=len(buffer) + 1):
            item = _row_to_item(row_pos, tuple(row or ()))
            if item:
                items.append(item)
        return {"headers": [str(h) if h is not None else "" for h in headers], "columns": columns, "items": items, "sheet_name": ws.title}
    finally:
        try:
            wb.close()
        except Exception:
            pass


def _fetch(url: str, timeout: float | None = None, headers: dict[str, str] | None = None) -> httpx.Response:
    t = httpx.Timeout(timeout or _http_timeout(), connect=min(10.0, timeout or _http_timeout()))
    resp = _get_client().get(url, timeout=t, headers=headers or None)
    resp.raise_for_status()
    return resp


_NOON_HOSTS = ("noon.com", "www.noon.com")


# The catalog endpoint is served through Envoy and drops requests that do not
# look like browser CORS calls (plain JSON Accept alone times out/blackholes),
# so send the same fetch metadata a real browser sends.
_NOON_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9,ar;q=0.8",
    "Referer": "https://www.noon.com/",
    "Origin": "https://www.noon.com",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
}


def _is_noon_url(url: str) -> bool:
    host = _domain(url)
    return host == "noon.com" or host.endswith(".noon.com")


def _noon_sku_from_url(url: str) -> str | None:
    # /egypt-en/<slug>/N12345A/p/  or  /p/N12345A  or bare SKU
    u = url or ""
    m = re.search(r"/([A-Z][A-Z0-9]{5,})/p(?:/|$|[?#])", u, re.I)
    if m:
        return m.group(1).upper()
    m = re.search(r"/p/([A-Z0-9]{5,})(?:/|$|[?#])", u, re.I)
    if m:
        return m.group(1).upper()
    m = re.search(r"[?&]sku=([A-Z0-9]{5,})", u, re.I)
    if m:
        return m.group(1).upper()
    return _product_id_from_url(u)


def _strip_html(text: Any) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None
    # cheap tag strip; good enough for catalog descriptions
    s = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n\s*\n+", "\n", s).strip()
    return s or None


def _noon_specs_text(specs: Any) -> str | None:
    if not isinstance(specs, list):
        return None
    parts: list[str] = []
    for spec in specs:
        if not isinstance(spec, dict):
            continue
        name = _clean_text(spec.get("name") or spec.get("code"))
        value = _clean_text(spec.get("value"))
        if name and value and len(value) <= 120:
            parts.append(f"{name}: {value}")
        if len(parts) >= 8:
            break
    return "; ".join(parts) if parts else None


def _noon_url_currency(url: str) -> str | None:
    """Currency implied by the Noon storefront locale in the link."""
    u = (url or "").lower()
    if "/egypt-" in u or "en-eg" in u or "ar-eg" in u:
        return "EGP"
    if "/saudi-" in u or "en-sa" in u or "ar-sa" in u:
        return "SAR"
    if "/en-ae" in u or "/ar-ae" in u:
        return "AED"
    return None


def _scrape_noon_api(url: str) -> dict[str, Any] | None:
    """Free, keyless Noon catalog JSON for name/description/images only.

    Prices are NEVER taken from this endpoint: it serves the UAE (AED) catalog
    even for Egypt storefront links. Prices must come from the product HTML page.
    """
    if not _is_noon_url(url):
        return None
    sku = _noon_sku_from_url(url)
    if not sku:
        return None
    api = f"https://www.noon.com/_vs/nc/mp-customer-catalog-api/api/v1/u/{sku}/p"
    try:
        resp = _get_client().get(api, headers={**HEADERS, **_NOON_HEADERS}, timeout=_http_timeout())
    except Exception:
        return None
    if resp.status_code != 200:
        return None
    try:
        data = resp.json()
    except Exception:
        return None
    product = data.get("product") if isinstance(data, dict) else None
    if not isinstance(product, dict):
        return None

    name = _clean_text(product.get("product_title") or product.get("name"))
    brand = product.get("brand")
    if isinstance(brand, dict):
        brand = brand.get("name") or brand.get("code")
    brand = _clean_text(brand)

    images = product.get("image_urls") or product.get("imageKeys") or []
    flat_images: list[str] = []
    for img in images if isinstance(images, list) else []:
        if isinstance(img, str) and img.startswith("http"):
            flat_images.append(img)
        elif isinstance(img, str) and len(img) > 10:
            flat_images.append("https://f.nooncdn.com/" + img.lstrip("/"))
    flat_images = _clean_image_urls(flat_images, limit=_max_images())

    desc = _strip_html(product.get("long_description") or product.get("description"))
    specs = _noon_specs_text(product.get("specifications"))
    if specs and desc:
        # keep desc compact; specs are factual
        desc = (desc + "\n" + specs).strip()
    elif specs and not desc:
        desc = specs

    if not (name or flat_images or desc):
        return None
    return {
        "name": name,
        "description": desc,
        "images": flat_images[: _max_images()],
        "price": None,
        "currency": None,
        "brand": brand,
        "product_id": sku,
        "extraction_source": "noon_api",
    }


def _extract_jsonld(html: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in re.finditer(r'<script[^>]+type=["\'][^"\']*application/ld\+json[^"\']*["\'][^>]*>(.*?)</script>', html, re.S | re.I):
        raw = unescape(m.group(1)).strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        if isinstance(data, list):
            out.extend([x for x in data if isinstance(x, dict)])
        elif isinstance(data, dict):
            if isinstance(data.get("@graph"), list):
                out.extend([x for x in data["@graph"] if isinstance(x, dict)])
            out.append(data)
    return out


_TAG_ATTR_RE = re.compile(
    r'([A-Za-z_:][-A-Za-z0-9_:.]*)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s"\'=<>`]+))'
)


def _html_tag_attrs(tag: str) -> dict[str, str]:
    """Parse tag attributes linearly (avoids catastrophic regex backtracking)."""
    attrs: dict[str, str] = {}
    for m in _TAG_ATTR_RE.finditer(tag or ""):
        key = m.group(1).lower()
        value = m.group(2)
        if value is None:
            value = m.group(3)
        if value is None:
            value = m.group(4) or ""
        attrs.setdefault(key, value)
    return attrs


def _meta_content(html: str, prop: str) -> str | None:
    target = (prop or "").strip().lower()
    if not html or not target:
        return None
    for m in re.finditer(r"<meta\b[^>]*>", html, re.I):
        attrs = _html_tag_attrs(m.group(0))
        keys = (attrs.get("property"), attrs.get("name"))
        if not any((k or "").strip().lower() == target for k in keys):
            continue
        content = attrs.get("content")
        if content is not None:
            content = unescape(content).strip()
            if content:
                return content
    return None


def _clean_text(v: Any) -> str | None:
    if v is None:
        return None
    s = re.sub(r"<[^>]+>", " ", str(v))
    s = unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s or None


def _looks_arabic(text: Any) -> bool:
    s = str(text or "")
    return bool(re.search(r"[\u0600-\u06FF]", s))


STOCK_INSTOCK = "instock"
STOCK_OUTOFSTOCK = "outofstock"
_STATE_ORIGINAL_KEYS = (
    "compare_at_price", "compareAtPrice", "compare_at", "compareAt",
    "original_price", "originalPrice", "list_price", "listPrice",
    "regular_price", "regularPrice", "msrp", "MSRP",
    "strike_price", "strikePrice", "price_before_discount", "priceBeforeDiscount",
    "old_price", "oldPrice", "before_price", "beforePrice",
)
_SALE_PRICE_KEYS = (
    "sale_price", "salePrice", "selling_price", "sellingPrice",
    "discount_price", "discountPrice", "final_price", "finalPrice",
    "current_price", "currentPrice", "special_price", "specialPrice",
)
_QUANTITY_KEYS = (
    "inventory_quantity", "inventoryQuantity", "stock_quantity", "stockQuantity",
    "available_quantity", "availableQuantity", "inventory", "stock", "quantity", "qty",
)


def _normalize_stock_status(value: Any) -> str | None:
    """Map page/API availability to the two catalog values instock/outofstock."""
    if isinstance(value, bool):
        return STOCK_INSTOCK if value else STOCK_OUTOFSTOCK
    if value is None:
        return None
    s = str(value).strip().lower()
    if not s:
        return None
    if any(
        tok in s
        for tok in (
            "outofstock", "out_of_stock", "out of stock", "out-of-stock",
            "soldout", "sold_out", "sold out", "sold-out", "discontinued",
            "unavailable", "not available", "نفذ", "غير متوفر", "غير متاح", "مباع",
        )
    ):
        return STOCK_OUTOFSTOCK
    if any(
        tok in s
        for tok in (
            "instock", "in_stock", "in stock", "in-stock", "limitedavailability",
            "onlineonly", "instoreonly", "preorder", "pre_order", "pre-order",
            "onbackorder", "on_backorder", "backorder", "available", "متوفر", "متاح",
        )
    ):
        return STOCK_INSTOCK
    return None


def _normalize_quantity(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            f = float(value)
        except Exception:
            return None
        if f < 0 or f != f:
            return None
        return int(f) if f.is_integer() else int(round(f))
    s = str(value).strip()
    if not s:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", s.replace(",", ""))
    if not m:
        return None
    try:
        f = float(m.group(0))
    except ValueError:
        return None
    if f < 0:
        return None
    return int(f) if f.is_integer() else int(round(f))


def _pick_original_price(effective: float | None, *candidates: Any) -> float | None:
    vals = [parse_price(c) for c in candidates]
    vals = [v for v in vals if v is not None]
    if effective is not None:
        vals = [v for v in vals if v > effective]
    return max(vals) if vals else None


def _discount_prices(effective: Any, original: Any = None) -> tuple[float | None, float | None, float | None]:
    """Return ``(effective_price, original_price, sale_price)``.

    ``effective`` is the price currently shown/charged on the page. When an
    ``original`` (list/regular/compare-at) price is higher, the original price
    is returned along with the discounted sale price; otherwise there is no
    discount and ``sale_price`` is None.
    """
    eff = parse_price(effective)
    orig = parse_price(original)
    if eff is None and orig is not None:
        return orig, None, None
    if eff is None:
        return None, None, None
    if orig is not None and orig > eff:
        return eff, orig, eff
    return eff, None, None


def _resolve_source_pricing(price: Any, sale_price: Any = None) -> tuple[float | None, float | None, float | None]:
    """Resolve sheet/discovery ``price`` + optional ``sale_price`` columns.

    Returns ``(effective, original, sale)``: when a lower sale price is given,
    the regular price is the original and the sale price is the effective one.
    """
    p = parse_price(price)
    s = parse_price(sale_price)
    if p is not None and s is not None and s < p:
        return s, p, s
    eff = p if p is not None else s
    return eff, None, None


def _availability_from_dict(d: dict[str, Any]) -> str | None:
    if not isinstance(d, dict):
        return None
    for k in ("availability", "stock_status", "stockStatus", "availability_status", "availabilityStatus"):
        if k in d and d.get(k) is not None:
            st = _normalize_stock_status(d.get(k))
            if st:
                return st
    for k in ("in_stock", "inStock", "is_in_stock", "isInStock", "available"):
        if k in d and isinstance(d.get(k), bool):
            return STOCK_INSTOCK if d.get(k) else STOCK_OUTOFSTOCK
    for k in ("out_of_stock", "outOfStock", "sold_out", "soldOut"):
        if k in d and d.get(k) is True:
            return STOCK_OUTOFSTOCK
    return None


def _quantity_from_dict(d: dict[str, Any]) -> int | None:
    if not isinstance(d, dict):
        return None
    for k in _QUANTITY_KEYS:
        if k in d and d.get(k) is not None:
            q = _normalize_quantity(d.get(k))
            if q is not None:
                return q
    return None


def _inventory_level_qty(obj: Any) -> int | None:
    if not isinstance(obj, dict):
        return None
    lvl = obj.get("inventoryLevel")
    if isinstance(lvl, list):
        lvl = lvl[0] if lvl else None
    if isinstance(lvl, dict):
        q = _normalize_quantity(lvl.get("value"))
        if q is not None:
            return q
    return None


def _jsonld_product(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    for b in blocks:
        t = b.get("@type")
        types = t if isinstance(t, list) else [t]
        if not any(str(x).lower() == "product" for x in types if x):
            continue
        images = b.get("image")
        if isinstance(images, str):
            images = [images]
        elif isinstance(images, dict):
            images = [images.get("url")] if images.get("url") else []
        elif isinstance(images, list):
            flat = []
            for it in images:
                if isinstance(it, str):
                    flat.append(it)
                elif isinstance(it, dict) and it.get("url"):
                    flat.append(it["url"])
            images = flat
        else:
            images = []
        raw_offers = b.get("offers")
        if isinstance(raw_offers, dict):
            offer_list = [raw_offers]
        elif isinstance(raw_offers, list):
            offer_list = [o for o in raw_offers if isinstance(o, dict)]
        else:
            offer_list = []
        price = None
        original_price = None
        currency = None
        stock_status = None
        quantity = None
        list_types = ("listprice", "list price", "regularprice", "regular price", "msrp")
        for off in offer_list:
            spec = off.get("priceSpecification")
            specs = spec if isinstance(spec, list) else ([spec] if isinstance(spec, dict) else [])
            spec_eff = None
            spec_orig = None
            for sp in specs:
                if not isinstance(sp, dict):
                    continue
                sp_type = str(sp.get("priceType") or "").lower()
                sp_price = parse_price(sp.get("price"))
                if sp_price is None:
                    continue
                if any(tok in sp_type for tok in list_types):
                    spec_orig = sp_price if spec_orig is None else max(spec_orig, sp_price)
                else:
                    if spec_eff is None:
                        spec_eff = sp_price
                        if not currency and sp.get("priceCurrency"):
                            currency = sp.get("priceCurrency")
            off_type = str(off.get("priceType") or "").lower()
            price_is_list = any(tok in off_type for tok in list_types)
            eff_candidates: list[Any] = []
            orig_candidates: list[Any] = []
            if price_is_list:
                orig_candidates.append(off.get("price"))
                eff_candidates.append(off.get("salePrice"))
            else:
                eff_candidates.append(off.get("price"))
                if off.get("salePrice") is not None:
                    eff_candidates.append(off.get("salePrice"))
                orig_candidates.extend([
                    off.get("listPrice"), off.get("regularPrice"), off.get("originalPrice"),
                ])
            eff_candidates.extend([off.get("lowPrice"), off.get("highPrice"), spec_eff])
            if spec_orig is not None:
                orig_candidates.append(spec_orig)
            p = None
            for cand in eff_candidates:
                p = parse_price(cand)
                if p is not None:
                    break
            if p is not None:
                price = p
                currency = off.get("priceCurrency") or currency
                original_price = _pick_original_price(p, *orig_candidates)
                stock_status = _availability_from_dict(off)
                quantity = _inventory_level_qty(off)
                break
        if price is None:
            price = parse_price(b.get("price"))
            if price is not None:
                currency = b.get("priceCurrency")
                original_price = _pick_original_price(price, b.get("listPrice"), b.get("regularPrice"))
        if stock_status is None:
            for off in offer_list:
                st = _availability_from_dict(off)
                if st:
                    stock_status = st
                    break
        if stock_status is None:
            stock_status = _availability_from_dict(b)
        if quantity is None:
            quantity = _inventory_level_qty(b)
        brand = b.get("brand")
        if isinstance(brand, dict):
            brand = brand.get("name")
        return {
            "name": _clean_text(b.get("name")),
            "description": _clean_text(b.get("description")),
            "images": [str(x).strip() for x in images if str(x).strip().startswith("http")][:5],
            "price": price,
            "original_price": original_price,
            "currency": currency,
            "brand": _clean_text(brand),
            "stock_status": stock_status,
            "quantity": quantity,
        }
    return {}


def _next_data_product(html: str) -> dict[str, Any]:
    m = re.search(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', html, re.S | re.I)
    if not m:
        return {}
    try:
        data = json.loads(m.group(1))
    except Exception:
        return {}
    stack = [data]
    seen = 0
    while stack and seen < 6000:
        cur = stack.pop()
        seen += 1
        if isinstance(cur, dict):
            keys = {str(k).lower() for k in cur.keys()}
            if ("name" in keys or "productname" in keys) and ("price" in keys or "saleprice" in keys or "image" in keys or "images" in keys or "image_key" in keys):
                name = cur.get("name") or cur.get("product_name") or cur.get("productName")
                desc = cur.get("long_description") or cur.get("longDescription") or cur.get("description") or cur.get("short_description") or cur.get("feature_bullets")
                if isinstance(desc, list):
                    desc = " ".join(str(x) for x in desc if x)
                has_sale = cur.get("sale_price") is not None or cur.get("salePrice") is not None
                sale_val = cur.get("sale_price") if cur.get("sale_price") is not None else cur.get("salePrice")
                regular_val = cur.get("price") if cur.get("price") is not None else cur.get("list_price")
                price = parse_price(sale_val if has_sale and parse_price(sale_val) is not None else (regular_val if regular_val is not None else cur.get("min_price")))
                orig_candidates = [cur.get(k) for k in _STATE_ORIGINAL_KEYS]
                if has_sale and regular_val is not None:
                    orig_candidates.append(regular_val)
                original_price = _pick_original_price(price, *orig_candidates)
                stock_status = _availability_from_dict(cur)
                quantity = _quantity_from_dict(cur)
                imgs = cur.get("images") or cur.get("image") or cur.get("gallery") or cur.get("image_keys") or []
                if isinstance(imgs, str):
                    imgs = [imgs]
                flat: list[str] = []
                if isinstance(imgs, list):
                    for it in imgs:
                        if isinstance(it, str):
                            flat.append(it)
                        elif isinstance(it, dict):
                            for k in ("url", "image_url", "src", "original", "large", "key"):
                                v = it.get(k)
                                if isinstance(v, str) and v.startswith("http"):
                                    flat.append(v)
                                    break
                                if isinstance(v, str) and len(v) > 10 and "/" in v:
                                    flat.append("https://f.nooncdn.com/" + v.lstrip("/"))
                                    break
                brand = cur.get("brand")
                if isinstance(brand, dict):
                    brand = brand.get("name") or brand.get("code")
                if name or desc or flat or price:
                    return {
                        "name": _clean_text(name),
                        "description": _clean_text(desc),
                        "images": [x for x in flat if x.startswith("http")][:5],
                        "price": price,
                        "original_price": original_price,
                        "brand": _clean_text(brand),
                        "stock_status": stock_status,
                        "quantity": quantity,
                    }
            for v in cur.values():
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            for v in cur:
                if isinstance(v, (dict, list)):
                    stack.append(v)
    return {}


_PRICE_KEYS = (
    "sale_price", "salePrice", "selling_price", "sellingPrice",
    "discount_price", "discountPrice", "final_price", "finalPrice",
    "current_price", "currentPrice", "special_price", "specialPrice",
    "price", "list_price", "listPrice", "regular_price", "regularPrice",
    "lowPrice", "low_price", "highPrice", "high_price",
    "unit_price", "unitPrice", "amount", "min_price",
)
_PRODUCT_CONTEXT_KEYS = (
    "sku", "product_id", "productId", "product_name", "productName",
    "images", "image", "description", "brand", "variants", "product",
)
_CURRENCY_KEYS = ("currency", "currency_code", "currencyCode", "priceCurrency", "price_currency")
_OFFER_KEYS = ("offer_code", "offerCode", "code", "id")


def _wanted_offer_code(url: str) -> str | None:
    m = re.search(r"[?&]o=([A-Za-z0-9]+)", url or "", re.I)
    return m.group(1).upper() if m else None


def _dict_currency(cur: dict[str, Any]) -> str | None:
    for key in _CURRENCY_KEYS:
        v = cur.get(key)
        if isinstance(v, str) and re.fullmatch(r"[A-Za-z]{3}", v.strip()):
            return v.strip().upper()
    return None


def _dominant_currency(text: str) -> str | None:
    counts: dict[str, int] = {}
    for m in re.finditer(r'"(?:currency|priceCurrency|currencyCode|currency_code)"\s*:\s*"([A-Za-z]{3})"', text):
        c = m.group(1).upper()
        counts[c] = counts.get(c, 0) + 1
    if not counts:
        return None
    return max(counts, key=counts.get)


def _next_data_json(html: str) -> Any:
    m = re.search(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', html, re.S | re.I)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except Exception:
        return None


_STATE_SCRIPT_IDS = (
    "__NEXT_DATA__", "__INITIAL_STATE__", "__PRELOADED_STATE__", "__NUXT_DATA__",
    "__APOLLO_STATE__", "__NUXT__", "__INITIAL_DATA__",
)


def _state_json_blobs(html: str) -> list[tuple[str, Any]]:
    """Find embedded JSON state (Next.js/Nuxt/Vue/Redux) that may hold the price."""
    blobs: list[tuple[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for m in re.finditer(r'<script[^>]+id=["\']([^"\']+)["\'][^>]*>(.*?)</script>', html, re.S | re.I):
        sid = m.group(1).strip()
        if sid not in _STATE_SCRIPT_IDS or ("id", sid) in seen:
            continue
        try:
            parsed = json.loads(m.group(2))
        except Exception:
            continue
        seen.add(("id", sid))
        blobs.append(("next_data" if sid == "__NEXT_DATA__" else "state_json", parsed))
    # Inline `window.__INITIAL_STATE__ = {...}` style scripts.
    for m in re.finditer(r'<script[^>]*>(.*?)</script>', html, re.S | re.I):
        body = m.group(1) or ""
        if "window." not in body or "{" not in body:
            continue
        for am in re.finditer(r'window\.([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\{.*\})\s*;?\s*$', body.strip(), re.S):
            name = am.group(1)
            if not any(tok in name.upper() for tok in ("STATE", "DATA", "PRODUCT", "APP")):
                continue
            try:
                parsed = json.loads(am.group(2))
            except Exception:
                continue
            key = ("window", name)
            if key in seen:
                continue
            seen.add(key)
            blobs.append(("state_json", parsed))
    return blobs


def _state_price_candidates(blob: Any, expected: str | None, wanted_offer: str | None) -> list[tuple[int, float, str | None]]:
    try:
        raw = json.dumps(blob, ensure_ascii=False)
    except Exception:
        raw = ""
    page_currency = _dominant_currency(raw) or (
        "EGP" if re.search(r'"(?:country|market|store)"\s*:\s*"(?:EG|egypt)"', raw, re.I) else None
    )
    candidates: list[tuple[int, float, str | None]] = []
    stack: list[Any] = [blob]
    seen = 0
    while stack and seen < 15000:
        cur = stack.pop()
        seen += 1
        if isinstance(cur, dict):
            cur_currency = _dict_currency(cur) or page_currency
            p_raw = next((cur[k] for k in _PRICE_KEYS if cur.get(k) is not None), None)
            p = parse_price(p_raw)
            if p is not None and p > 0:
                offer_val = " ".join(str(cur.get(k) or "") for k in _OFFER_KEYS).upper()
                rank = 0
                if wanted_offer and wanted_offer in offer_val:
                    rank = 3
                elif cur_currency and expected and cur_currency == expected:
                    rank = 2
                elif cur_currency:
                    rank = 1
                if expected is None and any(k in cur for k in _PRODUCT_CONTEXT_KEYS):
                    rank = max(rank, 2)
                candidates.append((rank, p, cur_currency))
            for v in cur.values():
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            for v in cur:
                if isinstance(v, (dict, list)):
                    stack.append(v)
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates


def _itemprop_value(html: str, prop: str) -> str | None:
    """Read a schema.org microdata property (meta content, attr or inner text)."""
    target = (prop or "").strip().lower()
    if not html or not target:
        return None
    for m in re.finditer(r"<([A-Za-z][A-Za-z0-9:-]*)\b([^>]*)>", html):
        attrs = _html_tag_attrs(m.group(2))
        if (attrs.get("itemprop") or "").strip().lower() != target:
            continue
        content = attrs.get("content")
        if content is not None and content.strip():
            val = _clean_text(unescape(content))
            if val:
                return val
        tag = m.group(1).lower()
        if tag in ("meta", "link", "img", "input", "br", "hr", "source"):
            continue
        close = html.lower().find(f"</{tag}>", m.end())
        if close != -1 and close - m.end() <= 4000:
            val = _clean_text(html[m.end():close])
            if val:
                return val
    return None


def _state_price_meta(blob: Any, effective: float | None) -> dict[str, Any]:
    """Extract original/list price, stock and quantity tied to the accepted state price."""
    meta: dict[str, Any] = {"original_price": None, "stock_status": None, "quantity": None}
    if effective is None:
        return meta
    stack: list[Any] = [blob]
    seen = 0
    matching: list[dict[str, Any]] = []
    ctx: list[dict[str, Any]] = []
    stock_keys = (
        "availability", "stock_status", "stockStatus", "in_stock", "inStock",
        "is_in_stock", "isInStock", "out_of_stock", "outOfStock",
    )
    qty_keys = _QUANTITY_KEYS
    while stack and seen < 12000:
        cur = stack.pop()
        seen += 1
        if isinstance(cur, dict):
            p_raw = next((cur[k] for k in _PRICE_KEYS if cur.get(k) is not None), None)
            p = parse_price(p_raw)
            if p is not None and abs(p - effective) < 0.005:
                matching.append(cur)
            elif any(k in cur for k in stock_keys + qty_keys) and any(
                k in cur for k in ("name", "title", "sku", "product", "productName", "variants", "offers", "price")
            ):
                ctx.append(cur)
            for v in cur.values():
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            for v in cur:
                if isinstance(v, (dict, list)):
                    stack.append(v)
    orig: list[float] = []
    for d in matching:
        for k in _STATE_ORIGINAL_KEYS + ("price",):
            v = parse_price(d.get(k))
            if v is not None and v > effective:
                orig.append(v)
    if orig:
        meta["original_price"] = max(orig)
    for d in matching + ctx:
        if meta["stock_status"] is None:
            meta["stock_status"] = _availability_from_dict(d)
        if meta["quantity"] is None:
            meta["quantity"] = _quantity_from_dict(d)
        if meta["stock_status"] is not None and meta["quantity"] is not None:
            break
    return meta


def _microdata_availability(html: str) -> str | None:
    if not html:
        return None
    for m in re.finditer(r"<([A-Za-z][A-Za-z0-9:-]*)\b([^>]*)>", html):
        attrs = _html_tag_attrs(m.group(2))
        if (attrs.get("itemprop") or "").strip().lower() != "availability":
            continue
        for key in ("content", "href"):
            val = attrs.get(key)
            if val:
                st = _normalize_stock_status(unescape(val))
                if st:
                    return st
        tag = m.group(1).lower()
        if tag in ("meta", "link", "img", "input", "br", "hr", "source"):
            continue
        close = html.lower().find(f"</{tag}>", m.end())
        if close != -1 and close - m.end() <= 200:
            st = _normalize_stock_status(unescape(html[m.end():close]))
            if st:
                return st
    return None


def _html_price(html: str, url: str | None = None) -> dict[str, Any]:
    """Extract the main product price from HTML with currency/offer validation.

    Checks embedded page state (__NEXT_DATA__/__INITIAL_STATE__/etc., preferring
    ?o=<offer_code> and the page's currency), JSON-LD Product offers, OpenGraph
    price meta tags, schema.org microdata and finally visible page text. Returns
    ``{"price": float|None, "currency": str|None, "source": str, "warning": str|None,
    "original_price": float|None, "stock_status": str|None, "quantity": int|None}``.
    ``price`` is the effective (selling/sale) price shown on the page; when a
    higher list/regular price exists it is returned in ``original_price``.
    """
    out: dict[str, Any] = {
        "price": None,
        "currency": None,
        "source": None,
        "warning": None,
        "original_price": None,
        "stock_status": None,
        "quantity": None,
    }
    if not html:
        return out
    expected = _noon_url_currency(url) if (url and _is_noon_url(url)) else None
    wanted_offer = _wanted_offer_code(url or "")

    def _accept(
        price: Any,
        currency: str | None,
        source: str,
        *,
        original: Any = None,
        stock: Any = None,
        quantity: Any = None,
    ) -> bool:
        p = parse_price(price)
        if p is None or p <= 0:
            return False
        if expected and currency and currency != expected:
            out["warning"] = f"html_price_currency_mismatch:{currency}_vs_{expected}"
            return False
        orig = parse_price(original)
        out.update({"price": p, "currency": currency or expected, "source": source, "warning": None})
        out["original_price"] = orig if (orig is not None and orig > p) else None
        out["stock_status"] = _normalize_stock_status(stock) if stock is not None else None
        out["quantity"] = _normalize_quantity(quantity) if quantity is not None else None
        return True

    for kind, blob in _state_json_blobs(html):
        for rank, p, cur_currency in _state_price_candidates(blob, expected, wanted_offer):
            if rank >= 2 or not expected or (cur_currency and cur_currency == expected):
                meta = _state_price_meta(blob, p)
                if _accept(
                    p,
                    cur_currency,
                    kind,
                    original=meta.get("original_price"),
                    stock=meta.get("stock_status"),
                    quantity=meta.get("quantity"),
                ):
                    return out

    product = _jsonld_product(_extract_jsonld(html))
    if product.get("price") is not None and _accept(
        product["price"],
        product.get("currency"),
        "jsonld",
        original=product.get("original_price"),
        stock=product.get("stock_status"),
        quantity=product.get("quantity"),
    ):
        return out

    meta_currency = (
        _meta_content(html, "product:price:currency")
        or _meta_content(html, "og:price:currency")
    )
    prod_price = parse_price(_meta_content(html, "product:price:amount"))
    og_price = parse_price(_meta_content(html, "og:price:amount"))
    prod_sale = parse_price(_meta_content(html, "product:sale_price:amount"))
    og_sale = parse_price(_meta_content(html, "og:price:sale_price:amount"))
    meta_effective: float | None = None
    meta_original: float | None = None
    if prod_price is not None:
        if prod_sale is not None and prod_sale < prod_price:
            meta_effective, meta_original = prod_sale, prod_price
        else:
            meta_effective = prod_price
    elif og_price is not None:
        if og_sale is not None and og_sale < og_price:
            meta_effective, meta_original = og_sale, og_price
        else:
            meta_effective = og_price
    elif prod_sale is not None:
        meta_effective = prod_sale
    elif og_sale is not None:
        meta_effective = og_sale
    elif parse_price(_meta_content(html, "og:price:price")) is not None:
        meta_effective = parse_price(_meta_content(html, "og:price:price"))
    if meta_effective is not None:
        if meta_original is None:
            meta_original = _pick_original_price(
                meta_effective,
                _meta_content(html, "product:original_price:amount"),
                _meta_content(html, "og:price:original_price:amount"),
                _meta_content(html, "product:list_price:amount"),
                _meta_content(html, "og:price:list_price:amount"),
                _meta_content(html, "product:compare_at_price:amount"),
                _meta_content(html, "og:price:compare_at_price:amount"),
                _meta_content(html, "product:regular_price:amount"),
            )
        meta_stock = None
        for prop in ("product:availability", "og:availability", "product:stock_status", "og:stock_status"):
            val = _meta_content(html, prop)
            if val:
                st = _normalize_stock_status(val)
                if st:
                    meta_stock = st
                    break
        if _accept(meta_effective, meta_currency, "meta", original=meta_original, stock=meta_stock):
            return out

    micro_price = parse_price(_itemprop_value(html, "price"))
    if micro_price is not None:
        micro_currency = _itemprop_value(html, "priceCurrency") or ""
        micro_currency = micro_currency.strip().upper() if re.fullmatch(r"[A-Za-z]{3}", micro_currency.strip()) else None
        if _accept(micro_price, micro_currency, "microdata", stock=_microdata_availability(html)):
            return out

    text_price, text_currency = _text_page_price(html)
    if text_price is not None and _accept(text_price, text_currency, "page_text"):
        return out
    return out


_TEXT_CURRENCY_PATTERNS = (
    (r"جنيه", "EGP"),
    (r"ج\.?\s?م\.?", "EGP"),
    (r"\bEGP\b", "EGP"),
    (r"(?<![A-Za-z])L\.?\s?E\.?(?![A-Za-z])", "EGP"),
    (r"\bLE\b", "EGP"),
    (r"درهم", "AED"),
    (r"د\.?\s?إ\.?", "AED"),
    (r"\bAED\b", "AED"),
    (r"ريال", "SAR"),
    (r"ر\.?\s?س\.?", "SAR"),
    (r"\bSAR\b", "SAR"),
    (r"\bKWD\b", "KWD"),
    (r"د\.?\s?ك\.?", "KWD"),
    (r"\bUSD\b", "USD"),
    (r"US\$", "USD"),
    (r"\bEUR\b", "EUR"),
    (r"\bGBP\b", "GBP"),
    (r"€", "EUR"),
    (r"£", "GBP"),
    (r"\$", "USD"),
)
_AR_DIGIT_TRANS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")


def _text_page_price(text: str) -> tuple[float | None, str | None]:
    """Extract a price from plain/markdown/HTML page text (e.g. reader-proxy output)."""
    if not text:
        return None, None
    clean = re.sub(r"<script\b.*?</script>|<style\b.*?</style>", " ", text, flags=re.S | re.I)
    clean = unescape(re.sub(r"<[^>]+>", " ", clean))
    clean = clean.translate(_AR_DIGIT_TRANS).replace("٬", "")
    num = r"([0-9][0-9,]*(?:\.[0-9]+)?)"
    for pat, currency in _TEXT_CURRENCY_PATTERNS:
        for expr in (rf"(?:{pat})\s*[\*:]*\s*{num}", rf"{num}\s*[\*:]*\s*(?:{pat})"):
            m = re.search(expr, clean, re.I)
            if m:
                val = parse_price(m.group(1))
                if val is not None:
                    return val, currency
    return None, None


def _html_proxy() -> str | None:
    """Free reader proxy used when direct product HTML times out (off to disable)."""
    v = (os.environ.get("LINK_HTML_PROXY", "https://r.jina.ai/") or "").strip()
    if not v or v.lower() == "off":
        return None
    return v.rstrip("/") + "/"


def _noon_html_urls(url: str) -> list[str]:
    """Candidate HTML URLs for a Noon product (SSR storefront path first, then direct)."""
    urls: list[str] = []
    sku = _noon_sku_from_url(url or "")
    m = re.search(r"^(https?://www\.noon\.com)/([a-z]{2}-[a-z]{2})/", url or "", re.I)
    if sku and m:
        query = urlparse(url).query
        suffix = ("?" + query) if query else ""
        urls.append(f"{m.group(1)}/{m.group(2).lower()}/_vs/nc/mp-customer-catalog-api/api/v1/u/{sku}/p{suffix}")
    if url:
        urls.append(url)
    return list(dict.fromkeys(urls))


def _reader_proxy_page(url: str, timeout: float | None = None, as_html: bool = True) -> tuple[str, dict[str, Any]]:
    """Read the product page via a free reader proxy when direct HTML is unreachable.

    Requests HTML (not markdown) by default so name/description/images/JSON-LD
    can be extracted with the normal HTML parser. Noon keeps the markdown format
    (``as_html=False``) because its local-currency price is visible in the text.
    """
    proxy = _html_proxy()
    empty: dict[str, Any] = {"price": None, "currency": None, "source": None, "warning": None}
    if not proxy or not url:
        return "", empty
    try:
        if as_html:
            resp = _fetch(proxy + url, timeout=timeout or 20.0, headers={"X-Return-Format": "html"})
        else:
            resp = _fetch(proxy + url, timeout=timeout or 20.0)
        text = resp.text or ""
    except Exception as e:
        empty["warning"] = f"reader_fetch_failed:{type(e).__name__}"
        return "", empty
    if not text:
        empty["warning"] = "reader_fetch_failed:empty"
        return "", empty
    found = _html_price(text, url)
    if found["price"] is None:
        found["warning"] = found["warning"] or "reader_price_not_found"
    return text, found


def _load_json_text(raw: Any) -> Any:
    """Parse JSON from a raw body, optional code fence, or HTML <pre> wrapper."""
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return raw
    text = str(raw).strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except Exception:
        pass
    m = re.search(r"<pre[^>]*>(.*?)</pre>", text, re.S | re.I)
    if m:
        try:
            return json.loads(unescape(m.group(1)))
        except Exception:
            return None
    return None


def _reader_proxy_json(url: str, timeout: float | None = None) -> Any:
    """Fetch JSON through the free reader proxy (read-only GET)."""
    proxy = _html_proxy()
    if not proxy or not url:
        return None
    try:
        resp = _fetch(proxy + url, timeout=timeout or 20.0, headers={"X-Return-Format": "text"})
        return _load_json_text(resp.text or "")
    except Exception:
        return None


def _playwright_fetch_html(url: str) -> tuple[str, dict[str, Any]]:
    """Optional headless-browser fallback (see ``app.browser_fetch``)."""
    try:
        from .browser_fetch import fetch_html
    except Exception as e:
        return "", {"error": f"not_installed:{type(e).__name__}"}
    return fetch_html(url)


def _playwright_fetch_text(url: str, timeout_ms: int | None = None) -> tuple[str, dict[str, Any]]:
    """Optional headless-browser raw text/JSON fetch."""
    try:
        from .browser_fetch import fetch_text
    except Exception as e:
        return "", {"error": f"not_installed:{type(e).__name__}"}
    return fetch_text(url, timeout_ms=timeout_ms)


def _playwright_fetch_json(url: str, timeout_ms: int | None = None) -> Any:
    text, _info = _playwright_fetch_text(url, timeout_ms=timeout_ms)
    return _load_json_text(text)


def _shopify_handle_from_url(url: str) -> str | None:
    try:
        path = urlparse(url or "").path or ""
    except Exception:
        return None
    parts = [p for p in path.split("/") if p]
    for i, seg in enumerate(parts[:-1]):
        if seg.lower() == "products":
            handle = unquote(parts[i + 1]).strip()
            if handle.lower().endswith((".json", ".js")):
                handle = handle.rsplit(".", 1)[0]
            if handle:
                return handle
    return None


def _shopify_raw_price(raw: Any, *, cents: bool = False) -> float | None:
    if raw is None:
        return None
    if cents:
        try:
            if isinstance(raw, (int, float)) or (isinstance(raw, str) and re.fullmatch(r"\d+", raw.strip())):
                value = float(raw) / 100.0
                return value if value > 0 else None
        except Exception:
            pass
    value = parse_price(raw)
    return value if value is not None and value > 0 else None


def _shopify_price_from_variants(variants: Any, *, cents: bool = False) -> float | None:
    """Pick the cheapest available variant price (fallback: cheapest any variant)."""
    return _shopify_pricing_from_variants(variants, cents=cents).get("price")


def _shopify_pricing_from_variants(variants: Any, *, cents: bool = False) -> dict[str, Any]:
    """Return effective price, compare-at original price, stock and tracked quantity."""
    out: dict[str, Any] = {"price": None, "original_price": None, "stock_status": None, "quantity": None}
    if not isinstance(variants, list):
        return out
    priced: list[tuple[bool, float, float | None, dict[str, Any]]] = []
    avail_flags: list[bool] = []
    for v in variants:
        if not isinstance(v, dict):
            continue
        price = _shopify_raw_price(v.get("price"), cents=cents)
        raw_compare = v.get("compare_at_price")
        compare = _shopify_raw_price(raw_compare, cents=cents) if raw_compare not in (None, "") else None
        avail = v.get("available")
        if isinstance(avail, bool):
            avail_flags.append(avail)
        if price is None:
            continue
        priced.append((avail is True, price, compare, v))
    if avail_flags:
        out["stock_status"] = STOCK_INSTOCK if any(avail_flags) else STOCK_OUTOFSTOCK
    qty_total = 0
    tracked = 0
    for _, _, _, v in priced:
        mgmt = v.get("inventory_management")
        if not (mgmt is True or (isinstance(mgmt, str) and mgmt.strip())):
            continue
        q = _normalize_quantity(v.get("inventory_quantity"))
        if q is None:
            continue
        tracked += 1
        qty_total += q
    if tracked:
        out["quantity"] = qty_total
    if not priced:
        return out
    available = [x for x in priced if x[0]]
    chosen = min(available or priced, key=lambda x: x[1])
    eff, compare = chosen[1], chosen[2]
    out["price"] = eff
    if compare is not None and compare > eff:
        out["original_price"] = compare
    return out


def _shopify_product_fields_from_payload(data: Any, *, cents: bool = False) -> dict[str, Any]:
    """Normalize Shopify ``/products/<handle>.json`` / ``.js`` payload to scrape fields."""
    if not isinstance(data, dict):
        return {}
    prod = data.get("product") if isinstance(data.get("product"), dict) else data
    if not isinstance(prod, dict):
        return {}
    title = _clean_text(prod.get("title") or prod.get("name")) or None
    raw_desc = prod.get("body_html") if prod.get("body_html") is not None else prod.get("description")
    desc = _strip_html(raw_desc) if isinstance(raw_desc, str) else (_clean_text(raw_desc) or None)
    images: list[Any] = []
    raw_images = prod.get("images")
    if isinstance(raw_images, list):
        for im in raw_images:
            if isinstance(im, dict):
                src = im.get("src") or im.get("url")
            else:
                src = im
            if isinstance(src, str) and src.strip():
                src = src.strip()
                if src.startswith("//"):
                    src = "https:" + src
                images.append(src)
    featured = prod.get("featured_image")
    if isinstance(featured, str) and featured.strip():
        src = featured.strip()
        if src.startswith("//"):
            src = "https:" + src
        if src.startswith(("http://", "https://")):
            images.append(src)
    variants = prod.get("variants") if isinstance(prod.get("variants"), list) else []
    pricing = _shopify_pricing_from_variants(variants, cents=cents)
    price = pricing.get("price")
    if price is None and prod.get("price") is not None:
        price = _shopify_raw_price(prod.get("price"), cents=cents)
    stock = pricing.get("stock_status")
    if stock is None and isinstance(prod.get("available"), bool):
        stock = STOCK_INSTOCK if prod["available"] else STOCK_OUTOFSTOCK
    sku = None
    for v in variants:
        if isinstance(v, dict) and v.get("sku"):
            sku = str(v.get("sku")).strip()
            break
    return {
        "scraped_name": title,
        "scraped_description": desc,
        "scraped_images": _clean_image_urls(images, limit=_max_images()),
        "scraped_price": price,
        "scraped_original_price": pricing.get("original_price"),
        "scraped_stock_status": stock,
        "scraped_quantity": pricing.get("quantity"),
        "brand": _clean_text(prod.get("vendor")) or None,
        "sku": sku,
    }


def _fetch_shopify_product_fields(url: str) -> dict[str, Any]:
    """Fetch Shopify product JSON for a /products/<handle> URL (direct/reader/browser)."""
    handle = _shopify_handle_from_url(url)
    if not handle:
        return {}
    p = urlparse(url)
    origin = f"{(p.scheme or 'https').lower()}://{p.netloc}"
    if not p.netloc:
        return {}
    for suffix, cents in ((".json", False), (".js", True)):
        jurl = f"{origin}/products/{quote(handle)}{suffix}"
        data = None
        try:
            resp = _fetch(jurl)
            data = _load_json_text(resp.text or "")
        except Exception:
            data = None
        if data is None:
            data = _reader_proxy_json(jurl)
        if data is None:
            data = _playwright_fetch_json(jurl)
        fields = _shopify_product_fields_from_payload(data, cents=cents)
        if fields and (fields.get("scraped_name") or fields.get("scraped_description")):
            fields["extraction_source"] = f"shopify{suffix}"
            return fields
    return {}


def _noon_html_page(url: str, timeout: float | None = None) -> tuple[str, dict[str, Any]]:
    """Fetch the Noon product page (direct, reader proxy, headless browser)."""
    empty: dict[str, Any] = {"price": None, "currency": None, "source": None, "warning": None}
    if not _host_is_blocked("www.noon.com"):
        for candidate in _noon_html_urls(url):
            try:
                resp = _fetch(candidate, timeout=timeout or min(_http_timeout(), 6.0))
                _note_host_result("www.noon.com", True)
            except Exception as e:
                empty["warning"] = f"html_fetch_failed:{type(e).__name__}"
                _note_host_result("www.noon.com", False)
                continue
            ct = (resp.headers.get("content-type") or "").lower()
            html = resp.text or ""
            if "html" not in ct and "<html" not in html[:1000].lower():
                continue
            found = _html_price(html, url)
            if found["price"] is not None:
                return html, found
            empty = found
    # Direct Noon HTML frequently times out from some networks; the free reader
    # proxy serves the same storefront page with the local-currency price intact.
    reader_html, reader_price = _reader_proxy_page(url, as_html=False)
    if reader_price["price"] is not None:
        return reader_html, reader_price
    if reader_price.get("warning"):
        empty["warning"] = (str(empty.get("warning")) + " | " if empty.get("warning") else "") + str(reader_price["warning"])
    # When both direct HTTP and the reader proxy fail (e.g. reader IP blocked),
    # render the page in a local headless browser as the final fallback.
    try:
        pw_html, pw_info = _playwright_fetch_html(url)
    except Exception as e:
        pw_html, pw_info = "", {"error": type(e).__name__}
    if pw_html:
        found = _html_price(pw_html, url)
        if found["price"] is not None:
            return pw_html, found
        found["warning"] = found.get("warning") or "playwright_price_not_found"
        return "", found
    pw_error = str((pw_info or {}).get("error") or "")
    if pw_error and pw_error != "disabled":
        note = f"playwright_failed:{pw_error}"
        empty["warning"] = (str(empty.get("warning")) + " | " if empty.get("warning") else "") + note
    return "", empty


def _noon_html_price(url: str, timeout: float | None = None) -> dict[str, Any]:
    """Return only the currency-verified page price extracted from Noon HTML."""
    return _noon_html_page(url, timeout=timeout)[1]


def _html_page_fields(html: str, url: str) -> dict[str, Any]:
    """Parse name/description/images/brand and the currency-verified price from page HTML."""
    blocks = _extract_jsonld(html)
    product = _jsonld_product(blocks)
    nd = _next_data_product(html)
    name = product.get("name") or nd.get("name") or _meta_content(html, "og:title") or _meta_content(html, "twitter:title")
    desc = product.get("description") or nd.get("description") or _meta_content(html, "og:description") or _meta_content(html, "description")
    images = (product.get("images") or []) + (nd.get("images") or [])
    og_img = _meta_content(html, "og:image")
    if og_img and og_img.startswith("http") and not _is_placeholder_image_url(og_img):
        images = [og_img] + [i for i in images if i != og_img]
    uniq = _clean_image_urls(images, limit=_max_images())
    hp = _html_price(html, url)
    effective = hp.get("price")
    original = hp.get("original_price") or _pick_original_price(
        effective, product.get("original_price"), nd.get("original_price")
    )
    stock = hp.get("stock_status") or product.get("stock_status") or nd.get("stock_status") or _microdata_availability(html)
    quantity = hp.get("quantity")
    if quantity is None:
        quantity = product.get("quantity") if product.get("quantity") is not None else nd.get("quantity")
    return {
        "scraped_name": _clean_text(name),
        "scraped_description": _clean_text(desc),
        "scraped_images": uniq,
        "scraped_price": effective,
        "scraped_original_price": original,
        "scraped_stock_status": stock,
        "scraped_quantity": quantity,
        "currency": hp.get("currency"),
        "brand": _clean_text(product.get("brand") or nd.get("brand")),
        "price_warning": hp.get("warning"),
    }


def _is_failed_scrape(payload: dict[str, Any] | None) -> bool:
    """True when a scrape captured a network failure or no page price.

    A missing price is never cached: otherwise pages whose price couldn't be
    extracted once (e.g. JS-rendered price, transient block) would stay without
    a price forever, even after retries or extractor improvements.
    """
    if not isinstance(payload, dict):
        return False
    if payload.get("error") or payload.get("scraped_price") is None:
        return True
    # A cached page without any product identity is almost always an old
    # reader-proxy markdown/error capture (often with a wrong price). Force a
    # fresh structured fetch instead of reusing it forever.
    if not payload.get("scraped_name") and not payload.get("scraped_description"):
        return True
    warning = str(payload.get("warning") or "")
    return bool(
        warning.startswith("html_fetch_failed")
        or warning.startswith("reader_fetch_failed")
        or "html_fetch_failed" in warning
        or "reader_fetch_failed" in warning
        or warning == "reader_price_not_found"
    )


def scrape_product_page(url: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "source_url": url,
        "url_type": _url_kind(url) if url else "empty",
        "domain": _domain(url),
        "product_id": _product_id_from_url(url),
    }
    if not url:
        result["error"] = "missing_url"
        return result
    kind = result["url_type"]
    if kind == "image_url":
        result["scraped_images"] = [url]
        result["extraction_source"] = "image_url"
        return result
    cache_key = "scrape:" + sha256_bytes(url.encode("utf-8"))
    conn = get_conn()
    cached = cache_get(conn, cache_key)
    if cached and _is_failed_scrape(cached):
        # A previous timeout/failed price fetch must never stick forever.
        try:
            conn.execute("DELETE FROM analysis_cache WHERE cache_key=?", (cache_key,))
            conn.commit()
        except Exception:
            pass
        cached = None
    conn.close()
    if cached:
        cached["cache"] = "hit"
        return cached

    # Price ALWAYS comes from the product page HTML, never from the catalog API
    # (the public Noon JSON serves the UAE/AED catalog even for Egypt links).
    noon_html, noon_price = ("", None)
    if _is_noon_url(url):
        noon_html, noon_price = _noon_html_page(url)
    noon = _scrape_noon_api(url)
    if noon or noon_html:
        fields = _html_page_fields(noon_html, url) if noon_html else {}
        noon_qty = (noon_price or {}).get("quantity")
        if noon_qty is None:
            noon_qty = fields.get("scraped_quantity")
        result.update({
            "scraped_name": fields.get("scraped_name") or (noon or {}).get("name"),
            "scraped_description": fields.get("scraped_description") or (noon or {}).get("description"),
            "scraped_images": fields.get("scraped_images") or (noon or {}).get("images") or [],
            "scraped_price": (noon_price or {}).get("price"),
            "scraped_original_price": _pick_original_price(
                (noon_price or {}).get("price"),
                (noon_price or {}).get("original_price"),
                fields.get("scraped_original_price"),
            ),
            "scraped_stock_status": (noon_price or {}).get("stock_status") or fields.get("scraped_stock_status"),
            "scraped_quantity": noon_qty,
            "currency": (noon_price or {}).get("currency"),
            "brand": fields.get("brand") or (noon or {}).get("brand"),
            "product_id": (noon or {}).get("product_id") or result.get("product_id"),
            "extraction_source": "noon_api+html" if (noon and noon_html) else ("noon_html" if noon_html else "noon_api"),
            "warning": (noon_price or {}).get("warning"),
        })
        if not _is_failed_scrape(result):
            conn = get_conn()
            cache_set(conn, cache_key, "scrape", result)
            conn.commit()
            conn.close()
        return result

    host = result.get("domain") or _host_of(url)
    blocked = _host_is_blocked(host)
    quick_only = _scrape_quick_only()
    html = ""
    source = ""
    warning = None
    direct_error: str | None = None
    if not blocked:
        try:
            resp = _fetch(url)
            _note_host_result(host, True)
            html = resp.text or ""
            if html:
                source = "jsonld/next/meta"
        except Exception as e:
            direct_error = type(e).__name__
            _note_host_result(host, False)
    if not html and not quick_only:
        # Direct fetch failed or the host is in cooldown: try the free reader proxy.
        html, price_info = _reader_proxy_page(url)
        if html:
            source = "reader_proxy"
            warning = price_info.get("warning")
            if blocked and price_info.get("price") is None:
                warning = "host_blocked" + (f" | {warning}" if warning else "")
    if not html and not quick_only:
        # Local headless browser fallback. Many Shopify/Cloudflare storefronts
        # reject plain HTTP clients with 429 while a real browser is served.
        try:
            pw_html, pw_info = _playwright_fetch_html(url)
        except Exception as e:
            pw_html, pw_info = "", {"error": type(e).__name__}
        if pw_html:
            html = pw_html
            source = "playwright"
            warning = None
        else:
            if blocked:
                result["error"] = "host_blocked"
                return result
            result["error"] = f"fetch_failed:{direct_error or 'unknown'}"
            return result
    if not html:
        # quick_only (complete discovery data): skip proxy/browser fallbacks.
        result["quick_only_failed"] = True
        if blocked:
            result["error"] = "host_blocked"
        else:
            result["error"] = f"fetch_failed:{direct_error or 'unknown'}"
        return result
    fields = _html_page_fields(html, url)
    warning = fields.pop("price_warning", None) or warning
    # Shopify product JSON fills gaps on themes whose HTML lacks name/description.
    # Only attempted when the page HTML gave no product name (and never while the
    # host circuit-breaker is open, to respect the cooldown).
    if not fields.get("scraped_name") and not blocked and not quick_only and _shopify_handle_from_url(url):
        sj = _fetch_shopify_product_fields(url)
        if sj:
            for k in ("scraped_name", "scraped_description"):
                if not fields.get(k) and sj.get(k):
                    fields[k] = sj[k]
            if not fields.get("scraped_images") and sj.get("scraped_images"):
                fields["scraped_images"] = list(sj["scraped_images"])
            if not fields.get("brand") and sj.get("brand"):
                fields["brand"] = sj["brand"]
            if fields.get("scraped_price") is None and sj.get("scraped_price") is not None:
                fields["scraped_price"] = sj["scraped_price"]
                if sj.get("scraped_original_price") is not None:
                    fields["scraped_original_price"] = sj["scraped_original_price"]
                cur = _dominant_currency(html) or fields.get("currency") or sj.get("currency")
                if cur:
                    fields["currency"] = cur
            elif not fields.get("scraped_original_price") and sj.get("scraped_original_price"):
                sjp = parse_price(sj.get("scraped_price"))
                fp = parse_price(fields.get("scraped_price"))
                if sjp is not None and fp is not None and abs(sjp - fp) < 0.005:
                    fields["scraped_original_price"] = sj["scraped_original_price"]
            if not fields.get("scraped_stock_status") and sj.get("scraped_stock_status"):
                fields["scraped_stock_status"] = sj["scraped_stock_status"]
            if fields.get("scraped_quantity") is None and sj.get("scraped_quantity") is not None:
                fields["scraped_quantity"] = sj["scraped_quantity"]
            sj_src = str(sj.get("extraction_source") or "").strip()
            if sj_src:
                source = (source + "+" + sj_src) if source else sj_src
    # JS-rendered prices: static HTML can have name/description/images (SEO/OG)
    # while the price is rendered client-side. Fall back to the local headless
    # browser and merge only the missing fields (price first).
    if fields.get("scraped_price") is None and not blocked and source != "playwright" and not quick_only:
        try:
            pw_html, pw_info = _playwright_fetch_html(url)
        except Exception as e:
            pw_html, pw_info = "", {"error": type(e).__name__}
        if pw_html:
            pw_fields = _html_page_fields(pw_html, url)
            pw_warning = pw_fields.pop("price_warning", None)
            if pw_fields.get("scraped_price") is not None:
                fields["scraped_price"] = pw_fields["scraped_price"]
                fields["currency"] = pw_fields.get("currency") or fields.get("currency")
                if pw_fields.get("scraped_original_price") is not None:
                    fields["scraped_original_price"] = pw_fields["scraped_original_price"]
                warning = None
                source = (source + "+playwright") if source else "playwright"
            elif pw_warning and not warning:
                warning = pw_warning
            elif pw_fields.get("scraped_original_price") and not fields.get("scraped_original_price"):
                po = parse_price(pw_fields.get("scraped_original_price"))
                fe = parse_price(fields.get("scraped_price"))
                if po is not None and fe is not None and po > fe:
                    fields["scraped_original_price"] = po
            for k in ("scraped_name", "scraped_description", "brand"):
                if not fields.get(k) and pw_fields.get(k):
                    fields[k] = pw_fields[k]
            if not fields.get("scraped_images") and pw_fields.get("scraped_images"):
                fields["scraped_images"] = list(pw_fields["scraped_images"])
            if not fields.get("currency") and pw_fields.get("currency"):
                fields["currency"] = pw_fields.get("currency")
            if not fields.get("scraped_stock_status") and pw_fields.get("scraped_stock_status"):
                fields["scraped_stock_status"] = pw_fields["scraped_stock_status"]
            if fields.get("scraped_quantity") is None and pw_fields.get("scraped_quantity") is not None:
                fields["scraped_quantity"] = pw_fields["scraped_quantity"]
        else:
            pw_err = str((pw_info or {}).get("error") or "")
            if pw_err and pw_err != "disabled":
                note = f"playwright_failed:{pw_err}"
                warning = f"{warning} | {note}" if warning else note
    result.update({**fields, "warning": warning, "extraction_source": source})
    if result.get("scraped_price") is None and not result.get("warning"):
        result["warning"] = "price_not_found"
    if not _is_failed_scrape(result):
        conn = get_conn()
        cache_set(conn, cache_key, "scrape", result)
        conn.commit()
        conn.close()
    return result


def _guess_ext(content_type: str | None, url: str) -> str:
    ct = (content_type or "").split(";")[0].strip().lower()
    mapping = {
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "image/bmp": ".bmp",
    }
    if ct in mapping:
        return mapping[ct]
    path = urlparse(url).path.lower()
    for ext in IMG_EXTS:
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    return ".jpg"


def _process_image_bytes(content: bytes, ext: str) -> tuple[bytes | None, str]:
    """Validate and normalise downloaded image bytes.

    Returns ``(bytes, ext)`` on success, or ``(None, ext)`` when the payload is
    not a readable image. Processing (EXIF orientation, optional downscale,
    re-encode to jpg/png) is best-effort; on any error the original bytes are
    kept so a valid image is never lost. Disable with ``LINK_IMAGE_PROCESS=0``.
    """
    if not content:
        return None, ext
    if _is_svg_payload(content):
        return None, ext
    try:
        with Image.open(BytesIO(content)) as im:
            im.load()
            # Tiny placeholder/icon payloads (e.g. 22x22 placeholder PNGs) are not product photos.
            if min(im.size) < _MIN_IMAGE_DIM:
                return None, ext
            if getattr(im, "is_animated", False):
                return content, ext
            if not _image_process_enabled():
                return content, ext
            im = ImageOps.exif_transpose(im)
            max_dim = _image_max_dim()
            if max_dim and max(im.size) > max_dim:
                im.thumbnail((max_dim, max_dim), Image.LANCZOS)
            has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
            buf = BytesIO()
            if has_alpha:
                if im.mode not in ("RGBA", "LA"):
                    im = im.convert("RGBA")
                im.save(buf, format="PNG", optimize=True)
                return buf.getvalue(), ".png"
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            im.save(buf, format="JPEG", quality=85, optimize=True)
            return buf.getvalue(), ".jpg"
    except Exception:
        return None, ext


def download_images(urls: list[str], dest_dir: Path, sku: str, max_images: int | None = None) -> list[dict[str, Any]]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    limit = max_images or _max_images()
    queue = _clean_image_urls(urls, limit=limit)
    if not queue:
        return []

    def _one(url: str) -> tuple[str, bytes, str] | None:
        candidates = [url]
        proxy = _proxy_url(url)
        if proxy != url:
            candidates.append(proxy)
        for cand in candidates:
            for _attempt in range(2):
                try:
                    resp = _fetch(cand, timeout=_image_timeout())
                except Exception:
                    continue
                content = resp.content or b""
                if len(content) < 200:
                    continue
                ext = _guess_ext(resp.headers.get("content-type"), cand)
                processed, out_ext = _process_image_bytes(content, ext)
                if processed:
                    return url, processed, out_ext
                break  # payload was not an image -> try the proxy
        return None

    # Images are independent requests -> fetch them in parallel.
    with ThreadPoolExecutor(max_workers=min(len(queue), 5)) as ex:
        fetched = list(ex.map(_one, queue))

    out: list[dict[str, Any]] = []
    for item in fetched:
        if not item:
            continue
        url, content, ext = item
        idx = len(out)
        base = f"{_safe_name(sku)}{'' if idx == 0 else '_' + str(idx)}"
        path = dest_dir / f"{base}{ext}"
        n = 1
        while path.exists():
            path = dest_dir / f"{base}_{n}{ext}"
            n += 1
        try:
            path.write_bytes(content)
        except Exception:
            continue
        out.append({"url": url, "path": str(path), "name": path.name})
    return out


def _normalize_usage(raw: Any) -> dict[str, int] | None:
    if not isinstance(raw, dict):
        return None
    def _i(v):
        try:
            n = int(v)
            return n if n >= 0 else None
        except Exception:
            return None
    pt = _i(raw.get("prompt_tokens"))
    ct = _i(raw.get("completion_tokens"))
    tt = _i(raw.get("total_tokens"))
    if tt is None and pt is not None and ct is not None:
        tt = pt + ct
    if all(v is None for v in (pt, ct, tt)):
        return None
    return {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": tt}


def _split_usage(usage: dict[str, int] | None, n: int) -> dict[str, int] | None:
    """Split batch usage across n rows (best-effort approximation)."""
    if not usage or n <= 0:
        return None
    out: dict[str, int] = {}
    for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
        v = usage.get(k)
        if isinstance(v, int):
            # give remainder to first rows by flooring; keep sum close
            out[k] = max(0, v // n)
    if not out:
        return None
    # attach metadata for transparency
    out["batch_size"] = n
    return out


def _cost_rates() -> tuple[float, float]:
    def _f(name: str) -> float:
        try:
            return max(0.0, float(os.environ.get(name, "0") or 0))
        except Exception:
            return 0.0
    return _f("AI_COST_PROMPT_PER_1M_USD"), _f("AI_COST_COMPLETION_PER_1M_USD")


def _estimated_cost_usd(prompt_tokens: int, completion_tokens: int) -> float:
    pr, cr = _cost_rates()
    cost = (max(0, int(prompt_tokens)) / 1_000_000) * pr + (max(0, int(completion_tokens)) / 1_000_000) * cr
    return round(cost, 6)


def _usage_add(state: dict[str, Any], usage: dict[str, int] | None) -> None:
    if not usage:
        return
    for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
        v = usage.get(k)
        if isinstance(v, int):
            state[k] = int(state.get(k) or 0) + v


def _ai_extract_or_translate(
    row: dict[str, Any],
    scraped: dict[str, Any],
    image_path: str | None,
    include_image: bool = True,
) -> dict[str, Any]:
    source_name = (scraped.get("scraped_name") or row.get("source_name") or "").strip()
    source_desc = (scraped.get("scraped_description") or "").strip()
    price = scraped.get("scraped_price") if scraped.get("scraped_price") is not None else row.get("source_price")
    payload = {
        "sku": row.get("sku"),
        "source_url": row.get("source_url") or row.get("image_url"),
        "source_name": source_name,
        "source_description": source_desc,
        "price": price,
        "brand": scraped.get("brand"),
        "domain": scraped.get("domain"),
        "task": "Extract/translate product catalog data. Return strict JSON only.",
        "rules": [
            "Do not invent specs, materials, sizes, compatibility, or claims not visible or stated.",
            "If info is missing, use null and lower confidence.",
            "Keep brand/model tokens as-is; do not mistranslate brands.",
            "desc_ar and desc_en are faithful translations/cleanups of the product description (2-4 short sentences max).",
            "name_ar/name_en should be clear product names (faithful to the source).",
            "marketing_name_ar/marketing_name_en: short catchy promotional product title for ads/social (max ~70 chars, no emojis), based only on stated facts.",
            "marketing_desc_ar/marketing_desc_en: persuasive marketing description (2-3 short sentences) highlighting real benefits from the stated facts with a light call to action; never invent specs, materials, compatibility, or claims.",
        ],
        "output_schema": {
            "name_ar": "string|null",
            "name_en": "string|null",
            "desc_ar": "string|null",
            "desc_en": "string|null",
            "marketing_name_ar": "string|null",
            "marketing_name_en": "string|null",
            "marketing_desc_ar": "string|null",
            "marketing_desc_en": "string|null",
            "brand_guess": "string|null",
            "color_guess": "string|null",
            "confidence": "number 0..1",
            "notes": "string|null",
        },
    }
    system = (
        "You are a product catalog assistant. "
        "Analyze the provided product data and image (if present). "
        "Return ONLY a JSON object matching output_schema. No markdown."
    )
    send_image = image_path if (include_image and image_path and has_vision_llm()) else None
    res = llm_generate(system, payload, image_path=send_image, purpose="text")
    if not isinstance(res, dict):
        return {"ai": "error"}
    out = {
        "name_ar": _clean_text(res.get("name_ar")),
        "name_en": _clean_text(res.get("name_en")),
        "desc_ar": _clean_text(res.get("desc_ar")),
        "desc_en": _clean_text(res.get("desc_en")),
        "marketing_name_ar": _clean_text(res.get("marketing_name_ar")),
        "marketing_name_en": _clean_text(res.get("marketing_name_en")),
        "marketing_desc_ar": _clean_text(res.get("marketing_desc_ar")),
        "marketing_desc_en": _clean_text(res.get("marketing_desc_en")),
        "brand_guess": _clean_text(res.get("brand_guess")),
        "color_guess": _clean_text(res.get("color_guess")),
        "confidence": res.get("confidence"),
        "notes": _clean_text(res.get("notes")),
        "ai": res.get("ai"),
        "provider": res.get("provider"),
        "errors": res.get("errors"),
        "usage": _normalize_usage(res.get("usage")),
    }
    try:
        if out["confidence"] is not None:
            out["confidence"] = max(0.0, min(1.0, float(out["confidence"])))
    except Exception:
        out["confidence"] = None
    return out


def _ai_extract_batch(items: list[dict[str, Any]]) -> dict[str, Any]:
    """One AI request for multiple rows. Returns {results:{row_index: {...}}, ai/provider/errors}."""
    clean_items = []
    for it in items:
        clean_items.append({
            "row_index": it.get("row_index"),
            "sku": it.get("sku"),
            "source_name": (it.get("source_name") or "")[:300],
            "source_description": (it.get("source_description") or "")[:1200],
            "price": it.get("price"),
            "brand": it.get("brand"),
            "domain": it.get("domain"),
        })
    payload = {
        "task": "Fill missing/translate product catalog fields for EACH item. Return strict JSON only.",
        "rules": [
            "Do not invent specs, materials, sizes, compatibility, or claims not visible or stated.",
            "If info is missing keep null.",
            "Keep brand/model tokens as-is; do not mistranslate brands.",
            "desc_ar and desc_en are faithful translations/cleanups of the product description (2-4 short sentences max).",
            "name_ar/name_en should be clear product names (faithful to the source).",
            "marketing_name_ar/marketing_name_en: short catchy promotional product title for ads/social (max ~70 chars, no emojis), based only on stated facts.",
            "marketing_desc_ar/marketing_desc_en: persuasive marketing description (2-3 short sentences) highlighting real benefits from the stated facts with a light call to action; never invent specs, materials, compatibility, or claims.",
            "Return one result per input row_index.",
        ],
        "items": clean_items,
        "output_schema": {
            "results": [
                {
                    "row_index": "number",
                    "name_ar": "string|null",
                    "name_en": "string|null",
                    "desc_ar": "string|null",
                    "desc_en": "string|null",
                    "marketing_name_ar": "string|null",
                    "marketing_name_en": "string|null",
                    "marketing_desc_ar": "string|null",
                    "marketing_desc_en": "string|null",
                    "brand_guess": "string|null",
                    "confidence": "number 0..1",
                    "notes": "string|null"
                }
            ]
        },
    }
    system = (
        "You are a product catalog assistant. "
        "Process the items array and return ONLY JSON: {\"results\":[...]}. No markdown."
    )
    res = llm_generate(system, payload, image_path=None, purpose="text")
    if not isinstance(res, dict):
        return {"ai": "error", "results": {}}
    raw_results = res.get("results")
    if not isinstance(raw_results, list):
        # tolerate single-object response
        if any(k in res for k in ("name_ar", "name_en", "desc_ar", "desc_en", "marketing_name_ar", "marketing_name_en", "marketing_desc_ar", "marketing_desc_en")) and len(items) == 1:
            raw_results = [{"row_index": items[0].get("row_index"), **res}]
        else:
            raw_results = []
    usage = _normalize_usage(res.get("usage"))
    mapped: dict[int, dict[str, Any]] = {}
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        ri = item.get("row_index")
        try:
            ri_int = int(ri)
        except Exception:
            continue
        mapped[ri_int] = {
            "name_ar": _clean_text(item.get("name_ar")),
            "name_en": _clean_text(item.get("name_en")),
            "desc_ar": _clean_text(item.get("desc_ar")),
            "desc_en": _clean_text(item.get("desc_en")),
            "marketing_name_ar": _clean_text(item.get("marketing_name_ar")),
            "marketing_name_en": _clean_text(item.get("marketing_name_en")),
            "marketing_desc_ar": _clean_text(item.get("marketing_desc_ar")),
            "marketing_desc_en": _clean_text(item.get("marketing_desc_en")),
            "brand_guess": _clean_text(item.get("brand_guess")),
            "confidence": item.get("confidence"),
            "notes": _clean_text(item.get("notes")),
            "ai": res.get("ai"),
            "provider": res.get("provider"),
            "errors": res.get("errors"),
        }
        try:
            if mapped[ri_int]["confidence"] is not None:
                mapped[ri_int]["confidence"] = max(0.0, min(1.0, float(mapped[ri_int]["confidence"])))
        except Exception:
            mapped[ri_int]["confidence"] = None
    # Attach per-row usage approximation (batch total split evenly) for reporting.
    if usage and mapped:
        per = _split_usage(usage, len(mapped))
        for v in mapped.values():
            v["usage"] = per
            v["usage_total"] = usage
    return {"ai": res.get("ai"), "provider": res.get("provider"), "errors": res.get("errors"), "usage": usage, "results": mapped}


def _job_dir_name(job_id: int) -> str:
    """Each job gets its own folder; the name is stored in the job summary so a
    fresh database never reuses a folder that still holds a previous run."""
    conn = get_conn()
    try:
        row = q1(conn, "SELECT summary_json FROM link_jobs WHERE id=?", (job_id,))
    finally:
        conn.close()
    name = None
    if row:
        try:
            name = json.loads(row["summary_json"] or "{}").get("dir")
        except Exception:
            name = None
    return _safe_name(str(name or job_id))


def _allocate_job_dir(job_id: int) -> str:
    base = LINK_JOBS_DIR / str(job_id)
    d = base if not base.exists() else LINK_JOBS_DIR / f"{job_id}-{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "images").mkdir(parents=True, exist_ok=True)
    return d.name


def _job_dir(job_id: int) -> Path:
    d = LINK_JOBS_DIR / _job_dir_name(job_id)
    d.mkdir(parents=True, exist_ok=True)
    (d / "images").mkdir(parents=True, exist_ok=True)
    return d


def create_link_job(excel_path: Path) -> dict[str, Any]:
    """Fast create: store the uploaded file and return immediately.

    The Excel is parsed later by run_link_job (background), so the upload
    endpoint does not block on parsing large files.
    """
    init_db()
    conn = get_conn()
    job_id = link_job_create(
        conn,
        excel_path.name,
        str(excel_path),
        {"phase": "uploaded", "total_rows": None},
    )
    conn.commit()
    dir_name = _allocate_job_dir(int(job_id))
    link_job_update(conn, int(job_id), summary={"dir": dir_name, "phase": "uploaded"})
    conn.commit()
    conn.close()
    return {"job_id": job_id, "status": "pending", "total_rows": None, "dir": dir_name}


def list_link_jobs(limit: int = 200) -> list[dict[str, Any]]:
    init_db()
    conn = get_conn()
    rows = q(conn, "SELECT * FROM link_jobs ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 2000)),))
    conn.close()

    def _j(v):
        try:
            return json.loads(v) if isinstance(v, str) else (v or {})
        except Exception:
            return {}

    out: list[dict[str, Any]] = []
    for r in rows:
        job = dict(r)
        summary = _j(job.get("summary_json"))
        out.append({
            "id": job.get("id"),
            "status": job.get("status"),
            "input_name": job.get("input_name"),
            "created_at": job.get("created_at"),
            "summary": summary,
        })
    return out


def get_link_job(job_id: int) -> dict[str, Any] | None:
    init_db()
    conn = get_conn()
    job = q1(conn, "SELECT * FROM link_jobs WHERE id=?", (job_id,))
    if not job:
        conn.close()
        return None
    rows = q(conn, "SELECT * FROM link_rows WHERE job_id=? ORDER BY row_index", (job_id,))
    conn.close()

    def _j(v):
        try:
            return json.loads(v) if isinstance(v, str) else (v or {})
        except Exception:
            return {}

    job["summary"] = _j(job.get("summary_json"))
    out_rows = []
    for r in rows:
        rr = dict(r)
        rr["result"] = _j(rr.get("result_json"))
        out_rows.append(rr)
    job["rows"] = out_rows
    return job


def _path_under(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except Exception:
        return False


def _remove_path_quiet(path: Path) -> None:
    # Windows can briefly keep handles on files (e.g. a worker finishing a row),
    # so retry a few times before giving up.
    for attempt in range(4):
        try:
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()
            return
        except Exception:
            if attempt < 3:
                time.sleep(0.15)


def _remove_job_artifacts(job: dict[str, Any]) -> None:
    """Remove the job's folder, downloaded images and original uploaded file."""
    job_id = int(job.get("id") or 0)
    summary: dict[str, Any] = {}
    try:
        raw = job.get("summary_json")
        summary = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:
        summary = {}
    dir_candidates: set[Path] = set()
    if summary.get("dir"):
        dir_candidates.add(LINK_JOBS_DIR / _safe_name(str(summary.get("dir"))))
    if job_id:
        dir_candidates.add(LINK_JOBS_DIR / str(job_id))
    for d in dir_candidates:
        if d.exists() and _path_under(d, LINK_JOBS_DIR) and d.resolve() != LINK_JOBS_DIR.resolve():
            _remove_path_quiet(d)
    input_path = str(job.get("input_path") or "").strip()
    if input_path:
        p = Path(input_path)
        if _path_under(p, LINK_UPLOADS_DIR):
            _remove_path_quiet(p)
            parent = p.parent
            if parent != LINK_UPLOADS_DIR and _path_under(parent, LINK_UPLOADS_DIR):
                try:
                    parent.rmdir()
                except Exception:
                    pass


def delete_link_job(job_id: int) -> bool:
    """Delete a single link/website job with its rows, failures, retries and files."""
    init_db()
    conn = get_conn()
    try:
        job = q1(conn, "SELECT * FROM link_jobs WHERE id=?", (int(job_id),))
        if not job:
            return False
        status = str(job.get("status") or "")
        if status in _ACTIVE_STATUSES:
            # Ask any live worker to stop at its next checkpoint before deleting.
            _set_control(int(job_id), "cancel")
        conn.execute("DELETE FROM link_retry_events WHERE job_id=?", (int(job_id),))
        conn.execute("DELETE FROM link_failures WHERE job_id=?", (int(job_id),))
        conn.execute("DELETE FROM link_rows WHERE job_id=?", (int(job_id),))
        conn.execute("DELETE FROM link_jobs WHERE id=?", (int(job_id),))
        conn.commit()
        if status not in _ACTIVE_STATUSES:
            _clear_control(int(job_id))
    finally:
        conn.close()
    _remove_job_artifacts(dict(job))
    return True


def delete_all_link_jobs() -> dict[str, Any]:
    """Delete every Link Import / Website Import job, its DB rows and files."""
    init_db()
    conn = get_conn()
    try:
        jobs = [dict(r) for r in q(conn, "SELECT * FROM link_jobs")]
        conn.execute("DELETE FROM link_retry_events")
        conn.execute("DELETE FROM link_failures")
        conn.execute("DELETE FROM link_rows")
        conn.execute("DELETE FROM link_jobs")
        try:
            conn.execute(
                "DELETE FROM sqlite_sequence WHERE name IN ('link_jobs','link_rows','link_failures','link_retry_events')"
            )
        except Exception:
            pass
        conn.commit()
    finally:
        conn.close()
    deleted_ids = {int(j["id"]) for j in jobs}
    for job in jobs:
        _remove_job_artifacts(job)
    # Also clean orphan folders/files left behind by earlier runs.
    for base in (LINK_JOBS_DIR, LINK_UPLOADS_DIR):
        if not base.exists():
            continue
        try:
            for entry in list(base.iterdir()):
                _remove_path_quiet(entry)
        except Exception:
            pass
    with _control_lock:
        _CONTROLS.clear()
    return {"deleted": len(deleted_ids), "deleted_ids": sorted(deleted_ids)}


def _write_outputs(job_id: int) -> dict[str, str]:
    job = get_link_job(job_id)
    if not job:
        raise ValueError("job not found")
    d = _job_dir(job_id)
    d.mkdir(parents=True, exist_ok=True)
    xlsx_path = d / f"link_import_{job_id}.xlsx"
    log_path = d / f"link_import_{job_id}_log.csv"

    wb = Workbook()
    ws = wb.active
    ws.title = "Results"
    headers = [
        "row_index", "sku", "source_url", "url_type", "domain", "product_id", "source_name", "source_price",
        "scraped_name", "scraped_description", "name_ar", "name_en", "desc_ar", "desc_en",
        "marketing_name_ar", "marketing_name_en", "marketing_desc_ar", "marketing_desc_en",
        "price", "sale_price", "page_price", "quantity", "stock_status", "currency", "brand",
        "image_urls", "downloaded_images", "extraction_source", "ai_provider", "confidence", "status", "error_reason", "duration_ms", "notes",
    ]
    ws.append(headers)
    for r in job.get("rows", []):
        res = r.get("result") or {}
        imgs = res.get("downloaded_images") or []
        img_paths = "; ".join([i.get("path", "") for i in imgs if i.get("path")])
        img_urls = "; ".join((res.get("scraped_images") or [])[:5])
        ws.append([
            r.get("row_index"), r.get("sku"), r.get("source_url"), res.get("url_type"), res.get("domain"), res.get("product_id"),
            res.get("source_name"), res.get("source_price"),
            res.get("scraped_name"), res.get("scraped_description"),
            res.get("name_ar"), res.get("name_en"), res.get("desc_ar"), res.get("desc_en"),
            res.get("marketing_name_ar"), res.get("marketing_name_en"), res.get("marketing_desc_ar"), res.get("marketing_desc_en"),
            res.get("price"), res.get("sale_price"), res.get("page_price"), res.get("quantity"), res.get("stock_status"), res.get("currency"), res.get("brand"),
            img_urls, img_paths, res.get("extraction_source"), res.get("ai_provider"), res.get("confidence"),
            r.get("status"), r.get("error"), res.get("duration_ms"), res.get("notes"),
        ])
    for col in ws.columns:
        letter = col[0].column_letter
        max_len = 10
        for cell in col[:200]:
            val = "" if cell.value is None else str(cell.value)
            max_len = min(60, max(max_len, len(val)))
        ws.column_dimensions[letter].width = max_len
    wb.save(xlsx_path)

    with log_path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["row_index", "sku", "source_url", "status", "error", "extraction_source", "confidence", "notes"])
        w.writeheader()
        for r in job.get("rows", []):
            res = r.get("result") or {}
            w.writerow({
                "row_index": r.get("row_index"), "sku": r.get("sku"), "source_url": r.get("source_url"),
                "status": r.get("status"), "error": r.get("error"), "extraction_source": res.get("extraction_source"),
                "confidence": res.get("confidence"), "notes": res.get("notes"),
            })
    return {"xlsx": str(xlsx_path), "log": str(log_path)}



# ---------------------------------------------------------------------------
# Job control: pause / cancel / resume
# ---------------------------------------------------------------------------
_CONTROLS: dict[int, str] = {}
_control_lock = threading.Lock()
_ACTIVE_STATUSES = ("running", "pending", "queued")
_STOPPED_STATUSES = ("paused", "cancelled", "error")


def _pid_alive(pid: Any) -> bool:
    """Best-effort cross-platform process liveness check (never signals)."""
    try:
        pid_i = int(pid)
    except Exception:
        return False
    if pid_i <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, pid_i)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return int(code.value) == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            # Conservative: if we cannot probe, do not mark the job stale.
            return True
    try:
        os.kill(pid_i, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def _parse_iso_ts(value: Any):
    from datetime import datetime, timezone

    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def recover_interrupted_jobs(max_age_seconds: float | None = None) -> list[int]:
    """Mark active jobs whose worker process is gone as interrupted/error.

    Jobs left in running/pending/queued after a server crash or force-kill stay
    stuck forever otherwise (cannot retry, UI keeps polling). We only recover a
    job when its recorded ``worker_pid`` is no longer alive, or (for legacy jobs
    without a pid) when there has been no activity timestamp for a while.
    """
    from datetime import datetime, timezone

    init_db()
    if max_age_seconds is None:
        try:
            max_age_seconds = float(os.environ.get("LINK_STALE_JOB_SECONDS", "300"))
        except Exception:
            max_age_seconds = 300.0
    conn = get_conn()
    recovered: list[int] = []
    try:
        rows = [dict(r) for r in q(conn, "SELECT * FROM link_jobs WHERE status IN ('running','pending','queued')")]
        if not rows:
            return []
        now = datetime.now(timezone.utc)
        for job in rows:
            jid = int(job["id"])
            try:
                summary = json.loads(job.get("summary_json") or "{}")
                if not isinstance(summary, dict):
                    summary = {}
            except Exception:
                summary = {}
            pid = summary.get("worker_pid")
            stale = False
            if pid is not None:
                stale = not _pid_alive(pid)
            else:
                last = None
                for key in ("heartbeat_at", "pause_requested_at", "retry_started_at", "started_at", "created_at"):
                    ts = _parse_iso_ts(summary.get(key))
                    if ts is not None and (last is None or ts > last):
                        last = ts
                if last is None:
                    last = _parse_iso_ts(job.get("created_at"))
                if last is None or (now - last).total_seconds() >= max_age_seconds:
                    stale = True
            if not stale:
                continue
            now_iso = utc_now()
            summary.update({
                "phase": "interrupted",
                "error": "worker interrupted (server stopped while job was running)",
                "interrupted_at": now_iso,
                "finished_at": now_iso,
                "worker_pid": None,
            })
            conn.execute(
                "UPDATE link_jobs SET status='error', summary_json=? WHERE id=?",
                (json.dumps(summary, ensure_ascii=False, default=str), jid),
            )
            conn.execute(
                "UPDATE link_retry_events SET status='error', finished_at=?, error=? WHERE job_id=? AND status IN ('queued','running')",
                (now_iso, "interrupted", jid),
            )
            recovered.append(jid)
        conn.commit()
        return recovered
    finally:
        conn.close()


def _set_control(job_id: int, action: str) -> None:
    jid = int(job_id)
    with _control_lock:
        # Cancel always wins over a pending pause request.
        if action == "pause" and _CONTROLS.get(jid) == "cancel":
            return
        _CONTROLS[jid] = action


def _job_control(job_id: int) -> str | None:
    with _control_lock:
        return _CONTROLS.get(int(job_id))


def _is_cancelled(job_id: int) -> bool:
    return _job_control(job_id) == "cancel"


def _clear_control(job_id: int) -> None:
    with _control_lock:
        _CONTROLS.pop(int(job_id), None)


# Backward-compatible alias.
_clear_cancel = _clear_control


def pause_link_job(job_id: int) -> dict[str, Any]:
    """Request a graceful pause of a running job (progress is kept)."""
    init_db()
    job = get_link_job(job_id)
    if not job:
        raise ValueError("job_not_found")
    status = str(job.get("status") or "")
    if status == "paused":
        return {"id": int(job_id), "status": "paused"}
    if status not in _ACTIVE_STATUSES:
        raise ValueError("job_not_running")
    _set_control(job_id, "pause")
    conn = get_conn()
    try:
        link_job_update(
            conn,
            int(job_id),
            summary={"phase": "pausing", "pause_requested_at": utc_now()},
        )
        conn.commit()
    finally:
        conn.close()
    return {"id": int(job_id), "status": "pausing"}


def cancel_link_job(job_id: int) -> bool:
    """Cancel a running or paused job.

    Running jobs stop at the next safe checkpoint (pending rows/AI calls are
    skipped). Paused jobs are marked cancelled immediately.
    """
    init_db()
    job = get_link_job(job_id)
    if not job:
        return False
    status = str(job.get("status") or "")
    if status in _ACTIVE_STATUSES:
        _set_control(job_id, "cancel")
        conn = get_conn()
        try:
            link_job_update(
                conn,
                int(job_id),
                summary={"phase": "cancelling", "cancel_requested_at": utc_now()},
            )
            conn.commit()
        finally:
            conn.close()
        return True
    if status == "paused":
        _clear_control(job_id)
        conn = get_conn()
        try:
            link_job_update(
                conn,
                int(job_id),
                status="cancelled",
                summary={
                    "phase": "cancelled",
                    "cancelled_at": utc_now(),
                    "finished_at": utc_now(),
                },
            )
            conn.commit()
        finally:
            conn.close()
        return True
    return status == "cancelled"


def queue_link_resume(job_id: int) -> dict[str, Any]:
    """Validate and mark a paused/cancelled/failed job as running to resume."""
    init_db()
    job = get_link_job(job_id)
    if not job:
        raise ValueError("job_not_found")
    status = str(job.get("status") or "")
    if status in _ACTIVE_STATUSES:
        raise ValueError("job_running")
    if status not in _STOPPED_STATUSES:
        raise ValueError("job_not_stopped")
    source_path = Path(str(job.get("input_path") or ""))
    if not source_path.exists():
        raise ValueError("source_file_missing")
    summary = job.get("summary") or {}
    _clear_control(job_id)
    conn = get_conn()
    try:
        link_job_update(
            conn,
            int(job_id),
            status="running",
            summary={
                "phase": "resuming",
                "resume_started_at": utc_now(),
                "resume_from_status": status,
                "worker_pid": os.getpid(),
                "heartbeat_at": utc_now(),
            },
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "id": int(job_id),
        "status": "running",
        "job_type": summary.get("job_type"),
        "paused_from": summary.get("paused_from"),
    }


def resume_link_job(job_id: int, progress_cb=None) -> dict[str, Any]:
    """Worker that continues a paused/cancelled/failed job from where it stopped."""
    init_db()
    job = get_link_job(job_id)
    if not job:
        raise ValueError("job_not_found")
    summary = job.get("summary") or {}
    paused_from = str(summary.get("paused_from") or "")
    raw_use_ai = summary.get("use_ai")
    use_ai = True if raw_use_ai is None else bool(raw_use_ai)
    if paused_from == "retry":
        scope = str(summary.get("retry_scope") or "job")
        only_row = summary.get("retry_requested_row") if scope == "row" else None
        if only_row is not None:
            only_row = int(only_row)
        return retry_link_job(
            int(job_id),
            only_row,
            use_ai=use_ai,
            progress_cb=progress_cb,
            full=False,
            resuming=True,
        )
    if paused_from == "full":
        meta = summary.get("full_retry_meta") or {}
        return _retry_full_link_job(
            int(job_id),
            bool(meta.get("use_ai", use_ai)),
            progress_cb,
            event_id=meta.get("event_id") or summary.get("full_retry_event_id"),
            summary=summary,
            prev_status=str(meta.get("prev_status") or "done"),
            resume=True,
        )
    limit = summary.get("limit")
    if limit is not None:
        try:
            limit = int(limit)
        except Exception:
            limit = None
        if limit is not None and limit <= 0:
            limit = None
    return run_link_job(
        int(job_id),
        limit=limit,
        use_ai=use_ai,
        progress_cb=progress_cb,
        resume=True,
    )


def _needs_ai(source_name: str | None, source_desc: str | None, is_image_case: bool) -> bool:
    """Only call the LLM when it can actually add something."""
    if not source_name or not source_desc or is_image_case:
        return True
    has_ar = _looks_arabic(source_desc)
    has_en = bool(re.search(r"[A-Za-z]{3,}", source_desc or ""))
    return not (has_ar and has_en)



def _prepare_link_row(job_dir: Path, row: dict[str, Any], use_ai: bool, website_mode: str | None = None) -> dict[str, Any]:
    """Phase 1 (parallel, no LLM): scrape/download/free-fill. Returns a prep dict.

    ``website_mode`` (website jobs only):
      - ``"discovered"``: import discovery metadata (name/price/image/description)
        directly without fetching the product page, then translate AR/EN.
      - ``"fallback"``: scrape the product page as usual, then fill any missing
        name/description/image from the discovery metadata.
      - ``None``: regular Link Import behaviour.
    """
    started = time.perf_counter()
    row_index = int(row.get("row_index") or 0)
    sku = str(row.get("sku") or f"ROW_{row_index}")
    source_url = row.get("source_url")
    try:
        mode = str(website_mode or row.get("_website_mode") or "").strip().lower() or None
        if mode not in ("discovered", "fallback"):
            mode = None
        disc_name = _clean_text(row.get("source_name")) or None
        disc_desc = _clean_text(row.get("source_description")) or None
        disc_price = row.get("source_price")
        disc_effective, disc_original, _disc_sale = _resolve_source_pricing(disc_price, row.get("source_sale_price"))
        disc_stock = _normalize_stock_status(row.get("source_stock_status"))
        disc_qty = _normalize_quantity(row.get("source_quantity"))
        disc_currency = row.get("source_currency")
        # All valid images (newline-separated in the Excel Image cell or list field).
        image_urls = _clean_image_urls(
            row.get("image_urls") if row.get("image_urls") is not None else _split_image_cell(row.get("image_url")),
            limit=_max_images(),
        )
        image_url = image_urls[0] if image_urls else None
        disc_image = image_url

        # Fast path: skip page scrape when there is no product page to scrape,
        # or when source row already carries enough data (saves time/cost).
        source_has_basics = bool(image_url and (row.get("source_name") or row.get("source_price") is not None))
        url_is_direct_image = _url_kind(source_url or "") == "image_url"
        no_product_page = (not source_url) or url_is_direct_image or (source_url == image_url)

        if mode == "discovered":
            # Direct import from discovery metadata (name/price/image/description).
            # Fill any gaps (e.g. missing description or sitemap-only rows) from the
            # product page without overriding the discovered values.
            scraped = {
                "url_type": _url_kind(source_url or ""),
                "domain": _domain(source_url or ""),
                "product_id": _product_id_from_url(source_url or ""),
                "scraped_name": disc_name,
                "scraped_description": disc_desc,
                "scraped_images": list(image_urls),
                "scraped_price": disc_effective,
                "scraped_original_price": disc_original,
                "scraped_stock_status": disc_stock,
                "scraped_quantity": disc_qty,
                "currency": disc_currency,
                "extraction_source": "discovered",
            }
            needs_enrich = bool(
                source_url
                and not no_product_page
                and (not disc_name or not disc_desc or not image_urls or disc_price is None)
            )
            if needs_enrich:
                try:
                    page = scrape_product_page(source_url)
                except Exception as e:
                    page = {"error": f"fetch_failed:{type(e).__name__}"}
                if page and not page.get("error"):
                    used_page = False
                    if not scraped.get("scraped_name") and page.get("scraped_name"):
                        scraped["scraped_name"] = page["scraped_name"]
                        used_page = True
                    if not scraped.get("scraped_description") and page.get("scraped_description"):
                        scraped["scraped_description"] = page["scraped_description"]
                        used_page = True
                    if not scraped.get("scraped_images") and page.get("scraped_images"):
                        scraped["scraped_images"] = _clean_image_urls(page["scraped_images"])
                        used_page = True
                    if scraped.get("scraped_price") is None and page.get("scraped_price") is not None:
                        scraped["scraped_price"] = page["scraped_price"]
                        if page.get("scraped_original_price") is not None:
                            scraped["scraped_original_price"] = page["scraped_original_price"]
                        used_page = True
                    if scraped.get("scraped_original_price") is None and page.get("scraped_original_price") is not None:
                        po = parse_price(page.get("scraped_original_price"))
                        pe = parse_price(scraped.get("scraped_price"))
                        if po is not None and pe is not None and po > pe:
                            scraped["scraped_original_price"] = po
                            used_page = True
                    if not scraped.get("scraped_stock_status") and page.get("scraped_stock_status"):
                        scraped["scraped_stock_status"] = page["scraped_stock_status"]
                        used_page = True
                    if scraped.get("scraped_quantity") is None and page.get("scraped_quantity") is not None:
                        scraped["scraped_quantity"] = page["scraped_quantity"]
                        used_page = True
                    if not scraped.get("currency") and page.get("currency"):
                        scraped["currency"] = page["currency"]
                    if not scraped.get("brand") and page.get("brand"):
                        scraped["brand"] = page["brand"]
                    if page.get("warning"):
                        scraped["warning"] = page["warning"]
                    if used_page:
                        src = str(page.get("extraction_source") or "").strip()
                        scraped["extraction_source"] = (
                            "discovered+" + src if src else "discovered+page"
                        )
                elif page and page.get("error"):
                    if not (
                        scraped.get("scraped_name")
                        or scraped.get("scraped_description")
                        or scraped.get("scraped_images")
                    ):
                        scraped["error"] = page.get("error")
                    else:
                        warn = "enrich_failed:" + str(page.get("error"))
                        scraped["warning"] = (
                            str(scraped["warning"]) + " | " + warn
                            if scraped.get("warning")
                            else warn
                        )
        elif (mode is None and ((not use_ai and source_has_basics) or (no_product_page and image_url))) or (mode == "fallback" and no_product_page and image_url):
            scraped = {
                "url_type": _url_kind(source_url or image_url or ""),
                "domain": _domain(source_url or image_url or ""),
                "product_id": _product_id_from_url(source_url or ""),
                "scraped_images": list(image_urls),
                "scraped_stock_status": disc_stock,
                "scraped_quantity": disc_qty,
                "extraction_source": "source_row",
            }
            if mode == "fallback":
                if disc_name:
                    scraped["scraped_name"] = disc_name
                if disc_desc:
                    scraped["scraped_description"] = disc_desc
            # Noon catalog JSON adds description/specs/extra images (never price);
            # the page price is scraped from the product HTML only.
            if source_url and _is_noon_url(source_url):
                noon = _scrape_noon_api(source_url)
                html, page_price = _noon_html_page(source_url)
                fields = _html_page_fields(html, source_url) if html else {}
                noon_qty = (page_price or {}).get("quantity")
                if noon_qty is None:
                    noon_qty = fields.get("scraped_quantity")
                scraped.update({
                    "scraped_name": fields.get("scraped_name") or (noon or {}).get("name"),
                    "scraped_description": fields.get("scraped_description") or (noon or {}).get("description"),
                    "scraped_images": fields.get("scraped_images") or (noon or {}).get("images") or scraped["scraped_images"],
                    "scraped_price": (page_price or {}).get("price"),
                    "scraped_original_price": _pick_original_price(
                        (page_price or {}).get("price"),
                        (page_price or {}).get("original_price"),
                        fields.get("scraped_original_price"),
                    ) or scraped.get("scraped_original_price"),
                    "scraped_stock_status": (page_price or {}).get("stock_status") or fields.get("scraped_stock_status") or scraped.get("scraped_stock_status"),
                    "scraped_quantity": noon_qty if noon_qty is not None else scraped.get("scraped_quantity"),
                    "currency": (page_price or {}).get("currency"),
                    "brand": fields.get("brand") or (noon or {}).get("brand"),
                    "product_id": (noon or {}).get("product_id") or scraped.get("product_id"),
                    "extraction_source": "noon_api+html" if (noon and html) else ("noon_html" if html else ("noon_api" if noon else scraped["extraction_source"])),
                    "warning": (page_price or {}).get("warning"),
                })
        else:
            scrape_target = source_url or image_url
            discovery_complete = bool(
                mode == "fallback"
                and source_url
                and disc_name
                and disc_desc
                and disc_price is not None
                and image_urls
            )
            if discovery_complete and _host_is_blocked(_host_of(source_url or "")):
                # Direct requests to this host are rate-limited/blocked: don't
                # waste per-row proxy/browser calls when discovery already has
                # the full product metadata (name, description, price, images).
                scraped = {
                    "url_type": _url_kind(source_url),
                    "domain": _domain(source_url),
                    "product_id": _product_id_from_url(source_url or ""),
                    "scraped_name": disc_name,
                    "scraped_description": disc_desc,
                    "scraped_images": list(image_urls),
                    "scraped_price": disc_effective,
                    "scraped_original_price": disc_original,
                    "scraped_stock_status": disc_stock,
                    "scraped_quantity": disc_qty,
                    "currency": disc_currency,
                    "extraction_source": "discovered_fallback",
                }
            else:
                quick_scrape = bool(mode == "fallback" and discovery_complete)
                _set_scrape_quick_only(quick_scrape)
                try:
                    scraped = scrape_product_page(scrape_target) if scrape_target else {"url_type": "empty", "error": "missing_url"}
                finally:
                    _set_scrape_quick_only(False)
                if mode == "fallback" and discovery_complete and scraped.get("quick_only_failed"):
                    # Complete discovery metadata is authoritative when the
                    # quick direct attempt is blocked/rate-limited (429 etc.):
                    # do not leave a bogus missing-page-price failure behind.
                    scraped = {
                        "url_type": scraped.get("url_type") or _url_kind(source_url or scrape_target or ""),
                        "domain": scraped.get("domain") or _domain(source_url or scrape_target or ""),
                        "product_id": scraped.get("product_id") or _product_id_from_url(source_url or ""),
                        "scraped_name": disc_name,
                        "scraped_description": disc_desc,
                        "scraped_images": list(image_urls),
                        "scraped_price": disc_effective,
                        "scraped_original_price": disc_original,
                        "scraped_stock_status": disc_stock,
                        "scraped_quantity": disc_qty,
                        "currency": disc_currency,
                        "extraction_source": "discovered_fallback",
                    }
                elif mode == "fallback":
                    used_discovery = False
                    if not _clean_text(scraped.get("scraped_name")) and disc_name:
                        scraped["scraped_name"] = disc_name
                        used_discovery = True
                    if not _clean_text(scraped.get("scraped_description")) and disc_desc:
                        scraped["scraped_description"] = disc_desc
                        used_discovery = True
                    if not (scraped.get("scraped_images") or []) and image_urls:
                        scraped["scraped_images"] = list(image_urls)
                        used_discovery = True
                    if used_discovery:
                        src = str(scraped.get("extraction_source") or "").strip()
                        if scraped.get("error"):
                            scraped["extraction_source"] = "discovered_fallback"
                        elif src and "discovered" not in src:
                            scraped["extraction_source"] = src + "+discovered_fallback"
                        elif not src:
                            scraped["extraction_source"] = "discovered_fallback"

        scraped_images = _clean_image_urls(scraped.get("scraped_images") or [])
        if mode == "fallback":
            # Page images win in fallback mode; discovery images fill/extend the list.
            for u in image_urls:
                if u not in scraped_images:
                    scraped_images.append(u)
        elif not scraped_images:
            # Sheet/discovery image is only a fallback when the page/API has no image.
            scraped_images = list(image_urls)
        scraped_images = scraped_images[: _max_images()]
        scraped["scraped_images"] = scraped_images

        img_dir = job_dir / "images" / _safe_name(sku)
        downloaded = download_images(scraped_images, img_dir, sku)
        local_image = downloaded[0]["path"] if downloaded else None

        # Prefer the name from the product page (the user's requirement: take
        # the name/description/price from the link). Fall back to the sheet name.
        source_name = scraped.get("scraped_name") or row.get("source_name")
        source_desc = scraped.get("scraped_description")
        is_image_case = _url_kind(source_url or "") == "image_url" or _url_kind(image_url or "") == "image_url"

        clean_source_name = _clean_free_name(_clean_text(source_name) or "") or None
        clean_source_desc = _clean_text(source_desc)
        name_ar = clean_source_name if _looks_arabic(clean_source_name) else None
        name_en = clean_source_name if (clean_source_name and not _looks_arabic(clean_source_name)) else None
        desc_ar = clean_source_desc if _looks_arabic(clean_source_desc) else None
        desc_en = clean_source_desc if (clean_source_desc and not _looks_arabic(clean_source_desc)) else None

        # --- Free-first fill (no DeepSeek/LLM) to minimize paid usage ---
        if not name_en or not name_ar:
            try:
                guess = _translate_name(name_ar or clean_source_name or name_en)
            except Exception:
                guess = {}
            if guess.get("name_en") and not name_en:
                name_en = _clean_free_name(guess["name_en"])
            if guess.get("name_ar") and not name_ar:
                name_ar = _clean_free_name(guess["name_ar"])
        # Translate existing description only (never invent). Saves DeepSeek tokens.
        if (not desc_ar or not desc_en) and (desc_ar or desc_en):
            try:
                from .free_translate import translate_long_text as _translate_long
                if desc_en and not desc_ar:
                    ar = _translate_long(desc_en[:4000], "en", "ar")
                    if ar:
                        desc_ar = ar
                elif desc_ar and not desc_en:
                    en = _translate_long(desc_ar[:4000], "ar", "en")
                    if en:
                        desc_en = en
            except Exception:
                pass

        # Call LLM for gaps and always for marketing copy when AI is enabled.
        # When use_ai is disabled, no LLM call happens (marketing fields stay empty).
        ai_needed = bool(use_ai)

        # Only attach the image when text alone cannot identify the product
        # (image-only rows). This saves vision tokens on text rows.
        include_image = bool(is_image_case and not (name_ar or name_en) and local_image)
        ai_batchable = bool(ai_needed and not include_image)

        return {
            "ok": True,
            "row_index": row_index,
            "sku": sku,
            "source_url": source_url,
            "image_url": image_url,
            "source_name": row.get("source_name"),
            "source_price": row.get("source_price"),
            "source_sale_price": row.get("source_sale_price"),
            "source_quantity": row.get("source_quantity"),
            "source_stock_status": row.get("source_stock_status"),
            "source_currency": row.get("source_currency"),
            "has_currency_column": bool(row.get("has_currency_column")),
            "scraped": scraped,
            "scraped_images": scraped_images,
            "downloaded": downloaded,
            "local_image": local_image,
            "name_ar": name_ar,
            "name_en": name_en,
            "desc_ar": desc_ar,
            "desc_en": desc_en,
            "clean_source_name": clean_source_name,
            "ai_needed": ai_needed,
            "ai_batchable": ai_batchable,
            "include_image": include_image,
            "duration_prep_ms": int((time.perf_counter() - started) * 1000),
        }
    except Exception as e:
        return {
            "ok": False,
            "row_index": row_index,
            "sku": sku,
            "source_url": source_url,
            "image_url": image_url,
            "source_name": row.get("source_name"),
            "source_price": row.get("source_price"),
            "source_sale_price": row.get("source_sale_price"),
            "source_quantity": row.get("source_quantity"),
            "source_stock_status": row.get("source_stock_status"),
            "source_currency": row.get("source_currency"),
            "has_currency_column": bool(row.get("has_currency_column")),
            "scraped": {},
            "scraped_images": [],
            "downloaded": [],
            "local_image": None,
            "name_ar": None,
            "name_en": None,
            "desc_ar": None,
            "desc_en": None,
            "clean_source_name": None,
            "ai_needed": False,
            "ai_batchable": False,
            "include_image": False,
            "duration_prep_ms": int((time.perf_counter() - started) * 1000),
            "error": str(e),
        }


def _finalize_link_row(prep: dict[str, Any], ai_out: dict[str, Any] | None) -> tuple[dict[str, Any], str, str | None]:
    """Phase 3: merge AI + compute final result/status."""
    ai_out = ai_out or {}
    if not prep.get("ok"):
        result = {"row_index": prep.get("row_index"), "sku": prep.get("sku"), "source_url": prep.get("source_url"), "image_url": prep.get("image_url"), "error": prep.get("error")}
        result["duration_ms"] = int(prep.get("duration_prep_ms") or 0)
        return result, "error", str(prep.get("error") or "prepare_failed")

    scraped = prep.get("scraped") or {}
    downloaded = prep.get("downloaded") or []
    scraped_images = prep.get("scraped_images") or []
    source_url = prep.get("source_url")
    image_url = prep.get("image_url")
    sku = prep.get("sku")
    ai_needed = bool(prep.get("ai_needed"))

    name_ar = ai_out.get("name_ar") or prep.get("name_ar") or prep.get("clean_source_name")
    name_en = ai_out.get("name_en") or prep.get("name_en")
    desc_ar = ai_out.get("desc_ar") or prep.get("desc_ar")
    desc_en = ai_out.get("desc_en") or prep.get("desc_en")
    marketing_name_ar = ai_out.get("marketing_name_ar")
    marketing_name_en = ai_out.get("marketing_name_en")
    marketing_desc_ar = ai_out.get("marketing_desc_ar")
    marketing_desc_en = ai_out.get("marketing_desc_en")

    notes = ai_out.get("notes")
    warnings: list[str] = []
    if ai_needed and ai_out.get("ai") == "skipped":
        warnings.append("ai_skipped:no_provider_key")
    elif ai_needed and ai_out.get("ai") == "error":
        codes = sorted(
            {f"{e.get('provider')}:{e.get('kind')}" for e in (ai_out.get("errors") or []) if isinstance(e, dict)}
        )
        warnings.append("ai_error" + (":" + ",".join(codes) if codes else ""))
    if scraped.get("warning"):
        warnings.append(str(scraped["warning"]))
    if scraped.get("error") and (downloaded or name_ar or name_en):
        warnings.append(f"scrape_warning:{scraped.get('error')}")
    if scraped_images and not downloaded:
        warnings.append("image_download_failed")
    missing = [k for k, v in (("name_en", name_en), ("desc_ar", desc_ar), ("desc_en", desc_en)) if not v]
    if ai_needed:
        missing += [k for k, v in (
            ("marketing_name_ar", marketing_name_ar), ("marketing_name_en", marketing_name_en),
            ("marketing_desc_ar", marketing_desc_ar), ("marketing_desc_en", marketing_desc_en),
        ) if not v]
    if missing:
        warnings.append("missing:" + ",".join(missing))
    if warnings:
        notes = (str(notes) + " | " if notes else "") + " | ".join(warnings)

    # Prefer the actual price on the product page (Noon API / JSON-LD / meta)
    # over the input sheet's price, which may be outdated or wrong.
    # ``price`` is the original/regular price when the page shows a discount;
    # ``sale_price`` is the discounted selling price (empty when no discount);
    # ``page_price`` is the effective selling price seen on the page.
    effective = parse_price(scraped.get("scraped_price"))
    original = parse_price(scraped.get("scraped_original_price"))
    page_price = effective
    sale_price = None
    if effective is not None:
        if original is not None and original > effective:
            price = original
            sale_price = effective
        else:
            price = effective
    else:
        source_price = parse_price(prep.get("source_price"))
        source_sale = parse_price(prep.get("source_sale_price"))
        if source_price is not None and source_sale is not None and source_sale < source_price:
            price = source_price
            sale_price = source_sale
        elif source_price is not None:
            price = source_price
        elif source_sale is not None:
            price = source_sale
        else:
            price = None
    currency = scraped.get("currency") or prep.get("source_currency")
    if currency is None and price is not None and not prep.get("has_currency_column"):
        currency = "EGP"
    brand = scraped.get("brand") or ai_out.get("brand_guess")
    quantity = scraped.get("scraped_quantity")
    if quantity is None:
        quantity = prep.get("source_quantity")
    quantity = _normalize_quantity(quantity)
    stock_status = _normalize_stock_status(scraped.get("scraped_stock_status")) or _normalize_stock_status(prep.get("source_stock_status"))

    status = "ok"
    error = None
    if scraped.get("error") and not downloaded and not name_ar and not name_en:
        status = "error"
        error = scraped.get("error")
    elif scraped.get("error") and not (name_ar or name_en):
        status = "partial_error"
        error = scraped.get("error")
    if stock_status is None and status == "ok":
        stock_status = STOCK_INSTOCK

    result = {
        "row_index": prep.get("row_index"),
        "sku": sku,
        "source_url": source_url,
        "image_url": image_url,
        "url_type": scraped.get("url_type") or _url_kind(source_url or image_url or ""),
        "domain": scraped.get("domain") or _domain(source_url or image_url or ""),
        "product_id": scraped.get("product_id") or _product_id_from_url(source_url or ""),
        "source_name": prep.get("source_name"),
        "source_price": prep.get("source_price"),
        "scraped_name": scraped.get("scraped_name"),
        "scraped_description": scraped.get("scraped_description"),
        "scraped_images": scraped_images,
        "name_ar": name_ar,
        "name_en": name_en,
        "desc_ar": desc_ar,
        "desc_en": desc_en,
        "marketing_name_ar": marketing_name_ar,
        "marketing_name_en": marketing_name_en,
        "marketing_desc_ar": marketing_desc_ar,
        "marketing_desc_en": marketing_desc_en,
        "price": price,
        "sale_price": sale_price,
        "page_price": page_price,
        "quantity": quantity,
        "stock_status": stock_status,
        "currency": currency,
        "brand": brand,
        "downloaded_images": downloaded,
        "images_failed": max(0, len(scraped_images) - len(downloaded)),
        "extraction_source": ("ai+" if ai_out.get("ai") == "ok" else "") + (scraped.get("extraction_source") or ("image" if image_url else "source")),
        "ai_provider": ai_out.get("provider"),
        "ai": ai_out.get("ai"),
        "confidence": ai_out.get("confidence"),
        "usage": _normalize_usage(ai_out.get("usage")),
        "page_warning": scraped.get("warning"),
        "scrape_error": scraped.get("error"),
        "notes": notes,
        "duration_ms": int(prep.get("duration_prep_ms") or 0),
    }
    return result, status, error


# ---------------------------------------------------------------------------
# Incomplete-item detection + persistent failure ledger
# ---------------------------------------------------------------------------
FAILURE_STAGES = ("price", "translation", "marketing", "images")
_TRANSLATION_FIELDS = ("name_ar", "name_en", "desc_ar", "desc_en")
_MARKETING_FIELDS = (
    "marketing_name_ar",
    "marketing_name_en",
    "marketing_desc_ar",
    "marketing_desc_en",
)
_FAILURE_NOTE_PREFIXES = (
    "missing:",
    "ai_error",
    "ai_skipped",
    "image_download_failed",
    "images_partial",
    "scrape_warning:",
    "html_fetch_failed",
    "reader_fetch_failed",
    "reader_price_not_found",
    "html_price_currency_mismatch",
    "noon_api_currency_mismatch",
    "noon_api_price_missing",
    "fetch_failed",
    "host_blocked",
    "price_not_found",
    "missing_page_price",
)


def _failure_text(result: dict[str, Any], status: str | None = None, error: str | None = None) -> str:
    parts: list[str] = []
    notes = result.get("notes")
    if isinstance(notes, (list, tuple)):
        parts.extend(str(x) for x in notes if x)
    elif notes:
        parts.append(str(notes))
    for key in ("page_warning", "scrape_error", "error"):
        val = result.get(key)
        if val:
            parts.append(str(val))
    if error:
        parts.append(str(error))
    return " | ".join(parts)


def _ai_reason_code(text: str) -> str | None:
    if "ai_skipped" in text:
        return "ai_skipped:no_provider_key"
    m = re.search(r"ai_error(?::([^\s|]+))?", text)
    if m:
        suffix = (m.group(1) or "").strip().strip(",")
        return "ai_error" + (":" + suffix if suffix else "")
    return None


def _field_missing(result: dict[str, Any], field: str) -> bool:
    return not str(result.get(field) or "").strip()


def _expected_image_urls(result: dict[str, Any]) -> list[str]:
    scraped = result.get("scraped_images")
    if not isinstance(scraped, list):
        return []
    return _clean_image_urls(scraped, limit=_max_images())


def _missing_image_urls(result: dict[str, Any]) -> list[str]:
    expected = _expected_image_urls(result)
    downloaded = result.get("downloaded_images")
    downloaded = downloaded if isinstance(downloaded, list) else []
    got_urls: set[str] = set()
    for d in downloaded:
        if isinstance(d, dict) and d.get("url"):
            got_urls.add(str(d["url"]))
    missing: list[str] = []
    for idx, url in enumerate(expected):
        if url in got_urls:
            continue
        # legacy rows without URL metadata: assume positional match
        if idx < len(downloaded) and not (isinstance(downloaded[idx], dict) and downloaded[idx].get("url")):
            continue
        missing.append(url)
    return missing


def detect_row_failures(
    result: dict[str, Any],
    status: str | None = None,
    error: str | None = None,
    use_ai: bool = True,
) -> list[dict[str, Any]]:
    """Detect incomplete fields/items on a processed row (pure, no DB writes)."""
    result = result if isinstance(result, dict) else {}
    status = str(status or "")
    text = _failure_text(result, status, error)
    low = text.lower()
    ai_reason = _ai_reason_code(text)
    out: list[dict[str, Any]] = []

    source_url = str(result.get("source_url") or "")
    image_url = str(result.get("image_url") or "")
    url_type = str(result.get("url_type") or _url_kind(source_url or image_url))
    expects_page_price = bool(source_url) and url_type not in ("image_url", "empty")
    if url_type == "image_url":
        expects_page_price = False
    if expects_page_price and result.get("page_price") is None:
        if "currency_mismatch" in low or "currency mismatch" in low:
            reason = "currency_mismatch"
        elif "html_fetch_failed" in low:
            reason = "html_fetch_failed"
        elif "reader_fetch_failed" in low or "reader_price_not_found" in low:
            reason = "price_fetch_failed"
        elif "host_blocked" in low:
            reason = "host_blocked"
        elif "fetch_failed" in low or status == "error":
            reason = "page_fetch_failed"
        else:
            reason = "missing_page_price"
        out.append({
            "stage": "price",
            "target": "page_price",
            "target_key": "price:page_price",
            "reason_code": reason,
            "message": (text or "Product page price is missing")[:1500],
        })

    for field in _TRANSLATION_FIELDS:
        if _field_missing(result, field):
            reason = ai_reason or "missing_translation"
            base_msg = text or f"Missing translation field: {field}"
            out.append({
                "stage": "translation",
                "target": field,
                "target_key": f"translation:{field}",
                "reason_code": reason,
                "message": base_msg[:1500],
            })

    if use_ai:
        for field in _MARKETING_FIELDS:
            if _field_missing(result, field):
                reason = ai_reason or "missing_marketing_copy"
                base_msg = text or f"Missing marketing field: {field}"
                out.append({
                    "stage": "marketing",
                    "target": field,
                    "target_key": f"marketing:{field}",
                    "reason_code": reason,
                    "message": base_msg[:1500],
                })

    for url in _missing_image_urls(result):
        if "image_download_failed" in low or "images_partial" in low:
            reason = "image_download_failed"
        elif result.get("downloaded_images"):
            reason = "images_partial"
        else:
            reason = "image_missing"
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
        out.append({
            "stage": "images",
            "target": url,
            "target_key": f"image:{digest}",
            "reason_code": reason,
            "message": f"Image not downloaded: {url}",
        })

    return out


def _failure_summary_fields(counts: dict[str, Any]) -> dict[str, Any]:
    by = counts.get("by_stage") or {}
    return {
        "failed_items_total": int(counts.get("open") or 0),
        "resolved_failures": int(counts.get("resolved") or 0),
        "rows_with_failures": int(counts.get("rows") or 0),
        "failed_prices": int(by.get("price") or 0),
        "failed_translations": int(by.get("translation") or 0),
        "failed_marketing": int(by.get("marketing") or 0),
        "failed_images": int(by.get("images") or 0),
        "retry_attempts": int(counts.get("attempts") or 0),
        "failures_synced": True,
    }


def _parse_result_json(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {}
    except Exception:
        return {}


def _primary_row_index_map(rows: list[dict[str, Any]]) -> dict[int, int]:
    """Map duplicate row_index -> canonical primary row_index."""
    indices = {int(r.get("row_index")) for r in rows if r.get("row_index") is not None}
    out: dict[int, int] = {}
    for r in rows:
        ri = r.get("row_index")
        if ri is None:
            continue
        ri_int = int(ri)
        res = _parse_result_json(r.get("result") if "result" in r else r.get("result_json"))
        dedup = res.get("dedup_of_row_index")
        try:
            dedup_int = int(dedup) if dedup is not None else None
        except Exception:
            dedup_int = None
        if dedup_int is not None and dedup_int != ri_int and dedup_int in indices:
            out[ri_int] = dedup_int
    return out


def _canonical_row_index(row_index: int, primary_map: dict[int, int]) -> int:
    seen: set[int] = set()
    cur = int(row_index)
    while cur in primary_map and cur not in seen:
        seen.add(cur)
        cur = primary_map[cur]
    return cur


def _sync_row_failures(
    conn,
    job_id: int,
    row: dict[str, Any],
    use_ai: bool,
) -> list[dict[str, Any]]:
    row_id = int(row.get("id") or 0)
    if row_id <= 0:
        return []
    result = _parse_result_json(row.get("result") if "result" in row else row.get("result_json"))
    failures = detect_row_failures(
        result,
        status=row.get("status"),
        error=row.get("error"),
        use_ai=use_ai,
    )
    keep: set[tuple[str, str]] = set()
    for f in failures:
        link_failure_upsert(
            conn,
            job_id,
            row_id,
            int(row["row_index"]) if row.get("row_index") is not None else None,
            row.get("sku"),
            f["stage"],
            f.get("target"),
            f["target_key"],
            f.get("reason_code"),
            f.get("message"),
        )
        keep.add((f["stage"], f["target_key"]))
    link_failure_resolve_stale(conn, row_id, keep)
    return failures


def sync_link_job_failures(job_id: int, only_row_id: int | None = None) -> dict[str, Any]:
    """Refresh the DB failure ledger for a job from persisted rows."""
    init_db()
    conn = get_conn()
    try:
        job = q1(conn, "SELECT * FROM link_jobs WHERE id=?", (int(job_id),))
        if not job:
            return {"open": 0, "resolved": 0, "rows": 0, "by_stage": {}, "attempts": 0}
        try:
            summary = json.loads(job.get("summary_json") or "{}")
        except Exception:
            summary = {}
        use_ai_raw = summary.get("use_ai")
        use_ai = True if use_ai_raw is None else bool(use_ai_raw)
        raw_rows = q(conn, "SELECT * FROM link_rows WHERE job_id=? ORDER BY row_index, id", (int(job_id),))
        rows = []
        for r in raw_rows:
            rr = dict(r)
            rr["result"] = _parse_result_json(rr.get("result_json"))
            rows.append(rr)
        primary_map = _primary_row_index_map(rows)
        for row in rows:
            if only_row_id is not None and int(row["id"]) != int(only_row_id):
                continue
            ri = int(row["row_index"]) if row.get("row_index") is not None else None
            if ri is not None and _canonical_row_index(ri, primary_map) != ri:
                # Duplicates inherit the canonical row failures; do not double count.
                continue
            _sync_row_failures(conn, int(job_id), row, use_ai)
        counts = link_failure_counts(conn, int(job_id))
        fresh = q1(conn, "SELECT summary_json FROM link_jobs WHERE id=?", (int(job_id),)) or {}
        try:
            cur_summary = json.loads(fresh.get("summary_json") or "{}")
        except Exception:
            cur_summary = {}
        cur_summary.update(_failure_summary_fields(counts))
        conn.execute(
            "UPDATE link_jobs SET summary_json=? WHERE id=?",
            (json.dumps(cur_summary, ensure_ascii=False, default=str), int(job_id)),
        )
        conn.commit()
        return counts
    finally:
        conn.close()


def _strip_failure_notes(notes: Any) -> list[str]:
    out: list[str] = []
    for seg in str(notes or "").split("|"):
        s = seg.strip()
        if not s:
            continue
        if any(s.startswith(p) for p in _FAILURE_NOTE_PREFIXES):
            continue
        out.append(s)
    return out


def _recompute_retry_notes(
    cur: dict[str, Any],
    use_ai: bool,
    ai_attempted: bool = False,
    ai_out: dict[str, Any] | None = None,
) -> None:
    warnings: list[str] = []
    if ai_attempted and isinstance(ai_out, dict):
        if ai_out.get("ai") == "skipped":
            warnings.append("ai_skipped:no_provider_key")
        elif ai_out.get("ai") == "error":
            codes = sorted({
                f"{e.get('provider')}:{e.get('kind')}"
                for e in (ai_out.get("errors") or []) if isinstance(e, dict)
            })
            warnings.append("ai_error" + (":" + ",".join(codes) if codes else ""))
    if cur.get("page_warning"):
        warnings.append(str(cur["page_warning"]))
    if cur.get("scrape_error") and (cur.get("downloaded_images") or cur.get("name_ar") or cur.get("name_en")):
        warnings.append(f"scrape_warning:{cur['scrape_error']}")
    scraped_imgs = _expected_image_urls(cur)
    if scraped_imgs and not (cur.get("downloaded_images") or []):
        warnings.append("image_download_failed")
    missing = [k for k in ("name_en", "desc_ar", "desc_en") if _field_missing(cur, k)]
    if use_ai:
        missing += [k for k in _MARKETING_FIELDS if _field_missing(cur, k)]
    if missing:
        warnings.append("missing:" + ",".join(missing))
    base = _strip_failure_notes(cur.get("notes"))
    combined = base + warnings
    cur["notes"] = " | ".join(combined) if combined else None


def _invalidate_scrape_cache(url: str | None) -> None:
    if not url:
        return
    try:
        conn = get_conn()
        conn.execute(
            "DELETE FROM analysis_cache WHERE cache_key=?",
            ("scrape:" + sha256_bytes(url.encode("utf-8")),),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


def _apply_free_translation_retry(cur: dict[str, Any]) -> None:
    src_name = _clean_text(cur.get("scraped_name") or cur.get("source_name"))
    if src_name:
        if _looks_arabic(src_name):
            if _field_missing(cur, "name_ar"):
                cur["name_ar"] = _clean_free_name(src_name) or src_name
        else:
            if _field_missing(cur, "name_en"):
                cur["name_en"] = _clean_free_name(src_name) or src_name
    if _field_missing(cur, "name_ar") or _field_missing(cur, "name_en"):
        try:
            guess = _translate_name(cur.get("name_ar") or cur.get("name_en") or src_name)
        except Exception:
            guess = {}
        if guess.get("name_en") and _field_missing(cur, "name_en"):
            cur["name_en"] = _clean_free_name(guess["name_en"])
        if guess.get("name_ar") and _field_missing(cur, "name_ar"):
            cur["name_ar"] = _clean_free_name(guess["name_ar"])

    src_desc = _clean_text(cur.get("scraped_description"))
    if src_desc:
        if _looks_arabic(src_desc):
            if _field_missing(cur, "desc_ar"):
                cur["desc_ar"] = src_desc
        else:
            if _field_missing(cur, "desc_en"):
                cur["desc_en"] = src_desc
    if (_field_missing(cur, "desc_ar") or _field_missing(cur, "desc_en")) and (cur.get("desc_ar") or cur.get("desc_en")):
        try:
            from .free_translate import translate_long_text as _translate_long
            if cur.get("desc_en") and _field_missing(cur, "desc_ar"):
                ar = _translate_long(str(cur["desc_en"])[:4000], "en", "ar")
                if ar:
                    cur["desc_ar"] = ar
            elif cur.get("desc_ar") and _field_missing(cur, "desc_en"):
                en = _translate_long(str(cur["desc_ar"])[:4000], "ar", "en")
                if en:
                    cur["desc_en"] = en
        except Exception:
            pass


def _select_retry_targets(
    job: dict[str, Any],
    open_failures: list[dict[str, Any]],
    only_row_index: int | None,
) -> tuple[list[dict[str, Any]], int | None, int]:
    rows = list(job.get("rows") or [])
    row_by_index: dict[int, dict[str, Any]] = {}
    for r in rows:
        if r.get("row_index") is not None:
            row_by_index[int(r["row_index"])] = r
    primary_map = _primary_row_index_map(rows)
    open_row_ids = {int(f["row_id"]) for f in open_failures if f.get("row_id") is not None}
    open_row_indices = {int(f["row_index"]) for f in open_failures if f.get("row_index") is not None}

    def _has_open(row: dict[str, Any]) -> bool:
        rid = row.get("id")
        ri = row.get("row_index")
        return (
            (rid is not None and int(rid) in open_row_ids)
            or (ri is not None and int(ri) in open_row_indices)
        )

    if only_row_index is not None:
        req = int(only_row_index)
        if req not in row_by_index:
            raise ValueError("row_not_found")
        canonical = _canonical_row_index(req, primary_map)
        row = row_by_index.get(canonical) or row_by_index[req]
        if not _has_open(row):
            raise ValueError("no_incomplete_items_for_row")
        row_failures = len(open_failures) if canonical == req else len([
            f for f in open_failures
            if f.get("row_id") == row.get("id") or (f.get("row_index") is not None and int(f["row_index"]) == canonical)
        ])
        return [row], req, max(1, row_failures)

    targets: list[dict[str, Any]] = []
    for r in rows:
        ri = r.get("row_index")
        if ri is None:
            continue
        ri_int = int(ri)
        if _canonical_row_index(ri_int, primary_map) != ri_int:
            continue
        if _has_open(r):
            targets.append(r)
    if not targets:
        raise ValueError("no_incomplete_items")
    return targets, None, len(open_failures)


def queue_link_retry(job_id: int, only_row_index: int | None = None, full: bool = False) -> dict[str, Any]:
    """Validate a retry request, refresh the ledger, and mark the job as queued.

    full=True reruns the complete job from the original uploaded Excel (all rows,
    fresh scrape/download/translate/marketing), even when no items are incomplete.
    """
    init_db()
    job = get_link_job(job_id)
    if not job:
        raise ValueError("job_not_found")
    status = str(job.get("status") or "")
    if status in ("running", "pending", "queued"):
        raise ValueError("job_running")
    if status == "paused":
        raise ValueError("job_paused")
    _clear_control(int(job_id))
    summary = job.get("summary") or {}
    if full:
        source_path = Path(str(job.get("input_path") or ""))
        if not source_path.exists():
            raise ValueError("source_file_missing")
        sync_link_job_failures(int(job_id))
        job = get_link_job(job_id) or job
        open_conn = get_conn()
        try:
            open_failures = link_failures_list(open_conn, int(job_id), status="open")
        finally:
            open_conn.close()
        rows = list(job.get("rows") or [])
        primary_map = _primary_row_index_map(rows)
        targets = []
        for r in rows:
            if r.get("row_index") is None:
                continue
            ri = int(r["row_index"])
            if _canonical_row_index(ri, primary_map) == ri:
                targets.append(r)
        requested = None
        open_count = len(open_failures)
    else:
        sync_link_job_failures(int(job_id))
        job = get_link_job(job_id) or job
        conn = get_conn()
        try:
            open_failures = link_failures_list(conn, int(job_id), status="open")
        finally:
            conn.close()
        targets, requested, open_count = _select_retry_targets(job, open_failures, only_row_index)
    prev_status = status or "done"
    scope = "full" if full else ("row" if only_row_index is not None else "job")
    conn = get_conn()
    try:
        event_id = link_retry_event_create(
            conn,
            int(job_id),
            scope,
            requested,
            failures_before=int(open_count),
            meta={
                "target_rows": [int(r.get("row_index") or 0) for r in targets],
                "use_ai": summary.get("use_ai"),
                "full": bool(full),
            },
            status="queued",
        )
        link_job_update(
            conn,
            int(job_id),
            status="running",
            summary={
                "phase": "retry_queued",
                "retry_prev_status": prev_status,
                "retry_scope": scope,
                "retry_requested_row": requested,
                "retry_started_at": utc_now(),
                "retry_event_id": int(event_id),
                "retry_total": len(targets),
                "retry_processed": 0,
                "retry_current_row": None,
                "worker_pid": os.getpid(),
                "heartbeat_at": utc_now(),
            },
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "job_id": int(job_id),
        "status": "queued",
        "scope": scope,
        "row_index": requested,
        "target_rows": [int(r.get("row_index") or 0) for r in targets],
        "open": int(open_count),
        "event_id": int(event_id),
        "full": bool(full),
    }


def _retry_full_link_job(
    job_id: int,
    use_ai: bool,
    progress_cb=None,
    *,
    event_id: int | None = None,
    summary: dict[str, Any] | None = None,
    prev_status: str = "done",
    resume: bool = False,
) -> dict[str, Any]:
    """Rerun the complete job from the original uploaded Excel (all rows)."""
    job = get_link_job(job_id)
    if not job:
        raise ValueError("job_not_found")
    summary = summary if summary is not None else (job.get("summary") or {})
    source_path = Path(str(job.get("input_path") or ""))
    if not source_path.exists():
        raise ValueError("source_file_missing")

    meta = summary.get("full_retry_meta") if resume else None
    if not isinstance(meta, dict):
        meta = {}
    if resume and meta:
        prev_pt = int(meta.get("prev_prompt_tokens") or 0)
        prev_ct = int(meta.get("prev_completion_tokens") or 0)
        prev_tt = int(meta.get("prev_total_tokens") or 0)
        prev_retry_count = int(meta.get("prev_retry_count") or 0)
        prev_limit = meta.get("prev_limit")
        failures_before = int(meta.get("failures_before") or 0)
        event_id = event_id or meta.get("event_id")
        prev_status = str(meta.get("prev_status") or prev_status)
    else:
        prev_pt = int(summary.get("prompt_tokens") or 0)
        prev_ct = int(summary.get("completion_tokens") or 0)
        prev_tt = int(summary.get("total_tokens") or 0)
        prev_retry_count = int(summary.get("retry_count") or 0)
        prev_limit = summary.get("limit")
        if prev_limit is not None:
            try:
                prev_limit = int(prev_limit)
            except Exception:
                prev_limit = None
            if prev_limit is not None and prev_limit <= 0:
                prev_limit = None
        failures_before = int(summary.get("failed_items_total") or 0)

    # Collect old URLs: reset host circuits / scrape cache.
    rows_old = list(job.get("rows") or [])
    old_urls: set[str] = set()
    for r in rows_old:
        res = r.get("result") if isinstance(r.get("result"), dict) else {}
        for u in (res.get("source_url"), res.get("image_url"), r.get("source_url"), r.get("image_url")):
            if u:
                old_urls.add(str(u))
    for u in old_urls:
        _reset_host_circuit(u)
        _invalidate_scrape_cache(u)
    reset_llm_circuits()

    if event_id is None:
        conn = get_conn()
        try:
            event_id = link_retry_event_create(
                conn,
                int(job_id),
                "full",
                None,
                failures_before=failures_before,
                meta={"full": True, "use_ai": use_ai},
                status="running",
            )
            conn.commit()
        finally:
            conn.close()
    else:
        conn = get_conn()
        try:
            link_retry_event_update(conn, int(event_id), status="running")
            conn.commit()
        finally:
            conn.close()

    meta = {
        "prev_prompt_tokens": prev_pt,
        "prev_completion_tokens": prev_ct,
        "prev_total_tokens": prev_tt,
        "prev_retry_count": prev_retry_count,
        "prev_limit": prev_limit,
        "failures_before": failures_before,
        "prev_status": prev_status,
        "use_ai": bool(use_ai),
        "event_id": int(event_id),
    }

    try:
        conn = get_conn()
        try:
            link_job_update(
                conn,
                int(job_id),
                summary={
                    "full_retry_meta": meta,
                    "full_retry_event_id": int(event_id),
                    "paused_from": "full",
                    "worker_pid": os.getpid(),
                    "heartbeat_at": utc_now(),
                },
            )
            conn.commit()
        finally:
            conn.close()
        if not resume:
            # Derived results/images are regenerated from scratch; original upload is untouched.
            conn = get_conn()
            try:
                conn.execute("DELETE FROM link_failures WHERE job_id=?", (int(job_id),))
                conn.execute("DELETE FROM link_rows WHERE job_id=?", (int(job_id),))
                conn.commit()
            finally:
                conn.close()
            job_dir = _job_dir(int(job_id))
            images_dir = job_dir / "images"
            if images_dir.exists():
                shutil.rmtree(images_dir, ignore_errors=True)
            images_dir.mkdir(parents=True, exist_ok=True)

        result = run_link_job(
            int(job_id),
            limit=prev_limit,
            use_ai=bool(use_ai),
            progress_cb=progress_cb,
            resume=bool(resume),
        )

        result_status = str(result.get("status") or "done")
        if result_status in ("paused", "cancelled"):
            now = utc_now()
            conn = get_conn()
            try:
                link_job_update(
                    conn,
                    int(job_id),
                    status=result_status,
                    summary={
                        "phase": result_status,
                        "paused_from": "full",
                        "full_retry_meta": meta,
                        "full_retry_event_id": int(event_id),
                        "paused_at": now if result_status == "paused" else None,
                        "finished_at": None if result_status == "paused" else now,
                        "cancelled_at": now if result_status == "cancelled" else None,
                    },
                )
                link_retry_event_update(
                    conn,
                    int(event_id),
                    status=result_status,
                    finished_at=None if result_status == "paused" else now,
                    retried_rows=int(result.get("processed") or 0),
                )
                conn.commit()
            finally:
                conn.close()
            result["event_id"] = int(event_id)
            return result

        conn = get_conn()
        try:
            fresh = q1(conn, "SELECT summary_json, status FROM link_jobs WHERE id=?", (int(job_id),)) or {}
            try:
                cur_summary = json.loads(fresh.get("summary_json") or "{}")
            except Exception:
                cur_summary = {}
            fresh_status = str(fresh.get("status") or result.get("status") or "done")
            run_pt = int(cur_summary.get("prompt_tokens") or 0)
            run_ct = int(cur_summary.get("completion_tokens") or 0)
            run_tt = int(cur_summary.get("total_tokens") or 0)
            new_pt = prev_pt + run_pt
            new_ct = prev_ct + run_ct
            new_tt = prev_tt + run_tt
            retry_count = prev_retry_count + 1
            retried_rows = int(cur_summary.get("processed") or result.get("processed") or 0)
            ai_calls = int(result.get("ai_requests") or 0)
            failures_after = int(cur_summary.get("failed_items_total") or 0)
            now = utc_now()
            link_job_update(
                conn,
                int(job_id),
                status=fresh_status,
                summary={
                    "phase": "completed",
                    "paused_from": None,
                    "paused_at": None,
                    "cancelled_at": None,
                    "full_retry_meta": None,
                    "last_retry_at": now,
                    "last_retry_scope": "full",
                    "last_retry_row": None,
                    "last_retry_rows": retried_rows,
                    "last_retry_ai_calls": ai_calls,
                    "last_retry_tokens": {
                        "prompt_tokens": run_pt,
                        "completion_tokens": run_ct,
                        "total_tokens": run_tt,
                    },
                    "retry_count": retry_count,
                    "retry_scope": "full",
                    "retry_requested_row": None,
                    "retry_finished_at": now,
                    "prompt_tokens": new_pt,
                    "completion_tokens": new_ct,
                    "total_tokens": new_tt,
                    "estimated_cost_usd": _estimated_cost_usd(new_pt, new_ct),
                    "failures_synced": True,
                },
            )
            link_retry_event_update(
                conn,
                int(event_id),
                status="done",
                finished_at=now,
                retried_rows=retried_rows,
                failures_before=failures_before,
                failures_after=failures_after,
                ai_calls=ai_calls,
                total_tokens=run_tt,
            )
            conn.commit()
            output_xlsx = cur_summary.get("output_xlsx")
            output_log = cur_summary.get("output_log")
        finally:
            conn.close()
        if progress_cb:
            try:
                progress_cb(100, "Retry done")
            except Exception:
                pass
        return {
            "job_id": int(job_id),
            "status": fresh_status,
            "scope": "full",
            "row_index": None,
            "retried_rows": retried_rows,
            "ai_calls": ai_calls,
            "event_id": int(event_id),
            "open": failures_after,
            "resolved": int(cur_summary.get("resolved_failures") or 0),
            "output_xlsx": output_xlsx,
            "output_log": output_log,
        }
    except Exception as e:
        _clear_control(job_id)
        conn = get_conn()
        try:
            link_job_update(
                conn,
                int(job_id),
                status="error",
                summary={"phase": "completed", "retry_error": str(e), "retry_finished_at": utc_now()},
            )
            link_retry_event_update(
                conn,
                int(event_id),
                status="error",
                finished_at=utc_now(),
                error=str(e)[:1000],
            )
            conn.commit()
        finally:
            conn.close()
        raise


def retry_link_job(
    job_id: int,
    only_row_index: int | None = None,
    use_ai: bool | None = None,
    progress_cb=None,
    full: bool = False,
    resuming: bool = False,
) -> dict[str, Any]:
    """Retry only incomplete items for a whole job/row, or fully rerun the job."""
    init_db()
    job = get_link_job(job_id)
    if not job:
        raise ValueError("job_not_found")
    summary = job.get("summary") or {}
    status = str(job.get("status") or "")
    phase = str(summary.get("phase") or "")
    if (
        status in ("running", "pending", "queued")
        and phase not in ("retry_queued", "resuming")
        and not resuming
    ):
        raise ValueError("job_running")
    prev_status = str(summary.get("retry_prev_status") or (status if status not in ("running", "pending", "queued") else "done"))
    if use_ai is None:
        raw_use_ai = summary.get("use_ai")
        use_ai = True if raw_use_ai is None else bool(raw_use_ai)
    queued_event_id = summary.get("retry_event_id") if (phase == "retry_queued" or (resuming and summary.get("retry_event_id") is not None)) else None
    if full:
        job = get_link_job(job_id) or job
        summary = job.get("summary") or summary
        return _retry_full_link_job(
            int(job_id),
            bool(use_ai),
            progress_cb,
            event_id=int(queued_event_id) if queued_event_id is not None else None,
            summary=summary,
            prev_status=prev_status,
        )

    # Refresh ledger first so legacy rows (imported before this feature) are covered.
    sync_link_job_failures(int(job_id))
    job = get_link_job(job_id) or job
    open_conn = get_conn()
    try:
        open_failures = link_failures_list(open_conn, int(job_id), status="open")
    finally:
        open_conn.close()
    try:
        targets, requested_row, _open_count = _select_retry_targets(job, open_failures, only_row_index)
    except ValueError:
        if not resuming or only_row_index is not None:
            raise
        targets, requested_row, _open_count = [], None, 0

    scope = "row" if only_row_index is not None else "job"
    event_id: int | None = int(queued_event_id) if queued_event_id is not None else None
    conn = get_conn()
    try:
        if event_id is None:
            event_id = link_retry_event_create(
                conn,
                int(job_id),
                scope,
                requested_row,
                failures_before=len(open_failures),
                meta={"target_rows": [int(r.get("row_index") or 0) for r in targets], "use_ai": use_ai},
                status="running",
            )
        else:
            link_retry_event_update(
                conn,
                int(event_id),
                status="running",
                failures_before=len(open_failures),
            )
        conn.commit()
    finally:
        conn.close()

    rows = list(job.get("rows") or [])
    job_dir = _job_dir(int(job_id))
    partial = summary.get("retry_partial") if resuming and isinstance(summary.get("retry_partial"), dict) else {}
    base_rows = int(partial.get("rows") or 0) if resuming else 0
    retry_pt = int(partial.get("prompt_tokens") or 0) if resuming else 0
    retry_ct = int(partial.get("completion_tokens") or 0) if resuming else 0
    retry_tt = int(partial.get("total_tokens") or 0) if resuming else 0
    retry_ai_calls = int(partial.get("ai_calls") or 0) if resuming else 0
    retried_rows = 0
    display_total = base_rows + len(targets)
    conn = get_conn()
    try:
        link_job_update(
            conn,
            int(job_id),
            status="running",
            summary={
                "phase": "retrying",
                "retry_scope": scope,
                "retry_requested_row": requested_row,
                "retry_started_at": summary.get("retry_started_at") or utc_now(),
                "retry_event_id": int(event_id),
                "retry_total": display_total,
                "retry_processed": base_rows,
                "retry_current_row": None,
                "worker_pid": os.getpid(),
                "heartbeat_at": utc_now(),
            },
        )
        conn.commit()
    finally:
        conn.close()

    reset_llm_circuits()
    stop_reason: str | None = None
    try:
        for target in targets:
            ctrl = _job_control(int(job_id))
            if ctrl in ("pause", "cancel"):
                stop_reason = ctrl
                break
            ri = int(target.get("row_index") or 0)
            target_id = target.get("id")
            row_failures = [
                f for f in open_failures
                if (f.get("row_id") is not None and target_id is not None and int(f["row_id"]) == int(target_id))
                or (f.get("row_index") is not None and int(f["row_index"]) == ri)
            ]
            stages = {str(f.get("stage")) for f in row_failures}
            # Persist retry attempt before touching network/AI.
            conn = get_conn()
            try:
                for f in row_failures:
                    link_failure_attempt(conn, int(f["id"]))
                conn.commit()
            finally:
                conn.close()

            cur = copy.deepcopy(target.get("result") or {})
            existing_notes = cur.get("notes")
            cur["notes"] = existing_notes
            source_url = str(cur.get("source_url") or target.get("source_url") or "")
            image_url = str(cur.get("image_url") or target.get("image_url") or "")
            sku = str(cur.get("sku") or target.get("sku") or f"ROW_{ri}")
            _reset_host_circuit(source_url)
            _reset_host_circuit(image_url)
            _invalidate_scrape_cache(source_url)
            _invalidate_scrape_cache(image_url)

            has_text = any(str(cur.get(k) or "").strip() for k in ("scraped_name", "source_name", "scraped_description"))
            needs_page = bool(source_url) and (
                "price" in stages
                or (bool(stages & {"translation", "marketing"}) and not has_text)
            )
            if needs_page:
                try:
                    scraped_new = scrape_product_page(source_url)
                except Exception as e:
                    scraped_new = {"error": f"fetch_failed:{type(e).__name__}", "source_url": source_url}
                if scraped_new.get("scraped_price") is not None:
                    eff_new = parse_price(scraped_new.get("scraped_price"))
                    orig_new = parse_price(scraped_new.get("scraped_original_price"))
                    cur["page_price"] = eff_new
                    if eff_new is not None and orig_new is not None and orig_new > eff_new:
                        cur["price"] = orig_new
                        cur["sale_price"] = eff_new
                    else:
                        cur["price"] = eff_new
                        cur["sale_price"] = None
                    cur["currency"] = scraped_new.get("currency") or cur.get("currency")
                new_stock = _normalize_stock_status(scraped_new.get("scraped_stock_status"))
                if new_stock:
                    cur["stock_status"] = new_stock
                elif scraped_new.get("scraped_price") is not None and not cur.get("stock_status"):
                    cur["stock_status"] = STOCK_INSTOCK
                if scraped_new.get("scraped_quantity") is not None:
                    cur["quantity"] = _normalize_quantity(scraped_new.get("scraped_quantity"))
                # Fill missing scraped text only (never overwrite good data).
                if not str(cur.get("scraped_name") or "").strip() and scraped_new.get("scraped_name"):
                    cur["scraped_name"] = scraped_new.get("scraped_name")
                if not str(cur.get("scraped_description") or "").strip() and scraped_new.get("scraped_description"):
                    cur["scraped_description"] = scraped_new.get("scraped_description")
                if "images" in stages:
                    existing_imgs = _clean_image_urls(cur.get("scraped_images") or [])
                    seen_imgs = set(existing_imgs)
                    for u in _clean_image_urls(scraped_new.get("scraped_images") or []):
                        if u not in seen_imgs:
                            existing_imgs.append(u)
                            seen_imgs.add(u)
                    cur["scraped_images"] = existing_imgs[: _max_images()]
                cur["page_warning"] = scraped_new.get("warning")
                cur["scrape_error"] = scraped_new.get("error")
                if scraped_new.get("brand") and not str(cur.get("brand") or "").strip():
                    cur["brand"] = scraped_new.get("brand")
                if scraped_new.get("extraction_source") and not str(cur.get("extraction_source") or "").startswith("ai+"):
                    cur["extraction_source"] = scraped_new.get("extraction_source")

            if "images" in stages or needs_page:
                missing_imgs = _missing_image_urls(cur)
                if missing_imgs and (("images" in stages) or not (cur.get("downloaded_images") or [])):
                    got = download_images(missing_imgs, job_dir / "images" / _safe_name(sku), sku)
                    cur["downloaded_images"] = list(cur.get("downloaded_images") or []) + list(got or [])
                expected_imgs = _expected_image_urls(cur)
                cur["images_failed"] = max(0, len(expected_imgs) - len(cur.get("downloaded_images") or []))

            # Free translation fill for anything still missing.
            _apply_free_translation_retry(cur)
            missing_trans = any(_field_missing(cur, f) for f in _TRANSLATION_FIELDS)
            missing_mkt = any(_field_missing(cur, f) for f in _MARKETING_FIELDS)
            need_ai = bool(use_ai and (missing_trans or (missing_mkt and ("marketing" in stages or not stages))))
            ai_attempted = False
            ai_out: dict[str, Any] = {}
            if need_ai:
                ai_attempted = True
                if has_llm():
                    row_ctx = {
                        "row_index": ri,
                        "sku": sku,
                        "source_url": source_url,
                        "image_url": image_url,
                        "source_name": cur.get("source_name"),
                        "source_price": cur.get("source_price"),
                    }
                    scraped_ctx = {
                        "scraped_name": cur.get("scraped_name"),
                        "scraped_description": cur.get("scraped_description"),
                        "scraped_price": cur.get("page_price"),
                        "brand": cur.get("brand"),
                        "domain": cur.get("domain"),
                    }
                    local_imgs = [d for d in (cur.get("downloaded_images") or []) if isinstance(d, dict) and d.get("path")]
                    include_image = bool(not (cur.get("scraped_name") or cur.get("source_name") or cur.get("scraped_description")) and local_imgs)
                    try:
                        ai_out = _ai_extract_or_translate(
                            row_ctx,
                            scraped_ctx,
                            local_imgs[0]["path"] if local_imgs else None,
                            include_image=include_image,
                        )
                    except Exception as e:
                        ai_out = {"ai": "error", "errors": [{"provider": "retry", "kind": "exception", "code": str(e)[:200]}]}
                    retry_ai_calls += 1
                else:
                    ai_out = {"ai": "skipped"}
                usage = _normalize_usage(ai_out.get("usage"))
                if usage:
                    retry_pt += int(usage.get("prompt_tokens") or 0)
                    retry_ct += int(usage.get("completion_tokens") or 0)
                    retry_tt += int(usage.get("total_tokens") or 0)
                for f in _TRANSLATION_FIELDS + _MARKETING_FIELDS:
                    if _field_missing(cur, f) and ai_out.get(f):
                        cur[f] = ai_out.get(f)
                if ai_out.get("provider") and not cur.get("ai_provider"):
                    cur["ai_provider"] = ai_out.get("provider")
                if ai_out.get("confidence") is not None and cur.get("confidence") is None:
                    cur["confidence"] = ai_out.get("confidence")
                if ai_out.get("ai") == "ok":
                    cur["ai"] = "ok"
                    src = str(cur.get("extraction_source") or "")
                    if src and not src.startswith("ai+"):
                        cur["extraction_source"] = "ai+" + src

            failures_after = detect_row_failures(cur, status=None, error=None, use_ai=use_ai)
            _recompute_retry_notes(cur, use_ai, ai_attempted=ai_attempted, ai_out=ai_out)
            if failures_after:
                # Keep row status/error consistent with the remaining scrape error.
                if cur.get("scrape_error") and not (cur.get("downloaded_images") or cur.get("name_ar") or cur.get("name_en")):
                    new_status, new_error = "error", str(cur.get("scrape_error"))
                elif cur.get("scrape_error") and not (cur.get("name_ar") or cur.get("name_en")):
                    new_status, new_error = "partial_error", str(cur.get("scrape_error"))
                else:
                    new_status = target.get("status") if target.get("status") not in ("error", "partial_error") else "ok"
                    new_error = None if new_status == "ok" else target.get("error")
            else:
                new_status, new_error = "ok", None

            conn = get_conn()
            try:
                row_id = link_row_upsert(
                    conn,
                    int(job_id),
                    ri,
                    str(cur.get("sku") or sku),
                    cur.get("source_url") or source_url or None,
                    cur.get("image_url") or image_url or None,
                    cur,
                    new_status,
                    new_error,
                )
                _sync_row_failures(
                    conn,
                    int(job_id),
                    {
                        "id": row_id,
                        "row_index": ri,
                        "sku": str(cur.get("sku") or sku),
                        "source_url": cur.get("source_url") or source_url,
                        "image_url": cur.get("image_url") or image_url,
                        "result": cur,
                        "status": new_status,
                        "error": new_error,
                    },
                    use_ai=use_ai,
                )
                # Propagate the refreshed result to duplicate rows of this primary.
                for dup in rows:
                    dres = dup.get("result") if isinstance(dup.get("result"), dict) else {}
                    try:
                        dedup_of = int(dres.get("dedup_of_row_index")) if dres.get("dedup_of_row_index") is not None else None
                    except Exception:
                        dedup_of = None
                    if dedup_of is None or dedup_of != ri or dup.get("row_index") is None:
                        continue
                    dri = int(dup.get("row_index"))
                    copied = copy.deepcopy(cur)
                    copied["row_index"] = dri
                    copied["sku"] = dup.get("sku") or copied.get("sku")
                    copied["source_url"] = dup.get("source_url") or copied.get("source_url")
                    copied["image_url"] = dup.get("image_url") or copied.get("image_url")
                    copied["dedup_of_row_index"] = ri
                    dnotes = str(copied.get("notes") or "")
                    marker = f"dedup:copied_from_row:{ri}"
                    if marker not in dnotes:
                        copied["notes"] = (dnotes + " | " if dnotes else "") + marker
                    link_row_upsert(
                        conn,
                        int(job_id),
                        dri,
                        str(copied.get("sku") or "") or None,
                        copied.get("source_url"),
                        copied.get("image_url"),
                        copied,
                        new_status,
                        new_error,
                    )
                conn.commit()
            finally:
                conn.close()
            retried_rows += 1
            conn = get_conn()
            try:
                link_job_update(
                    conn,
                    int(job_id),
                    summary={
                        "retry_processed": base_rows + retried_rows,
                        "retry_total": display_total,
                        "retry_current_row": ri,
                        "heartbeat_at": utc_now(),
                    },
                )
                conn.commit()
            finally:
                conn.close()
            if progress_cb:
                try:
                    progress_cb(base_rows + retried_rows, f"Retried row {ri}")
                except Exception:
                    pass

        ctrl = _job_control(int(job_id))
        if ctrl in ("pause", "cancel"):
            stop_reason = ctrl
        if stop_reason in ("pause", "cancel"):
            total_rows_done = base_rows + retried_rows
            counts = sync_link_job_failures(int(job_id))
            outputs = _write_outputs(int(job_id))
            now = utc_now()
            stopped_status = "paused" if stop_reason == "pause" else "cancelled"
            _clear_control(int(job_id))
            conn = get_conn()
            try:
                link_job_update(
                    conn,
                    int(job_id),
                    status=stopped_status,
                    summary={
                        "phase": stopped_status,
                        "paused_from": "retry",
                        "paused_at": now if stop_reason == "pause" else None,
                        "cancelled_at": now if stop_reason == "cancel" else None,
                        "finished_at": None if stop_reason == "pause" else now,
                        "retry_scope": scope,
                        "retry_requested_row": requested_row,
                        "retry_event_id": int(event_id) if event_id is not None else None,
                        "retry_total": display_total,
                        "retry_processed": total_rows_done,
                        "retry_partial": {
                            "rows": total_rows_done,
                            "prompt_tokens": retry_pt,
                            "completion_tokens": retry_ct,
                            "total_tokens": retry_tt,
                            "ai_calls": retry_ai_calls,
                        },
                        "output_xlsx": outputs["xlsx"],
                        "output_log": outputs["log"],
                        **_failure_summary_fields(counts),
                    },
                )
                if event_id is not None:
                    link_retry_event_update(
                        conn,
                        int(event_id),
                        status=stopped_status,
                        finished_at=None if stop_reason == "pause" else now,
                        retried_rows=total_rows_done,
                        failures_after=int(counts.get("open") or 0),
                        ai_calls=retry_ai_calls,
                        total_tokens=retry_tt,
                    )
                conn.commit()
            finally:
                conn.close()
            return {
                "job_id": int(job_id),
                "status": stopped_status,
                "scope": scope,
                "row_index": requested_row,
                "retried_rows": total_rows_done,
                "ai_calls": retry_ai_calls,
                "event_id": int(event_id) if event_id is not None else None,
                **counts,
                **outputs,
            }

        counts = sync_link_job_failures(int(job_id))
        outputs = _write_outputs(int(job_id))
        # Accumulate retry token usage into the persisted job summary.
        conn = get_conn()
        try:
            fresh = q1(conn, "SELECT summary_json FROM link_jobs WHERE id=?", (int(job_id),)) or {}
            try:
                cur_summary = json.loads(fresh.get("summary_json") or "{}")
            except Exception:
                cur_summary = {}
            new_pt = int(cur_summary.get("prompt_tokens") or 0) + retry_pt
            new_ct = int(cur_summary.get("completion_tokens") or 0) + retry_ct
            new_tt = int(cur_summary.get("total_tokens") or 0) + retry_tt
            retry_count = int(cur_summary.get("retry_count") or 0) + 1
            summary_update = {
                "phase": "completed",
                "paused_from": None,
                "paused_at": None,
                "cancelled_at": None,
                "retry_partial": None,
                "finished_at": utc_now(),
                "last_retry_at": utc_now(),
                "retry_count": retry_count,
                "retry_scope": scope,
                "last_retry_scope": scope,
                "last_retry_row": requested_row,
                "last_retry_rows": retried_rows,
                "retry_total": display_total,
                "retry_processed": base_rows + retried_rows,
                "last_retry_ai_calls": retry_ai_calls,
                "last_retry_tokens": {"prompt_tokens": retry_pt, "completion_tokens": retry_ct, "total_tokens": retry_tt},
                "prompt_tokens": new_pt,
                "completion_tokens": new_ct,
                "total_tokens": new_tt,
                "estimated_cost_usd": _estimated_cost_usd(new_pt, new_ct),
                "output_xlsx": outputs["xlsx"],
                "output_log": outputs["log"],
                **_failure_summary_fields(counts),
            }
            link_job_update(conn, int(job_id), status="done", summary=summary_update)
            if event_id is not None:
                link_retry_event_update(
                    conn,
                    int(event_id),
                    status="done",
                    finished_at=utc_now(),
                    retried_rows=base_rows + retried_rows,
                    failures_after=int(counts.get("open") or 0),
                    ai_calls=retry_ai_calls,
                    total_tokens=retry_tt,
                )
            conn.commit()
        finally:
            conn.close()
        _clear_control(int(job_id))
        if progress_cb:
            try:
                progress_cb(100, "Retry done")
            except Exception:
                pass
        return {
            "job_id": int(job_id),
            "status": "done",
            "scope": scope,
            "row_index": requested_row,
            "retried_rows": base_rows + retried_rows,
            "ai_calls": retry_ai_calls,
            "event_id": int(event_id) if event_id is not None else None,
            **counts,
            **outputs,
        }
    except Exception as e:
        _clear_control(int(job_id))
        conn = get_conn()
        try:
            link_job_update(
                conn,
                int(job_id),
                status=prev_status if prev_status not in ("running", "pending", "queued") else "done",
                summary={
                    "phase": "completed",
                    "retry_error": str(e),
                    "retry_finished_at": utc_now(),
                },
            )
            if event_id is not None:
                link_retry_event_update(
                    conn,
                    int(event_id),
                    status="error",
                    finished_at=utc_now(),
                    error=str(e)[:1000],
                )
            conn.commit()
        finally:
            conn.close()
        raise


def _save_row_progress(
    conn,
    job_id: int,
    prep: dict[str, Any],
    result: dict[str, Any],
    row_status: str,
    row_error: str | None,
    state: dict[str, Any],
    total: int,
    progress_cb=None,
    use_ai: bool = True,
) -> None:
    row_index = int(prep.get("row_index") or 0)
    sku = str(prep.get("sku") or f"ROW_{row_index}")
    source_url = prep.get("source_url")
    image_url = prep.get("image_url")
    # The job may have been deleted while this row was being scraped (e.g. the
    # delete request hit another worker process). Stop instead of writing rows
    # against a missing job (which leaves orphan files / lock contention).
    if not q1(conn, "SELECT id FROM link_jobs WHERE id=?", (int(job_id),)):
        raise ValueError("job_deleted")
    row_id = link_row_upsert(conn, job_id, row_index, sku or None, source_url, image_url, result, row_status, row_error)
    # Ledger tracks canonical rows only (duplicates inherit the primary failures).
    if isinstance(result, dict) and result.get("dedup_of_row_index") is None:
        _sync_row_failures(
            conn,
            job_id,
            {
                "id": row_id,
                "row_index": row_index,
                "sku": sku or None,
                "source_url": source_url,
                "image_url": image_url,
                "result": result,
                "status": row_status,
                "error": row_error,
            },
            use_ai=use_ai,
        )
    state["processed"] += 1
    if row_status == "ok":
        state["ok"] += 1
    else:
        state["errors"] += 1
    state["durations"].append(int(result.get("duration_ms") or 0))
    # usage: prefer per-row approx; fall back to request-total only when single-row request
    usage = _normalize_usage((result or {}).get("usage"))
    if usage:
        _usage_add(state, usage)
    pt = int(state.get("prompt_tokens") or 0)
    ct = int(state.get("completion_tokens") or 0)
    tt = int(state.get("total_tokens") or 0)
    count_row = q1(conn, "SELECT COUNT(*) AS n FROM link_failures WHERE job_id=? AND status='open'", (job_id,)) or {}
    counts_live = {
        "open": int(count_row.get("n") or 0),
    }
    # Cheap live counters; full breakdown is refreshed by sync_link_job_failures.
    failure_summary = {
        "failed_items_total": counts_live["open"],
        "failures_synced": False,
    }
    link_job_update(
        conn,
        job_id,
        status="running",
        summary={
            "total_rows": total,
            "processed": state["processed"],
            "ok": state["ok"],
            "errors": state["errors"],
            "last_ms": int(result.get("duration_ms") or 0),
            "ai_requests": int(state.get("ai_requests") or 0),
            "ai_rows": int(state.get("ai_rows") or 0),
            "deduped": int(state.get("deduped") or 0),
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "total_tokens": tt,
            "estimated_cost_usd": _estimated_cost_usd(pt, ct),
            "worker_pid": os.getpid(),
            "heartbeat_at": utc_now(),
            **failure_summary,
        },
    )
    conn.commit()
    if progress_cb:
        try:
            progress_cb(int(state["processed"] * 100 / max(1, total)), f"Processing {state['processed']}/{total}")
        except Exception:
            pass


def run_link_job(
    job_id: int,
    limit: int | None = None,
    use_ai: bool = True,
    progress_cb=None,
    concurrency: int | None = None,
    resume: bool = False,
) -> dict[str, Any]:
    init_db()
    job = get_link_job(job_id)
    if not job:
        raise ValueError("job not found")

    prev_summary = job.get("summary") or {}
    website_mode = str(prev_summary.get("website_mode") or "").strip().lower()
    if website_mode not in ("discovered", "fallback"):
        website_mode = "fallback" if prev_summary.get("job_type") == "website" else None
    existing_rows = list(job.get("rows") or []) if resume else []
    existing_by_ri: dict[int, dict[str, Any]] = {}
    for r in existing_rows:
        if r.get("row_index") is None:
            continue
        try:
            existing_by_ri[int(r["row_index"])] = r
        except Exception:
            pass

    state: dict[str, Any] = {"processed": 0, "ok": 0, "errors": 0, "durations": [], "ai_requests": 0, "ai_rows": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "deduped": 0}
    work_conn = None
    if resume and existing_by_ri:
        state["processed"] = len(existing_by_ri)
        state["ok"] = sum(1 for r in existing_by_ri.values() if str(r.get("status") or "") == "ok")
        state["errors"] = len(existing_by_ri) - state["ok"]
        state["durations"] = [int((r.get("result") or {}).get("duration_ms") or 0) for r in existing_by_ri.values()]
        for key in ("ai_requests", "ai_rows", "prompt_tokens", "completion_tokens"):
            state[key] = int(prev_summary.get(key) or 0)
        state["total_tokens"] = int(
            prev_summary.get("total_tokens")
            or (state["prompt_tokens"] + state["completion_tokens"])
        )

    try:
        source_path = Path(job.get("input_path") or "")
        if not source_path.exists():
            raise ValueError("source excel not found")

        started_at = (
            prev_summary.get("started_at")
            if resume and prev_summary.get("started_at")
            else utc_now()
        )

        # Parse Excel in background (keeps upload response fast).
        conn = get_conn()
        link_job_update(conn, job_id, status="running", summary={
            "phase": "parsing",
            "started_at": started_at,
            "worker_pid": os.getpid(),
            "heartbeat_at": utc_now(),
        })
        conn.commit()
        conn.close()
        if progress_cb:
            try:
                progress_cb(0, "Preparing file...")
            except Exception:
                pass

        parsed = read_link_rows(source_path)
        items = parsed.get("items", [])
        if limit is not None:
            items = items[: max(0, int(limit))]
        total = len(items)
        workers = max(1, min(int(concurrency or _row_concurrency()), max(1, total)))
        job_dir = _job_dir(job_id)

        conn = get_conn()
        link_job_update(conn, job_id, status="running", summary={
            "total_rows": total, "started_at": started_at,
            "processed": state["processed"], "ok": state["ok"], "errors": state["errors"],
            "use_ai": use_ai, "limit": limit, "concurrency": workers,
            "phase": "processing",
            "sheet_name": parsed.get("sheet_name"),
            "columns": parsed.get("columns"),
            "headers": parsed.get("headers"),
            "worker_pid": os.getpid(),
            "heartbeat_at": utc_now(),
        })
        conn.commit()
        conn.close()

        # Dedup: same URL/SKU -> process once, copy result to duplicates.
        def _dedup_key(row: dict[str, Any]) -> str:
            url = str(row.get("source_url") or row.get("image_url") or "").strip().lower()
            sku = str(row.get("sku") or "").strip().lower()
            if url:
                return "url:" + url
            if sku:
                return "sku:" + sku
            return "row:" + str(row.get("row_index") or "")

        primary_by_key: dict[str, int] = {}
        unique_items: list[dict[str, Any]] = []
        dup_of: dict[int, int] = {}  # row_index -> primary row_index
        for row in items:
            ri = int(row.get("row_index") or 0)
            k = _dedup_key(row)
            if k in primary_by_key:
                dup_of[ri] = primary_by_key[k]
                state["deduped"] += 1
            else:
                primary_by_key[k] = ri
                unique_items.append(row)

        # Pipeline (fast): prepare rows in parallel; as each row is ready, run AI
        # (batched for text-only rows, per-row for image/vision) and persist immediately.
        # This avoids waiting for the whole batch to finish scraping before AI starts.
        batch_size = _ai_batch_size()
        ai_workers = _ai_batch_concurrency()
        conn = get_conn()
        work_conn = conn
        finalized_by_ri: dict[int, tuple[dict[str, Any], str, str | None]] = {}
        for ri, r in existing_by_ri.items():
            finalized_by_ri[ri] = (r.get("result") or {}, str(r.get("status") or "ok"), r.get("error"))
        text_batch: list[dict[str, Any]] = []
        inflight = set()
        state_lock = threading.Lock()
        # Rows already persisted by a previous paused/cancelled/errored run are kept.
        pending_unique = [
            ({**row, "_website_mode": website_mode} if website_mode else row)
            for row in unique_items
            if int(row.get("row_index") or 0) not in existing_by_ri
        ]

        def _finalize_and_persist(prep: dict[str, Any], ai_out: dict[str, Any]) -> None:
            result, row_status, row_error = _finalize_link_row(prep, ai_out)
            _save_row_progress(conn, job_id, prep, result, row_status, row_error, state, total, progress_cb, use_ai=use_ai)
            finalized_by_ri[int(prep.get("row_index") or 0)] = (result, row_status, row_error)

        def _run_text_batch(batch: list[dict[str, Any]], preps: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
            if not batch:
                return preps, {}
            if has_llm():
                try:
                    resp = _ai_extract_batch(batch)
                except Exception as e:
                    with state_lock:
                        state["ai_requests"] += 1
                        state["ai_rows"] += len(batch)
                    return preps, {str(int(it.get("row_index") or 0)): {"ai": "error", "errors": [{"provider": "batch", "kind": "exception", "code": str(e)[:200]}]} for it in batch}
                with state_lock:
                    state["ai_requests"] += 1
                    state["ai_rows"] += len(batch)
                results = resp.get("results") or {}
                usage = _normalize_usage(resp.get("usage"))
                per = _split_usage(usage, len(batch)) if usage else None
                out: dict[str, dict[str, Any]] = {}
                for it in batch:
                    ri = int(it.get("row_index") or 0)
                    got = results.get(ri)
                    if got is None:
                        got = {"ai": resp.get("ai"), "provider": resp.get("provider"), "errors": resp.get("errors"), "usage": per}
                    elif per and not got.get("usage"):
                        got["usage"] = per
                    out[str(ri)] = got
                return preps, out
            return preps, {str(int(it.get("row_index") or 0)): {"ai": "skipped"} for it in batch}

        def _drain_done(block: bool = False) -> None:
            if not inflight:
                return
            if block:
                while True:
                    if _job_control(job_id) in ("pause", "cancel"):
                        return
                    done, _pending = wait(inflight, timeout=0.25, return_when=FIRST_COMPLETED)
                    if done:
                        break
            else:
                done, _pending = wait(inflight, timeout=0, return_when=FIRST_COMPLETED)
            for fut in done:
                inflight.discard(fut)
                try:
                    batch, res_map = fut.result()
                except Exception:
                    # Should not happen (_run_text_batch catches), but never lose rows.
                    batch, res_map = [], {}
                for prep in batch:
                    ri = str(int(prep.get("row_index") or 0))
                    ai_out = res_map.get(ri) or {"ai": "error", "errors": [{"provider": "batch", "kind": "parse", "code": "missing_row"}]}
                    _finalize_and_persist(prep, ai_out)

        def _submit_text_batch(batch_items: list[dict[str, Any]], preps: list[dict[str, Any]], ai_ex: ThreadPoolExecutor) -> None:
            payload = [{k: v for k, v in it.items() if k != "_prep"} for it in batch_items]
            inflight.add(ai_ex.submit(_run_text_batch, payload, preps))
            while len(inflight) >= ai_workers:
                if _job_control(job_id) in ("pause", "cancel"):
                    return
                _drain_done(block=True)

        stop_reason: str | None = None
        pending_futs: set = set()
        ex = ThreadPoolExecutor(max_workers=max(1, min(workers, len(pending_unique) or 1)))
        ai_ex = ThreadPoolExecutor(max_workers=ai_workers)
        try:
            if pending_unique:
                futs = [ex.submit(_prepare_link_row, job_dir, row, use_ai) for row in pending_unique]
                pending_futs = set(futs)
            while pending_futs:
                ctrl = _job_control(job_id)
                if ctrl in ("pause", "cancel"):
                    stop_reason = ctrl
                    break
                done, pending_futs = wait(pending_futs, timeout=0.25, return_when=FIRST_COMPLETED)
                if not done:
                    continue
                for fut in done:
                    ctrl = _job_control(job_id)
                    if ctrl in ("pause", "cancel"):
                        stop_reason = ctrl
                        break
                    prep = fut.result()
                    if not prep.get("ai_needed"):
                        _finalize_and_persist(prep, {})
                        _drain_done(block=False)
                        continue

                    if prep.get("ai_batchable"):
                        scraped = prep.get("scraped") or {}
                        text_batch.append({
                            "row_index": prep.get("row_index"),
                            "sku": prep.get("sku"),
                            "source_name": (scraped.get("scraped_name") or prep.get("source_name") or "")[:300],
                            "source_description": (scraped.get("scraped_description") or "")[:1200],
                            "price": scraped.get("scraped_price") if scraped.get("scraped_price") is not None else prep.get("source_price"),
                            "brand": scraped.get("brand"),
                            "domain": scraped.get("domain"),
                            "_prep": prep,
                        })
                        if len(text_batch) >= batch_size:
                            batch = list(text_batch)
                            text_batch = []
                            preps = [b.pop("_prep") for b in batch]
                            _submit_text_batch(batch, preps, ai_ex)
                        ctrl = _job_control(job_id)
                        if ctrl in ("pause", "cancel"):
                            stop_reason = ctrl
                            break
                        _drain_done(block=False)
                        continue

                    # Per-row: image-only/vision (needs image) or other non-batchable AI case.
                    # Drain completed text batches first to keep DB/state updates single-threaded.
                    _drain_done(block=False)
                    ctrl = _job_control(job_id)
                    if ctrl in ("pause", "cancel"):
                        stop_reason = ctrl
                        break
                    ri = int(prep.get("row_index") or 0)
                    if has_llm() or (prep.get("local_image") and has_vision_llm()):
                        row = next((r for r in items if int(r.get("row_index") or 0) == ri), {"row_index": ri, "sku": prep.get("sku"), "source_url": prep.get("source_url"), "image_url": prep.get("image_url"), "source_name": prep.get("source_name"), "source_price": prep.get("source_price")})
                        ai_out = _ai_extract_or_translate(row, prep.get("scraped") or {}, prep.get("local_image"), include_image=bool(prep.get("include_image")))
                        with state_lock:
                            state["ai_requests"] += 1
                            state["ai_rows"] += 1
                    else:
                        ai_out = {"ai": "skipped"}
                    _finalize_and_persist(prep, ai_out)
                if stop_reason:
                    break

            if not stop_reason:
                # flush remaining text batch
                if text_batch:
                    batch = list(text_batch)
                    text_batch = []
                    preps = [b.pop("_prep") for b in batch]
                    _submit_text_batch(batch, preps, ai_ex)
                    ctrl = _job_control(job_id)
                    if ctrl in ("pause", "cancel"):
                        stop_reason = ctrl
                while inflight and not stop_reason:
                    ctrl = _job_control(job_id)
                    if ctrl in ("pause", "cancel"):
                        stop_reason = ctrl
                        break
                    _drain_done(block=True)
        finally:
            if stop_reason:
                for f in list(pending_futs):
                    f.cancel()
                for f in list(inflight):
                    f.cancel()
                ex.shutdown(wait=False, cancel_futures=True)
                ai_ex.shutdown(wait=False, cancel_futures=True)
            else:
                ex.shutdown(wait=True)
                ai_ex.shutdown(wait=True)

        # Copy results to duplicate rows (no extra scrape/AI).
        for row in items:
            ctrl = _job_control(job_id)
            if ctrl in ("pause", "cancel"):
                stop_reason = ctrl
                break
            ri = int(row.get("row_index") or 0)
            primary = dup_of.get(ri)
            if primary is None or ri in existing_by_ri:
                continue
            base = finalized_by_ri.get(primary)
            if not base:
                if stop_reason:
                    continue
                fake_prep = {"row_index": ri, "sku": row.get("sku"), "source_url": row.get("source_url"), "image_url": row.get("image_url")}
                err_res = {"row_index": ri, "sku": row.get("sku"), "source_url": row.get("source_url"), "error": "dedup_primary_missing"}
                _save_row_progress(conn, job_id, fake_prep, err_res, "error", "dedup_primary_missing", state, total, progress_cb, use_ai=use_ai)
                continue
            base_res, base_status, base_err = base
            copied = dict(base_res)
            copied["row_index"] = ri
            copied["sku"] = row.get("sku") or copied.get("sku")
            copied["source_url"] = row.get("source_url") or copied.get("source_url")
            copied["image_url"] = row.get("image_url") or copied.get("image_url")
            copied["dedup_of_row_index"] = primary
            copied["usage"] = None
            notes = str(copied.get("notes") or "")
            copied["notes"] = (notes + " | " if notes else "") + f"dedup:copied_from_row:{primary}"
            fake_prep = {"row_index": ri, "sku": copied.get("sku"), "source_url": copied.get("source_url"), "image_url": copied.get("image_url")}
            _save_row_progress(conn, job_id, fake_prep, copied, base_status, base_err, state, total, progress_cb, use_ai=use_ai)
        conn.close()
        work_conn = None

        ctrl = _job_control(job_id)
        if ctrl in ("pause", "cancel") and not stop_reason:
            stop_reason = ctrl
        _clear_control(job_id)
        if stop_reason == "pause":
            status = "paused"
            phase = "paused"
        elif stop_reason == "cancel":
            status = "cancelled"
            phase = "cancelled"
        else:
            status = "done"
            phase = "completed"
        failure_counts = sync_link_job_failures(job_id)
        outputs = _write_outputs(job_id)
        durations = state["durations"]
        conn = get_conn()
        pt = int(state.get("prompt_tokens") or 0)
        ct = int(state.get("completion_tokens") or 0)
        tt = int(state.get("total_tokens") or 0)
        cost = _estimated_cost_usd(pt, ct)
        pr, cr = _cost_rates()
        summary = {
            "total_rows": total,
            "processed": state["processed"],
            "ok": state["ok"],
            "errors": state["errors"],
            "phase": phase,
            "paused_from": "run" if status == "paused" else None,
            "finished_at": utc_now() if status != "paused" else None,
            "paused_at": utc_now() if status == "paused" else None,
            "cancelled_at": utc_now() if status == "cancelled" else None,
            "output_xlsx": outputs["xlsx"],
            "output_log": outputs["log"],
            "use_ai": use_ai,
            "limit": limit,
            "concurrency": workers,
            "ai_batch_size": batch_size,
            "ai_requests": int(state.get("ai_requests") or 0),
            "ai_rows": int(state.get("ai_rows") or 0),
            "deduped": int(state.get("deduped") or 0),
            "unique_rows": max(0, total - int(state.get("deduped") or 0)),
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "total_tokens": tt,
            "estimated_cost_usd": cost,
            "cost_rates": {"prompt_per_1m_usd": pr, "completion_per_1m_usd": cr},
            "avg_ms": int(sum(durations) / len(durations)) if durations else None,
            "total_ms": int(sum(durations)),
            **_failure_summary_fields(failure_counts),
        }
        link_job_update(conn, job_id, status=status, summary=summary)
        conn.commit()
        conn.close()
        if progress_cb:
            try:
                cb_pct = 100 if status == "done" else int(state["processed"] * 100 / max(1, total))
                progress_cb(cb_pct, "Done" if status == "done" else status)
            except Exception:
                pass
        return {
            "job_id": job_id,
            "status": status,
            "processed": state["processed"],
            "ok": state["ok"],
            "errors": state["errors"],
            "ai_requests": int(state.get("ai_requests") or 0),
            "ai_rows": int(state.get("ai_rows") or 0),
            "ai_batch_size": batch_size,
            "deduped": int(state.get("deduped") or 0),
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "total_tokens": tt,
            "estimated_cost_usd": cost,
            **_failure_summary_fields(failure_counts),
            **outputs,
        }
    except Exception as e:
        # Never leave a job stuck in "running" forever.
        _clear_control(job_id)
        # Release any in-flight write transaction/connection first; otherwise a
        # failed commit can keep the SQLite write lock and block the whole app
        # (including login, listing and deleting jobs) until the server dies.
        for _conn in (work_conn, locals().get("conn")):
            if _conn is None:
                continue
            try:
                _conn.rollback()
            except Exception:
                pass
            try:
                _conn.close()
            except Exception:
                pass
        work_conn = None
        job_exists = True
        conn = get_conn()
        try:
            if not q1(conn, "SELECT id FROM link_jobs WHERE id=?", (int(job_id),)):
                job_exists = False
            else:
                link_job_update(
                    conn,
                    job_id,
                    status="error",
                    summary={
                        "processed": state.get("processed", 0),
                        "ok": state.get("ok", 0),
                        "errors": state.get("errors", 0),
                        "error": str(e),
                        "finished_at": utc_now(),
                        "worker_pid": None,
                    },
                )
                conn.commit()
        finally:
            conn.close()
        if not job_exists:
            # Job was deleted while this worker was still running: remove any
            # artifacts it recreated and stop quietly.
            try:
                _remove_job_artifacts(job)
            except Exception:
                pass
            return {"job_id": job_id, "status": "deleted"}
        raise
