from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from .utils import looks_like_sku, normalize_sku, parse_price, row_hash, sha256_file, text_stats

# ---------------------------------------------------------------------------
# Header / column detection
# ---------------------------------------------------------------------------

AR = "\u0600-\u06FF"


def _norm_header(value: Any) -> str:
    s = "" if value is None else str(value).lower().strip()
    s = re.sub(r"[^a-z0-9" + AR + "]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


_STRONG = "strong"
_WEAK = "weak"


def _header_match(norm: str) -> dict[str, str]:
    """Return {canonical_field: strong|weak} for a normalized header string."""
    if not norm:
        return {}
    t = set(norm.split())
    out: dict[str, str] = {}

    def has(*words: str) -> bool:
        return all(w in t or w in norm for w in words)

    # SKU / code
    if t & {"sku", "code", "barcode", "itemcode"} or norm in {"sku", "code"}:
        out["sku"] = _STRONG if t & {"sku"} else _WEAK
    elif ({"product", "id"} <= t) is False and ("sku" in norm or "رمز" in norm or "كود" in norm or "باركود" in norm):
        out["sku"] = _WEAK

    # sale / price (specific before generic price)
    if ("sale" in t or "discount" in t or "offer" in t) and ({"price"} & t or "السعر" in norm or "سعر" in norm):
        out["sale_price"] = _STRONG
    elif ("sale" in t and ({"has"} & t or {"is"} & t or {"on"} & t)) or norm in {"onsale"}:
        out["has_sale"] = _STRONG
    if ("cost" not in t) and (("price" in t and not ({"sale", "discount", "offer", "old"} & t)) or "السعر" in norm or (
        "سعر" in norm and "خصم" not in norm and "قديم" not in norm
    )):
        out["price"] = _STRONG if ("price" in t or "السعر" in norm) else _WEAK

    # short descriptions before long descriptions
    is_desc = bool({"description", "desc", "details", "detail"} & t) or "وصف" in norm
    if is_desc and ({"short", "brief"} & t or "short" in norm or "مختصر" in norm):
        if ({"en", "english"} & t) or "انجليز" in norm or "إنجليز" in norm:
            out["short_desc_en"] = _STRONG
        if ({"ar", "arabic"} & t) or "عرب" in norm:
            out["short_desc_ar"] = _STRONG

    if is_desc and "short_desc_en" not in out and "short_desc_ar" not in out:
        long_en = ({"en", "english"} & t) or "انجليز" in norm or "إنجليز" in norm
        long_ar = ({"ar", "arabic"} & t) or "عرب" in norm
        if long_en:
            out["desc_en"] = _STRONG
        elif long_ar:
            out["desc_ar"] = _STRONG
        elif not long_en and not long_ar:
            out["desc_en"] = _WEAK

    # names
    is_name = bool({"name", "title"} & t) or "اسم" in norm or "الاسم" in norm
    if is_name and "short_desc_en" not in out and "short_desc_ar" not in out:
        en = ({"en", "english"} & t) or "انجليز" in norm or "إنجليز" in norm
        ar = ({"ar", "arabic"} & t) or "عرب" in norm
        if en:
            out["name_en"] = _STRONG
        elif ar:
            out["name_ar"] = _STRONG
        elif not en and not ar:
            out["name_en"] = _WEAK

    return out


def _detect_header(rows: list[list[Any]], scan: int = 80) -> tuple[int | None, dict[str, int], dict[str, float]]:
    """Pick the row that looks most like a header. Returns (row_pos, mapping, scores)."""
    best_pos = None
    best_map: dict[str, int] = {}
    best_scores: dict[str, float] = {}
    best_score = 0.0
    limit = min(len(rows), scan)
    for pos in range(limit):
        row = rows[pos]
        mapping: dict[str, int] = {}
        score = 0.0
        for col, value in enumerate(row):
            norm = _norm_header(value)
            if not norm or len(norm) > 40:
                continue
            hits = _header_match(norm)
            for field, strength in hits.items():
                if field in mapping:
                    continue
                mapping[field] = col
                score += 3.0 if strength == _STRONG else 1.0
        # a header row must identify at least two fields OR a strong sku + one text field
        if len(mapping) >= 2 and score > best_score:
            best_score = score
            best_pos = pos
            best_map = mapping
            best_scores = {"score": score}
    if best_score < 3.0:
        return None, {}, {}
    return best_pos, best_map, best_scores


def _col_stats(rows: list[list[Any]], ncols: int) -> list[dict[str, float]]:
    nrows = max(1, len(rows))
    stats: list[dict[str, float]] = []
    for i in range(ncols):
        values = [r[i] for r in rows if i < len(r) and r[i] is not None and str(r[i]).strip() != ""]
        total = len(values)
        ar = en = mixed = numeric = skuish = 0
        lens = 0
        uniq = set()
        for v in values:
            st = text_stats(v)
            if st["has_ar"] and st["has_en"]:
                mixed += 1
            elif st["has_ar"]:
                ar += 1
            elif st["has_en"]:
                en += 1
            if parse_price(v) is not None and not st["has_en"]:
                numeric += 1
            if looks_like_sku(v):
                skuish += 1
            lens += st["len"]
            uniq.add(str(v).strip().lower())
        stats.append(
            {
                "non_empty": total,
                "ratio": total / nrows,
                "ar": ar / total if total else 0.0,
                "en": en / total if total else 0.0,
                "mixed": mixed / total if total else 0.0,
                "numeric": numeric / total if total else 0.0,
                "sku": skuish / total if total else 0.0,
                "uniq": (len(uniq) / total) if total else 0.0,
                "avg_len": (lens / total) if total else 0.0,
            }
        )
    return stats


def _content_pick(stats: list[dict[str, float]], used: set[int], kind: str) -> int | None:
    best_i = None
    best_s = 0.0
    for i, s in enumerate(stats):
        if i in used or s["non_empty"] == 0:
            continue
        if kind == "sku":
            score = s["sku"] * 4 + s["uniq"] * 2 + (1.0 if s["ratio"] > 0.9 else 0.0)
            score -= s["numeric"] * 1.5
        elif kind == "price":
            score = s["numeric"] * 4 + s["ratio"]
            score -= s["sku"] * 3
        elif kind in ("name_en", "desc_en"):
            score = (s["en"] + s["mixed"] * 0.5) * s["ratio"]
            score += 1.5 if 0 < s["avg_len"] <= 140 else 0.0
            if kind == "name_en":
                score += 1.0 if 3 <= s["avg_len"] <= 90 else -1.0
            else:
                score += 1.0 if s["avg_len"] > 55 else -1.0
            score -= s["numeric"] * 2
        elif kind in ("name_ar", "desc_ar"):
            score = (s["ar"] + s["mixed"] * 0.7) * s["ratio"]
            score += 1.5 if 0 < s["avg_len"] <= 180 else 0.0
            if kind == "name_ar":
                score += 1.0 if 2 <= s["avg_len"] <= 100 else -1.0
            else:
                score += 1.0 if s["avg_len"] > 40 else -1.0
            score -= s["numeric"] * 2
        elif kind == "sale_price":
            score = s["numeric"] * 2 + s["ratio"] * 0.5
            score -= s["sku"] * 3
        elif kind == "has_sale":
            score = s["ratio"] if (s["numeric"] + s["uniq"]) and s["avg_len"] <= 4 else 0.0
        else:
            score = 0.0
        if score > best_s:
            best_s = score
            best_i = i
    threshold = 0.8 if kind in ("name_en", "name_ar", "desc_en", "desc_ar") else 1.0
    return best_i if best_s >= threshold else None


def detect_mapping(data_rows: list[list[Any]], header_map: dict[str, int] | None = None) -> tuple[dict[str, int | None], dict[str, float]]:
    """Combine header hints with content validation. Generic: no column letters/brands."""
    ncols = max((len(r) for r in data_rows), default=0)
    stats = _col_stats(data_rows, ncols)
    mapping: dict[str, int | None] = {
        k: None for k in ("sku", "name_en", "name_ar", "desc_en", "desc_ar", "price", "sale_price", "has_sale", "short_desc_en", "short_desc_ar")
    }
    used: set[int] = set()
    header_map = header_map or {}

    order = ["sku", "price", "sale_price", "has_sale", "name_en", "name_ar", "desc_en", "desc_ar", "short_desc_en", "short_desc_ar"]
    # Header hints first, but refuse a header column that is essentially empty.
    for field in order:
        col = header_map.get(field)
        if col is None or col >= ncols or col in used:
            continue
        if stats[col]["ratio"] < 0.1 and stats[col]["non_empty"] < 3:
            continue
        mapping[field] = col
        used.add(col)

    # Fill by content.
    for field in order:
        if mapping.get(field) is not None:
            continue
        col = _content_pick(stats, used, field)
        if col is not None:
            mapping[field] = col
            used.add(col)

    # Pair fallbacks: if name_ar missing but desc_ar found and name_ar empty, and vice versa.
    if mapping["name_ar"] is None and mapping["desc_ar"] is not None:
        # Only if there is a second arabic-ish column.
        candidates = [i for i, s in enumerate(stats) if i not in used and (s["ar"] + s["mixed"] * 0.7) * s["ratio"] > 0.5]
        if candidates:
            mapping["name_ar"] = min(candidates, key=lambda i: stats[i]["avg_len"])
            used.add(mapping["name_ar"])
    if mapping["name_en"] is None and mapping["desc_en"] is not None:
        candidates = [i for i, s in enumerate(stats) if i not in used and (s["en"] + s["mixed"] * 0.5) * s["ratio"] > 0.5]
        if candidates:
            mapping["name_en"] = min(candidates, key=lambda i: stats[i]["avg_len"])
            used.add(mapping["name_en"])

    confidence = {}
    for field, col in mapping.items():
        if col is None:
            confidence[field] = 0.0
        elif field in header_map and header_map[field] == col:
            confidence[field] = 1.0
        else:
            confidence[field] = round(min(0.95, max(0.2, stats[col]["ratio"])), 2)
    return mapping, confidence


# ---------------------------------------------------------------------------
# Safe formula evaluation
# ---------------------------------------------------------------------------

_ALLOWED_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Mod,
    ast.Pow,
    ast.UAdd,
    ast.USub,
    ast.Constant,
)


