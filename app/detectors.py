from __future__ import annotations

import difflib
import re
import statistics
from collections import Counter, defaultdict
from typing import Any, Iterable

from .checks_images import check_image, image_stats

# ---------------------------------------------------------------------------
# Language / domain helpers (generic, no SKUs or brands hard-coded)
# ---------------------------------------------------------------------------

AR = "\u0600-\u06FF"
# Arabic letters only (no punctuation) so "BRAND، كلمة" is not flagged.
_AR_LET = r"\u0621-\u064A\u0660-\u0669\u0671-\u06D3\u06D5-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF"
_AR_PUNCT = r"\u060C\u061B\u061F"  # ، ؛ ؟
AR_LATIN_JOIN = re.compile(
    rf"(?<=[{_AR_LET}])(?=[A-Za-z0-9])"      # Arabic letter directly before Latin/digit
    rf"|(?<=[A-Za-z0-9])(?=[{_AR_LET}])"      # Latin/digit directly before Arabic letter
    rf"|(?<=[{_AR_PUNCT}])(?=[A-Za-z0-9])"    # Arabic punctuation directly before Latin/digit (missing space)
)

COLOR_ALIASES: dict[str, list[str]] = {
    "black": ["أسود", "اسود", "سوداء", "black", "blk"],
    "white": ["أبيض", "ابيض", "بيضاء", "white", "wht"],
    "blue": ["أزرق", "ازرق", "زرقاء", "blue", "blu"],
    "dark blue": ["أزرق داكن", "ازرق داكن", "أزرق غامق", "d.bLue", "dark blue", "dk blue", "navy blue"],
    "navy": ["كحلي", "navy"],
    "light blue": ["أزرق فاتح", "ازرق فاتح", "سماوي", "light blue", "lt blue", "sky blue"],
    "red": ["أحمر", "احمر", "حمراء", "red"],
    "green": ["أخضر", "اخضر", "خضراء", "green", "grn"],
    "yellow": ["أصفر", "اصفر", "صفراء", "yellow", "yel"],
    "orange": ["برتقالي", "orange", "org"],
    "grey": ["رمادي", "رمادى", "grey", "gray", "gry"],
    "beige": ["بيج", "beige"],
    "pink": ["وردي", "وردى", "pink", "pnk"],
    "purple": ["بنفسجي", "موف", "purple"],
    "brown": ["بني", "بنى", "brown", "brn"],
    "olive": ["زيتوني", "زيتونى", "olive"],
    "gold": ["ذهبي", "gold"],
    "silver": ["فضي", "silver"],
}

GENERIC_UPPER = {
    "SWIMWEAR", "SWIM", "SHORT", "SHORTS", "JEANS", "TROUSER", "TROUSERS", "PANTS", "SHIRT", "TSHIRT",
    "T", "T-SHIRT", "SWEATSHIRT", "JACKET", "COAT", "DRESS", "BAG", "SHOES", "SIZE", "MEN", "WOMEN",
    "KIDS", "KID", "NEW", "SALE", "SET", "TOP", "SKIRT", "SCARF", "BELT", "WATCH", "PERFUME", "CREAM",
    "FACE", "BODY", "ML", "L", "XL", "XXL", "XXXL", "XS", "S", "M", "AND", "THE", "WITH", "FOR",
    "OF", "BLUE", "BLACK", "WHITE", "RED", "GREEN", "YELLOW", "ORANGE", "GREY", "GRAY", "BEIGE", "PINK",
    "PURPLE", "BROWN", "OLIVE", "GOLD", "SILVER", "NAVY", "BLK", "WHT", "GRY", "BLU",
}

SIZE_WORDS = re.compile(r"\b(XXS|XS|S|M|L|XL|XXL|XXXL|2XL|3XL|4XL)\b", re.I)


def _norm(text: str | None) -> str:
    s = (text or "").strip().lower()
    s = re.sub(r"[\u200e\u200f\u202a-\u202e]", "", s)
    s = re.sub(r"\s+", " ", s)
    return s


def detect_colors(text: str | None) -> set[str]:
    t = (text or "").lower()
    found: set[str] = set()
    for canon, aliases in COLOR_ALIASES.items():
        for alias in aliases:
            if re.search(r"(?<![a-z])" + re.escape(alias.lower()) + r"(?![a-z])", t):
                found.add(canon)
                break
    return found


