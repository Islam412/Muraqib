from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .db import (
    add_finding,
    cache_get,
    cache_set,
    get_conn,
    q,
    q1,
    utc_now,
)
from .detectors import (
    detect_colors,
    duplicate_images,
    image_reference,
    layer1_within_row,
    layer2_cross_row,
    layer3_images_local,
    orphans,
)
from .findings import (
    FIELD_LABELS, STATUS_AR, STATUS_EN, TAXONOMY, normalize_finding, product_status, validate_type,
)
from .ingest import index_images, images_for_product, read_excel
from .providers import (
    ProviderError,
    has_llm,
    has_search,
    has_vision_llm,
    llm_health,
    llm_json,
    search_market,
)
from .utils import normalize_sku

ROOT = Path(__file__).resolve().parent.parent
UPLOADS = ROOT / "data" / "uploads"
EXPORTS = ROOT / "data" / "exports"
_AI_TYPE_MAP = {
    "IMG_WRONG_PRODUCT": "PRODUCT_TYPE_MISMATCH",
    "IMG_BLURRY": "BLUR",
    "IMG_BAD_ASPECT": "ASPECT_OUTLIER",
    "IMG_TEXT_OVERLAY": "GARBLED_TEXT",
    "NAME_MISMATCH_AR_EN": "NAME_EN_AR_MISMATCH",
    "NAME_TYPO": "OTHER",
    "DESC_WEAK": "OTHER",
    "DESC_MISSING": "OTHER",
    "PRICE_HIGH": "PRICE_ABOVE_MARKET",
    "PRICE_LOW": "PRICE_BELOW_MARKET",
}


# ---------------------------------------------------------------------------
# Ingest / rows
# ---------------------------------------------------------------------------

def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


def _load_json(text: Any, default: Any) -> Any:
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text or "")
    except Exception:
        return default


def hydrate_product(p: dict[str, Any]) -> dict[str, Any]:
    p = dict(p)
    p["extra"] = _load_json(p.get("extra_json"), {})
    p["meta"] = _load_json(p.get("meta_json"), {})
    p["image_paths"] = _load_json(p.get("image_paths_json"), [])
    if not isinstance(p["image_paths"], list):
        p["image_paths"] = []
    if not p["image_paths"] and p.get("image_path"):
        p["image_paths"] = [{"path": p["image_path"], "hash": p.get("image_hash"), "name": Path(p["image_path"]).name}]
    p["image_path"] = p["image_paths"][0]["path"] if p["image_paths"] else None
    p["formulas"] = p["meta"].get("formulas") or {}
    return p


def create_batch(excel_path: Path, image_paths: list[Path], mapping_override: dict[str, Any] | None = None) -> int:
    ingest = read_excel(excel_path, mapping_override=mapping_override)
    image_index = index_images(image_paths)
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO batches(created_at, excel_name, excel_hash, excel_path, status, summary_json) VALUES(?,?,?,?,?,?)",
        (
            utc_now(),
            excel_path.name,
            ingest["excel_hash"],
            str(excel_path),
            "ingested",
            json.dumps(
                {
                    "mapping": ingest["mapping"],
                    "mapping_confidence": ingest.get("mapping_confidence", {}),
                    "header_row": ingest.get("header_row"),
                    "headers": ingest.get("headers", []),
                    "sheet_name": ingest.get("sheet_name"),
                    "total_rows_read": ingest.get("total_rows_read"),
                    "image_paths": [str(p) for p in image_paths],
                },
                ensure_ascii=False,
            ),
        ),
    )
    batch_id = int(cur.lastrowid)
    _insert_products(conn, batch_id, ingest, image_index)
    conn.commit()
    conn.close()
    return batch_id