def safe_eval_formula(formula: Any) -> float | None:
    """Evaluate simple arithmetic formulas like '=19870/2'. Refuse refs/names."""
    if not isinstance(formula, str):
        return None
    s = formula.strip()
    if not s.startswith("="):
        return None
    expr = s[1:].strip()
    if not expr or not re.fullmatch(r"[0-9eE\.\+\-\*/%\(\)\s]+", expr):
        return None
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            return None
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            return None
    try:
        value = eval(compile(tree, "<formula>", "eval"), {"__builtins__": {}}, {})
    except Exception:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _cell_value(cached: Any, raw: Any) -> Any:
    if cached is not None:
        return cached
    if isinstance(raw, str) and raw.startswith("="):
        evaluated = safe_eval_formula(raw)
        if evaluated is not None:
            return evaluated
        return None
    return raw


# ---------------------------------------------------------------------------
# Excel reading
# ---------------------------------------------------------------------------

def _iter_rows_with_values(path: Path, sheet_name: str):
    wb_vals = load_workbook(path, read_only=True, data_only=True)
    wb_raw = load_workbook(path, read_only=True, data_only=False)
    try:
        ws_vals = wb_vals[sheet_name]
        ws_raw = wb_raw[sheet_name]
        for vals_row, raw_row in zip(ws_vals.iter_rows(values_only=True), ws_raw.iter_rows(values_only=True)):
            width = max(len(vals_row), len(raw_row))
            out = []
            raw_out = []
            for i in range(width):
                cv = vals_row[i] if i < len(vals_row) else None
                rv = raw_row[i] if i < len(raw_row) else None
                out.append(_cell_value(cv, rv))
                raw_out.append(rv)
            yield out, raw_out
    finally:
        wb_vals.close()
        wb_raw.close()