def _size_tokens(text: str | None) -> set[str]:
    t = (text or "").lower()
    t = t.replace("مل", "ml").replace("جم", "g").replace("لتر", "l")
    # strip abbreviations such as "S.SHIRT" / "T.BAG" so the leading letter is not a size
    t = re.sub(r"\b([a-z])\.(?=[a-z])", r"\1", t)
    out: set[str] = set()
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(ml|g|kg|oz|l)\b", t, re.I):
        out.add(f"{m.group(1)}:{m.group(2).lower()}")
    for m in re.finditer(r"(?:size|مقاس|مقاس:)\s*([a-z0-9]+)", t, re.I):
        out.add(f"size:{m.group(1).lower()}")
    for m in re.finditer(r"\b(xxs|xs|xl|xxl|xxxl|2xl|3xl|4xl)\b", t):
        out.add(f"size:{m.group(1).lower()}")
    for m in re.finditer(r"(?:shade|درجة|رقم|no\.?)\s*([0-9]{1,4})", t, re.I):
        out.add(f"num:{int(m.group(1))}")
    for m in re.finditer(r"\b(\d{2,3})\b", t):
        v = int(m.group(1))
        if 26 <= v <= 70:
            out.add(f"num:{v}")
    return out


def _body_size_tokens(tokens: set[str]) -> set[str]:
    """Only tokens that carry a real size/shade, not random numbers."""
    return {t for t in tokens if t.startswith(("size:", "ml:", "g:", "kg:", "oz:", "l:", "num:"))}


def _brands(text: str | None) -> set[str]:
    toks = re.findall(r"[A-Za-z][A-Za-z&.'-]{1,}", text or "")
    out = set()
    for tok in toks:
        clean = tok.strip(".'-&")
        if len(clean) < 2:
            continue
        if clean.upper() != clean:
            continue
        up = clean.upper()
        if up in GENERIC_UPPER:
            continue
        out.add(up)
    return out


def _finding(product: dict[str, Any], field: str | None, ftype: str, severity: str, description: str,
             evidence: str | None = None, confidence: float = 0.6, source: str = "rule",
             suggested_fix: str | None = None, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "product_id": product.get("id"),
        "sku": product.get("sku"),
        "field": field,
        "type": ftype,
        "severity": severity,
        "description": description,
        "evidence": evidence,
        "confidence": confidence,
        "source": source,
        "suggested_fix": suggested_fix,
        "meta": meta or {},
    }


# ---------------------------------------------------------------------------
# Layer 1 — within-row checks
# ---------------------------------------------------------------------------