def _insert_products(conn, batch_id: int, ingest: dict[str, Any], image_index: dict[str, Any]) -> None:
    cur = conn.cursor()
    for prod in ingest["products"]:
        sku = normalize_sku(prod.get("sku"))
        images = images_for_product(prod, image_index)
        primary = images[0] if images else None
        meta = {
            "source_row": prod.get("row_index"),
            "source_sheet": prod.get("sheet_name"),
            "formulas": prod.get("formulas") or {},
            "image_match": "sku" if primary and sku in image_index.get("by_sku", {}) else ("name" if primary else None),
        }
        cur.execute(
            """INSERT INTO products(batch_id,row_index,sheet_name,sku,name_en,name_ar,desc_en,desc_ar,price,sale_price,has_sale,currency,row_hash,image_path,image_hash,extra_json,image_paths_json,meta_json)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                batch_id,
                prod.get("row_index"),
                prod.get("sheet_name"),
                sku,
                prod.get("name_en"),
                prod.get("name_ar"),
                prod.get("desc_en"),
                prod.get("desc_ar"),
                prod.get("price"),
                prod.get("sale_price"),
                1 if prod.get("has_sale") is True else (0 if prod.get("has_sale") is False else None),
                "EGP",
                prod.get("row_hash"),
                primary["path"] if primary else None,
                primary["hash"] if primary else None,
                json.dumps(prod.get("extra") or {}, ensure_ascii=False, default=str),
                json.dumps(images, ensure_ascii=False, default=str),
                json.dumps(meta, ensure_ascii=False, default=str),
            ),
        )
        if not images:
            add_finding(
                conn, batch_id, int(cur.lastrowid), sku, "image", "IMG_MISSING", "high",
                "No image found for this product",
                evidence=f"sku={sku}" if sku else "no SKU and no image",
                confidence=1.0, source="rule",
                suggested_fix="Upload an image named with the SKU",
            )

    for of in orphans(image_index, ingest["products"]):
        add_finding(
            conn, batch_id, None, of["sku"], of["field"], of["type"], of["severity"],
            of["description"], evidence=of.get("evidence"), confidence=of.get("confidence"),
            source=of.get("source", "rule"), suggested_fix=of.get("suggested_fix"), meta=of.get("meta"),
        )


def reingest_batch(batch_id: int, mapping_override: dict[str, Any]) -> dict[str, Any]:
    conn = get_conn()
    batch = q1(conn, "SELECT * FROM batches WHERE id=?", (batch_id,))
    if not batch:
        conn.close()
        raise ValueError("batch not found")
    source = Path(batch.get("excel_path") or "")
    if not source.exists():
        conn.close()
        raise ValueError("source workbook not found")
    summary = _load_json(batch.get("summary_json"), {})
    image_paths = [Path(p) for p in (summary.get("image_paths") or []) if Path(p).exists()]
    ingest = read_excel(source, mapping_override=mapping_override)
    image_index = index_images(image_paths)

    conn.execute("DELETE FROM findings WHERE batch_id=?", (batch_id,))
    conn.execute("DELETE FROM products WHERE batch_id=?", (batch_id,))
    _insert_products(conn, batch_id, ingest, image_index)
    summary.update(
        {
            "mapping": ingest["mapping"],
            "mapping_confidence": ingest.get("mapping_confidence", {}),
            "header_row": ingest.get("header_row"),
            "headers": ingest.get("headers", []),
            "sheet_name": ingest.get("sheet_name"),
            "total_rows_read": ingest.get("total_rows_read"),
            "image_paths": [str(p) for p in image_paths],
        }
    )
    conn.execute("UPDATE batches SET status='ingested', summary_json=? WHERE id=?", (json.dumps(summary, ensure_ascii=False, default=str), batch_id))
    conn.commit()
    conn.close()
    return {
        "batch_id": batch_id,
        "mapping": ingest["mapping"],
        "mapping_confidence": ingest.get("mapping_confidence", {}),
        "products": len(ingest["products"]),
        "name_ar_populated": sum(1 for p in ingest["products"] if p.get("name_ar")),
        "with_images": sum(1 for p in ingest["products"] if images_for_product(p, image_index)),
        "missing_images": sum(1 for p in ingest["products"] if not images_for_product(p, image_index)),
    }


def get_mapping(batch_id: int, sample_limit: int = 8) -> dict[str, Any] | None:
    conn = get_conn()
    batch = q1(conn, "SELECT * FROM batches WHERE id=?", (batch_id,))
    if not batch:
        conn.close()
        return None
    summary = _load_json(batch.get("summary_json"), {})
    products = q(conn, "SELECT * FROM products WHERE batch_id=? ORDER BY id LIMIT ?", (batch_id, sample_limit))
    total = q1(conn, "SELECT COUNT(*) c FROM products WHERE batch_id=?", (batch_id,))
    conn.close()
    headers = summary.get("headers") or []
    return {
        "batch_id": batch_id,
        "mapping": summary.get("mapping") or {},
        "mapping_confidence": summary.get("mapping_confidence") or {},
        "headers": headers,
        "header_row": summary.get("header_row"),
        "sheet_name": summary.get("sheet_name"),
        "total_products": (total or {}).get("c", 0),
        "sample": [
            {
                "row": p.get("row_index"), "sku": p.get("sku"), "name_en": p.get("name_en"),
                "name_ar": p.get("name_ar"), "desc_en": p.get("desc_en"), "desc_ar": p.get("desc_ar"),
                "price": p.get("price"), "sale_price": p.get("sale_price"), "has_sale": p.get("has_sale"),
            }
            for p in products
        ],
    }



# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

def _persist(conn, batch_id: int, f: dict[str, Any], source: str | None = None) -> bool:
    ftype = validate_type(str(f.get("type") or "OTHER"))
    desc = str(f.get("description") or f.get("comment") or "").strip()
    evidence = str(f.get("evidence") or "").strip() or None
    if not desc and not evidence:
        return False
    severity = str(f.get("severity") or "medium").lower()
    if severity not in ("high", "medium", "low", "info"):
        severity = "medium"
    add_finding(
        conn,
        batch_id,
        f.get("product_id"),
        f.get("sku"),
        f.get("field"),
        ftype,
        severity,
        desc,
        evidence=evidence,
        confidence=f.get("confidence"),
        source=source or f.get("source") or "rule",
        suggested_fix=f.get("suggested_fix"),
        meta=f.get("meta"),
    )
    return True


def _normalize_ai_issue(raw: dict[str, Any], field_hint: str | None = None) -> dict[str, Any] | None:
    raw = dict(raw)
    raw["type"] = _AI_TYPE_MAP.get(str(raw.get("type") or "").upper(), raw.get("type"))
    norm = normalize_finding(raw)
    if not norm:
        return None
    if not norm.get("evidence"):
        return None
    if norm.get("confidence") is None:
        norm["confidence"] = 0.55
    if norm["confidence"] < 0.5:
        return None
    if not norm.get("field"):
        norm["field"] = field_hint
    return norm


def _build_feedback(reviewed: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate reviewer accept/reject decisions by (type, field). Never SKU-specific."""
    counts: dict[str, dict[str, int]] = {}
    rejected: list[dict[str, Any]] = []
    accepted: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for row in reviewed:
        ftype = str(row.get("type") or "OTHER")
        field = str(row.get("field") or "")
        key = f"{ftype}|{field}"
        bucket = counts.setdefault(key, {"accepted": 0, "rejected": 0})
        if row.get("status") == "rejected":
            bucket["rejected"] += 1
            target = rejected
        else:
            bucket["accepted"] += 1
            target = accepted
        desc = str(row.get("description") or "").strip()
        sig = (ftype, field, desc)
        if desc and sig not in seen and len(target) < 12:
            seen.add(sig)
            target.append({"type": ftype, "field": field, "description": desc})
    return {"counts": counts, "rejected": rejected, "accepted": accepted}


def _feedback_token(feedback: dict[str, Any]) -> str:
    blob = json.dumps({"c": feedback.get("counts") or {}, "r": feedback.get("rejected") or []},
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:10]


def _apply_feedback(f: dict[str, Any], feedback: dict[str, Any]) -> dict[str, Any]:
    """Lower confidence for finding patterns the reviewer repeatedly rejected."""
    counts = feedback.get("counts") or {}
    ftype = validate_type(str(f.get("type") or "OTHER"))
    key = f"{ftype}|{f.get('field') or ''}"
    row = counts.get(key)
    if not row or not row.get("rejected"):
        return f
    rej = int(row.get("rejected") or 0)
    acc = int(row.get("accepted") or 0)
    if rej < max(1, acc):
        return f
    factor = 0.6 if rej >= 2 else 0.75
    conf = f.get("confidence")
    if conf is not None:
        f["confidence"] = round(float(conf) * factor, 3)
    f.setdefault("meta", {})["feedback_penalty"] = factor
    return f


# ---------------------------------------------------------------------------
# AI: vision (two passes), auditor, description improvements
# ---------------------------------------------------------------------------

_VISION_BLIND_SYSTEM = (
    "You are a product-image analyst for an e-commerce catalog. "
    "Look at the image and return STRICT JSON: "
    '{"product_type":"","colors":[],"brand_text":"","item_count":0,"view":"","garbled_text":false,"description":""}. '
    "Describe only what is visibly verifiable. Do not infer size, fit, material or price. "
    "If printed text is garbled/unreadable, set garbled_text true and quote what is visible."
)

_VISION_COMPARE_SYSTEM = (
    "You are a meticulous catalog QA reviewer. You will receive image FACTS and the product row. "
    "Compare the image with the product name/description and return STRICT JSON: "
    '{"match":"correct|wrong|uncertain","confidence":0.0,"evidence":"","issues":[]}. '
    "Each issue: {type,severity,field,description,evidence,confidence,suggested_fix}. "
    "Allowed types: PRODUCT_TYPE_MISMATCH, COLOR_MISMATCH, BRAND_MISMATCH, MULTIPLE_ITEMS, GARBLED_TEXT, BLUR, OTHER. "
    "Flag only clear conflicts and quote the visible evidence. Arabic transliteration of brand names is NORMAL - never flag it. "
    "Never claim size, fit, material or authenticity."
)

_AUDITOR_SYSTEM = (
    "You are a meticulous e-commerce catalog editor. Given one product row, its existing findings and batch statistics, "
    "list every problem a careful editor would find. Return STRICT JSON {\"issues\":[...]}. "
    "Each issue: {type,severity,field,description,evidence,confidence,suggested_fix}. "
    "Allowed types: " + ", ".join(TAXONOMY) + ". "
    "Rules: every issue MUST include evidence quoting the exact field value or image fact; never invent specs, materials or claims; "
    "never flag Arabic transliteration of brand names; use OTHER only when no specific type fits. "
    "If descriptions are generic/template-like, put a concrete improved description in BOTH languages inside suggested_fix. "
    "Return an empty issues list if the row is fine. Temperature is low; be conservative."
)


def _image_hash(p: dict[str, Any]) -> str | None:
    paths = p.get("image_paths") or []
    return paths[0].get("hash") if paths else p.get("image_hash")


def _vision_product(p: dict[str, Any], conn) -> tuple[list[dict[str, Any]], str | None]:
    path = p.get("image_path")
    if not path or not Path(path).exists():
        return [], "image_not_checked"
    ih = _image_hash(p) or ""
    blind_key = f"vis_blind:{ih}"
    blind = cache_get(conn, blind_key)
    if blind is None:
        blind = llm_json(_VISION_BLIND_SYSTEM, {"sku": p.get("sku")}, image_path=path)
        if blind.get("ai") == "ok":
            cache_set(conn, blind_key, "vision_blind", blind)
            conn.commit()
    if blind.get("ai") != "ok":
        return [], "vision_unavailable"

    facts = {k: blind.get(k) for k in ("product_type", "colors", "brand_text", "item_count", "view", "garbled_text", "description")}
    compare_key = f"vis_cmp:{ih}:{p.get('row_hash')}"
    cmp_res = cache_get(conn, compare_key)
    if cmp_res is None:
        payload = {
            "image_facts": facts,
            "sku": p.get("sku"),
            "name_en": p.get("name_en"),
            "name_ar": p.get("name_ar"),
            "desc_en": (p.get("desc_en") or "")[:500],
            "desc_ar": (p.get("desc_ar") or "")[:500],
        }
        cmp_res = llm_json(_VISION_COMPARE_SYSTEM, payload, image_path=path)
        if cmp_res.get("ai") == "ok":
            cache_set(conn, compare_key, "vision_compare", cmp_res)
            conn.commit()
    if cmp_res.get("ai") != "ok":
        return [], "vision_unavailable"

    out: list[dict[str, Any]] = []
    if facts.get("garbled_text") is True:
        ev = str(facts.get("brand_text") or facts.get("description") or "").strip()
        out.append({
            "product_id": p["id"], "sku": p.get("sku"), "field": "image", "type": "GARBLED_TEXT",
            "severity": "medium", "description": "Printed text in the image appears garbled/unreadable",
            "evidence": ev or "garbled_text=true", "confidence": 0.6, "source": "ai-vision",
            "suggested_fix": "Replace with a clean product image", "meta": facts,
        })
    for raw in cmp_res.get("issues") or []:
        norm = _normalize_ai_issue(raw, "image")
        if not norm:
            continue
        norm.update({"product_id": p["id"], "sku": p.get("sku"), "source": "ai-vision",
                     "meta": {**(norm.get("meta") or {}), "image_facts": facts}})
        out.append(norm)
    return out, None


def _auditor_product(p: dict[str, Any], conn, batch_stats: dict[str, Any], existing: list[dict[str, Any]], feedback: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], str | None]:
    feedback = feedback or {}
    key = f"audit:{p.get('row_hash')}:{_feedback_token(feedback)}"
    cached = cache_get(conn, key)
    if cached is None:
        payload = {
            "row": {
                "sku": p.get("sku"), "name_en": p.get("name_en"), "name_ar": p.get("name_ar"),
                "desc_en": p.get("desc_en"), "desc_ar": p.get("desc_ar"),
                "price": p.get("price"), "sale_price": p.get("sale_price"), "has_sale": p.get("has_sale"),
                "extra": p.get("extra") or {},
            },
            "existing_findings": [
                {"field": f.get("field"), "type": f.get("type"), "severity": f.get("severity"),
                 "description": f.get("description"), "evidence": f.get("evidence")}
                for f in existing[:25]
            ],
            "batch_stats": batch_stats,
            "review_feedback": {
                "rejected_examples": feedback.get("rejected") or [],
                "accepted_examples": feedback.get("accepted") or [],
                "instruction": "Do not repeat rejected patterns unless new evidence is present; accepted examples were valid.",
            },
        }
        cached = llm_json(_AUDITOR_SYSTEM, payload)
        if cached.get("ai") == "ok":
            cache_set(conn, key, "audit", cached)
            conn.commit()
    if cached.get("ai") != "ok":
        return [], "text_ai_unavailable"
    out = []
    for raw in cached.get("issues") or []:
        norm = _normalize_ai_issue(raw, raw.get("field") or "name")
        if not norm:
            continue
        norm.update({"product_id": p["id"], "sku": p.get("sku"), "source": "ai-auditor"})
        out.append(norm)
    return out, None


