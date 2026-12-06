from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from .utils import looks_like_sku, normalize_sku, parse_price, row_hash, sha256_file, text_stats


def _header_hints(rows: list[list[Any]]) -> dict[str, int | None]:
    hints: dict[str, int | None] = {"sku": None, "name_en": None, "name_ar": None, "desc_en": None, "desc_ar": None, "price": None}
    patterns = {
        "sku": [r"\bsku\b", r"\bcode\b", r"رمز", r"كود", r"الصنف"],
        "name_en": [r"name\s*en", r"english\s*name", r"product\s*name\s*en", r"\bname\b", r"اسم.*انج"],
        "name_ar": [r"name\s*ar", r"arabic\s*name", r"product\s*name\s*ar", r"اسم.*عرب", r"الاسم"],
        "desc_en": [r"desc.*en", r"description\s*en", r"english\s*desc", r"\bdescription\b", r"وصف.*انج"],
        "desc_ar": [r"desc.*ar", r"description\s*ar", r"arabic\s*desc", r"وصف.*عرب", r"الوصف"],
        "price": [r"\bprice\b", r"السعر", r"سعر", r"egp"],
    }
    for r in rows[:120]:
        for i, v in enumerate(r):
            if v is None:
                continue
            s = str(v).strip().lower()
            if not s or len(s) > 60:
                continue
            for key, pats in patterns.items():
                if hints[key] is not None:
                    continue
                if any(re.search(p, s, re.I) for p in pats):
                    # avoid generic "name" stealing desc columns badly; basic guard
                    hints[key] = i
        if sum(1 for v in hints.values() if v is not None) >= 4:
            break
    return hints


def _score_columns(rows: list[list[Any]]) -> dict[str, int | None]:
    # rows: list of row values (by column index 0-based)
    max_cols = max((len(r) for r in rows), default=0)
    scores = {
        "sku": [0.0] * max_cols,
        "name_en": [0.0] * max_cols,
        "name_ar": [0.0] * max_cols,
        "desc_en": [0.0] * max_cols,
        "desc_ar": [0.0] * max_cols,
        "price": [0.0] * max_cols,
    }
    for r in rows:
        for i in range(max_cols):
            v = r[i] if i < len(r) else None
            if v is None or str(v).strip() == "":
                continue
            st = text_stats(v)
            p = parse_price(v)
            sku = normalize_sku(v)
            if looks_like_sku(v):
                scores["sku"][i] += 2.0
                if sku and len(sku) <= 16:
                    scores["sku"][i] += 0.5
            if p is not None and not looks_like_sku(v):
                # prices are usually short numeric
                if len(str(v).strip()) <= 10:
                    scores["price"][i] += 2.0
                else:
                    scores["price"][i] += 0.5
            if st["has_en"] and not st["has_ar"]:
                if 10 <= st["len"] <= 90:
                    scores["name_en"][i] += 1.5
                if st["len"] > 90:
                    scores["desc_en"][i] += 2.0
                elif st["len"] > 35:
                    scores["desc_en"][i] += 0.5
            if st["has_ar"] and not st["has_en"]:
                if 6 <= st["len"] <= 90:
                    scores["name_ar"][i] += 1.5
                if st["len"] > 60:
                    scores["desc_ar"][i] += 2.0
                elif st["len"] > 25:
                    scores["desc_ar"][i] += 0.5
            # mixed text: slight penalty for name-only slots
            if st["has_ar"] and st["has_en"]:
                if st["len"] > 60:
                    scores["desc_en"][i] += 0.2
                    scores["desc_ar"][i] += 0.2

    # dynamic threshold for small files
    non_empty = sum(1 for r in rows for v in r if v is not None and str(v).strip() != "")
    min_score = 1.5 if non_empty < 80 else 5.0

    def pick(key: str, used: set[int], min_s: float = min_score) -> int | None:
        best_i = None
        best_s = min_s
        for i, s in enumerate(scores[key]):
            if i in used:
                continue
            if s > best_s:
                best_s = s
                best_i = i
        return best_i

    used: set[int] = set()
    mapping: dict[str, int | None] = {k: None for k in scores}

    # header hints first (strong signal for small/structured sheets)
    hints = _header_hints(rows)
    for key in ["sku", "price", "name_en", "name_ar", "desc_en", "desc_ar"]:
        idx = hints.get(key)
        if idx is not None and 0 <= idx < max_cols and idx not in used:
            mapping[key] = idx
            used.add(idx)

    # fill remaining by content score
    for key in ["sku", "price", "name_en", "name_ar", "desc_en", "desc_ar"]:
        if mapping[key] is not None:
            continue
        idx = pick(key, used)
        mapping[key] = idx
        if idx is not None:
            used.add(idx)

    # fallback heuristics when price/name not found: try to infer by content type
    if mapping["price"] is None:
        # numeric-ish column not sku
        for i, s in enumerate(scores["price"]):
            if i not in used and s > 0:
                mapping["price"] = i
                used.add(i)
                break
    return mapping