def _pick_sheet(path: Path) -> str:
    wb = load_workbook(path, read_only=True)
    try:
        best = wb.sheetnames[0]
        best_nonempty = -1
        for name in wb.sheetnames:
            ws = wb[name]
            count = 0
            for row in ws.iter_rows(values_only=True):
                if any(v is not None and str(v).strip() != "" for v in row):
                    count += 1
                    if count > 50:
                        break
            if count > best_nonempty:
                best_nonempty = count
                best = name
        return best
    finally:
        wb.close()


def read_excel(path: Path, max_rows: int | None = None, mapping_override: dict[str, Any] | None = None) -> dict[str, Any]:
    sheet_name = _pick_sheet(path)
    raw_rows: list[tuple[int, list[Any], list[Any]]] = []
    for idx, (vals, raws) in enumerate(_iter_rows_with_values(path, sheet_name), start=1):
        if not any(v is not None and str(v).strip() != "" for v in vals):
            continue
        raw_rows.append((idx, vals, raws))
        if max_rows is not None and len(raw_rows) >= max_rows:
            break

    row_lists = [r for _, r, _ in raw_rows]
    header_pos, header_map, _ = _detect_header(row_lists)
    if header_pos is not None:
        headers = [("" if v is None else str(v).strip()) for v in row_lists[header_pos]]
        data_pairs = raw_rows[header_pos + 1:]
    else:
        headers = []
        data_pairs = raw_rows

    data_rows = [r for _, r, _ in data_pairs]
    # Limit the sample used for scoring (enough for stable stats).
    sample = data_rows[:500]
    mapping, confidence = detect_mapping(sample, header_map)
    ncols = max((len(r) for r in sample), default=0)
    if mapping_override:
        for field in list(mapping):
            if field not in mapping_override:
                continue
            value = mapping_override[field]
            try:
                idx = int(value) if value is not None and str(value).strip() != "" else None
            except (TypeError, ValueError):
                continue
            mapping[field] = idx if idx is not None and 0 <= idx < ncols else None
            confidence[field] = 1.0 if mapping[field] is not None else 0.0

    if not headers:
        ncols = max((len(r) for r in sample), default=0)
        headers = [f"col_{i + 1}" for i in range(ncols)]

    products: list[dict[str, Any]] = []
    for row_index, vals, raws in data_pairs:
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
        family = _looks_like_header_row(vals) if not headers else False
        if family:
            continue
        if not sku and not (name_en or name_ar):
            continue
        if sku and sku.lower() in {"sku", "code", "item", "itemcode", "productid"}:
            continue

        price = parse_price(get("price"))
        sale_price = parse_price(get("sale_price"))
        has_sale_raw = get("has_sale")
        has_sale = _parse_bool(has_sale_raw)

        extra: dict[str, Any] = {}
        for i, v in enumerate(vals):
            key = headers[i] if i < len(headers) and headers[i] else f"col_{i + 1}"
            if v is None or str(v).strip() == "":
                continue
            extra[key] = v

        formulas: dict[str, str] = {}
        for field in ("price", "sale_price", "has_sale"):
            ci = mapping.get(field)
            if ci is not None and ci < len(raws):
                rv = raws[ci]
                if isinstance(rv, str) and rv.startswith("="):
                    formulas[field] = rv

        payload = {
            "row_index": row_index,
            "sheet_name": sheet_name,
            "sku": sku,
            "name_en": (str(name_en).strip() if name_en is not None else None) or None,
            "name_ar": (str(name_ar).strip() if name_ar is not None else None) or None,
            "desc_en": (str(desc_en).strip() if desc_en is not None else None) or None,
            "desc_ar": (str(desc_ar).strip() if desc_ar is not None else None) or None,
            "price": price,
            "sale_price": sale_price,
            "has_sale": has_sale,
            "extra": extra,
            "formulas": formulas,
        }
        payload["row_hash"] = row_hash({k: payload[k] for k in ("sku", "name_en", "name_ar", "desc_en", "desc_ar", "price", "sale_price", "has_sale")})
        products.append(payload)

    return {
        "mapping": mapping,
        "mapping_confidence": confidence,
        "header_row": raw_rows[header_pos][0] if header_pos is not None else None,
        "headers": headers,
        "sheet_name": sheet_name,
        "products": products,
        "total_rows_read": len(raw_rows),
        "products_detected": len(products),
        "excel_hash": sha256_file(path),
    }