# ---------------------------------------------------------------------------
# AI: market prices
# ---------------------------------------------------------------------------

def _price_query(p: dict[str, Any]) -> str | None:
    name = (p.get("name_en") or p.get("name_ar") or "").strip()
    if not name:
        return None
    name = re.sub(r"\s+", " ", name)[:100]
    return f"{name} price Egypt site:amazon.eg OR site:noon.com OR site:jumia.com.eg"


def _market_product(p: dict[str, Any], conn) -> tuple[list[dict[str, Any]], str | None, dict[str, Any] | None]:
    price = p.get("price")
    if not price:
        return [], None, None
    query = _price_query(p)
    if not query:
        return [], None, None
    key = f"market:{p.get('row_hash')}"
    res = cache_get(conn, key)
    if res is None:
        res = search_market(query)
        if res.get("items") or res.get("provider") in ("none", "error"):
            cache_set(conn, key, "market", res)
            conn.commit()
    items = [it for it in (res.get("items") or []) if it.get("price")]
    if not items:
        if res.get("provider") == "error" or res.get("errors"):
            return [], "market_price_unavailable", None
        return [], "market_price_not_found", None
    prices = sorted(float(it["price"]) for it in items)
    mid = len(prices) // 2
    market = prices[mid] if len(prices) % 2 == 1 else (prices[mid - 1] + prices[mid]) / 2
    diff_pct = ((float(price) - market) / market) * 100 if market else 0.0
    best = min(items, key=lambda x: abs(float(x.get("price", 0)) - market))
    meta = {
        "local": float(price), "market": round(market, 2), "diff_pct": round(diff_pct, 1),
        "url": best.get("link"), "provider": res.get("provider"),
        "checked_at": datetime.now(timezone.utc).date().isoformat(), "samples": prices[:5],
    }
    out = []
    if diff_pct >= 20:
        out.append({
            "product_id": p["id"], "sku": p.get("sku"), "field": "price", "type": "PRICE_ABOVE_MARKET",
            "severity": "medium", "description": f"Store price is {diff_pct:.0f}% above the market median ({market:.0f} EGP)",
            "evidence": f"store={price:.0f} EGP, market median={market:.0f} EGP; {best.get('link') or 'source n/a'} ({meta['checked_at']})",
            "confidence": 0.6 if len(items) >= 3 else 0.5, "source": "market",
            "suggested_fix": "Review the price against the linked market listings", "meta": meta,
        })
    elif diff_pct <= -20:
        out.append({
            "product_id": p["id"], "sku": p.get("sku"), "field": "price", "type": "PRICE_BELOW_MARKET",
            "severity": "low", "description": f"Store price is {abs(diff_pct):.0f}% below the market median ({market:.0f} EGP)",
            "evidence": f"store={price:.0f} EGP, market median={market:.0f} EGP; {best.get('link') or 'source n/a'} ({meta['checked_at']})",
            "confidence": 0.55 if len(items) >= 3 else 0.45, "source": "market",
            "suggested_fix": "Confirm the price is intentional", "meta": meta,
        })
    return out, None, meta


