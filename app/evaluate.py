from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .db import get_conn, q1, utc_now
from .utils import normalize_sku

ROOT = Path(__file__).resolve().parent.parent
GOLDEN_DIR = ROOT / "tests" / "golden"
GOLDEN_FIELDS = ["sku", "field", "type", "severity", "description"]


def _safe_name(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", (text or "").strip())
    return s.strip("_") or "batch"


def save_golden(batch_id: int, name: str | None = None) -> Path:
    conn = get_conn()
    batch = q1(conn, "SELECT * FROM batches WHERE id=?", (batch_id,))
    if not batch:
        conn.close()
        raise ValueError("batch not found")
    findings = conn.execute(
        "SELECT sku, field, type, severity, description FROM findings WHERE batch_id=? AND status!='rejected' ORDER BY id",
        (batch_id,),
    ).fetchall()
    conn.close()
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    base = name or Path(batch.get("excel_name") or f"batch_{batch_id}.xlsx").stem
    path = GOLDEN_DIR / f"golden_{_safe_name(base)}.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(GOLDEN_FIELDS)
        for row in findings:
            w.writerow([
                row["sku"] or "ALL",
                row["field"] or "",
                row["type"] or "OTHER",
                row["severity"] or "",
                row["description"] or "",
            ])
    return path


def list_golden() -> list[dict[str, Any]]:
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    for path in sorted(GOLDEN_DIR.glob("golden_*.csv")):
        try:
            with path.open(encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
        except Exception:
            rows = []
        out.append({"name": path.name, "path": str(path), "rows": len(rows)})
    return out


def _read_golden(name: str) -> list[dict[str, str]]:
    name = Path(name).name
    if not name.startswith("golden_") or not name.endswith(".csv"):
        raise ValueError("invalid golden name")
    path = GOLDEN_DIR / name
    if not path.exists():
        raise ValueError("golden file not found")
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _key_type(row: dict[str, Any]) -> tuple[str, str]:
    return ((row.get("sku") or "ALL").upper(), (row.get("type") or "OTHER").upper())


def _key_field(row: dict[str, Any]) -> tuple[str, str]:
    return ((row.get("sku") or "ALL").upper(), (row.get("field") or "").upper())


def evaluate_batch(batch_id: int, golden_name: str) -> dict[str, Any]:
    golden = _read_golden(golden_name)
    conn = get_conn()
    batch = q1(conn, "SELECT * FROM batches WHERE id=?", (batch_id,))
    if not batch:
        conn.close()
        raise ValueError("batch not found")
    findings = [
        dict(r)
        for r in conn.execute(
            "SELECT sku, field, type, severity, description, evidence, confidence FROM findings WHERE batch_id=? AND status!='rejected' ORDER BY id",
            (batch_id,),
        ).fetchall()
    ]
    prior = [
        dict(r)
        for r in conn.execute(
            "SELECT precision, recall, created_at, golden_name FROM evaluations WHERE batch_id=? ORDER BY id DESC LIMIT 5",
            (batch_id,),
        ).fetchall()
    ]

    gold_left = list(range(len(golden)))
    find_left = list(range(len(findings)))
    matched_gold: set[int] = set()
    matched_find: set[int] = set()

    # Pass 1: (sku, type)
    by_type: dict[tuple[str, str], list[int]] = defaultdict(list)
    for idx in find_left:
        by_type[_key_type(findings[idx])].append(idx)
    for gi, g in enumerate(golden):
        key = _key_type(g)
        bucket = by_type.get(key)
        if bucket:
            fi = bucket.pop(0)
            matched_gold.add(gi)
            matched_find.add(fi)

    # Pass 2: (sku, field) partial
    by_field: dict[tuple[str, str], list[int]] = defaultdict(list)
    for idx in find_left:
        if idx in matched_find:
            continue
        by_field[_key_field(findings[idx])].append(idx)
    for gi, g in enumerate(golden):
        if gi in matched_gold:
            continue
        key = _key_field(g)
        bucket = by_field.get(key)
        if bucket:
            fi = bucket.pop(0)
            matched_gold.add(gi)
            matched_find.add(fi)

    tp = len(matched_gold)
    fp = len(findings) - len(matched_find)
    fn = len(golden) - len(matched_gold)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0

    per_type_total = Counter((g.get("type") or "OTHER").upper() for g in golden)
    per_type_hit = Counter((golden[gi].get("type") or "OTHER").upper() for gi in matched_gold)
    per_type_recall = {
        t: round(per_type_hit.get(t, 0) / total, 3) if total else 0.0
        for t, total in sorted(per_type_total.items())
    }
    missed = [
        {"sku": g.get("sku"), "field": g.get("field"), "type": g.get("type"),
         "severity": g.get("severity"), "description": g.get("description")}
        for gi, g in enumerate(golden) if gi not in matched_gold
    ]
    extra = [
        {"sku": findings[fi].get("sku"), "field": findings[fi].get("field"),
         "type": findings[fi].get("type"), "severity": findings[fi].get("severity"),
         "description": findings[fi].get("description")}
        for fi in find_left if fi not in matched_find
    ]

    report = {
        "batch_id": batch_id,
        "golden": Path(golden_name).name,
        "golden_count": len(golden),
        "findings_count": len(findings),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "per_type_recall": per_type_recall,
        "missed": missed,
        "extra": extra,
        "prior": list(reversed(prior)),
        "created_at": utc_now(),
    }
    conn.execute(
        "INSERT INTO evaluations(batch_id, golden_name, precision, recall, report_json, created_at) VALUES(?,?,?,?,?,?)",
        (batch_id, Path(golden_name).name, precision, recall, json.dumps(report, ensure_ascii=False), report["created_at"]),
    )
    conn.commit()
    conn.close()
    return report
