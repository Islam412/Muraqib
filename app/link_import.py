from __future__ import annotations

import csv
import json
import re
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from openpyxl import Workbook, load_workbook

from .db import cache_get, cache_set, get_conn, init_db, link_job_create, link_job_update, link_row_upsert, q, q1, utc_now
from .providers import has_llm, has_vision_llm, llm_generate
from .utils import normalize_sku, parse_price, sha256_bytes

ROOT = Path(__file__).resolve().parent.parent
LINK_JOBS_DIR = ROOT / "data" / "link_jobs"

IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
}


def _safe_name(value: str) -> str:
    v = re.sub(r"[^A-Za-z0-9._-]+", "_", (value or "").strip()).strip("._")
    return v[:120] or "item"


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

    def find(*keys: str) -> int | None:
        for i, h in enumerate(norm):
            if any(k in h for k in keys):
                return i
        return None

    sku = find("sku", "\u0643\u0648\u062f", "\u0631\u0645\u0632", "code")
    name = find("\u0627\u0633\u0645 \u0627\u0644\u0645\u0646\u062a\u062c", "product name", "name", "\u0627\u0633\u0645")
    price = find("\u0627\u0644\u0633\u0639\u0631", "price")
    url = find("\u0631\u0627\u0628\u0637 \u0627\u0644\u0645\u0646\u062a\u062c", "product url", "product link", "url", "link", "\u0631\u0627\u0628\u0637")
    image = find("\u0627\u0644\u0635\u0648\u0631\u0629", "image", "img", "photo", "main image")
    used: set[int] = set()
    for key, idx in [("sku", sku), ("name", name), ("price", price), ("url", url), ("image", image)]:
        if idx is None or idx in used:
            continue
        out[key] = idx
        used.add(idx)
    return out