# ---------------------------------------------------------------------------
# Analysis orchestration
# ---------------------------------------------------------------------------

def analyze_batch(batch_id: int, use_ai: bool = True, do_price: bool = True, progress_cb=None) -> dict[str, Any]:
    def _p(pct: int, msg: str) -> None:
        if progress_cb:
            try:
                progress_cb(pct, msg)
            except Exception:
                pass

    conn = get_conn()
    batch = q1(conn, "SELECT * FROM batches WHERE id=?", (batch_id,))
    if not batch:
        conn.close()
        raise ValueError("batch not found")
    conn.execute("UPDATE batches SET status='analyzing' WHERE id=?", (batch_id,))
    reviewed = q(
        conn,
        "SELECT type, field, status, description, sku FROM findings "
        "WHERE batch_id=? AND status IN ('accepted','rejected') ORDER BY id DESC",
        (batch_id,),
    )
    feedback = _build_feedback(reviewed)
    # Keep manual review edits; recompute everything else.
    conn.execute("DELETE FROM findings WHERE batch_id=? AND source!='manual'", (batch_id,))
    conn.commit()
    rows = [hydrate_product(p) for p in q(conn, "SELECT * FROM products WHERE batch_id=? ORDER BY id", (batch_id,))]
    conn.close()

    _p(5, "preparing")

    health: dict[str, Any] = {}
    ai_ok = use_ai and has_llm()
    vision_ok = use_ai and has_vision_llm()
    market_ok = do_price and has_search()
    if use_ai:
        try:
            health = llm_health()
        except Exception:
            health = {}

    not_checked: dict[int, list[str]] = defaultdict(list)
    low_confidence: list[dict[str, Any]] = []
    batch_stats = {
        "products": len(rows),
        "with_price": sum(1 for p in rows if p.get("price")),
        "with_sale": sum(1 for p in rows if p.get("has_sale")),
        "with_images": sum(1 for p in rows if p.get("image_paths")),
        "duplicate_names": 0,
    }
    name_counts = Counter((p.get("name_en") or "").strip().lower() for p in rows if (p.get("name_en") or "").strip())
    batch_stats["duplicate_names"] = sum(1 for c in name_counts.values() if c > 1)

    conn = get_conn()
    _p(15, "text and price rules")
    rule_findings = layer1_within_row(rows) + layer2_cross_row(rows) + duplicate_images(rows)
    _p(30, "image checks")
    ref = image_reference(rows)
    image_findings, _ = layer3_images_local(rows, reference=ref)
    for f in rule_findings + image_findings:
        _persist(conn, batch_id, _apply_feedback(f, feedback))
    conn.commit()
    conn.close()

    # Image vision (two passes) + auditor + market, parallel where possible.
    workers = _int_env("ANALYSIS_WORKERS", 4)
    vision_tasks = 0
    audit_tasks = 0
    price_tasks = 0
    ai_findings_all: list[dict[str, Any]] = []

    if use_ai:
        _p(45, "vision checks")
        conn = get_conn()
        existing_by_pid: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for f in q(conn, "SELECT * FROM findings WHERE batch_id=?", (batch_id,)):
            if f.get("product_id"):
                existing_by_pid[f["product_id"]].append(f)
        conn.close()

        def _vision_worker(p: dict[str, Any]):
            c = get_conn()
            try:
                return p["id"], _vision_product(p, c)
            except Exception:
                return p["id"], ([], "vision_unavailable")
            finally:
                c.close()

        if vision_ok:
            targets = [p for p in rows if p.get("image_path")]
            vision_tasks = len(targets)
            if targets:
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    for pid, (fs, reason) in ex.map(_vision_worker, targets):
                        if reason:
                            not_checked[pid].append(reason)
                        ai_findings_all.extend(fs)
        else:
            for p in rows:
                if p.get("image_path"):
                    not_checked[p["id"]].append("vision_no_key")

        _p(70, "catalog auditor")
        if ai_ok:
            def _audit_worker(item: tuple[dict[str, Any], list[dict[str, Any]]]):
                p, existing = item
                c = get_conn()
                try:
                    return p["id"], _auditor_product(p, c, batch_stats, existing, feedback)
                except Exception:
                    return p["id"], ([], "text_ai_unavailable")
                finally:
                    c.close()

            audit_items = [(p, existing_by_pid.get(p["id"], [])) for p in rows]
            audit_tasks = len(audit_items)
            if audit_items:
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    for pid, (fs, reason) in ex.map(_audit_worker, audit_items):
                        if reason:
                            not_checked[pid].append(reason)
                        ai_findings_all.extend(fs)
        else:
            for p in rows:
                not_checked[p["id"]].append("text_ai_no_key")
    else:
        for p in rows:
            if p.get("image_path"):
                not_checked[p["id"]].append("vision_disabled")
            not_checked[p["id"]].append("text_ai_disabled")

    # Persist AI findings (drop low confidence into a separate list).
    conn = get_conn()
    for f in ai_findings_all:
        f = _apply_feedback(f, feedback)
        conf = f.get("confidence")
        if conf is not None and float(conf) < 0.5:
            low_confidence.append({k: f.get(k) for k in ("sku", "field", "type", "description", "evidence", "confidence", "source")})
            continue
        _persist(conn, batch_id, f)
    conn.commit()

    # Market prices.
    market_meta: dict[int, dict[str, Any]] = {}
    if do_price:
        _p(85, "market prices")
        priced = [p for p in rows if p.get("price")]
        if market_ok:
            def _price_worker(p: dict[str, Any]):
                c = get_conn()
                try:
                    return p["id"], _market_product(p, c)
                except Exception:
                    return p["id"], ([], "market_price_unavailable", None)
                finally:
                    c.close()

            price_tasks = len(priced)
            if priced:
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    for pid, (fs, reason, meta) in ex.map(_price_worker, priced):
                        if reason:
                            not_checked[pid].append(reason)
                        if meta:
                            market_meta[pid] = meta
                        for f in fs:
                            f = _apply_feedback(f, feedback)
                            conf = f.get("confidence")
                            if conf is not None and float(conf) < 0.5:
                                low_confidence.append({k: f.get(k) for k in ("sku", "field", "type", "description", "evidence", "confidence", "source")})
                                continue
                            _persist(conn, batch_id, f)
        else:
            for p in priced:
                not_checked[p["id"]].append("market_price_no_key")
    conn.commit()

    # Build summary from the single findings table.
    findings = q(conn, "SELECT * FROM findings WHERE batch_id=? AND status!='rejected'", (batch_id,))
    by_type = Counter(f["type"] for f in findings)
    by_sev = Counter(f["severity"] for f in findings)
    status_by_pid: dict[int, str] = {}
    status_counts = Counter()
    for p in rows:
        pfind = [f for f in findings if f.get("product_id") == p["id"]]
        st = product_status(pfind, not_checked.get(p["id"]))
        status_by_pid[p["id"]] = st
        status_counts[st] += 1

    base = _load_json(batch.get("summary_json"), {})
    base.update(
        {
            "generated_at": utc_now(),
            "health": _sanitize_health(health),
            "ai_enabled": bool(use_ai),
            "not_checked": {str(k): v for k, v in not_checked.items()},
            "batch_not_checked": [],
            "low_confidence": low_confidence[:200],
            "market": {str(k): v for k, v in market_meta.items()},
            "findings_count": len(findings),
            "by_type": dict(by_type),
            "by_severity": dict(by_sev),
            "status_counts": dict(status_counts),
            "batch_stats": batch_stats,
            "feedback": {
                "patterns": len(feedback.get("counts") or {}),
                "rejected_examples": len(feedback.get("rejected") or []),
                "accepted_examples": len(feedback.get("accepted") or []),
            },
            "tasks": {"vision": vision_tasks, "auditor": audit_tasks, "price": price_tasks},
        }
    )
    if not has_search():
        base["batch_not_checked"].append("market_price_no_key")
    if use_ai and not has_llm():
        base["batch_not_checked"].append("text_ai_no_key")
    if use_ai and not has_vision_llm():
        base["batch_not_checked"].append("vision_no_key")
    conn.execute("UPDATE batches SET status='done', summary_json=? WHERE id=?", (json.dumps(base, ensure_ascii=False, default=str), batch_id))
    conn.commit()
    conn.close()
    _p(100, "done")
    return {
        "batch_id": batch_id,
        "findings_count": len(findings),
        "by_type": dict(by_type),
        "by_severity": dict(by_sev),
        "status_counts": dict(status_counts),
        "not_checked": {str(k): v for k, v in not_checked.items()},
    }