def _parse_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s in {"1", "true", "yes", "y", "on", "active"}:
        return True
    if s in {"0", "false", "no", "n", "off", ""}:
        return False
    return None


def _looks_like_header_row(vals: list[Any]) -> bool:
    hits = 0
    for v in vals:
        norm = _norm_header(v)
        if norm and _header_match(norm):
            hits += 1
    return hits >= 3


# ---------------------------------------------------------------------------
# Images: SKU grouping with _1/_2 variants
# ---------------------------------------------------------------------------

_IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def _image_group_key(stem: str) -> str | None:
    s = stem.strip()
    if not s:
        return None
    base = re.sub(r"_\d+$", "", s)
    return normalize_sku(base) or normalize_sku(s)


def index_images(image_paths: list[Path]) -> dict[str, Any]:
    by_sku: dict[str, dict[str, Any]] = {}
    items: list[dict[str, Any]] = []
    for p in image_paths:
        if p.suffix.lower() not in _IMG_EXTS:
            continue
        stem = p.stem
        group = _image_group_key(stem)
        info = {
            "path": str(p),
            "name": p.name,
            "stem": stem,
            "sku": group,
            "hash": sha256_file(p),
            "is_variant": bool(re.search(r"_\d+$", stem)),
        }
        items.append(info)
        if not group:
            continue
        entry = by_sku.setdefault(group, {"sku": group, "images": []})
        entry["images"].append(info)

    # deterministic order: base file first, then _1, _2, ...
    for entry in by_sku.values():
        entry["images"].sort(key=lambda it: (it["is_variant"], it["name"].lower()))
        entry["path"] = entry["images"][0]["path"]
        entry["hash"] = entry["images"][0]["hash"]
    return {"by_sku": by_sku, "items": items}