def _text_hygiene(product: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    fields = [("name_en", product.get("name_en")), ("name_ar", product.get("name_ar")),
              ("desc_en", product.get("desc_en")), ("desc_ar", product.get("desc_ar"))]
    for field, value in fields:
        text = str(value or "")
        if not text:
            continue
        m = AR_LATIN_JOIN.search(text)
        if m:
            i = m.start()
            snippet = text[max(0, i - 12): i + 15]
            out.append(_finding(product, field, "MISSING_SPACE", "low",
                                "Missing space between Arabic and Latin text",
                                evidence=f"...{snippet}...",
                                confidence=0.85,
                                suggested_fix="Insert a space at the Arabic/Latin boundary"))
        dup = re.search(r"\b(\w{2,})\s+\1\b", text, re.I)
        if dup:
            out.append(_finding(product, field, "DUPLICATE_WORD", "low",
                                f"Repeated word '{dup.group(1)}'",
                                evidence=dup.group(0), confidence=0.8,
                                suggested_fix="Remove the repeated word"))
        if re.search(r"[\u200e\u200f\u202a-\u202e]", text):
            out.append(_finding(product, field, "OTHER", "medium",
                                "Hidden bidi control characters detected (possible pasted/garbled text)",
                                evidence="unicode bidi marks", confidence=0.7,
                                suggested_fix="Re-type the text in a plain editor"))
        if re.search(r"([!?.,؛،])\1{1,}", text):
            out.append(_finding(product, field, "OTHER", "low",
                                "Repeated punctuation / stray symbols",
                                evidence=re.search(r"([!?.,؛،])\1{1,}", text).group(0),
                                confidence=0.6,
                                suggested_fix="Clean up duplicate punctuation"))
    return out


def _required_fields(product: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for field, value, sev in (
        ("name_en", product.get("name_en"), "high"),
        ("name_ar", product.get("name_ar"), "high"),
        ("desc_en", product.get("desc_en"), "medium"),
        ("desc_ar", product.get("desc_ar"), "medium"),
    ):
        if not str(value or "").strip():
            out.append(_finding(product, field, "OTHER", sev,
                                f"Required field '{field}' is empty",
                                evidence="(empty)", confidence=1.0,
                                suggested_fix=f"Fill in {field}"))
        elif len(str(value).strip()) < 12:
            out.append(_finding(product, field, "OTHER", "low",
                                f"Field '{field}' is very short",
                                evidence=str(value)[:60], confidence=0.6,
                                suggested_fix=f"Expand {field}"))
    return out


def _name_consistency(product: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    en = str(product.get("name_en") or "")
    ar = str(product.get("name_ar") or "")
    if not en or not ar:
        return out

    en_sizes = _size_tokens(en)
    ar_sizes = _size_tokens(ar)
    if en_sizes and ar_sizes:
        en_cmp = {t.replace("size:", "") for t in en_sizes}
        ar_cmp = {t.replace("size:", "") for t in ar_sizes}
        common = en_cmp & ar_cmp
        if not common and (en_cmp - ar_cmp) and (ar_cmp - en_cmp):
            out.append(_finding(product, "name", "SIZE_MISMATCH", "high",
                                "Size/shade differs between Arabic and English names",
                                evidence=f"EN={sorted(en_sizes)} AR={sorted(ar_sizes)}",
                                confidence=0.8,
                                suggested_fix="Make the size/shade identical in both names"))

    en_colors = detect_colors(en)
    ar_colors = detect_colors(ar)
    if en_colors and ar_colors and not (en_colors & ar_colors):
        out.append(_finding(product, "name", "COLOR_MISMATCH", "high",
                            "Colour differs between Arabic and English names",
                            evidence=f"EN={sorted(en_colors)} AR={sorted(ar_colors)}",
                            confidence=0.8,
                            suggested_fix="Align the colour in both names"))

    # brand: only when both sides expose a Latin brand token
    en_brands = _brands(en)
    ar_brands = _brands(ar)
    if en_brands and ar_brands and not (en_brands & ar_brands):
        out.append(_finding(product, "name", "UNVERIFIED_BRAND", "medium",
                            "Brand in the English name does not appear in the Arabic name",
                            evidence=f"EN brand={sorted(en_brands)} AR Latin={sorted(ar_brands)}",
                            confidence=0.5,
                            suggested_fix="Confirm the Arabic name refers to the same brand"))
    return out


def _name_vs_description(product: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    name = str(product.get("name_en") or "")
    for field, desc in (("desc_en", product.get("desc_en")), ("desc_ar", product.get("desc_ar"))):
        text = str(desc or "")
        if not name or not text:
            continue
        name_brands = _brands(name)
        if field == "desc_en":
            desc_brands = _brands(text)
        else:
            # Arabic description: pick Latin brand tokens if present
            desc_brands = _brands(text)
        if name_brands and desc_brands and not (name_brands & desc_brands):
            near = []
            for nb in name_brands:
                for db in desc_brands:
                    if difflib.SequenceMatcher(None, nb, db).ratio() >= 0.86:
                        near.append((nb, db))
            if near:
                variants = sorted({v for pair in near for v in pair})
                out.append(_finding(product, field, "BRAND_SPELLING", "medium",
                                    "Brand spelled differently in the description",
                                    evidence=f"name={sorted(name_brands)} description={sorted(desc_brands)}; variants={variants}",
                                    confidence=0.7,
                                    suggested_fix=f"Use one spelling consistently (e.g. '{near[0][0]}')"))
            else:
                out.append(_finding(product, field, "BRAND_MISMATCH", "high",
                                    "Brand in the description differs from the product name",
                                    evidence=f"name brand={sorted(name_brands)} description brand={sorted(desc_brands)}",
                                    confidence=0.75,
                                    suggested_fix="Rewrite the description to match the product/brand in the name"))
        if field == "desc_en":
            name_colors = detect_colors(name)
            desc_colors = detect_colors(text)
            if name_colors and desc_colors and not (name_colors & desc_colors):
                out.append(_finding(product, field, "COLOR_MISMATCH", "high",
                                    "Colour in the description differs from the product name",
                                    evidence=f"name colour={sorted(name_colors)} description colour={sorted(desc_colors)}",
                                    confidence=0.7,
                                    suggested_fix="Fix the colour in the description"))

        # Near-miss spelling of a term used in the name (e.g. TRUCKSUIT vs tracksuit).
        desc_words = re.findall(r"[A-Za-z][A-Za-z]{3,}", text)
        for nb in name_brands:
            near = [w for w in desc_words if w.upper() != nb and w.upper() not in GENERIC_UPPER
                    and difflib.SequenceMatcher(None, nb, w.upper()).ratio() >= 0.86]
            if near:
                out.append(_finding(product, field, "BRAND_SPELLING", "medium",
                                    "A term in the description is spelled differently from the name",
                                    evidence=f"name='{nb}' description variants={sorted(set(w.upper() for w in near))}",
                                    confidence=0.6,
                                    suggested_fix=f"Use one consistent spelling (e.g. '{nb}')"))
                break
    return out


def _price_consistency(product: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    price = product.get("price")
    sale = product.get("sale_price")
    has_sale = product.get("has_sale")
    if price is None:
        return out
    if has_sale is True:
        if not sale or sale <= 0:
            out.append(_finding(product, "sale_price", "SALE_INCONSISTENT", "high",
                                "Product is marked on sale but has no sale price",
                                evidence=f"has_sale=True, sale_price={sale}", confidence=0.9,
                                suggested_fix="Set a sale price or turn off the sale flag"))
        elif sale >= price:
            out.append(_finding(product, "sale_price", "SALE_INCONSISTENT", "high",
                                "Sale price is not lower than the regular price",
                                evidence=f"price={price}, sale_price={sale}", confidence=0.95,
                                suggested_fix="Set sale_price below price or remove the sale"))
    elif has_sale is False and sale and sale > 0 and sale != price:
        out.append(_finding(product, "sale_price", "SALE_INCONSISTENT", "medium",
                            "A sale price is set but the product is not marked on sale",
                            evidence=f"has_sale=False, sale_price={sale}", confidence=0.7,
                            suggested_fix="Either enable the sale or clear the sale price"))
    return out


def layer1_within_row(products: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for p in products:
        out.extend(_required_fields(p))
        out.extend(_text_hygiene(p))
        out.extend(_name_consistency(p))
        out.extend(_name_vs_description(p))
        out.extend(_price_consistency(p))
    return out


# ---------------------------------------------------------------------------
# Layer 2 — cross-row anomalies
# ---------------------------------------------------------------------------

def _robust_outliers(values: list[float]) -> tuple[float, float]:
    if len(values) < 4:
        return (float("-inf"), float("inf"))
    med = statistics.median(values)
    mad = statistics.median([abs(v - med) for v in values]) or 0
    if mad == 0:
        return (med * 0.25, med * 4)
    return (med - 4.5 * mad, med + 4.5 * mad)


def _discount(p: dict[str, Any]) -> float | None:
    price = p.get("price")
    sale = p.get("sale_price")
    if not price or not sale or sale <= 0 or sale >= price:
        return None
    return (price - sale) / price


def layer2_cross_row(products: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not products:
        return out

    prices = [p["price"] for p in products if p.get("price")]
    lo, hi = _robust_outliers([float(x) for x in prices])
    for p in products:
        price = p.get("price")
        if price and prices and (price < lo or price > hi):
            out.append(_finding(p, "price", "OTHER", "low",
                                "Price is a statistical outlier for this batch",
                                evidence=f"price={price}; batch range flagged {lo:.0f}..{hi:.0f}",
                                confidence=0.55,
                                suggested_fix="Verify the price is intentional"))

    # Formula structure inconsistency: only flag when the formula could NOT be evaluated.
    formula_rows = [p for p in products if (p.get("formulas") or {}).get("price")]
    if 0 < len(formula_rows) < len(products):
        for p in formula_rows:
            if p.get("price") is None:
                out.append(_finding(p, "price", "PRICE_FORMULA_OUTLIER", "low",
                                    "Price is stored as a formula and could not be evaluated",
                                    evidence=f"formula={p['formulas'].get('price')}",
                                    confidence=0.6, source="rule",
                                    suggested_fix="Store the final numeric price (or apply the formula consistently)"))

    # Discount policy consistency.
    discounts = [(p, _discount(p)) for p in products]
    known = [d for _, d in discounts if d is not None]
    if known:
        buckets = Counter(round(d, 2) for d in known)
        dominant = max(buckets, key=buckets.get)
        for p, d in discounts:
            if d is None:
                continue
            if d >= 0.8:
                out.append(_finding(p, "sale_price", "HIGH_DISCOUNT", "medium",
                                    f"Discount is very high ({d * 100:.0f}%)",
                                    evidence=f"price={p.get('price')}, sale_price={p.get('sale_price')}",
                                    confidence=0.7,
                                    suggested_fix="Confirm the discount is intended"))
            elif len(known) >= 6 and abs(d - dominant) > 0.2 and buckets[round(d, 2)] <= 1:
                out.append(_finding(p, "sale_price", "HIGH_DISCOUNT", "low",
                                    f"Discount ({d * 100:.0f}%) differs from the batch's usual {dominant * 100:.0f}%",
                                    evidence=f"price={p.get('price')}, sale_price={p.get('sale_price')}",
                                    confidence=0.45,
                                    suggested_fix="Review the discount for consistency"))

    # Brand / token spelling clusters (brand-position tokens from product names).
    token_rows: dict[str, list[tuple[dict[str, Any], str]]] = defaultdict(list)
    for p in products:
        for tok in _brands(str(p.get("name_en") or "")):
            token_rows[tok].append((p, tok))
    variants = list(token_rows.keys())
    clusters: list[list[str]] = []
    for i, a in enumerate(variants):
        for b in variants[i + 1:]:
            if a[0] != b[0] or abs(len(a) - len(b)) > 3:
                continue
            if difflib.SequenceMatcher(None, a, b).ratio() >= 0.86:
                placed = False
                for cluster in clusters:
                    if a in cluster or b in cluster:
                        cluster.extend([x for x in (a, b) if x not in cluster])
                        placed = True
                        break
                if not placed:
                    clusters.append([a, b])
    for cluster in clusters:
        counts = Counter()
        for var in cluster:
            counts[var] = len(token_rows.get(var, []))
        if sum(counts.values()) < 3:
            continue
        canonical = counts.most_common(1)[0][0]
        for var in cluster:
            if var == canonical:
                continue
            for p, original in token_rows.get(var, []):
                out.append(_finding(p, "name", "BRAND_SPELLING", "medium",
                                    f"'{original}' may be a misspelling of '{canonical}'",
                                    evidence=f"variants in batch: {', '.join(sorted(cluster))}; majority='{canonical}'",
                                    confidence=0.55,
                                    suggested_fix=f"Use the majority spelling '{canonical}'"))

    # Duplicate names / descriptions.
    name_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    desc_map: dict[str, list[tuple[dict[str, Any], str]]] = defaultdict(list)
    for p in products:
        n = _norm(p.get("name_en"))
        if n:
            name_map[n].append(p)
        for field in ("desc_en", "desc_ar"):
            d = _norm(p.get(field))
            if len(d) >= 40:
                desc_map[f"{field}:{d}"].append((p, field))
    for n, rows in name_map.items():
        if len(rows) > 1:
            for p in rows:
                out.append(_finding(p, "name", "OTHER", "low",
                                    f"Product name is duplicated across {len(rows)} rows",
                                    evidence=p.get("name_en"), confidence=0.9,
                                    suggested_fix="Make each product name specific (add shade/size/colour)"))
    for key, rows in desc_map.items():
        if len(rows) > 1:
            field = key.split(":", 1)[0]
            for p, _ in rows:
                out.append(_finding(p, field, "DESC_DUPLICATE", "medium",
                                    f"Description is identical to {len(rows) - 1} other product(s)",
                                    evidence=str(p.get(field))[:100], confidence=0.9,
                                    suggested_fix="Write a product-specific description"))

    # Generic/template descriptions via shared shingles.
    shingles: dict[str, set[str]] = {}
    for p in products:
        for field in ("desc_en", "desc_ar"):
            d = _norm(p.get(field))
            if len(d) < 40:
                continue
            words = d.split()
            shingles[f"{p['id']}:{field}"] = {" ".join(words[i:i + 6]) for i in range(max(0, len(words) - 5))}
    keys = list(shingles)
    for i, a in enumerate(keys):
        pa = a.split(":")[0]
        sa = shingles[a]
        if not sa:
            continue
        shared = 0
        for b in keys[i + 1:]:
            if b.split(":")[0] == pa:
                continue
            sb = shingles[b]
            if not sb:
                continue
            jac = len(sa & sb) / max(1, len(sa | sb))
            if jac >= 0.5:
                shared += 1
        if shared >= 2:
            field = a.split(":")[1]
            p = next(x for x in products if str(x["id"]) == pa)
            out.append(_finding(p, field, "DESC_GENERIC", "medium",
                                f"Description is template-like: shares phrasing with {shared} other products",
                                evidence=str(p.get(field))[:120], confidence=0.6,
                                suggested_fix="Replace with product-specific details (use, size, key features)"))
    return out


# ---------------------------------------------------------------------------
# Layer 3 — images (local, batch-relative)
# ---------------------------------------------------------------------------

def _image_paths(product: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for it in product.get("image_paths") or []:
        if isinstance(it, dict):
            if it.get("path"):
                out.append(str(it["path"]))
        elif it:
            out.append(str(it))
    if not out and product.get("image_path"):
        out.append(str(product["image_path"]))
    return out


def image_reference(products: list[dict[str, Any]]) -> dict[str, float]:
    stats = []
    for p in products:
        for path in _image_paths(p):
            s = image_stats(__import__("pathlib").Path(path))
            if s.get("exists") and s.get("width"):
                stats.append(s)
    if not stats:
        return {}
    return {
        "min_dim_median": statistics.median(min(s["width"], s["height"]) for s in stats),
        "size_kb_median": statistics.median(s.get("size_kb", 0) for s in stats),
        "aspect_median": statistics.median(s.get("aspect", 1) for s in stats),
    }


def layer3_images_local(products: list[dict[str, Any]], reference: dict[str, float] | None = None) -> tuple[list[dict[str, Any]], dict[int, list[str]]]:
    out: list[dict[str, Any]] = []
    not_checked: dict[int, list[str]] = defaultdict(list)
    ref = reference or {}
    from pathlib import Path

    for p in products:
        paths = _image_paths(p)
        if not paths:
            out.append(_finding(p, "image", "IMG_MISSING", "high",
                                "No image found for this product",
                                evidence=f"sku={p.get('sku')}", confidence=1.0,
                                suggested_fix="Upload an image named with the SKU"))
            continue
        for path in paths:
            res = check_image(Path(path), reference=ref)
            name = Path(path).name
            if not res.get("exists"):
                out.append(_finding(p, "image", "IMG_MISSING", "high",
                                    "Mapped image file is missing on disk",
                                    evidence=name, confidence=1.0,
                                    suggested_fix="Re-upload the image"))
                continue
            meta = {k: res.get(k) for k in ("width", "height", "size_kb", "blur_score", "aspect", "format")}
            meta["file"] = name
            for ftype, sev, field, desc, fix in res.get("issues", []):
                out.append(_finding(p, field, ftype, sev, desc,
                                    evidence=f"{name}: {res.get('width')}x{res.get('height')}px, {res.get('size_kb')}KB",
                                    confidence=0.8, source="pillow", suggested_fix=fix, meta=meta))
    return out, not_checked


def orphans(image_index: dict[str, Any], products: list[dict[str, Any]]) -> list[dict[str, Any]]:
    skus = {str(p.get("sku")) for p in products if p.get("sku")}
    out = []
    for group, entry in image_index.get("by_sku", {}).items():
        if group not in skus:
            first = entry["images"][0]
            out.append({
                "product_id": None,
                "sku": group,
                "field": "image",
                "type": "IMG_ORPHAN",
                "severity": "low",
                "description": f"Image has no matching product row ({len(entry['images'])} file(s))",
                "evidence": ", ".join(it["name"] for it in entry["images"][:4]),
                "confidence": 1.0,
                "source": "rule",
                "suggested_fix": "Rename the image to its SKU or add the missing product row",
                "meta": {"files": [it["name"] for it in entry["images"]]},
            })
    return out


def duplicate_images(products: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flag the same image file reused by more than one SKU (generic, no hard-coding)."""
    by_hash: dict[str, list[dict[str, Any]]] = {}
    for p in products:
        seen: set[str] = set()
        for it in p.get("image_paths") or []:
            h = (it or {}).get("hash")
            if h and h not in seen:
                seen.add(h)
                by_hash.setdefault(h, []).append(p)
    out: list[dict[str, Any]] = []
    for h, owners in by_hash.items():
        skus = [str(p.get("sku")) for p in owners if p.get("sku")]
        if len(set(skus)) < 2:
            continue
        for p in owners:
            others = [s for s in dict.fromkeys(skus) if s != str(p.get("sku"))]
            if not others:
                continue
            out.append(_finding(
                p, "image", "OTHER", "low",
                "Image file is reused by multiple products",
                evidence="same image as " + ", ".join(others[:5]),
                confidence=0.65,
                suggested_fix="Use a unique image for each SKU",
                meta={"image_hash": h[:12], "shared_with": others[:10]},
            ))
    return out