def _sanitize_health(health: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for provider, value in (health or {}).items():
        if not isinstance(value, dict):
            continue
        out[provider] = {
            "configured": bool(value.get("configured")),
            "ok": value.get("ok"),
            "error_kind": value.get("error_kind"),
            "error_code": value.get("error_code"),
        }
    return out


# ---------------------------------------------------------------------------
# Summary / read APIs
# ---------------------------------------------------------------------------

def get_batch_summary(batch_id: int, include_meta: bool = False) -> dict[str, Any] | None:
    conn = get_conn()
    b = q1(conn, "SELECT * FROM batches WHERE id=?", (batch_id,))
    if not b:
        conn.close()
        return None
    rows = [hydrate_product(p) for p in q(conn, "SELECT * FROM products WHERE batch_id=? ORDER BY row_index, id", (batch_id,))]
    findings = q(conn, "SELECT * FROM findings WHERE batch_id=? ORDER BY CASE severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1 WHEN 'low' THEN 2 ELSE 3 END, id", (batch_id,))
    conn.close()

    summary = _load_json(b.get("summary_json"), {})
    not_checked = summary.get("not_checked") or {}
    by_pid: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for f in findings:
        if f.get("product_id"):
            by_pid[f["product_id"]].append(f)

    for p in rows:
        pid = p["id"]
        reasons = not_checked.get(str(pid)) or []
        st = product_status(by_pid.get(pid, []), reasons)
        p["status"] = st
        p["status_ar"] = STATUS_AR.get(st, st)
        p["not_checked"] = reasons
        p["findings_count"] = len([f for f in by_pid.get(pid, []) if f.get("status") != "rejected"])
        p["image_files"] = [Path(it["path"]).name for it in p.get("image_paths", []) if it.get("path")]
        if not include_meta:
            p.pop("meta_json", None)
            p.pop("extra_json", None)
            p.pop("image_paths_json", None)
            p.pop("meta", None)
            p.pop("extra", None)
            p.pop("image_paths", None)
            p.pop("image_path", None)
            p.pop("image_hash", None)
    if not include_meta:
        for f in findings:
            f.pop("meta_json", None)

    other_counts = Counter(
        str(f.get("description") or "").strip()
        for f in findings
        if f.get("status") != "rejected" and f.get("type") == "OTHER" and str(f.get("description") or "").strip()
    )
    other_patterns = [
        {"description": desc, "count": count}
        for desc, count in other_counts.most_common(20)
    ]

    return {
        "batch": b,
        "summary": summary,
        "products": rows,
        "findings": findings,
        "not_checked": not_checked,
        "batch_not_checked": summary.get("batch_not_checked") or [],
        "other_patterns": other_patterns,
        "counts": {
            "findings": len([f for f in findings if f.get("status") != "rejected"]),
            "by_type": Counter(f["type"] for f in findings if f.get("status") != "rejected"),
            "by_severity": Counter(f["severity"] for f in findings if f.get("status") != "rejected"),
            "statuses": Counter(p["status"] for p in rows),
        },
    }


def get_product_images(batch_id: int, product_id: int) -> list[Path]:
    conn = get_conn()
    p = q1(conn, "SELECT * FROM products WHERE id=? AND batch_id=?", (product_id, batch_id))
    conn.close()
    if not p:
        return []
    hp = hydrate_product(p)
    return [Path(it["path"]) for it in hp.get("image_paths", []) if it.get("path") and Path(it["path"]).exists()]


def update_finding(finding_id: int, status: str | None = None, ftype: str | None = None, description: str | None = None, suggested_fix: str | None = None) -> dict[str, Any] | None:
    conn = get_conn()
    row = q1(conn, "SELECT * FROM findings WHERE id=?", (finding_id,))
    if not row:
        conn.close()
        return None
    sets = []
    args: list[Any] = []
    if status in ("open", "accepted", "rejected"):
        sets.append("status=?")
        args.append(status)
    if ftype:
        sets.append("type=?")
        args.append(validate_type(ftype))
    if description is not None:
        sets.append("description=?")
        args.append(description)
    if suggested_fix is not None:
        sets.append("suggested_fix=?")
        args.append(suggested_fix)
    if sets:
        sets.append("source='manual'")
        args.append(finding_id)
        conn.execute(f"UPDATE findings SET {', '.join(sets)} WHERE id=?", tuple(args))
        conn.commit()
    out = q1(conn, "SELECT * FROM findings WHERE id=?", (finding_id,))
    conn.close()
    return out


def add_manual_finding(batch_id: int, sku: str | None, field: str | None, ftype: str, severity: str, description: str, evidence: str | None, suggested_fix: str | None, product_id: int | None = None) -> int:
    conn = get_conn()
    add_finding(conn, batch_id, product_id, sku, field, validate_type(ftype), severity, description,
                evidence=evidence, confidence=1.0, source="manual", suggested_fix=suggested_fix)
    row = q1(conn, "SELECT id FROM findings WHERE batch_id=? AND ifnull(product_id,0)=ifnull(?,0) AND ifnull(field,'')=ifnull(?,'') AND type=? ORDER BY id DESC LIMIT 1",
             (batch_id, product_id, field or "", validate_type(ftype)))
    conn.commit()
    conn.close()
    return int(row["id"]) if row else 0


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------

def export_findings_csv(batch_id: int, out_path: Path | None = None) -> Path:
    data = get_batch_summary(batch_id)
    if not data:
        raise ValueError("batch not found")
    EXPORTS.mkdir(parents=True, exist_ok=True)
    if out_path is None:
        base = Path(data["batch"].get("excel_name") or f"batch_{batch_id}.xlsx").stem
        safe = re.sub(r"[^A-Za-z0-9._\-\u0600-\u06FF ]+", "_", base).strip() or f"batch_{batch_id}"
        out_path = EXPORTS / f"{safe}_findings.csv"
    with out_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["sku", "field", "type", "severity", "description", "evidence", "confidence", "source", "status"])
        for f in data["findings"]:
            if f.get("status") == "rejected":
                continue
            w.writerow([
                f.get("sku") or "ALL",
                f.get("field") or "",
                f.get("type") or "OTHER",
                f.get("severity") or "",
                f.get("description") or "",
                f.get("evidence") or "",
                "" if f.get("confidence") is None else f.get("confidence"),
                f.get("source") or "",
                f.get("status") or "open",
            ])
    return out_path