def images_for_product(product: dict[str, Any], image_index: dict[str, Any]) -> list[dict[str, Any]]:
    by_sku = image_index.get("by_sku", {})
    sku = normalize_sku(product.get("sku"))
    if sku and sku in by_sku:
        return list(by_sku[sku]["images"])
    # filename-contains-SKU fallback (e.g. "foo SCST1009 bar.jpeg")
    if sku:
        found = [it for it in image_index.get("items", []) if sku.lower() in it["name"].lower() and not it["is_variant"]]
        if found:
            return found[:1]
    # name-based fallback
    return _match_by_name(product, image_index)


def match_image_for_product(product: dict[str, Any], image_index: dict[str, Any], used_image_paths: set[str] | None = None) -> tuple[dict[str, Any] | None, str | None]:
    """Backward-compatible single-image matcher."""
    images = images_for_product(product, image_index)
    if not images:
        return None, None
    return images[0], "sku" if normalize_sku(product.get("sku")) in image_index.get("by_sku", {}) else "name"


def _norm_name(s: str | None) -> str:
    s = (s or "").lower().strip()
    s = re.sub("[" + AR + "]", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _match_by_name(product: dict[str, Any], image_index: dict[str, Any]) -> list[dict[str, Any]]:
    name_en = _norm_name(product.get("name_en"))
    if not name_en:
        return []
    tokens = [t for t in name_en.split() if len(t) >= 3]
    nums = re.findall(r"\d+", name_en)
    best = None
    best_score = 0
    for it in image_index.get("items", []):
        if it.get("is_variant"):
            continue
        hay = _norm_name(it.get("stem"))
        if not hay:
            continue
        if nums and not any(n in hay for n in nums):
            continue
        score = sum(1 for t in tokens if t in hay)
        for n in nums:
            if n in hay:
                score += 2
        if score > best_score:
            best_score = score
            best = it
    min_score = max(3, min(6, len(tokens) + len(nums)))
    return [best] if best and best_score >= min_score else []
