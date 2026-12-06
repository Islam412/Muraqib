from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_TAXONOMY_PATH = Path(__file__).resolve().parent / "types.json"
with _TAXONOMY_PATH.open(encoding="utf-8") as _f:
    TAXONOMY: list[str] = json.load(_f)["types"]
TAXONOMY_SET = set(TAXONOMY)

SEVERITIES = ("high", "medium", "low", "info")
FIELD_LABELS = {
    "sku": "SKU",
    "name_en": "Name EN",
    "name_ar": "Name AR",
    "name": "Name",
    "desc_en": "Desc EN",
    "desc_ar": "Desc AR",
    "description": "Description",
    "price": "Price",
    "sale_price": "Sale price",
    "has_sale": "Has sale",
    "image": "Image",
    "batch": "Batch",
}

# Arabic labels for the UI / Excel comments.
FIELD_LABELS_AR = {
    "sku": "SKU",
    "name_en": "الاسم الإنجليزي",
    "name_ar": "الاسم العربي",
    "name": "الاسم",
    "desc_en": "الوصف الإنجليزي",
    "desc_ar": "الوصف العربي",
    "description": "الوصف",
    "price": "السعر",
    "sale_price": "سعر العرض",
    "has_sale": "حالة العرض",
    "image": "الصورة",
    "batch": "الدفعة",
}


def validate_type(ftype: str) -> str:
    return ftype if ftype in TAXONOMY_SET else "OTHER"


def normalize_finding(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate an LLM/rule finding against the schema; drop empty evidence."""
    ftype = validate_type(str(raw.get("type") or "OTHER"))
    desc = str(raw.get("description") or raw.get("comment") or "").strip()
    evidence = str(raw.get("evidence") or "").strip()
    if not desc and not evidence:
        return {}
    sev = str(raw.get("severity") or "medium").lower()
    if sev not in SEVERITIES:
        sev = "medium"
    try:
        conf = float(raw.get("confidence")) if raw.get("confidence") is not None else None
    except (TypeError, ValueError):
        conf = None
    if conf is not None:
        conf = max(0.0, min(1.0, conf))
    return {
        "type": ftype,
        "severity": sev,
        "field": str(raw.get("field") or "").strip() or None,
        "description": desc,
        "evidence": evidence or None,
        "confidence": conf,
        "source": str(raw.get("source") or "rule"),
        "suggested_fix": str(raw.get("suggested_fix") or raw.get("fix") or "").strip() or None,
    }


def product_status(findings: list[dict[str, Any]], not_checked: list[str] | None = None) -> str:
    """OK | Fix | Needs review | Not checked — technical failures never count as issues."""
    active = [f for f in findings if f.get("status") != "rejected"]
    sevs = {str(f.get("severity") or "").lower() for f in active}
    if "high" in sevs:
        return "Fix"
    if "medium" in sevs or "low" in sevs:
        return "Needs review"
    if not_checked:
        return "Not checked"
    return "OK"


STATUS_AR = {"OK": "سليم", "Fix": "إصلاح", "Needs review": "مراجعة", "Not checked": "لم يُفحص"}
STATUS_EN = {"OK": "OK", "Fix": "Fix", "Needs review": "Needs review", "Not checked": "Not checked"}