def export_findings_excel(batch_id: int) -> Path:
    """Export errors only (one row per finding) as a separate Excel file."""
    data = get_batch_summary(batch_id)
    if not data:
        raise ValueError("batch not found")
    wb = Workbook()
    ws = wb.active
    ws.title = "Errors"
    ws.append(["SKU", "Field", "Type", "Severity", "Status", "Description", "Evidence", "Suggested fix", "Confidence", "Source"])
    for f in data["findings"]:
        if f.get("status") == "rejected":
            continue
        ws.append([
            f.get("sku") or "ALL",
            FIELD_LABELS.get(f.get("field") or "", f.get("field") or ""),
            f.get("type") or "OTHER",
            f.get("severity") or "",
            STATUS_EN.get(f.get("status") or "open", f.get("status") or "open"),
            f.get("description") or "",
            f.get("evidence") or "",
            f.get("suggested_fix") or "",
            "" if f.get("confidence") is None else f.get("confidence"),
            f.get("source") or "",
        ])
        ws.cell(row=ws.max_row, column=4).fill = _sev_fill(str(f.get("severity")))
    _style_report_sheet(ws, {"A": 16, "B": 16, "C": 24, "D": 10, "E": 12, "F": 70, "G": 70, "H": 60, "I": 10, "J": 10})
    for r in range(2, ws.max_row + 1):
        for col in (6, 7, 8):
            ws.cell(row=r, column=col).alignment = Alignment(vertical="top", wrap_text=True)

    EXPORTS.mkdir(parents=True, exist_ok=True)
    base = Path(data["batch"].get("excel_name") or f"batch_{batch_id}.xlsx").stem
    safe = re.sub(r"[^A-Za-z0-9._\-\u0600-\u06FF ]+", "_", base).strip() or f"batch_{batch_id}"
    out = EXPORTS / f"{safe}_errors_only.xlsx"
    wb.save(out)
    return out


def _sev_fill(sev: str | None) -> PatternFill:
    s = (sev or "").lower()
    if s == "high":
        return PatternFill("solid", fgColor="FFFDE7E7")
    if s == "medium":
        return PatternFill("solid", fgColor="FFFFF6E0")
    if s == "low":
        return PatternFill("solid", fgColor="FFF0F7E9")
    return PatternFill("solid", fgColor="FFF5F5F5")


def _status_fill(status: str) -> PatternFill:
    if status == "Fix":
        return PatternFill("solid", fgColor="FFF8D7DA")
    if status == "Needs review":
        return PatternFill("solid", fgColor="FFFFF3CD")
    if status == "Not checked":
        return PatternFill("solid", fgColor="FFE8E8E8")
    return PatternFill("solid", fgColor="FFDDEFD8")


def _style_report_sheet(ws, widths: dict[str, int] | None = None, freeze: str = "A2") -> None:
    ws.freeze_panes = freeze
    thin = Side(style="thin", color="FFDDDDDD")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    max_col = ws.max_column or 1
    max_row = ws.max_row or 1
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FF1F2937")
        cell.fill = PatternFill("solid", fgColor="FFE9EEF5")
        cell.alignment = Alignment(vertical="top", wrap_text=True)
        cell.border = border
    for row in ws.iter_rows(min_row=2, max_row=max_row, min_col=1, max_col=max_col):
        for cell in row:
            cell.border = border
            cell.alignment = Alignment(vertical="top", wrap_text=False)
    if widths:
        for col, w in widths.items():
            ws.column_dimensions[col].width = w
    else:
        for idx in range(1, max_col + 1):
            letter = get_column_letter(idx)
            length = max((len(str(ws.cell(row=r, column=idx).value or "")) for r in range(1, min(max_row, 200) + 1)), default=8)
            ws.column_dimensions[letter].width = min(60, max(10, length + 2))
    ws.auto_filter.ref = f"A1:{get_column_letter(max_col)}{max_row}"