def read_excel(path: Path, max_rows: int | None = None) -> dict[str, Any]:
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    # collect non-empty rows as raw lists
    raw_rows: list[tuple[int, list[Any]]] = []
    for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
        vals = list(row)
        if not any(v is not None and str(v).strip() != "" for v in vals):
            continue
        raw_rows.append((idx, vals))
        if max_rows is not None and len(raw_rows) >= max_rows:
            break
    wb.close()

    sample = [r for _, r in raw_rows[:300]]
    mapping = _score_columns(sample)
    # fallback: common Cosmo layout (B sku, C en name, D ar name, F en desc, G ar desc, M price)
    if mapping.get("sku") is not None and mapping.get("name_en") is None and mapping.get("name_ar") is None:
        max_cols = max((len(r) for r in sample), default=0)
        def has_latin(i):
            c=0
            for r in sample:
                v=r[i] if i < len(r) else None
                if v and re.search(r'[A-Za-z]', str(v)): c+=1
            return c
        def has_ar(i):
            c=0
            for r in sample:
                v=r[i] if i < len(r) else None
                if v and re.search(r'[\u0600-\u06FF]', str(v)): c+=1
            return c
        sku_i = mapping["sku"]
        candidates = [i for i in range(max_cols) if i != sku_i]
        latin_cols = [i for i in candidates if has_latin(i) >= 2]
        ar_cols = [i for i in candidates if has_ar(i) >= 2]
        def avg_len(i):
            vals=[len(str(r[i]).strip()) for r in sample if i < len(r) and r[i] is not None and str(r[i]).strip()]
            return sum(vals)/len(vals) if vals else 0
        if latin_cols:
            latin_cols_sorted = sorted(latin_cols, key=avg_len)
            mapping["name_en"] = latin_cols_sorted[0]
            if len(latin_cols_sorted) > 1:
                mapping["desc_en"] = latin_cols_sorted[-1]
        if ar_cols:
            ar_cols_sorted = sorted(ar_cols, key=avg_len)
            mapping["name_ar"] = ar_cols_sorted[0]
            if len(ar_cols_sorted) > 1:
                mapping["desc_ar"] = ar_cols_sorted[-1]

    products: list[dict[str, Any]] = []
    for row_index, vals in raw_rows:
        def get(col: str) -> Any:
            mi = mapping.get(col)
            if mi is None or mi >= len(vals):
                return None
            return vals[mi]

        sku = normalize_sku(get("sku"))
        name_en = get("name_en")
        name_ar = get("name_ar")
        desc_en = get("desc_en")
        desc_ar = get("desc_ar")
        price = parse_price(get("price"))

        # skip rows that look like noise (no sku and no names)
        if not sku and not (name_en or name_ar):
            continue
        # skip header-ish rows
        if sku and sku.lower() in {"sku", "code", "item"}:
            continue

        payload = {
            "row_index": row_index,
            "sheet_name": ws.title,
            "sku": sku,
            "name_en": (str(name_en).strip() if name_en is not None else None) or None,
            "name_ar": (str(name_ar).strip() if name_ar is not None else None) or None,
            "desc_en": (str(desc_en).strip() if desc_en is not None else None) or None,
            "desc_ar": (str(desc_ar).strip() if desc_ar is not None else None) or None,
            "price": price,
        }
        payload["row_hash"] = row_hash(payload)
        products.append(payload)

    return {
        "mapping": mapping,
        "sheet_name": ws.title,
        "products": products,
        "total_rows_read": len(raw_rows),
        "products_detected": len(products),
        "excel_hash": sha256_file(path),
    }


def _norm_name(s: str | None) -> str:
    s = (s or "").lower().strip()
    s = re.sub(r"[\u0600-\u06FF]", " ", s)  # drop arabic for latin matching key
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def index_images(image_paths: list[Path]) -> dict[str, Any]:
    by_sku: dict[str, dict[str, Any]] = {}
    items: list[dict[str, Any]] = []
    for p in image_paths:
        stem = p.stem
        sku = normalize_sku(stem)
        info = {"path": str(p), "name": p.name, "stem": stem, "sku": sku, "hash": sha256_file(p), "norm": _norm_name(stem)}
        items.append(info)
        if sku:
            entry = by_sku.get(sku)
            if entry is None:
                by_sku[sku] = {**info, "duplicates": []}
            else:
                entry.setdefault("duplicates", []).append(info)
    return {"by_sku": by_sku, "items": items}


def match_image_for_product(product: dict[str, Any], image_index: dict[str, Any], used_image_paths: set[str] | None = None) -> tuple[dict[str, Any] | None, str | None]:
    used_image_paths = used_image_paths or set()
    by_sku = image_index.get("by_sku", {})
    items = image_index.get("items", [])
    sku = normalize_sku(product.get("sku"))
    if sku and sku in by_sku:
        it = by_sku[sku]
        if it["path"] not in used_image_paths:
            return it, "sku"

    # try filename contains sku
    if sku:
        for it in items:
            if it["path"] in used_image_paths:
                continue
            if sku.lower() in it["name"].lower():
                return it, "filename_contains_sku"

    # try name-based matching (english name tokens)
    name_en = _norm_name(product.get("name_en"))
    if name_en:
        name_tokens = [t for t in name_en.split() if len(t) >= 3]
        nums = re.findall(r"\d+", name_en)
        best = None
        best_score = 0
        for it in items:
            if it["path"] in used_image_paths:
                continue
            hay = it.get("norm") or ""
            if not hay:
                continue
            score = sum(1 for t in name_tokens if t in hay)
            # bonus for number/size match
            for n in nums:
                if n and n in hay:
                    score += 2
            # require number match when product has numbers (shade/size) to avoid wrong variant
            if nums and not any(n in hay for n in nums):
                continue
            if score > best_score:
                best_score = score
                best = it
        min_score = max(3, min(6, len(name_tokens) + len(nums)))
        if best and best_score >= min_score:
            return best, "name"
    return None, None
