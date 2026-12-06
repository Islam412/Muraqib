from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
from typing import Any

import httpx
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from .checks_images import check_image
from .db import cache_get, cache_set, get_conn, price_cache_get, price_cache_set, q, q1, utc_now
from .ingest import index_images, match_image_for_product, read_excel
from .providers import has_llm, llm_json, search_market
from .utils import normalize_sku, parse_price, row_hash, sha256_bytes

ROOT = Path(__file__).resolve().parent.parent
UPLOADS = ROOT / "data" / "uploads"


def _save_upload(fileobj, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("wb") as f:
        while True:
            chunk = fileobj.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
    return dest


def create_batch(excel_path: Path, image_paths: list[Path]) -> int:
    ingest = read_excel(excel_path)
    image_index = index_images(image_paths)
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO batches(created_at, excel_name, excel_hash, excel_path, status, summary_json) VALUES(?,?,?,?,?,?)",
        (utc_now(), excel_path.name, ingest["excel_hash"], str(excel_path), "ingested", json.dumps({"mapping": ingest["mapping"], "total_rows_read": ingest["total_rows_read"], "sheet_name": ingest.get("sheet_name")}, ensure_ascii=False)),
    )
    batch_id = int(cur.lastrowid)

    used_image_paths: set[str] = set()
    for p in ingest["products"]:
        sku = normalize_sku(p.get("sku"))
        img, match_by = match_image_for_product(p, image_index, used_image_paths=used_image_paths)
        if img:
            used_image_paths.add(img["path"])
        meta = {"source_row": p.get("row_index"), "source_sheet": p.get("sheet_name"), "image_match": match_by}
        cur.execute(
            """INSERT INTO products(batch_id,row_index,sheet_name,sku,name_en,name_ar,desc_en,desc_ar,price,currency,row_hash,image_path,image_hash,meta_json)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                batch_id,
                p.get("row_index"),
                p.get("sheet_name"),
                sku,
                p.get("name_en"),
                p.get("name_ar"),
                p.get("desc_en"),
                p.get("desc_ar"),
                p.get("price"),
                "EGP",
                p.get("row_hash"),
                img["path"] if img else None,
                img["hash"] if img else None,
                json.dumps(meta, ensure_ascii=False),
            ),
        )
        product_id = int(cur.lastrowid)
        if not img:
            _add_issue(conn, batch_id, product_id, sku, "IMG_MISSING", "high", "image", "No image found for product (matched by SKU/name)", "Add product image named with SKU or product name")

    # orphan images (not used by any product)
    for it in image_index.get("items", []):
        if it["path"] in used_image_paths:
            continue
        _add_issue(conn, batch_id, None, it.get("sku"), "IMG_ORPHAN", "low", "image", f"Image has no matching product row ({it['name']})", "Rename image to SKU/product name or add matching row")
    conn.commit()
    conn.close()
    return batch_id


def _add_issue(conn, batch_id: int, product_id: int | None, sku: str | None, issue_type: str, severity: str, field: str | None, comment: str, suggested_fix: str, source: str = "rule", meta: dict[str, Any] | None = None) -> None:
    # simple dedupe
    row = q1(conn, "SELECT id FROM issues WHERE batch_id=? AND ifnull(product_id,0)=ifnull(?,0) AND issue_type=? AND ifnull(field,'')=ifnull(?, '')", (batch_id, product_id, issue_type, field or ""))
    if row:
        conn.execute("UPDATE issues SET comment=?, suggested_fix=?, source=?, meta_json=? WHERE id=?", (comment, suggested_fix, source, json.dumps(meta or {}, ensure_ascii=False), row["id"]))
        return
    conn.execute(
        """INSERT INTO issues(batch_id,product_id,sku,issue_type,severity,field,comment,suggested_fix,source,status,meta_json,created_at)
             VALUES(?,?,?,?,?,?,?,?,?,'open',?,?)""",
        (batch_id, product_id, sku, issue_type, severity, field, comment, suggested_fix, source, json.dumps(meta or {}, ensure_ascii=False), utc_now()),
    )


def _image_match_text(p: dict[str, Any], web: dict[str, Any]) -> str:
    items = web.get("items") or []
    if not items:
        if web.get("provider") in (None, "none"):
            return "Reference web image: not checked (no search API key)."
        if web.get("error"):
            return f"Reference web image check failed: {web.get('error')}"
        return "No reference web image found."
    top = items[0]
    src = top.get("source") or top.get("link") or ""
    title = top.get("title") or "reference image"
    return f"Reference web image found: {title} ({src})"


def run_image_checks(batch_id: int, use_ai: bool = False) -> dict[str, Any]:
    conn = get_conn()
    products = q(conn, "SELECT * FROM products WHERE batch_id=? ORDER BY id", (batch_id,))
    checked = 0
    ai_used = 0
    web_checked = 0
    for p in products:
        path = p.get("image_path")
        if not path:
            _add_issue(conn, batch_id, p["id"], p["sku"], "IMG_MISSING", "high", "image", "No image found for product (matched by SKU/name)", "Add product image named with SKU or product name", source="rule")
            continue
        pth = Path(path)
        if not pth.exists():
            _add_issue(conn, batch_id, p["id"], p["sku"], "IMG_MISSING", "high", "image", "Mapped image file is missing on disk", "Re-upload image named with the SKU", source="rule")
            continue

        cache_key = f"img2:{p['image_hash']}" if p.get("image_hash") else None
        cached = cache_get(conn, cache_key) if cache_key else None
        result = cached or check_image(pth)
        if cache_key and not cached:
            cache_set(conn, cache_key, "image", result)
            conn.commit()
        checked += 1
        for itype, sev, field, comment, fix in result.get("issues", []):
            _add_issue(conn, batch_id, p["id"], p["sku"], itype, sev, field, comment, fix, source="pillow", meta={"width": result.get("width"), "height": result.get("height"), "blur": result.get("blur_score"), "size_kb": result.get("size_kb")})

        # Web reference image (by product name) for comparison evidence
        # Only when a search key is configured; ddgs is too slow/unreliable for bulk runs.
        query = (p.get("name_en") or p.get("name_ar") or "").strip()
        web = {"provider": "none", "items": []}
        can_web_ref = bool(os.environ.get("SERPER_API_KEY") or os.environ.get("TAVILY_API_KEY"))
        if query and can_web_ref:
            qtxt = re.sub(r"\s+", " ", query)[:90] + " product image"
            wkey = "imgref:" + sha256_bytes(qtxt.lower().encode("utf-8"))
            web = price_cache_get(conn, wkey, max_age_hours=24) or _search_product_images(qtxt)
            if not price_cache_get(conn, wkey, max_age_hours=24):
                price_cache_set(conn, wkey, qtxt, web)
            web_checked += 1

        ref_text = _image_match_text(p, web)
        local_meta = {"width": result.get("width"), "height": result.get("height"), "blur": result.get("blur_score"), "size_kb": result.get("size_kb"), "reference": (web.get("items") or [])[:2], "image_match": (json.loads(p.get('meta_json') or '{}').get('image_match') if p.get('meta_json') else None)}

        if use_ai and has_llm():
            vkey = f"vision5:{p.get('image_hash')}:{p.get('row_hash')}:{(web.get('items') or [{}])[0].get('imageUrl','')[:80]}"
            vcached = cache_get(conn, vkey)
            vres = vcached or _ai_image_review(p, pth, web)
            if not vcached and vres.get("ai") == "ok":
                cache_set(conn, vkey, "vision", vres)
                conn.commit()
            if vres.get("ai") == "ok":
                ai_used += 1
                issues = vres.get("issues", [])
                base = f"SKU {p.get('sku')}: {result.get('width','?')}x{result.get('height','?')}px, {result.get('size_kb','?')}KB, blur={result.get('blur_score','?')}. "
                if issues:
                    for issue in issues:
                        comment = issue.get("comment", "")
                        if ref_text and ref_text not in comment:
                            comment = (base + comment + " " + ref_text).strip()
                        _add_issue(conn, batch_id, p["id"], p["sku"], issue.get("type","IMG_WRONG_PRODUCT"), issue.get("severity","medium"), issue.get("field","image"), comment, issue.get("suggested_fix",""), source="ai-vision", meta=local_meta)
                else:
                    _add_issue(conn, batch_id, p["id"], p["sku"], "IMG_MATCH_OK", "low", "image", f"{base}Image appears to match product name/description (AI check). {ref_text}".strip(), "No action", source="ai-vision", meta=local_meta)
            else:
                base = f"SKU {p.get('sku')}: {result.get('width','?')}x{result.get('height','?')}px, {result.get('size_kb','?')}KB, blur={result.get('blur_score','?')}. "
                _add_issue(conn, batch_id, p["id"], p["sku"], "IMG_MATCH_UNVERIFIED", "low", "image", f"{base}Could not auto-verify image vs product name/web reference. {ref_text}".strip(), "Configure AI key (GEMINI_API_KEY/GROQ_API_KEY) for visual match check", source="rule", meta=local_meta)
        else:
            base = f"SKU {p.get('sku')}: {result.get('width','?')}x{result.get('height','?')}px, {result.get('size_kb','?')}KB, blur={result.get('blur_score','?')}. "
            _add_issue(conn, batch_id, p["id"], p["sku"], "IMG_MATCH_UNVERIFIED", "low", "image", f"{base}Local quality checked; product-image match not AI-verified. {ref_text}".strip(), "Configure AI key (GEMINI_API_KEY/GROQ_API_KEY) to verify image matches product name/web reference", source="rule", meta=local_meta)
    conn.commit()
    conn.close()
    return {"checked": checked, "ai_used": ai_used, "web_refs_checked": web_checked}


AR_BRAND_ALIASES = {
    "topface": ["توب فيس", "توبفيس"],
    "dragon": ["دراجون"],
    "beauty": ["بيوتي"],
    "cosmo": ["كوزمو", "كوسمو"],
    "loreal": ["لوريال"],
    "l'oreal": ["لوريال"],
    "maybelline": ["ميبلين"],
    "nyx": ["نيكس"],
    "essence": ["ايسنس", "إيسنس"],
    "catrice": ["كاتريس"],
    "flormar": ["فلورمار"],
    "note": ["نوت"],
    "sivanna": ["سيفانا"],
    "bourjois": ["برجوا"],
    "pink": ["بينك"],
    "rose": ["روز"],
}


def _norm_ar(s: str) -> str:
    s = (s or "").strip().lower()
    # normalize common Arabic variants
    repl = {"أ":"ا","إ":"ا","آ":"ا","ة":"ه","ى":"ي","ؤ":"و","ئ":"ي","ـ":""}
    for a,b in repl.items(): s = s.replace(a,b)
    s = re.sub(r"[\s\-_]+", " ", s)
    return s


def _phonetic_key_en(token: str) -> str:
    t = re.sub(r"[^a-z0-9]", "", token.lower())
    t = t.replace("ph","f").replace("ck","k").replace("ce","s").replace("ci","s")
    t = re.sub(r"[aeiouy]+", "", t)
    return t


def _phonetic_key_ar(token: str) -> str:
    t = _norm_ar(token)
    t = re.sub(r"[^اآبپتثجچحخدذرزژسشصضطظعغفقكلمنهوي0-9 ]", "", t)
    # rough consonant skeleton
    keep = []
    vowels = set("اوي")
    for ch in t:
        if ch == " ":
            continue
        if ch not in vowels:
            keep.append(ch)
    return "".join(keep)


def _brand_mentioned(name_en: str, name_ar: str) -> tuple[bool, str | None]:
    m = re.match(r"([A-Za-z][A-Za-z0-9\-']+)", (name_en or "").strip())
    if not m:
        return True, None
    brand = m.group(1).lower()
    ar = _norm_ar(name_ar)
    # direct latin mention
    if brand in name_ar.lower():
        return True, brand
    # known aliases
    for alias in AR_BRAND_ALIASES.get(brand, []):
        if _norm_ar(alias) in ar:
            return True, brand
    # phonetic/substring fallback (conservative): check if any arabic token skeleton contains brand skeleton
    brand_key = _phonetic_key_en(brand)
    if len(brand_key) < 3:
        return True, brand
    ar_tokens = re.split(r"\s+", ar)
    for tok in ar_tokens:
        if not tok:
            continue
        # transliteration-like rough match: brand appears as latin-ish sound in arabic token skeleton
        if brand in tok:
            return True, brand
        tk = _phonetic_key_ar(tok)
        if brand_key and (brand_key == tk or (len(brand_key) >= 4 and (brand_key in tk or tk in brand_key))):
            return True, brand
    # also try common first token alias by loose startswith
    return False, brand


def _extract_size_tokens(text: str) -> set[str]:
    t = (text or "").lower().replace("مل", "ml").replace("جم", "g")
    out = set()
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(ml|g|kg|oz|l)\b", t, re.I):
        out.add(m.group(1).lstrip('0') + m.group(2).lower())
    # shade numbers like 01, 02
    for m in re.finditer(r"\b(?:no\.?|shade|رقم)\s*([0-9]{1,3})\b", t, re.I):
        out.add("no"+m.group(1).lstrip('0'))
    return out


def _heuristic_text_issues(p: dict[str, Any]) -> list[tuple]:
    issues = []
    name_en = (p.get("name_en") or "").strip()
    name_ar = (p.get("name_ar") or "").strip()
    desc_en = (p.get("desc_en") or "").strip()
    desc_ar = (p.get("desc_ar") or "").strip()
    if not name_en:
        issues.append(("NAME_MISSING", "high", "name_en", "English name is missing", "Add English product name"))
    if not name_ar:
        issues.append(("NAME_MISSING", "high", "name_ar", "Arabic name is missing", "Add Arabic product name"))
    if name_en and name_ar:
        # numeric/size mismatch (real issue)
        en_nums = _extract_size_tokens(name_en) or set(re.findall(r"\d+(?:\.\d+)?", name_en))
        ar_nums = _extract_size_tokens(name_ar) or set(re.findall(r"\d+(?:\.\d+)?", name_ar))
        if en_nums and ar_nums and not (en_nums & ar_nums):
            issues.append(("NAME_MISMATCH_AR_EN", "high", "name", f"Size/number differs between AR and EN names ({'/'.join(sorted(en_nums))} vs {'/'.join(sorted(ar_nums))})", "Align size/shade number in both names"))

        # Brand transliteration is common (Topface -> توب فيس). 
        # Do NOT flag by rule to avoid false positives; real conflicts are handled by AI when available.
    for field, val, lang in [("desc_en", desc_en, "English"), ("desc_ar", desc_ar, "Arabic")]:
        if not val:
            issues.append(("DESC_MISSING", "high", field, f"{lang} description is missing", f"Write a clear {lang} product description"))
        elif len(val) < 30:
            issues.append(("DESC_WEAK", "medium", field, f"{lang} description is too short", f"Expand {lang} description with key benefits/use/size"))
    return issues


def run_text_checks(batch_id: int, use_ai: bool = True) -> dict[str, Any]:
    conn = get_conn()
    products = q(conn, "SELECT * FROM products WHERE batch_id=? ORDER BY id", (batch_id,))
    # duplicate description detection
    desc_map: dict[str, list[int]] = {}
    for p in products:
        for field in ("desc_en", "desc_ar"):
            v = (p.get(field) or "").strip().lower()
            if len(v) >= 40:
                desc_map.setdefault(f"{field}:{v}", []).append(p["id"])
    dup_ids = {pid for ids in desc_map.values() if len(ids) > 1 for pid in ids}

    ai_used = 0
    for p in products:
        # rule-based first
        for itype, sev, field, comment, fix in _heuristic_text_issues(p):
            _add_issue(conn, batch_id, p["id"], p["sku"], itype, sev, field, comment, fix, source="rule")
        for field in ("desc_en", "desc_ar"):
            v = (p.get(field) or "").strip().lower()
            key = f"{field}:{v}"
            if len(v) >= 40 and len(desc_map.get(key, [])) > 1:
                _add_issue(conn, batch_id, p["id"], p["sku"], "DESC_DUPLICATE", "medium", field, "Description is duplicated across multiple products", "Write a product-specific description")
            if len(v) >= 40 and _looks_generic(v):
                _add_issue(conn, batch_id, p["id"], p["sku"], "DESC_GENERIC", "medium", field, "Description looks generic/template-like", "Replace with specific benefits, ingredients, size, usage")

        # AI (optional, cached) - only when there is a reason or description is generic/missing
        desc_en = (p.get("desc_en") or "").strip()
        desc_ar = (p.get("desc_ar") or "").strip()
        needs_ai = (not desc_en) or (not desc_ar) or _looks_generic(desc_en.lower()) or _looks_generic(desc_ar.lower())
        if use_ai and has_llm() and needs_ai:
            cache_key = "txt3:" + (p.get("row_hash") or row_hash({k: p.get(k) for k in ("sku","name_en","name_ar","desc_en","desc_ar","price")}))
            cached = cache_get(conn, cache_key)
            result = cached
            if result is None:
                result = _ai_text_review(p)
                if result.get("ai") == "ok":
                    cache_set(conn, cache_key, "text", result)
                    conn.commit()
            if result.get("ai") == "ok":
                ai_used += 1
                for issue in result.get("issues", []):
                    _add_issue(conn, batch_id, p["id"], p["sku"], issue.get("type","DESC_WEAK"), issue.get("severity","medium"), issue.get("field"), issue.get("comment",""), issue.get("suggested_fix",""), source="ai", meta=issue.get("meta"))
    conn.commit()
    conn.close()
    return {"products": len(products), "ai_used": ai_used, "duplicate_desc_products": len(dup_ids)}


def _looks_generic(text: str) -> bool:
    markers = [
        "targeted skincare step", "designed to support", "easy to add to your routine",
        "منتج للعناية", "مصمم لدعم", "سهل الإضافة إلى روتينك", "خطوة مستهدفة"
    ]
    t = text.lower()
    hits = sum(1 for m in markers if m in t)
    return hits >= 2


def _ai_text_review(p: dict[str, Any]) -> dict[str, Any]:
    prompt = {
        "sku": p.get("sku"),
        "name_en": p.get("name_en"),
        "name_ar": p.get("name_ar"),
        "desc_en": p.get("desc_en"),
        "desc_ar": p.get("desc_ar"),
        "price_egp": p.get("price"),
    }
    system = (
        "You are a product QA reviewer for Egyptian e-commerce listings. Return STRICT JSON: {\"issues\":[...]}. "
        "Each issue: {type,severity,field,comment,suggested_fix}. "
        "Allowed types: NAME_MISMATCH_AR_EN,NAME_TYPO,DESC_GENERIC,DESC_WEAK,DESC_MISSING. "
        "Rules: "
        "1) NAME_MISMATCH_AR_EN only for REAL conflicts (different product/brand/size/shade). "
        "Arabic transliteration of brand names is NORMAL (Topface=توب فيس, Dragon=دراجون) - do NOT flag it. "
        "2) Flag missing/very weak/generic descriptions. "
        "3) When description is generic or weak, suggested_fix MUST contain a better replacement description in the same language (concise, specific: product type, use, size/shade if known). "
        "4) Do not invent medical claims or unknown specs."
    )
    return llm_json(system, prompt)


def _openai_json(system: str, payload: dict[str, Any]) -> dict[str, Any]:
    key = os.environ["OPENAI_API_KEY"]
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    body = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        "temperature": 0.2,
    }
    r = httpx.post("https://api.openai.com/v1/chat/completions", headers={"Authorization": f"Bearer {key}"}, json=body, timeout=60)
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    data = json.loads(content)
    data["ai"] = "ok"
    data.setdefault("issues", [])
    return data


def _anthropic_json(system: str, payload: dict[str, Any]) -> dict[str, Any]:
    key = os.environ["ANTHROPIC_API_KEY"]
    model = os.environ.get("ANTHROPIC_MODEL", "claude-3-5-haiku-latest")
    body = {
        "model": model,
        "max_tokens": 800,
        "system": system,
        "messages": [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
    }
    r = httpx.post("https://api.anthropic.com/v1/messages", headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}, json=body, timeout=60)
    r.raise_for_status()
    content = r.json()["content"][0]["text"]
    # extract JSON
    m = re.search(r"\{.*\}", content, re.S)
    data = json.loads(m.group(0) if m else content)
    data["ai"] = "ok"
    data.setdefault("issues", [])
    return data


def run_price_checks(batch_id: int, max_items: int | None = None) -> dict[str, Any]:
    conn = get_conn()
    if max_items is None:
        products = q(conn, "SELECT * FROM products WHERE batch_id=? AND price IS NOT NULL ORDER BY id", (batch_id,))
    else:
        products = q(conn, "SELECT * FROM products WHERE batch_id=? AND price IS NOT NULL ORDER BY id LIMIT ?", (batch_id, max_items))
    checked = 0
    provider = None
    has_search_key = bool(os.environ.get("SERPER_API_KEY") or os.environ.get("TAVILY_API_KEY"))
    for idx, p in enumerate(products, start=1):
        query = _price_query(p)
        if not query:
            continue
        key = "price2:" + sha256_bytes(query.lower().encode("utf-8"))
        cached = price_cache_get(conn, key, max_age_hours=24)
        if cached is None:
            if not has_search_key:
                # no point hammering ddgs for 600+ items
                cached = {"provider": "none", "items": [], "error": "No search API key configured"}
            else:
                cached = _search_price(query)
            price_cache_set(conn, key, query, cached)
        result = cached
        provider = result.get("provider") or provider
        checked += 1
        _apply_price_result(conn, batch_id, p, result)
        if idx % 25 == 0:
            conn.commit()
    conn.commit()
    conn.close()
    note = "ok"
    if provider in (None, "none"):
        note = "No market price check (configure SERPER_API_KEY or TAVILY_API_KEY in .env)."
    return {"checked": checked, "provider": provider, "note": note}


def _price_query(p: dict[str, Any]) -> str | None:
    name = (p.get("name_en") or "").strip()
    if not name:
        name = (p.get("name_ar") or "").strip()
    if not name:
        return None
    # keep meaningful tokens (brand + product + size/shade) for better matching
    name = re.sub(r"\s+", " ", name).strip()[:100]
    return f"{name} price Egypt site:amazon.eg OR site:noon.com OR site:jumia.com.eg"


def _search_price(query: str) -> dict[str, Any]:
    res = search_market(query)
    res.setdefault("items", [])
    return res


def _search_product_images(query: str) -> dict[str, Any]:
    from .providers import search_images
    res = search_images(query, limit=5)
    res.setdefault("items", [])
    return res


def _extract_price_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for it in items:
        title = it.get("title") or ""
        link = it.get("link") or ""
        snippet = it.get("snippet") or ""
        blob = " ".join([title, snippet])
        # extract EGP-like numbers
        prices = []
        for m in re.finditer(r"(?:EGP|LE|ج\.م|جم)?\s*([0-9]{2,6}(?:\.[0-9]{1,2})?)", blob, re.I):
            v = parse_price(m.group(1))
            if v and 20 <= v <= 200000:
                prices.append(v)
        # prefer plausible ones
        if prices:
            out.append({"title": title, "link": link, "price": min(prices), "all": prices[:4]})
    return out[:5]




def _ai_image_review(p: dict[str, Any], image_path: Path, web: dict[str, Any] | None = None) -> dict[str, Any]:
    system = (
        "You are a product image QA reviewer. Return STRICT JSON: {\"issues\":[...]}. "
        "Each issue: {type,severity,field,comment,suggested_fix}. "
        "Allowed types: IMG_WRONG_PRODUCT,IMG_TEXT_OVERLAY,IMG_BLURRY,IMG_BAD_ASPECT. "
        "Compare uploaded image to product name/description and any reference web image hints. "
        "Flag only clear problems: wrong product type/brand/shade cues, obvious watermark/text overlay, clearly blurry/unusable image. "
        "If image plausibly matches the named product, return no issues. Do not guess unseen details."
    )
    refs = []
    for it in (web or {}).get("items", [])[:3]:
        refs.append({"title": it.get("title"), "source": it.get("source") or it.get("link"), "imageUrl": it.get("imageUrl")})
    payload = {"sku": p.get("sku"), "name_en": p.get("name_en"), "name_ar": p.get("name_ar"), "desc_en": (p.get("desc_en") or "")[:300], "desc_ar": (p.get("desc_ar") or "")[:300], "reference_images": refs}
    return llm_json(system, payload, image_path=str(image_path))


def _openai_vision_json(system: str, payload: dict[str, Any], image_path: Path) -> dict[str, Any]:
    key = os.environ["OPENAI_API_KEY"]
    model = os.environ.get("OPENAI_VISION_MODEL", os.environ.get("OPENAI_MODEL", "gpt-4o-mini"))
    mime = "image/png" if image_path.suffix.lower() == ".png" else "image/webp" if image_path.suffix.lower() == ".webp" else "image/jpeg"
    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    body = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": [
                {"type": "text", "text": json.dumps(payload, ensure_ascii=False)},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}
            ]}
        ],
        "temperature": 0.1,
    }
    r = httpx.post("https://api.openai.com/v1/chat/completions", headers={"Authorization": f"Bearer {key}"}, json=body, timeout=90)
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    data = json.loads(content)
    data["ai"] = "ok"; data.setdefault("issues", [])
    return data


def _anthropic_vision_json(system: str, payload: dict[str, Any], image_path: Path) -> dict[str, Any]:
    key = os.environ["ANTHROPIC_API_KEY"]
    model = os.environ.get("ANTHROPIC_MODEL", "claude-3-5-haiku-latest")
    media = "image/png" if image_path.suffix.lower() == ".png" else "image/webp" if image_path.suffix.lower() == ".webp" else "image/jpeg"
    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    body = {
        "model": model,
        "max_tokens": 800,
        "system": system,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": json.dumps(payload, ensure_ascii=False)},
            {"type": "image", "source": {"type": "base64", "media_type": media, "data": b64}}
        ]}],
    }
    r = httpx.post("https://api.anthropic.com/v1/messages", headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}, json=body, timeout=90)
    r.raise_for_status()
    content = r.json()["content"][0]["text"]
    m = re.search(r"\{.*\}", content, re.S)
    data = json.loads(m.group(0) if m else content)
    data["ai"] = "ok"; data.setdefault("issues", [])
    return data

def _overall_status(issues: list[dict[str, Any]]) -> str:
    sevs = {str(i.get("severity")) for i in issues if i.get("status") != "resolved"}
    if "high" in sevs:
        return "Fix"
    if "medium" in sevs or "low" in sevs:
        return "Review"
    return "OK"


def _issues_for(product_issues: list[dict[str, Any]], fields: set[str], types: set[str] | None = None) -> list[dict[str, Any]]:
    out = []
    for i in product_issues:
        if i.get("status") == "resolved":
            continue
        if types is not None and i.get("issue_type") not in types:
            continue
        f = i.get("field") or ""
        if f in fields or (not f and types is not None):
            out.append(i)
    return out


def _field_label(field: str | None, issue_type: str = "") -> str:
    f = (field or "").lower()
    t = (issue_type or "").upper()
    if f.startswith("name") or "NAME" in t:
        return "الاسم/Name"
    if f == "price" or t.startswith("PRICE_"):
        return "السعر/Price"
    if f == "image" or t.startswith("IMG_"):
        return "الصورة/Image"
    if f.startswith("desc") or t.startswith("DESC_"):
        return "الوصف/Description"
    return "أخرى/Other"


def _fmt_issues(items: list[dict[str, Any]], with_category: bool = False) -> str:
    parts = []
    for i in items:
        msg = (i.get("comment") or i.get("issue_type") or "").strip()
        if not msg:
            continue
        if with_category:
            msg = f"[{_field_label(i.get('field'), i.get('issue_type',''))}] {msg}"
        parts.append(msg)
    # dedupe preserve order
    seen=set(); out=[]
    for p in parts:
        if p not in seen:
            seen.add(p); out.append(p)
    return " | ".join(out)


def _fmt_fixes(items: list[dict[str, Any]]) -> str:
    parts = []
    for i in items:
        msg = (i.get("suggested_fix") or "").strip()
        if msg:
            parts.append(msg)
    seen=set(); out=[]
    for p in parts:
        if p not in seen:
            seen.add(p); out.append(p)
    return " | ".join(out)

def _apply_price_result(conn, batch_id: int, p: dict[str, Any], result: dict[str, Any]) -> None:
    items = [it for it in (result.get("items") or []) if it.get("price")]
    if not items:
        # No search provider configured: skip noisy per-product errors.
        if result.get("provider") in (None, "none") and not result.get("error"):
            return
        reason = result.get("error") or "No market price found"
        if result.get("provider") in (None, "none"):
            reason = "No market price found (search API key not configured)"
        _add_issue(conn, batch_id, p["id"], p["sku"], "PRICE_UNKNOWN", "low", "price", reason, "Configure SERPER_API_KEY/TAVILY_API_KEY in .env, then rerun price check", source="price", meta=result)
        return
    prices = sorted(float(it["price"]) for it in items)
    # median is more robust than min
    mid = len(prices)//2
    market = prices[mid] if len(prices) % 2 == 1 else (prices[mid-1] + prices[mid]) / 2
    local = float(p["price"])
    diff_pct = ((local - market) / market) * 100 if market else 0
    best = min(items, key=lambda x: abs(float(x.get("price", 10**12)) - market))
    meta = {"local": local, "market": market, "diff_pct": round(diff_pct, 1), "source": best.get("link"), "provider": result.get("provider"), "samples": prices[:5]}
    if diff_pct >= 20:
        _add_issue(conn, batch_id, p["id"], p["sku"], "PRICE_HIGH", "medium", "price", f"Price is {diff_pct:.0f}% above market median ({market:.0f} EGP)", f"Review price; market median {market:.0f} EGP. Source: {best.get('link','')}", source="price", meta=meta)
    elif diff_pct <= -20:
        _add_issue(conn, batch_id, p["id"], p["sku"], "PRICE_LOW", "low", "price", f"Price is {abs(diff_pct):.0f}% below market median ({market:.0f} EGP)", f"Confirm price is intentional; market median {market:.0f} EGP. Source: {best.get('link','')}", source="price", meta=meta)
    else:
        conn.execute("UPDATE issues SET status='resolved' WHERE batch_id=? AND product_id=? AND issue_type IN ('PRICE_UNKNOWN','PRICE_HIGH','PRICE_LOW')", (batch_id, p["id"]))


def analyze_batch(batch_id: int, use_ai: bool = True, do_price: bool = True, progress_cb=None) -> dict[str, Any]:
    def _p(pct: int, msg: str):
        if progress_cb:
            try: progress_cb(pct, msg)
            except Exception: pass

    conn = get_conn()
    conn.execute("UPDATE batches SET status='analyzing' WHERE id=?", (batch_id,))
    # clear previous auto issues so reruns don't leave stale results,
    # but keep ingest-structural issues (missing/orphan) which are rechecked below as needed.
    conn.execute(
        "DELETE FROM issues WHERE batch_id=? AND (source IN ('pillow','ai','ai-vision','price') OR (source='rule' AND issue_type NOT IN ('IMG_MISSING','IMG_ORPHAN')))",
        (batch_id,),
    )
    conn.commit()
    conn.close()
    _p(20, "image checks")
    img = run_image_checks(batch_id, use_ai=use_ai)
    _p(65, "text checks")
    txt = run_text_checks(batch_id, use_ai=use_ai)
    _p(85, "price checks")
    price = run_price_checks(batch_id) if do_price else {"checked": 0}
    _p(95, "saving")
    conn = get_conn()
    counts = q(conn, "SELECT issue_type, COUNT(*) c FROM issues WHERE batch_id=? AND status!='resolved' GROUP BY issue_type ORDER BY c DESC", (batch_id,))
    total = q1(conn, "SELECT COUNT(*) c FROM issues WHERE batch_id=? AND status!='resolved'", (batch_id,))
    existing = q1(conn, "SELECT summary_json FROM batches WHERE id=?", (batch_id,)) or {}
    try:
        base = json.loads(existing.get("summary_json") or "{}")
    except Exception:
        base = {}
    if not isinstance(base, dict):
        base = {}
    base.update({"image": img, "text": txt, "price": price, "issue_counts": counts, "open_issues": (total or {}).get("c", 0)})
    conn.execute("UPDATE batches SET status='done', summary_json=? WHERE id=?", (json.dumps(base, ensure_ascii=False), batch_id))
    conn.commit()
    conn.close()
    _p(100, "done")
    return {"batch_id": batch_id, "image": img, "text": txt, "price": price, "issue_counts": counts}


def get_batch_summary(batch_id: int, include_meta: bool = False) -> dict[str, Any] | None:
    conn = get_conn()
    b = q1(conn, "SELECT * FROM batches WHERE id=?", (batch_id,))
    if not b:
        conn.close()
        return None
    products = q(conn, "SELECT * FROM products WHERE batch_id=? ORDER BY row_index, id", (batch_id,))
    issues = q(conn, "SELECT * FROM issues WHERE batch_id=? ORDER BY severity DESC, id DESC", (batch_id,))
    conn.close()
    if not include_meta:
        for p in products:
            p.pop("meta_json", None)
        for i in issues:
            i.pop("meta_json", None)
    return {"batch": b, "products": products, "issues": issues}


def _sev_fill(sev: str | None):
    s = (sev or "").lower()
    if s == "high":
        return PatternFill("solid", fgColor="FFFDECEC")  # light red
    if s == "medium":
        return PatternFill("solid", fgColor="FFFFF8E1")  # light amber
    if s == "low":
        return PatternFill("solid", fgColor="FFF1F8E9")  # light green
    return PatternFill("solid", fgColor="FFF5F5F5")


def _status_fill(status: str) -> PatternFill:
    if status == "Fix":
        return PatternFill("solid", fgColor="FFF8D7DA")
    if status == "Review":
        return PatternFill("solid", fgColor="FFFFF3CD")
    return PatternFill("solid", fgColor="FFDDEFD8")


def _max_severity(items: list[dict[str, Any]]) -> str | None:
    sevs = {str(i.get("severity")).lower() for i in items if i.get("status") != "resolved"}
    if "high" in sevs: return "high"
    if "medium" in sevs: return "medium"
    if "low" in sevs: return "low"
    return None


def _safe_comment(text: str) -> str:
    t = (text or "").strip()
    if len(t) > 3000:
        t = t[:2990] + "..."
    return t


def _style_sheet(ws, freeze: str = "A2", max_width: int = 52) -> None:
    ws.freeze_panes = freeze
    ws.sheet_view.rightToLeft = False
    thin = Side(style="thin", color="FFDDDDDD")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    max_col = ws.max_column or 1
    max_row = ws.max_row or 1
    # header
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FF1F2937")
        cell.fill = PatternFill("solid", fgColor="FFE9EEF5")
        cell.alignment = Alignment(vertical="top", wrap_text=True)
        cell.border = border
    # body
    for row in ws.iter_rows(min_row=2, max_row=max_row, min_col=1, max_col=max_col):
        for cell in row:
            cell.border = border
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            # keep existing fills (status/severity) if any
    # widths
    for col_idx in range(1, max_col + 1):
        letter = get_column_letter(col_idx)
        max_len = 0
        for row in ws.iter_rows(min_row=1, max_row=min(max_row, 200), min_col=col_idx, max_col=col_idx):
            v = row[0].value
            if v is None:
                continue
            ln = len(str(v))
            if ln > max_len:
                max_len = ln
        # heuristic minimums for known headers
        header = str(ws.cell(row=1, column=col_idx).value or "")
        min_w = 10
        if "Comment" in header or "Fix" in header or "Description" in header or "Name" in header:
            min_w = 28
        if header in ("Row", "SKU", "Price"):
            min_w = 10
        width = min(max_width, max(min_w, min(max_len + 2, max_width)))
        ws.column_dimensions[letter].width = width
    ws.auto_filter.ref = f"A1:{get_column_letter(max_col)}{max_row}" if max_row >= 1 else None


def _annotate_original_sheet(ws, products: list[dict[str, Any]], issues_by_pid: dict[int, list[dict[str, Any]]], mapping: dict[str, Any]) -> int:
    # map detected columns (0-based) to 1-based excel cols
    colmap = {}
    for k in ("name_en","name_ar","desc_en","desc_ar","price","sku"):
        v = mapping.get(k)
        if isinstance(v, int) and v >= 0:
            colmap[k] = v + 1
    # find anchor row to place headers (a row near data start)
    header_row = 1
    if products:
        header_row = max(1, min(p.get("row_index") or 1 for p in products) - 1)
    # avoid overwriting existing header if it has content; find next empty header row in our block
    # append columns after last used column
    start_col = (ws.max_column or 1) + 1
    headers = ["حالة الفحص", "خطأ الاسم", "خطأ الوصف", "خطأ الصورة", "خطأ السعر", "الحل المقترح"]
    for i, h in enumerate(headers):
        cell = ws.cell(row=header_row, column=start_col + i, value=h)
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="FFD9D9D9")
        cell.alignment = Alignment(vertical="top", wrap_text=True)

    annotated = 0
    for p in products:
        row_idx = p.get("row_index")
        if not isinstance(row_idx, int) or row_idx < 1:
            continue
        pissues = [i for i in issues_by_pid.get(p["id"], []) if i.get("status") != "resolved"]
        name_issues = _issues_for(pissues, {"name_en","name_ar","name"})
        desc_issues = _issues_for(pissues, {"desc_en","desc_ar"})
        price_issues = _issues_for(pissues, {"price"})
        image_issues = _issues_for(pissues, {"image"})
        overall = _overall_status(pissues)
        vals = [overall, _fmt_issues(name_issues, True), _fmt_issues(desc_issues, True), _fmt_issues(image_issues, True), _fmt_issues(price_issues, True), _fmt_fixes(pissues)]
        for i, val in enumerate(vals):
            cell = ws.cell(row=row_idx, column=start_col + i, value=val)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if i == 0:
                cell.fill = _status_fill(overall)
            else:
                # color by severity of the corresponding field group
                grp = [None, name_issues, desc_issues, image_issues, price_issues, pissues][i]
                sev = _max_severity(grp) if isinstance(grp, list) else None
                if sev:
                    cell.fill = _sev_fill(sev)

        # Excel cell comments on original cells (non-destructive)
        comment_targets = [
            (("name_en","name_ar","name"), name_issues),
            (("desc_en","desc_ar"), desc_issues),
            (("price",), price_issues),
        ]
        for fields, items in comment_targets:
            if not items:
                continue
            txt = _safe_comment(_fmt_issues(items, True) + ("\nFix: " + _fmt_fixes(items) if _fmt_fixes(items) else ""))
            for f in fields:
                cidx = colmap.get(f)
                if not cidx:
                    continue
                try:
                    cell = ws.cell(row=row_idx, column=cidx)
                    existing = cell.comment.text if cell.comment else ""
                    newtxt = (existing + "\n---\n" + txt).strip() if existing else txt
                    cell.comment = Comment(newtxt, "Muraqib")
                except Exception:
                    pass
        # image comment goes on SKU cell if present
        if image_issues and colmap.get("sku"):
            try:
                cell = ws.cell(row=row_idx, column=colmap["sku"])
                txt = _safe_comment(_fmt_issues(image_issues, True) + ("\nFix: " + _fmt_fixes(image_issues) if _fmt_fixes(image_issues) else ""))
                existing = cell.comment.text if cell.comment else ""
                newtxt = (existing + "\n---\n" + txt).strip() if existing else txt
                cell.comment = Comment(newtxt, "Muraqib")
            except Exception:
                pass
        annotated += 1
    return annotated


def export_batch_excel(batch_id: int) -> Path:
    data = get_batch_summary(batch_id, include_meta=True)
    if not data:
        raise ValueError("batch not found")
    batch = data["batch"]
    issues_by_pid: dict[int, list[dict[str, Any]]] = {}
    for it in data["issues"]:
        pid = it.get("product_id")
        if pid:
            issues_by_pid.setdefault(pid, []).append(it)

    counts: dict[str, int] = {}
    for it in data["issues"]:
        if it.get("status") == "resolved":
            continue
        counts[it["issue_type"]] = counts.get(it["issue_type"], 0) + 1

    summary = {}
    try:
        summary = json.loads(batch.get("summary_json") or "{}")
    except Exception:
        summary = {}
    mapping = summary.get("mapping") or {}
    source_excel = Path(batch.get("excel_path") or "") if batch.get("excel_path") else None
    used_original = False
    if source_excel and source_excel.exists():
        wb = load_workbook(source_excel)
        # pick target sheet
        target_name = None
        for p in data["products"]:
            if p.get("sheet_name"):
                target_name = p.get("sheet_name")
                break
        ws_target = wb[target_name] if target_name and target_name in wb.sheetnames else wb[wb.sheetnames[0]]
        _annotate_original_sheet(ws_target, data["products"], issues_by_pid, mapping)
        used_original = True
    else:
        wb = Workbook()
        # remove default empty sheet; we'll create structured sheets below
        wb.remove(wb.active)

    # Summary sheet (always added)
    ws_sum_name = "ملخص الفحص" if "ملخص الفحص" not in wb.sheetnames else "ملخص الفحص 2"
    ws = wb.create_sheet(ws_sum_name)
    ws.append(["Metric", "Value"])
    ws.append(["Batch", batch_id])
    ws.append(["Excel", batch.get("excel_name")])
    ws.append(["Created", batch.get("created_at")])
    ws.append(["Source preserved", "Yes" if used_original else "No"])
    ws.append(["Total products", len(data["products"])])
    ws.append(["Open issues", sum(counts.values())])
    if not used_original:
        ws.append(["Note", "Original uploaded Excel file not found; exported report only."])
    ws.append([])
    ws.append(["Issue Type", "Count"])
    for k, v in sorted(counts.items(), key=lambda x: -x[1]):
        ws.append([k, v])

    # Product Cards (main review sheet)
    ws_cards = wb.create_sheet("Product Cards")
    ws_cards.append([
        "Row","SKU","Overall Status","Product Comment (All Errors)",
        "Name EN","Name EN Comment","Name EN Suggested Fix",
        "Name AR","Name AR Comment","Name AR Suggested Fix",
        "Desc EN","Desc EN Comment","Desc EN Suggested Fix",
        "Desc AR","Desc AR Comment","Desc AR Suggested Fix",
        "Price","Price Comment","Price Suggested Fix",
        "Image File","Image Match (by)","Image Check (dims/size/blur/match)","Image Comment","Image Suggested Fix",
    ])

    for p in data["products"]:
        pid = p["id"]
        pissues = [i for i in issues_by_pid.get(pid, []) if i.get("status") != "resolved"]
        name_en_issues = _issues_for(pissues, {"name_en","name"})
        name_ar_issues = _issues_for(pissues, {"name_ar","name"})
        desc_en_issues = _issues_for(pissues, {"desc_en"})
        desc_ar_issues = _issues_for(pissues, {"desc_ar"})
        price_issues = _issues_for(pissues, {"price"})
        image_issues = _issues_for(pissues, {"image"})
        price_comment = _fmt_issues(price_issues)
        price_fix = _fmt_fixes(price_issues)
        image_name = Path(p["image_path"]).name if p.get("image_path") else "MISSING"
        img_meta = ""
        for it in image_issues:
            meta = it.get("meta_json")
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except Exception:
                    meta = None
            if isinstance(meta, dict) and meta.get("width") and meta.get("height"):
                img_meta = f" ({meta.get('width')}x{meta.get('height')}, {meta.get('size_kb','?')}KB)"
                break
        meta_match = None
        try:
            meta_match = (json.loads(p.get('meta_json') or '{}') or {}).get('image_match')
        except Exception:
            meta_match = None
        img_check = ""
        for it in image_issues:
            meta = it.get('meta_json')
            if isinstance(meta, str):
                try: meta = json.loads(meta)
                except Exception: meta = None
            if isinstance(meta, dict) and meta.get('width'):
                img_check = f"{meta.get('width')}x{meta.get('height')}px, {meta.get('size_kb','?')}KB, blur={meta.get('blur','?')}"
                break
        if not img_check and img_meta:
            img_check = img_meta.strip(' ()')
        all_comment = _fmt_issues(pissues, with_category=True)
        row_vals = [
            p.get("row_index"), p.get("sku"), _overall_status(pissues), all_comment,
            p.get("name_en"), _fmt_issues(name_en_issues), _fmt_fixes(name_en_issues),
            p.get("name_ar"), _fmt_issues(name_ar_issues), _fmt_fixes(name_ar_issues),
            p.get("desc_en"), _fmt_issues(desc_en_issues), _fmt_fixes(desc_en_issues),
            p.get("desc_ar"), _fmt_issues(desc_ar_issues), _fmt_fixes(desc_ar_issues),
            p.get("price"), price_comment, price_fix,
            image_name, meta_match or ("" if image_name=="MISSING" else "unknown"), img_check, _fmt_issues(image_issues), _fmt_fixes(image_issues),
        ]
        ws_cards.append(row_vals)
        r = ws_cards.max_row
        status = row_vals[2]
        ws_cards.cell(row=r, column=3).fill = _status_fill(str(status))
        # color comment/fix cells when there are issues
        # columns: 6-7 name_en, 9-10 name_ar, 12-13 desc_en, 15-16 desc_ar, 18-19 price, 23-24 image
        groups = [(6,7,name_en_issues),(9,10,name_ar_issues),(12,13,desc_en_issues),(15,16,desc_ar_issues),(18,19,price_issues),(23,24,image_issues)]
        for cmt_col, fix_col, grp in groups:
            sev = _max_severity(grp)
            if sev:
                ws_cards.cell(row=r, column=cmt_col).fill = _sev_fill(sev)
                ws_cards.cell(row=r, column=fix_col).fill = _sev_fill(sev)

    # Raw issues sheet
    ws2 = wb.create_sheet("Issues")
    ws2.append(["Row","SKU", "Severity", "Type", "Field", "Comment", "Suggested Fix", "Source", "Status"])
    row_by_pid = {p["id"]: p.get("row_index") for p in data["products"]}
    for it in data["issues"]:
        ws2.append([row_by_pid.get(it.get("product_id")), it.get("sku"), it.get("severity"), it.get("issue_type"), it.get("field"), it.get("comment"), it.get("suggested_fix"), it.get("source"), it.get("status")])
        rr = ws2.max_row
        sev = str(it.get("severity") or "")
        if sev:
            ws2.cell(row=rr, column=3).fill = _sev_fill(sev)

    # Raw products sheet (no local absolute paths)
    products_sheet_name = "Products List" if "Products" in wb.sheetnames else "Products"
    ws3 = wb.create_sheet(products_sheet_name)
    ws3.append(["Row", "SKU", "Name EN", "Name AR", "Desc EN", "Desc AR", "Price", "Image File", "Issue Count"])
    issue_count: dict[int, int] = {}
    for it in data["issues"]:
        pid = it.get("product_id")
        if pid and it.get("status") != "resolved":
            issue_count[pid] = issue_count.get(pid, 0) + 1
    for p in data["products"]:
        ws3.append([p.get("row_index"), p.get("sku"), p.get("name_en"), p.get("name_ar"), p.get("desc_en"), p.get("desc_ar"), p.get("price"), (Path(p["image_path"]).name if p.get("image_path") else None), issue_count.get(p["id"], 0)])

    # formatting (only report sheets; don't restyle original source sheet)
    report_sheet_names = {"Product Cards", "Issues", products_sheet_name, ws_sum_name}
    for name in wb.sheetnames:
        wsx = wb[name]
        if name not in report_sheet_names:
            # original/source sheet: keep original formatting, just ensure top freeze
            try:
                wsx.freeze_panes = "A2"
            except Exception:
                pass
            continue
        _style_sheet(wsx)
        if name == "Product Cards":
            widths = {"A":8,"B":14,"C":14,"D":45,"E":28,"F":35,"G":35,"H":28,"I":35,"J":35,"K":34,"L":35,"M":35,"N":34,"O":35,"P":35,"Q":10,"R":30,"S":30,"T":20,"U":16,"V":28,"W":35,"X":35}
            for col,w in widths.items(): wsx.column_dimensions[col].width = w
        elif name == "Issues":
            widths = {"A":8,"B":14,"C":10,"D":20,"E":12,"F":50,"G":45,"H":12,"I":10}
            for col,w in widths.items(): wsx.column_dimensions[col].width = w
        elif name == products_sheet_name:
            widths = {"A":8,"B":14,"C":30,"D":30,"E":45,"F":45,"G":10,"H":22,"I":10}
            for col,w in widths.items(): wsx.column_dimensions[col].width = w
        elif name.startswith("ملخص"):
            wsx.column_dimensions["A"].width = 24
            wsx.column_dimensions["B"].width = 60

    # move report sheets to front for convenience (keep original sheet too)
    names = wb.sheetnames
    front = [n for n in ["Product Cards", "Issues", products_sheet_name, ws_sum_name] if n in names]
    rest = [n for n in names if n not in front]
    wb._sheets = [wb[n] for n in front + rest]

    base = Path(batch.get("excel_name") or f"batch_{batch_id}.xlsx").stem
    safe_base = re.sub(r"[^A-Za-z0-9._\-\u0600-\u06FF ]+", "_", base).strip() or f"batch_{batch_id}"
    out = UPLOADS / f"{safe_base}_audited.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out