def export_batch_excel(batch_id: int) -> Path:
    data = get_batch_summary(batch_id, include_meta=True)
    if not data:
        raise ValueError("batch not found")
    batch = data["batch"]
    findings = [f for f in data["findings"] if f.get("status") != "rejected"]
    products = data["products"]
    summary = data.get("summary") or {}

    source = Path(batch.get("excel_path") or "")
    if source and source.exists():
        wb = load_workbook(source)
        used_original = True
    else:
        wb = Workbook()
        wb.remove(wb.active)
        used_original = False

    # --- Summary ---
    ws = wb.create_sheet("Summary")
    ws.append(["Metric", "Value"])
    ws.append(["Batch", batch_id])
    ws.append(["Excel", batch.get("excel_name")])
    ws.append(["Created", batch.get("created_at")])
    ws.append(["Analyzed", summary.get("generated_at")])
    ws.append(["Original preserved", "Yes" if used_original else "No (source missing)"])
    ws.append(["Products", len(products)])
    ws.append(["Findings", len(findings)])
    for st_name in ("OK", "Fix", "Needs review", "Not checked"):
        ws.append([f"Status: {st_name}", (data.get("counts", {}).get("statuses") or Counter()).get(st_name, 0)])
    ws.append([])
    ws.append(["Severity", "Count"])
    for sev, c in (data.get("counts", {}).get("by_severity") or Counter()).most_common():
        ws.append([sev, c])
    ws.append([])
    ws.append(["Type", "Count"])
    for t, c in (data.get("counts", {}).get("by_type") or Counter()).most_common():
        ws.append([t, c])
    if data.get("batch_not_checked"):
        ws.append([])
        ws.append(["Not checked", ", ".join(data["batch_not_checked"])])

    # --- Products ---
    ws_p = wb.create_sheet("Products")
    ws_p.append(["Row", "SKU", "Status", "Name EN", "Name AR", "Desc EN", "Desc AR", "Price", "Sale price", "Has sale", "Image file(s)", "Findings", "Suggested fixes"])
    by_pid: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for f in findings:
        if f.get("product_id"):
            by_pid[f["product_id"]].append(f)
    for p in products:
        pfind = by_pid.get(p["id"], [])
        fixes = []
        for f in pfind:
            if f.get("suggested_fix") and f["suggested_fix"] not in fixes:
                fixes.append(f["suggested_fix"])
        desc = " | ".join(f"[{f.get('type')}] {f.get('description') or ''}" for f in pfind)[:1000]
        ws_p.append([
            p.get("row_index"), p.get("sku"), p.get("status"),
            p.get("name_en"), p.get("name_ar"), p.get("desc_en"), p.get("desc_ar"),
            p.get("price"), p.get("sale_price"), p.get("has_sale"),
            ", ".join(p.get("image_files") or []), desc, " | ".join(fixes)[:1000],
        ])
        ws_p.cell(row=ws_p.max_row, column=3).fill = _status_fill(str(p.get("status")))

    # --- Issues ---
    ws_i = wb.create_sheet("Issues")
    ws_i.append(["SKU", "Field", "Type", "Severity", "Description", "Evidence", "Confidence", "Source", "Status"])
    for f in findings:
        ws_i.append([
            f.get("sku") or "ALL", FIELD_LABELS.get(f.get("field") or "", f.get("field") or ""),
            f.get("type"), f.get("severity"), f.get("description"), f.get("evidence"),
            f.get("confidence"), f.get("source"), f.get("status"),
        ])
        ws_i.cell(row=ws_i.max_row, column=4).fill = _sev_fill(str(f.get("severity")))

    # --- Prices ---
    ws_pr = wb.create_sheet("Prices")
    ws_pr.append(["SKU", "Store price", "Sale price", "Has sale", "Discount %", "Market median", "Diff %", "Provider", "Checked", "Source URL"])
    market = summary.get("market") or {}
    for p in products:
        meta = market.get(str(p["id"]))
        if not meta:
            continue
        price = p.get("price") or 0
        sale = p.get("sale_price") or 0
        disc = round((price - sale) / price * 100, 1) if price and sale and sale < price else ""
        ws_pr.append([p.get("sku"), p.get("price"), p.get("sale_price"), p.get("has_sale"), disc,
                      meta.get("market"), meta.get("diff_pct"), meta.get("provider"), meta.get("checked_at"), meta.get("url")])

    # --- Orphans / Missing ---
    ws_o = wb.create_sheet("Orphans-Missing")
    ws_o.append(["SKU", "Type", "Severity", "Description", "Evidence", "Suggested fix"])
    for f in findings:
        if f.get("type") in ("IMG_MISSING", "IMG_ORPHAN"):
            ws_o.append([f.get("sku") or "ALL", f.get("type"), f.get("severity"), f.get("description"),
                         f.get("evidence"), f.get("suggested_fix")])

    _style_report_sheet(ws, {"A": 26, "B": 60})
    _style_report_sheet(ws_p, {"A": 7, "B": 14, "C": 14, "D": 32, "E": 32, "F": 44, "G": 44, "H": 10, "I": 10, "J": 9, "K": 26, "L": 60, "M": 60})
    _style_report_sheet(ws_i, {"A": 14, "B": 14, "C": 22, "D": 10, "E": 50, "F": 50, "G": 10, "H": 12, "I": 10})
    _style_report_sheet(ws_pr, {"A": 14, "B": 12, "C": 12, "D": 9, "E": 10, "F": 14, "G": 9, "H": 12, "I": 12, "J": 50})
    _style_report_sheet(ws_o, {"A": 14, "B": 14, "C": 10, "D": 44, "E": 44, "F": 44})

    # Report sheets first; original sheet sheets are left untouched.
    report_names = ["Summary", "Products", "Issues", "Prices", "Orphans-Missing"]
    rest = [n for n in wb.sheetnames if n not in report_names]
    wb._sheets = [wb[n] for n in report_names if n in wb.sheetnames] + [wb[n] for n in rest]

    EXPORTS.mkdir(parents=True, exist_ok=True)
    base = Path(batch.get("excel_name") or f"batch_{batch_id}.xlsx").stem
    safe = re.sub(r"[^A-Za-z0-9._\-\u0600-\u06FF ]+", "_", base).strip() or f"batch_{batch_id}"
    out = EXPORTS / f"{safe}_audited.xlsx"
    wb.save(out)
    return out


def _error_reason_text(findings: list[dict[str, Any]]) -> str:
    # Clear, human-readable reasons only (no evidence dump / no noisy prefixes).
    seen: set[str] = set()
    lines: list[str] = []
    for f in findings:
        desc = str(f.get("description") or "").strip()
        if not desc:
            continue
        key = desc.lower()
        if key in seen:
            continue
        seen.add(key)
        lines.append(f"- {desc}")
    return "\n".join(lines)


def _product_workbook(product: dict[str, Any], findings: list[dict[str, Any]]) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = "Worksheet"
    template_headers = [
        "productid", "sku", "name_en", "name_ar", "name_chin", "description_en", "description_ar", "description_chin",
        "short_description_en", "short_description_ar", "productavail", "quantity", "price", "sale_price", "has_sale",
        "barcode", "measurement_unit", "minimumproductquant", "maximumproductquant", "maximumproductquantityperday",
        "orderedquantity", "productcashbackvalue", "productindex", "deliverydatetext", "quantavailtype",
        "productshippingfees", "cost_price", "vendorname", "vendorphone", "vendorproviderid", "productcanrate",
        "isrequiredsubscription", "is_unify_variants_quantity", "prodaffpercentprofit", "lastquantityadded",
        "tags", "refcollectionid", "collectionname", "MainImageLink", "productsitelink",
    ]
    headers = template_headers + ["الخطأ"]
    ws.append(headers)
    extra = product.get("extra") or {}
    row_map = {
        "productid": extra.get("productid") or product.get("row_index"),
        "sku": product.get("sku"),
        "name_en": product.get("name_en"),
        "name_ar": product.get("name_ar"),
        "name_chin": product.get("name_chin") or extra.get("name_chin"),
        "description_en": product.get("desc_en"),
        "description_ar": product.get("desc_ar"),
        "description_chin": product.get("description_chin") or extra.get("description_chin"),
        "short_description_en": product.get("short_description_en") or extra.get("short_description_en"),
        "short_description_ar": product.get("short_description_ar") or extra.get("short_description_ar"),
        "productavail": product.get("productavail") or extra.get("productavail"),
        "quantity": product.get("quantity") if product.get("quantity") is not None else extra.get("quantity"),
        "price": product.get("price"),
        "sale_price": product.get("sale_price"),
        "has_sale": product.get("has_sale"),
        "barcode": product.get("barcode") or extra.get("barcode"),
        "measurement_unit": product.get("measurement_unit") or extra.get("measurement_unit"),
        "minimumproductquant": extra.get("minimumproductquant"),
        "maximumproductquant": extra.get("maximumproductquant"),
        "maximumproductquantityperday": extra.get("maximumproductquantityperday"),
        "orderedquantity": extra.get("orderedquantity"),
        "productcashbackvalue": extra.get("productcashbackvalue"),
        "productindex": extra.get("productindex"),
        "deliverydatetext": extra.get("deliverydatetext"),
        "quantavailtype": extra.get("quantavailtype"),
        "productshippingfees": extra.get("productshippingfees"),
        "cost_price": extra.get("cost_price"),
        "vendorname": extra.get("vendorname"),
        "vendorphone": extra.get("vendorphone"),
        "vendorproviderid": extra.get("vendorproviderid"),
        "productcanrate": extra.get("productcanrate"),
        "isrequiredsubscription": extra.get("isrequiredsubscription"),
        "is_unify_variants_quantity": extra.get("is_unify_variants_quantity"),
        "prodaffpercentprofit": extra.get("prodaffpercentprofit"),
        "lastquantityadded": extra.get("lastquantityadded"),
        "tags": extra.get("tags"),
        "refcollectionid": extra.get("refcollectionid"),
        "collectionname": product.get("collectionname") or extra.get("collectionname"),
        "MainImageLink": extra.get("MainImageLink") or ", ".join(product.get("image_files") or []),
        "productsitelink": extra.get("productsitelink"),
        "الخطأ": _error_reason_text(findings),
    }
    ws.append([row_map.get(h) for h in headers])
    _style_report_sheet(ws, {get_column_letter(i + 1): (42 if h == "الخطأ" else 18) for i, h in enumerate(headers)})
    err_col = len(headers)
    cell = ws.cell(row=2, column=err_col)
    cell.alignment = Alignment(vertical="top", wrap_text=True)
    if str(cell.value or "").strip():
        cell.fill = PatternFill("solid", fgColor="FFFDECEC")
        cell.font = Font(color="FF9C0006")
        ws.row_dimensions[2].height = min(90, 15 * max(1, str(cell.value).count("\n") + 1))
    return wb


