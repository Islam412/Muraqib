import hashlib
import json
import re
from pathlib import Path
from typing import Any

AR_RE = re.compile(r"[\u0600-\u06FF]")
EN_RE = re.compile(r"[A-Za-z]")
SKU_RE = re.compile(r"^[A-Z]{2,}[A-Z0-9_-]{2,}\d{2,}$")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_sku(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.lower() == "none":
        return None
    s = s.upper()
    s = re.sub(r"\s+", "", s)
    return s or None


def looks_like_sku(value: Any) -> bool:
    s = normalize_sku(value)
    if not s:
        return False
    if SKU_RE.match(s):
        return True
    # fallback: alnum token with letters and digits, len 5-30
    return bool(re.match(r"^[A-Z0-9_-]{5,30}$", s) and any(c.isalpha() for c in s) and any(c.isdigit() for c in s))


def text_stats(value: Any) -> dict[str, Any]:
    s = "" if value is None else str(value).strip()
    return {
        "text": s,
        "len": len(s),
        "has_ar": bool(AR_RE.search(s)),
        "has_en": bool(EN_RE.search(s)),
        "digit_ratio": (sum(c.isdigit() for c in s) / len(s)) if s else 0.0,
    }


def parse_price(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        if v <= 0 or v > 10_000_000:
            return None
        return v
    s = str(value).strip()
    if not s:
        return None
    s = s.replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    if v <= 0 or v > 10_000_000:
        return None
    return v


def row_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return sha256_bytes(raw.encode("utf-8"))