def read_link_rows(excel_path: Path) -> dict[str, Any]:
    wb = load_workbook(excel_path, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return {"headers": [], "columns": {}, "items": [], "sheet_name": ws.title}
    header_idx = 0
    for i, row in enumerate(rows[:30]):
        non_empty = sum(1 for v in row if v not in (None, ""))
        if non_empty >= 2:
            header_idx = i
            break
    headers = list(rows[header_idx] or [])
    columns = _detect_columns(headers)
    items: list[dict[str, Any]] = []
    for row_pos, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        if not row or all(v in (None, "") for v in row):
            continue

        def get(col: str) -> Any:
            idx = columns.get(col)
            if idx is None or idx >= len(row):
                return None
            return row[idx]

        source_url = str(get("url") or "").strip() or None
        image_url = str(get("image") or "").strip() or None
        if not source_url:
            for v in row:
                s = str(v or "").strip()
                if s.startswith("http") and _url_kind(s) != "image_url":
                    source_url = s
                    break
        if not image_url:
            for v in row:
                s = str(v or "").strip()
                if s.startswith("http") and _url_kind(s) == "image_url":
                    image_url = s
                    break
        sku = normalize_sku(get("sku")) or normalize_sku(_product_id_from_url(source_url or "")) or f"ROW_{row_pos}"
        name = str(get("name") or "").strip() or None
        price = parse_price(get("price"))
        if not source_url and not image_url and not name:
            continue
        items.append(
            {
                "row_index": row_pos,
                "sku": sku,
                "source_url": source_url,
                "image_url": image_url,
                "source_name": name,
                "source_price": price,
            }
        )
    return {
        "headers": ["" if h is None else str(h) for h in headers],
        "columns": columns,
        "items": items,
        "sheet_name": ws.title,
    }


def _fetch(url: str, timeout: float = 20.0) -> httpx.Response:
    t = httpx.Timeout(timeout, connect=min(10.0, timeout))
    with httpx.Client(follow_redirects=True, timeout=t, headers=HEADERS) as client:
        resp = client.get(url)
        resp.raise_for_status()
        return resp


def _extract_jsonld(html: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S | re.I):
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


def _meta_content(html: str, prop: str) -> str | None:
    patterns = [
        rf'<meta[^>]+property=["\']{re.escape(prop)}["\'][^>]+content=["\'](.*?)["\']',
        rf'<meta[^>]+content=["\'](.*?)["\'][^>]+property=["\']{re.escape(prop)}["\']',
        rf'<meta[^>]+name=["\']{re.escape(prop)}["\'][^>]+content=["\'](.*?)["\']',
        rf'<meta[^>]+content=["\'](.*?)["\'][^>]+name=["\']{re.escape(prop)}["\']',
    ]
    for pat in patterns:
        m = re.search(pat, html, re.I | re.S)
        if m:
            return unescape(m.group(1)).strip() or None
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
        offers = b.get("offers") or {}
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        price = parse_price(offers.get("price") or offers.get("lowPrice") or offers.get("highPrice"))
        currency = offers.get("priceCurrency")
        brand = b.get("brand")
        if isinstance(brand, dict):
            brand = brand.get("name")
        return {
            "name": _clean_text(b.get("name")),
            "description": _clean_text(b.get("description")),
            "images": [str(x).strip() for x in images if str(x).strip().startswith("http")][:5],
            "price": price,
            "currency": currency,
            "brand": _clean_text(brand),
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
                price = parse_price(cur.get("sale_price") or cur.get("salePrice") or cur.get("price") or cur.get("list_price") or cur.get("min_price"))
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
                        "brand": _clean_text(brand),
                    }
            for v in cur.values():
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            for v in cur:
                if isinstance(v, (dict, list)):
                    stack.append(v)
    return {}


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
    conn.close()
    if cached:
        cached["cache"] = "hit"
        return cached
    try:
        resp = _fetch(url)
    except Exception as e:
        result["error"] = f"fetch_failed:{type(e).__name__}"
        return result
    html = resp.text or ""
    blocks = _extract_jsonld(html)
    product = _jsonld_product(blocks)
    nd = _next_data_product(html)
    name = product.get("name") or nd.get("name") or _meta_content(html, "og:title") or _meta_content(html, "twitter:title")
    desc = product.get("description") or nd.get("description") or _meta_content(html, "og:description") or _meta_content(html, "description")
    images = (product.get("images") or []) + (nd.get("images") or [])
    og_img = _meta_content(html, "og:image")
    if og_img and og_img.startswith("http"):
        images = [og_img] + [i for i in images if i != og_img]
    seen: set[str] = set()
    uniq: list[str] = []
    for img in images:
        if not isinstance(img, str) or not img.startswith("http"):
            continue
        if img in seen:
            continue
        seen.add(img)
        uniq.append(img)
    price = product.get("price") or nd.get("price") or parse_price(_meta_content(html, "product:price:amount"))
    currency = product.get("currency") or _meta_content(html, "product:price:currency")
    brand = product.get("brand") or nd.get("brand")
    result.update(
        {
            "scraped_name": _clean_text(name),
            "scraped_description": _clean_text(desc),
            "scraped_images": uniq[:5],
            "scraped_price": price,
            "currency": currency,
            "brand": _clean_text(brand),
            "extraction_source": "jsonld/next/meta",
        }
    )
    conn = get_conn()
    cache_set(conn, cache_key, "scrape", result)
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


def download_images(urls: list[str], dest_dir: Path, sku: str, max_images: int = 5) -> list[dict[str, Any]]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for url in urls:
        if not isinstance(url, str) or not url.startswith("http"):
            continue
        if url in seen:
            continue
        seen.add(url)
        if len(out) >= max_images:
            break
        ok = False
        for attempt in range(2):
            try:
                resp = _fetch(url, timeout=12.0)
                content = resp.content or b""
                if len(content) < 200:
                    break
                ext = _guess_ext(resp.headers.get("content-type"), url)
                idx = len(out)
                name = f"{_safe_name(sku)}{'' if idx == 0 else '_' + str(idx)}{ext}"
                path = dest_dir / name
                n = 1
                while path.exists():
                    path = dest_dir / f"{_safe_name(sku)}{'' if idx == 0 else '_' + str(idx)}_{n}{ext}"
                    n += 1
                path.write_bytes(content)
                out.append({"url": url, "path": str(path), "name": path.name})
                ok = True
                break
            except Exception:
                if attempt == 0:
                    continue
                break
        if not ok:
            continue
    return out


def _ai_extract_or_translate(row: dict[str, Any], scraped: dict[str, Any], image_path: str | None) -> dict[str, Any]:
    source_name = (row.get("source_name") or scraped.get("scraped_name") or "").strip()
    source_desc = (scraped.get("scraped_description") or "").strip()
    price = row.get("source_price") if row.get("source_price") is not None else scraped.get("scraped_price")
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
            "desc_ar and desc_en should be clean catalog descriptions (2-4 short sentences max).",
            "name_ar/name_en should be clear product names.",
        ],
        "output_schema": {
            "name_ar": "string|null",
            "name_en": "string|null",
            "desc_ar": "string|null",
            "desc_en": "string|null",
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
    res = llm_generate(system, payload, image_path=image_path if (image_path and has_vision_llm()) else None, purpose="text")
    if not isinstance(res, dict):
        return {"ai": "error"}
    out = {
        "name_ar": _clean_text(res.get("name_ar")),
        "name_en": _clean_text(res.get("name_en")),
        "desc_ar": _clean_text(res.get("desc_ar")),
        "desc_en": _clean_text(res.get("desc_en")),
        "brand_guess": _clean_text(res.get("brand_guess")),
        "color_guess": _clean_text(res.get("color_guess")),
        "confidence": res.get("confidence"),
        "notes": _clean_text(res.get("notes")),
        "ai": res.get("ai"),
        "provider": res.get("provider"),
        "errors": res.get("errors"),
    }
    try:
        if out["confidence"] is not None:
            out["confidence"] = max(0.0, min(1.0, float(out["confidence"])))
    except Exception:
        out["confidence"] = None
    return out


def _job_dir(job_id: int) -> Path:
    d = LINK_JOBS_DIR / str(job_id)
    d.mkdir(parents=True, exist_ok=True)
    (d / "images").mkdir(parents=True, exist_ok=True)
    return d


def create_link_job(excel_path: Path) -> dict[str, Any]:
    init_db()
    parsed = read_link_rows(excel_path)
    items = parsed["items"]
    conn = get_conn()
    job_id = link_job_create(
        conn,
        excel_path.name,
        str(excel_path),
        {
            "sheet_name": parsed.get("sheet_name"),
            "columns": parsed.get("columns"),
            "headers": parsed.get("headers"),
            "total_rows": len(items),
        },
    )
    conn.commit()
    conn.close()
    return {"job_id": job_id, "total_rows": len(items), "columns": parsed.get("columns"), "headers": parsed.get("headers"), "sheet_name": parsed.get("sheet_name")}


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


def _write_outputs(job_id: int) -> dict[str, str]:
    job = get_link_job(job_id)
    if not job:
        raise ValueError("job not found")
    d = _job_dir(job_id)
    xlsx_path = d / f"link_import_{job_id}.xlsx"
    log_path = d / f"link_import_{job_id}_log.csv"

    wb = Workbook()
    ws = wb.active
    ws.title = "Results"
    headers = [
        "row_index", "sku", "source_url", "url_type", "domain", "product_id", "source_name", "source_price",
        "scraped_name", "scraped_description", "name_ar", "name_en", "desc_ar", "desc_en", "price", "currency", "brand",
        "image_urls", "downloaded_images", "extraction_source", "ai_provider", "confidence", "status", "error_reason",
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
            res.get("price"), res.get("currency"), res.get("brand"),
            img_urls, img_paths, res.get("extraction_source"), res.get("ai_provider"), res.get("confidence"),
            r.get("status"), r.get("error"),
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
        w = csv.DictWriter(f, fieldnames=["row_index", "sku", "source_url", "status", "error", "extraction_source", "confidence"])
        w.writeheader()
        for r in job.get("rows", []):
            res = r.get("result") or {}
            w.writerow({
                "row_index": r.get("row_index"), "sku": r.get("sku"), "source_url": r.get("source_url"),
                "status": r.get("status"), "error": r.get("error"), "extraction_source": res.get("extraction_source"),
                "confidence": res.get("confidence"),
            })
    return {"xlsx": str(xlsx_path), "log": str(log_path)}



def run_link_job(job_id: int, limit: int | None = None, use_ai: bool = True, progress_cb=None) -> dict[str, Any]:
    init_db()
    job = get_link_job(job_id)
    if not job:
        raise ValueError("job not found")
    source_path = Path(job.get("input_path") or "")
    if not source_path.exists():
        raise ValueError("source excel not found")
    parsed = read_link_rows(source_path)
    items = parsed.get("items", [])
    if limit is not None:
        items = items[: max(0, int(limit))]
    total = len(items)
    conn = get_conn()
    link_job_update(conn, job_id, status="running", summary={"total_rows": total, "started_at": utc_now(), "processed": 0})
    conn.commit()
    conn.close()

    processed = ok_count = err_count = 0
    for idx, row in enumerate(items, start=1):
        if progress_cb:
            try:
                progress_cb(int((idx - 1) * 100 / max(1, total)), f"Processing {idx}/{total}")
            except Exception:
                pass
        try:
            sku = str(row.get("sku") or f"ROW_{row.get('row_index')}")
            source_url = row.get("source_url")
            image_url = row.get("image_url")

            # Fast path: when AI is off and we already have source row data + image URL, skip product-page scraping.
            if (not use_ai) and image_url and (row.get("source_name") or row.get("source_price") is not None):
                scraped = {
                    "url_type": _url_kind(source_url or image_url or ""),
                    "domain": _domain(source_url or image_url or ""),
                    "product_id": _product_id_from_url(source_url or ""),
                    "scraped_images": [image_url],
                    "extraction_source": "source_row",
                }
            else:
                scrape_target = source_url or image_url
                scraped = scrape_product_page(scrape_target) if scrape_target else {"url_type": "empty", "error": "missing_url"}

            scraped_images = list(scraped.get("scraped_images") or [])
            if image_url and image_url.startswith("http") and image_url not in scraped_images:
                scraped_images.insert(0, image_url)
            scraped_images = scraped_images[:5]

            img_dir = _job_dir(job_id) / "images" / _safe_name(sku)
            downloaded = download_images(scraped_images, img_dir, sku, max_images=5)
            local_image = downloaded[0]["path"] if downloaded else None

            ai_out: dict[str, Any] = {}
            source_name = row.get("source_name") or scraped.get("scraped_name")
            source_desc = scraped.get("scraped_description")
            needs_ai = (not source_name) or (not source_desc) or bool(use_ai)
            is_image_case = _url_kind(source_url or "") == "image_url" or _url_kind(image_url or "") == "image_url"
            if use_ai and (needs_ai or is_image_case):
                if has_llm() or (local_image and has_vision_llm()):
                    ai_out = _ai_extract_or_translate(row, scraped, local_image)
                else:
                    ai_out = {"ai": "skipped"}

            name_ar = ai_out.get("name_ar") or _clean_text(source_name)
            name_en = ai_out.get("name_en")
            desc_ar = ai_out.get("desc_ar") or (_clean_text(source_desc) if _looks_arabic(source_desc) else None)
            desc_en = ai_out.get("desc_en") or (_clean_text(source_desc) if source_desc and not _looks_arabic(source_desc) else None)
            if not desc_ar and not desc_en:
                desc_ar = _clean_text(source_desc) if _looks_arabic(source_desc) else None
                desc_en = _clean_text(source_desc) if (source_desc and not _looks_arabic(source_desc)) else None

            notes = ai_out.get("notes")
            scrape_warning = None
            if scraped.get("error") and (downloaded or name_ar or name_en):
                scrape_warning = f"scrape_warning:{scraped.get('error')}"
                notes = (str(notes) + " | " if notes else "") + scrape_warning

            price = row.get("source_price") if row.get("source_price") is not None else scraped.get("scraped_price")
            currency = scraped.get("currency") or ("EGP" if price is not None else None)
            brand = scraped.get("brand") or ai_out.get("brand_guess")

            status = "ok"
            error = None
            if scraped.get("error") and not downloaded and not name_ar and not name_en:
                status = "error"
                error = scraped.get("error")
                err_count += 1
            else:
                if scraped.get("error") and not (name_ar or name_en):
                    status = "partial_error"
                    error = scraped.get("error")
                    err_count += 1
                else:
                    ok_count += 1
                    # keep scrape warning in notes only when row has usable data

            result = {
                "row_index": row.get("row_index"),
                "sku": sku,
                "source_url": source_url,
                "image_url": image_url,
                "url_type": scraped.get("url_type") or _url_kind(source_url or image_url or ""),
                "domain": scraped.get("domain") or _domain(source_url or image_url or ""),
                "product_id": scraped.get("product_id") or _product_id_from_url(source_url or ""),
                "source_name": row.get("source_name"),
                "source_price": row.get("source_price"),
                "scraped_name": scraped.get("scraped_name"),
                "scraped_description": scraped.get("scraped_description"),
                "scraped_images": scraped_images,
                "name_ar": name_ar,
                "name_en": name_en,
                "desc_ar": desc_ar,
                "desc_en": desc_en,
                "price": price,
                "currency": currency,
                "brand": brand,
                "downloaded_images": downloaded,
                "extraction_source": ("ai+" if ai_out.get("ai") == "ok" else "") + (scraped.get("extraction_source") or ("image" if image_url else "source")),
                "ai_provider": ai_out.get("provider"),
                "ai": ai_out.get("ai"),
                "confidence": ai_out.get("confidence"),
                "notes": notes,
            }
            conn = get_conn()
            link_row_upsert(conn, job_id, int(row.get("row_index")), sku, source_url, image_url, result, status, error)
            link_job_update(conn, job_id, status="running", summary={"total_rows": total, "processed": idx, "ok": ok_count, "errors": err_count})
            conn.commit()
            conn.close()
            processed += 1
        except Exception as e:
            processed += 1
            err_count += 1
            conn = get_conn()
            link_row_upsert(conn, job_id, int(row.get("row_index") or idx), str(row.get("sku") or ""), row.get("source_url"), row.get("image_url"), {"error": str(e)}, "error", str(e))
            link_job_update(conn, job_id, status="running", summary={"total_rows": total, "processed": idx, "ok": ok_count, "errors": err_count})
            conn.commit()
            conn.close()

    outputs = _write_outputs(job_id)
    conn = get_conn()
    link_job_update(conn, job_id, status="done", summary={
        "total_rows": total,
        "processed": processed,
        "ok": ok_count,
        "errors": err_count,
        "finished_at": utc_now(),
        "output_xlsx": outputs["xlsx"],
        "output_log": outputs["log"],
        "use_ai": use_ai,
        "limit": limit,
    })
    conn.commit()
    conn.close()
    if progress_cb:
        try:
            progress_cb(100, "Done")
        except Exception:
            pass
    return {"job_id": job_id, "status": "done", "processed": processed, "ok": ok_count, "errors": err_count, **outputs}