def _safe_name(value: Any, fallback: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._\-\u0600-\u06FF ]+", "_", str(value or fallback)).strip()
    return name or fallback


def export_product_excel(batch_id: int, product_id: int) -> Path:
    """Single-product workbook: product row + its findings/suggested fixes."""
    data = get_batch_summary(batch_id, include_meta=True)
    if not data:
        raise ValueError("batch not found")
    product = next((p for p in data["products"] if int(p["id"]) == int(product_id)), None)
    if not product:
        raise ValueError("product not found")
    findings = [
        f for f in data["findings"]
        if int(f.get("product_id") or 0) == int(product_id) and f.get("status") != "rejected"
    ]
    wb = _product_workbook(product, findings)
    EXPORTS.mkdir(parents=True, exist_ok=True)
    sku = _safe_name(product.get("sku"), "product")
    out = EXPORTS / f"{sku}_batch{batch_id}_audited.xlsx"
    wb.save(out)
    return out


def export_all_products_excel(batch_id: int) -> Path:
    """One Excel with same layout as import-links template, plus an error column."""
    data = get_batch_summary(batch_id, include_meta=True)
    if not data:
        raise ValueError("batch not found")
    by_pid: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for f in data["findings"]:
        if f.get("status") == "rejected":
            continue
        if f.get("product_id"):
            by_pid[int(f["product_id"])].append(f)

    template_headers = [
        "productid", "sku", "name_en", "name_ar", "name_chin", "description_en", "description_ar", "description_chin",
        "short_description_en", "short_description_ar", "productavail", "quantity", "price", "sale_price", "has_sale",
        "barcode", "measurement_unit", "minimumproductquant", "maximumproductquant", "maximumproductquantityperday",
        "orderedquantity", "productcashbackvalue", "productindex", "deliverydatetext", "quantavailtype",
        "productshippingfees", "cost_price", "vendorname", "vendorphone", "vendorproviderid", "productcanrate",
        "isrequiredsubscription", "is_unify_variants_quantity", "prodaffpercentprofit", "lastquantityadded",
        "tags", "refcollectionid", "collectionname", "MainImageLink", "productsitelink",
    ]
    headers = template_headers + ["الخطأ"]

    wb = Workbook()
    ws = wb.active
    ws.title = "Worksheet"
    ws.append(headers)

    for p in data["products"]:
        pfind = by_pid.get(int(p["id"]), [])
        extra = p.get("extra") or {}
        row_map = {
            "productid": extra.get("productid") or p.get("row_index"),
            "sku": p.get("sku"),
            "name_en": p.get("name_en"),
            "name_ar": p.get("name_ar"),
            "name_chin": p.get("name_chin") or extra.get("name_chin"),
            "description_en": p.get("desc_en"),
            "description_ar": p.get("desc_ar"),
            "description_chin": p.get("description_chin") or extra.get("description_chin"),
            "short_description_en": p.get("short_description_en") or extra.get("short_description_en"),
            "short_description_ar": p.get("short_description_ar") or extra.get("short_description_ar"),
            "productavail": p.get("productavail") or extra.get("productavail"),
            "quantity": p.get("quantity") if p.get("quantity") is not None else extra.get("quantity"),
            "price": p.get("price"),
            "sale_price": p.get("sale_price"),
            "has_sale": p.get("has_sale"),
            "barcode": p.get("barcode") or extra.get("barcode"),
            "measurement_unit": p.get("measurement_unit") or extra.get("measurement_unit"),
            "minimumproductquant": extra.get("minimumproductquant"),
            "maximumproductquant": extra.get("maximumproductquant"),
            "maximumproductquantityperday": extra.get("maximumproductquantityperday"),
            "orderedquantity": extra.get("orderedquantity"),
            "productcashbackvalue": extra.get("productcashbackvalue"),
            "productindex": extra.get("productindex"),
            "deliverydatetext": extra.get("deliverydatetext"),
            "quantavailtype": extra.get("quantavailtype"),
            "productshippingfees": extra.get("productshippingfees"),
            "cost_price": extra.get("cost_price"),
            "vendorname": extra.get("vendorname"),
            "vendorphone": extra.get("vendorphone"),
            "vendorproviderid": extra.get("vendorproviderid"),
            "productcanrate": extra.get("productcanrate"),
            "isrequiredsubscription": extra.get("isrequiredsubscription"),
            "is_unify_variants_quantity": extra.get("is_unify_variants_quantity"),
            "prodaffpercentprofit": extra.get("prodaffpercentprofit"),
            "lastquantityadded": extra.get("lastquantityadded"),
            "tags": extra.get("tags"),
            "refcollectionid": extra.get("refcollectionid"),
            "collectionname": p.get("collectionname") or extra.get("collectionname"),
            "MainImageLink": extra.get("MainImageLink") or ", ".join(p.get("image_files") or []),
            "productsitelink": extra.get("productsitelink"),
            "الخطأ": _error_reason_text(pfind),
        }
        ws.append([row_map.get(h) for h in headers])

    _style_report_sheet(ws, {get_column_letter(i + 1): (42 if h == "الخطأ" else 18) for i, h in enumerate(headers)})
    err_col = len(headers)
    for r in range(2, ws.max_row + 1):
        cell = ws.cell(row=r, column=err_col)
        cell.alignment = Alignment(vertical="top", wrap_text=True)
        if str(cell.value or "").strip():
            cell.fill = PatternFill("solid", fgColor="FFFDECEC")
            cell.font = Font(color="FF9C0006")
            ws.row_dimensions[r].height = min(90, 15 * max(1, str(cell.value).count("\n") + 1))

    EXPORTS.mkdir(parents=True, exist_ok=True)
    base = Path(data["batch"].get("excel_name") or f"batch_{batch_id}.xlsx").stem
    safe = _safe_name(base, f"batch_{batch_id}")
    out = EXPORTS / f"{safe}_all_errors_batch{batch_id}.xlsx"
    wb.save(out)
    return out
