from __future__ import annotations

import io
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .cat_excel import (
    CATEGORY_FIELDS,
    PRODUCT_FIELDS,
    ExcelParseError,
    clean_rich_text,
    cell_text,
    coerce_mapping,
    column_value,
    inspect_workbook,
    load_sheet,
    normalize_category_id,
)
from .cat_text import CategoryClassifier, normalize_name_key, normalize_text
from .db import get_conn, q, q1, utc_now

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "categorization"

STATUS_AUTO_APPROVED = "AUTO_APPROVED"
STATUS_PENDING_REVIEW = "PENDING_REVIEW"
STATUS_MANUALLY_APPROVED = "MANUALLY_APPROVED"
STATUS_UNMATCHED = "UNMATCHED"
STATUS_FAILED = "FAILED"
ALL_STATUSES = [
    STATUS_AUTO_APPROVED,
    STATUS_PENDING_REVIEW,
    STATUS_MANUALLY_APPROVED,
    STATUS_UNMATCHED,
    STATUS_FAILED,
]
OUTPUT_COLUMNS = [
    "Category ID",
    "Category Name",
    "Match Score",
    "Method",
    "Mapping Status",
    "Review Required",
    "Original Category ID",
    "Original Category Name",
    "Top Candidates",
    "Reason / Note",
    "Reviewed At",
]


class CategorizationError(ValueError):
    """Domain error whose message is a stable machine-readable code."""


def _safe_filename(filename: str, default_suffix: str = ".xlsx") -> str:
    name = Path(filename or "file").name
    stem = Path(name).stem or "file"
    suffix = Path(name).suffix or default_suffix
    stem = re.sub(r"[^\w.\-]+", "_", stem, flags=re.UNICODE).strip("._") or "file"
    return f"{stem[:100]}{suffix.lower()}"


def _save_upload(kind: str, data: bytes, filename: str) -> str:
    folder = DATA_DIR / kind
    folder.mkdir(parents=True, exist_ok=True)
    safe = _safe_filename(filename)
    path = folder / f"{uuid.uuid4().hex[:12]}_{safe}"
    path.write_bytes(data)
    return str(path)


def _unlink_quiet(path_value: Any) -> None:
    if not path_value:
        return
    try:
        Path(str(path_value)).unlink(missing_ok=True)
    except Exception:
        pass


def _loads(text: Any, default: Any) -> Any:
    if text is None or text == "":
        return default
    if isinstance(text, (list, dict)):
        return text
    try:
        return json.loads(str(text))
    except Exception:
        return default


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _raise_parse(exc: ExcelParseError) -> None:
    raise CategorizationError(str(exc)) from exc


# ---------------------------------------------------------------------------
# Inspection (categories catalog + products file)
# ---------------------------------------------------------------------------

def inspect_categories_file(
    data: bytes,
    filename: str,
    *,
    sheet: str | None = None,
    header_row: Any = None,
) -> dict[str, Any]:
    try:
        return inspect_workbook(data, filename, "categories", sheet=sheet, header_row=header_row)
    except ExcelParseError as exc:
        _raise_parse(exc)


def inspect_products_file(
    data: bytes,
    filename: str,
    *,
    sheet: str | None = None,
    header_row: Any = None,
) -> dict[str, Any]:
    try:
        return inspect_workbook(data, filename, "products", sheet=sheet, header_row=header_row)
    except ExcelParseError as exc:
        _raise_parse(exc)


# ---------------------------------------------------------------------------
# Category catalog (flat; only `id` is the key, name_en/name_ar display)
# ---------------------------------------------------------------------------

def _catalog_record(row: dict[str, Any]) -> dict[str, Any]:
    rec = dict(row)
    rec["warnings"] = _loads(rec.pop("warnings_json", "[]"), [])
    rec["mapping"] = _loads(rec.pop("mapping_json", "{}"), {})
    rec["is_active"] = bool(rec.get("is_active"))
    return rec


def import_categories(
    data: bytes,
    filename: str,
    *,
    sheet: str | None = None,
    header_row: Any = None,
    mapping: Any = None,
    name: str | None = None,
) -> dict[str, Any]:
    try:
        parsed = load_sheet(data, filename, sheet=sheet, header_row=header_row)
        mapping_dict = coerce_mapping(mapping, CATEGORY_FIELDS, len(parsed["columns"]))
    except ExcelParseError as exc:
        _raise_parse(exc)
    if "id" not in mapping_dict:
        raise CategorizationError("category_id_column_required")
    if not mapping_dict.get("name_en") and not mapping_dict.get("name_ar"):
        raise CategorizationError("category_name_column_required")

    items: list[dict[str, str]] = []
    seen: set[str] = set()
    skipped_no_id = 0
    skipped_dup = 0
    missing_name = 0
    dup_samples: list[str] = []
    for row in parsed["rows"]:
        cid = normalize_category_id(column_value(row, mapping_dict["id"]))
        if not cid:
            skipped_no_id += 1
            continue
        if cid in seen:
            skipped_dup += 1
            if len(dup_samples) < 5 and cid not in dup_samples:
                dup_samples.append(cid)
            continue
        seen.add(cid)
        name_en = clean_rich_text(column_value(row, mapping_dict.get("name_en")))
        name_ar = clean_rich_text(column_value(row, mapping_dict.get("name_ar")))
        desc_en = clean_rich_text(column_value(row, mapping_dict.get("description_en")))
        desc_ar = clean_rich_text(column_value(row, mapping_dict.get("description_ar")))
        if not name_en and not name_ar:
            missing_name += 1
        items.append({
            "category_id": cid,
            "name_en": name_en,
            "name_ar": name_ar,
            "description_en": desc_en,
            "description_ar": desc_ar,
        })
    if not items:
        raise CategorizationError("no_categories_found")

    warnings: list[str] = []
    if skipped_no_id:
        warnings.append(f"rows_without_id_skipped:{skipped_no_id}")
    if skipped_dup:
        extras = f" ({', '.join(dup_samples)})" if dup_samples else ""
        warnings.append(f"duplicate_ids_skipped:{skipped_dup}{extras}")
    if missing_name:
        warnings.append(f"categories_without_name:{missing_name}")

    source_path = _save_upload("categories", data, filename)
    display_name = normalize_text(name) or Path(filename).stem or "Categories"
    now = utc_now()
    conn = get_conn()
    try:
        conn.execute("UPDATE category_catalogs SET is_active=0")
        cur = conn.execute(
            """INSERT INTO category_catalogs
               (name, source_filename, source_path, sheet_name, header_row, mapping_json,
                total_items, warnings_json, is_active, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,1,?,?)""",
            (
                display_name, filename, source_path, parsed["sheet"], parsed["header_row"],
                _dumps(mapping_dict), len(items), _dumps(warnings), now, now,
            ),
        )
        catalog_id = int(cur.lastrowid)
        conn.executemany(
            """INSERT INTO category_catalog_items
               (catalog_id, category_id, name_en, name_ar, description_en, description_ar, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            [
                (
                    catalog_id, it["category_id"], it["name_en"], it["name_ar"],
                    it["description_en"], it["description_ar"], now,
                )
                for it in items
            ],
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return get_catalog(catalog_id, include_items=False) or {}


def list_catalogs(limit: int = 100) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = q(
            conn,
            "SELECT * FROM category_catalogs ORDER BY is_active DESC, id DESC LIMIT ?",
            (max(1, min(int(limit or 100), 500)),),
        )
    finally:
        conn.close()
    return [_catalog_record(r) for r in rows]


def get_catalog_items(catalog_id: int) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        return q(
            conn,
            """SELECT category_id, name_en, name_ar, description_en, description_ar
               FROM category_catalog_items WHERE catalog_id=?
               ORDER BY lower(CASE WHEN name_en!='' THEN name_en ELSE name_ar END), category_id""",
            (catalog_id,),
        )
    finally:
        conn.close()


def get_catalog(catalog_id: int, *, include_items: bool = True) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        row = q1(conn, "SELECT * FROM category_catalogs WHERE id=?", (catalog_id,))
        if not row:
            return None
        rec = _catalog_record(row)
        if include_items:
            rec["items"] = get_catalog_items(catalog_id)
        return rec
    finally:
        conn.close()


def get_active_catalog() -> dict[str, Any] | None:
    conn = get_conn()
    try:
        row = q1(conn, "SELECT * FROM category_catalogs WHERE is_active=1 ORDER BY id DESC LIMIT 1")
    finally:
        conn.close()
    return _catalog_record(row) if row else None


def activate_catalog(catalog_id: int) -> dict[str, Any]:
    conn = get_conn()
    try:
        exists = q1(conn, "SELECT id FROM category_catalogs WHERE id=?", (catalog_id,))
        if not exists:
            raise CategorizationError("catalog_not_found")
        now = utc_now()
        conn.execute("UPDATE category_catalogs SET is_active=0, updated_at=?", (now,))
        conn.execute("UPDATE category_catalogs SET is_active=1, updated_at=? WHERE id=?", (now, catalog_id))
        conn.commit()
    finally:
        conn.close()
    rec = get_catalog(catalog_id, include_items=False)
    assert rec is not None
    return rec


def delete_catalog(catalog_id: int) -> bool:
    conn = get_conn()
    try:
        row = q1(conn, "SELECT * FROM category_catalogs WHERE id=?", (catalog_id,))
        if not row:
            return False
        was_active = bool(row.get("is_active"))
        conn.execute("DELETE FROM category_catalogs WHERE id=?", (catalog_id,))
        if was_active:
            nxt = q1(conn, "SELECT id FROM category_catalogs ORDER BY id DESC LIMIT 1")
            if nxt:
                conn.execute("UPDATE category_catalogs SET is_active=1 WHERE id=?", (nxt["id"],))
        conn.commit()
    finally:
        conn.close()
    _unlink_quiet(row.get("source_path"))
    return True


# ---------------------------------------------------------------------------
# Product sheet import (original columns preserved verbatim)
# ---------------------------------------------------------------------------

def _product_import_record(row: dict[str, Any]) -> dict[str, Any]:
    rec = dict(row)
    rec["headers"] = _loads(rec.pop("headers_json", "[]"), [])
    rec["mapping"] = _loads(rec.pop("mapping_json", "{}"), {})
    rec["warnings"] = _loads(rec.pop("warnings_json", "[]"), [])
    return rec


def import_products(
    data: bytes,
    filename: str,
    *,
    sheet: str | None = None,
    header_row: Any = None,
    mapping: Any = None,
    name: str | None = None,
) -> dict[str, Any]:
    try:
        parsed = load_sheet(data, filename, sheet=sheet, header_row=header_row)
        mapping_dict = coerce_mapping(mapping, PRODUCT_FIELDS, len(parsed["columns"]))
    except ExcelParseError as exc:
        _raise_parse(exc)
    if not mapping_dict:
        raise CategorizationError("mapping_required")
    if not any(mapping_dict.get(k) for k in ("sku", "name_en", "name_ar")):
        raise CategorizationError("product_columns_required")

    records: list[tuple[Any, ...]] = []
    missing_sku = 0
    missing_name = 0
    missing_cat_id = 0
    duplicate_skus: set[str] = set()
    seen_skus: set[str] = set()
    for idx, row in enumerate(parsed["rows"], start=1):
        sku = cell_text(column_value(row, mapping_dict.get("sku")))
        name_en = clean_rich_text(column_value(row, mapping_dict.get("name_en")))
        name_ar = clean_rich_text(column_value(row, mapping_dict.get("name_ar")))
        desc_en = clean_rich_text(column_value(row, mapping_dict.get("description_en")))
        desc_ar = clean_rich_text(column_value(row, mapping_dict.get("description_ar")))
        extra = clean_rich_text(column_value(row, mapping_dict.get("extra_text")))
        cat_id = normalize_category_id(column_value(row, mapping_dict.get("category_id")))
        cat_name = normalize_text(cell_text(column_value(row, mapping_dict.get("category_name"))))
        if not sku:
            missing_sku += 1
        if not name_en and not name_ar:
            missing_name += 1
        if not cat_id:
            missing_cat_id += 1
        if sku:
            if sku in seen_skus:
                duplicate_skus.add(sku)
            seen_skus.add(sku)
        records.append((
            idx, sku, _dumps(row), name_en, name_ar, desc_en, desc_ar, extra, cat_id, cat_name,
        ))
    if not records:
        raise CategorizationError("no_products_found")

    warnings: list[str] = []
    if missing_sku:
        warnings.append(f"rows_without_sku:{missing_sku}")
    if missing_name:
        warnings.append(f"rows_without_name:{missing_name}")
    if missing_cat_id:
        warnings.append(f"rows_without_category_id:{missing_cat_id}")
    if duplicate_skus:
        warnings.append(f"duplicate_skus:{len(duplicate_skus)}")

    source_path = _save_upload("products", data, filename)
    display_name = normalize_text(name) or Path(filename).stem or "Products"
    now = utc_now()
    conn = get_conn()
    try:
        cur = conn.execute(
            """INSERT INTO product_imports
               (name, source_filename, source_path, sheet_name, header_row, headers_json,
                mapping_json, total_rows, warnings_json, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                display_name, filename, source_path, parsed["sheet"], parsed["header_row"],
                _dumps(parsed["header_cells"]), _dumps(mapping_dict), len(records),
                _dumps(warnings), now, now,
            ),
        )
        import_id = int(cur.lastrowid)
        conn.executemany(
            """INSERT INTO product_import_rows
               (import_id, row_index, sku, data_json, name_en, name_ar, description_en,
                description_ar, extra_text, category_id_raw, category_name_raw)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            [(import_id,) + rec for rec in records],
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return get_product_import(import_id) or {}


def _result_counts(conn, import_id: int) -> dict[str, Any]:
    rows = q(
        conn,
        "SELECT status, COUNT(*) AS n FROM category_results WHERE import_id=? GROUP BY status",
        (import_id,),
    )
    counts = {s: 0 for s in ALL_STATUSES}
    for row in rows:
        counts[row["status"]] = int(row["n"])
    review = q1(
        conn,
        "SELECT COUNT(*) AS n FROM category_results WHERE import_id=? AND review_required=1",
        (import_id,),
    )
    total = q1(conn, "SELECT COUNT(*) AS n FROM category_results WHERE import_id=?", (import_id,))
    counts["review_required"] = int(review["n"]) if review else 0
    counts["total_results"] = int(total["n"]) if total else 0
    return counts


def _latest_run(conn, import_id: int) -> dict[str, Any] | None:
    row = q1(conn, "SELECT * FROM categorization_runs WHERE import_id=? ORDER BY id DESC LIMIT 1", (import_id,))
    if not row:
        return None
    rec = dict(row)
    rec["summary"] = _loads(rec.pop("summary_json", "{}"), {})
    return rec


def get_product_import(import_id: int) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        row = q1(conn, "SELECT * FROM product_imports WHERE id=?", (import_id,))
        if not row:
            return None
        rec = _product_import_record(row)
        rec["latest_run"] = _latest_run(conn, import_id)
        rec["counts"] = _result_counts(conn, import_id)
        return rec
    finally:
        conn.close()


def list_product_imports(limit: int = 100) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = q(
            conn,
            "SELECT * FROM product_imports ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit or 100), 500)),),
        )
        out = []
        for row in rows:
            rec = _product_import_record(row)
            rec["latest_run"] = _latest_run(conn, rec["id"])
            rec["counts"] = _result_counts(conn, rec["id"])
            out.append(rec)
        return out
    finally:
        conn.close()


def delete_product_import(import_id: int) -> bool:
    conn = get_conn()
    try:
        row = q1(conn, "SELECT * FROM product_imports WHERE id=?", (import_id,))
        if not row:
            return False
        conn.execute("DELETE FROM category_audit WHERE import_id=?", (import_id,))
        conn.execute("DELETE FROM categorization_runs WHERE import_id=?", (import_id,))
        conn.execute("DELETE FROM product_imports WHERE id=?", (import_id,))
        conn.commit()
    finally:
        conn.close()
    _unlink_quiet(row.get("source_path"))
    return True


# ---------------------------------------------------------------------------
# Classification + review + export
# ---------------------------------------------------------------------------

def _row_product(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "sku": row.get("sku") or "",
        "name_en": row.get("name_en") or "",
        "name_ar": row.get("name_ar") or "",
        "description_en": row.get("description_en") or "",
        "description_ar": row.get("description_ar") or "",
        "extra_text": row.get("extra_text") or "",
    }


def _catalog_map(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(it["category_id"]): it for it in items if it.get("category_id") is not None}


def _result_for_existing_valid(row: dict[str, Any], cat: dict[str, Any], *, now: str, run_id: int, catalog_id: int) -> dict[str, Any]:
    return {
        "import_id": row["import_id"], "row_id": row["id"], "catalog_id": catalog_id, "run_id": run_id,
        "category_id": str(cat["category_id"]),
        "category_name": normalize_text(cat.get("name_en")) or normalize_text(cat.get("name_ar")),
        "category_name_en": normalize_text(cat.get("name_en")),
        "category_name_ar": normalize_text(cat.get("name_ar")),
        "original_category_id": row.get("category_id_raw") or "",
        "original_category_name": row.get("category_name_raw") or "",
        "original_status": "valid",
        "status": STATUS_AUTO_APPROVED,
        "match_score": 1.0,
        "method": "existing_catalog_id",
        "review_required": 0,
        "candidates": [],
        "reason": "",
        "note": "",
        "reviewed_by": "",
        "reviewed_at": None,
        "created_at": now,
        "updated_at": now,
    }


def _result_from_classifier(
    row: dict[str, Any], classified: dict[str, Any], *, original_status: str, now: str,
    run_id: int, catalog_id: int,
) -> dict[str, Any]:
    return {
        "import_id": row["import_id"], "row_id": row["id"], "catalog_id": catalog_id, "run_id": run_id,
        "category_id": classified.get("category_id"),
        "category_name": classified.get("category_name") or "",
        "category_name_en": classified.get("category_name_en") or "",
        "category_name_ar": classified.get("category_name_ar") or "",
        "original_category_id": row.get("category_id_raw") or "",
        "original_category_name": row.get("category_name_raw") or "",
        "original_status": original_status,
        "status": classified.get("status") or STATUS_PENDING_REVIEW,
        "match_score": float(classified.get("score") or 0.0),
        "method": classified.get("method") or "no_match",
        "review_required": 1 if classified.get("review_required", True) else 0,
        "candidates": classified.get("candidates") or [],
        "reason": classified.get("reason") or "",
        "note": "",
        "reviewed_by": "",
        "reviewed_at": None,
        "created_at": now,
        "updated_at": now,
    }


def classify_products(import_id: int, catalog_id: int | None = None, *, user: dict[str, Any] | None = None) -> dict[str, Any]:
    started = time.time()
    conn = get_conn()
    try:
        imp = q1(conn, "SELECT * FROM product_imports WHERE id=?", (import_id,))
        if not imp:
            raise CategorizationError("import_not_found")
        if catalog_id is None:
            cat_row = q1(conn, "SELECT * FROM category_catalogs WHERE is_active=1 ORDER BY id DESC LIMIT 1")
            if not cat_row:
                cat_row = q1(conn, "SELECT * FROM category_catalogs ORDER BY id DESC LIMIT 1")
        else:
            cat_row = q1(conn, "SELECT * FROM category_catalogs WHERE id=?", (catalog_id,))
        if not cat_row:
            raise CategorizationError("catalog_not_found")
        catalog_id = int(cat_row["id"])
        items = q(
            conn,
            """SELECT category_id, name_en, name_ar, description_en, description_ar
               FROM category_catalog_items WHERE catalog_id=?""",
            (catalog_id,),
        )
        if not items:
            raise CategorizationError("catalog_empty")
        rows = q(conn, "SELECT * FROM product_import_rows WHERE import_id=? ORDER BY row_index", (import_id,))
        existing_rows = q(conn, "SELECT * FROM category_results WHERE import_id=?", (import_id,))
    finally:
        conn.close()

    cat_map = _catalog_map(items)
    existing_by_row = {int(r["row_id"]): r for r in existing_rows}
    rows_by_id = {int(r["id"]): r for r in rows}

    # Labelled examples: authoritative original IDs still present in the catalog,
    # plus rows already manually approved by a human.
    labeled: dict[int, tuple[dict[str, Any], str]] = {}
    for row in rows:
        rid = int(row["id"])
        cid = str(row.get("category_id_raw") or "")
        if cid in cat_map:
            prod = _row_product(row)
            prod["category_id"] = cid
            labeled[rid] = (prod, cid)
    for res in existing_rows:
        if res.get("status") != STATUS_MANUALLY_APPROVED:
            continue
        cid = str(res.get("category_id") or "")
        rid = int(res["row_id"])
        if cid in cat_map and rid in rows_by_id:
            prod = _row_product(rows_by_id[rid])
            prod["category_id"] = cid
            labeled[rid] = (prod, cid)
    classifier = CategoryClassifier(items, [p for p, _ in labeled.values()])

    now = utc_now()
    writes: list[dict[str, Any]] = []
    audits: list[dict[str, Any]] = []
    preserved_manual = 0
    preserved_auto = 0
    flagged_revalidation = 0
    validated_existing = 0
    auto_classified = 0
    pending_review = 0
    unmatched = 0
    failed = 0

    def audit(action: str, row: dict[str, Any], *, old: dict[str, Any] | None = None, new: dict[str, Any] | None = None, note: str = "") -> None:
        user_name = ""
        if user:
            user_name = user.get("username") or user.get("email") or user.get("name") or ""
        audits.append({
            "import_id": import_id,
            "row_id": row["id"],
            "result_id": None,
            "run_id": None,
            "action": action,
            "old_category_id": (old or {}).get("category_id") if old else None,
            "old_status": (old or {}).get("status") if old else None,
            "new_category_id": (new or {}).get("category_id") if new else None,
            "new_status": (new or {}).get("status") if new else None,
            "method": (new or {}).get("method") if new else None,
            "score": (new or {}).get("match_score") if new else None,
            "note": note,
            "user_id": (user or {}).get("id"),
            "user_name": user_name,
            "created_at": now,
        })

    for row in rows:
        rid = int(row["id"])
        existing = existing_by_row.get(rid)
        orig_id = str(row.get("category_id_raw") or "")
        orig_name = str(row.get("category_name_raw") or "")
        prod = _row_product(row)
        orig_status = "valid" if orig_id in cat_map else ("missing" if not orig_id else "invalid")

        if existing and existing.get("status") == STATUS_MANUALLY_APPROVED:
            chosen = str(existing.get("category_id") or "")
            if chosen in cat_map:
                preserved_manual += 1
                continue
            # Never silently retain/overwrite an approved mapping that is no
            # longer valid in this catalog: flag it for explicit re-evaluation.
            fresh = classifier.classify(prod, original_category_name=orig_name, original_status=orig_status)
            new = _result_from_classifier(row, fresh, original_status=orig_status, now=now, run_id=0, catalog_id=catalog_id)
            new["status"] = STATUS_PENDING_REVIEW
            new["review_required"] = 1
            new["category_id"] = None
            new["category_name"] = ""
            new["category_name_en"] = ""
            new["category_name_ar"] = ""
            new["match_score"] = 0.0
            new["method"] = "revalidation_required"
            old_choice = existing.get("category_id")
            new["reason"] = f"approved_category_missing_in_catalog:{old_choice}"
            new["reviewed_by"] = ""
            new["reviewed_at"] = None
            writes.append(new)
            audit("flagged_for_revalidation", row, old=existing, new=new, note=f"old_category_id={old_choice}")
            flagged_revalidation += 1
            continue

        # A previously approved mapping whose category disappeared is flagged
        # for explicit re-review; never silently auto-resolve it on a later run.
        if (
            existing
            and existing.get("method") == "revalidation_required"
            and existing.get("status") == STATUS_PENDING_REVIEW
        ):
            flagged_revalidation += 1
            continue

        if existing and existing.get("status") == STATUS_AUTO_APPROVED:
            chosen = str(existing.get("category_id") or "")
            if chosen in cat_map and existing.get("method") != "existing_catalog_id" or (
                chosen in cat_map and orig_status == "valid"
            ):
                preserved_auto += 1
                # Keep display names in sync with the selected catalog snapshot.
                cat = cat_map.get(chosen)
                if cat and (
                    normalize_text(cat.get("name_en")) != (existing.get("category_name_en") or "")
                    or normalize_text(cat.get("name_ar")) != (existing.get("category_name_ar") or "")
                ):
                    updated = dict(existing)
                    updated["category_name_en"] = normalize_text(cat.get("name_en"))
                    updated["category_name_ar"] = normalize_text(cat.get("name_ar"))
                    updated["category_name"] = updated["category_name_en"] or updated["category_name_ar"]
                    updated["updated_at"] = now
                    updated["candidates"] = _loads(existing.get("candidates_json"), [])
                    writes.append(updated)
                continue
            # Previously auto-approved item is no longer valid or its original ID changed.

        if existing and existing.get("catalog_id") == catalog_id and existing.get("status") == STATUS_AUTO_APPROVED:
            # Already handled above; safety fallthrough.
            preserved_auto += 1
            continue

        if orig_id in cat_map:
            if existing:
                # Only re-validate rows that were not approved; should not happen.
                pass
            new = _result_for_existing_valid(row, cat_map[orig_id], now=now, run_id=0, catalog_id=catalog_id)
            writes.append(new)
            audit("imported_validated", row, old=existing, new=new)
            validated_existing += 1
            continue

        try:
            classified = classifier.classify(prod, original_category_name=orig_name, original_status=orig_status)
            new = _result_from_classifier(row, classified, original_status=orig_status, now=now, run_id=0, catalog_id=catalog_id)
            action = {
                STATUS_AUTO_APPROVED: "auto_classified",
                STATUS_PENDING_REVIEW: "pending_review",
                STATUS_UNMATCHED: "unmatched",
            }.get(new["status"], "pending_review")
            audit(action, row, old=existing, new=new)
            if new["status"] == STATUS_AUTO_APPROVED:
                auto_classified += 1
            elif new["status"] == STATUS_UNMATCHED:
                unmatched += 1
            else:
                pending_review += 1
        except Exception as exc:  # per-row safety: one failure never aborts the run
            new = {
                "import_id": import_id, "row_id": rid, "catalog_id": catalog_id, "run_id": 0,
                "category_id": None, "category_name": "", "category_name_en": "", "category_name_ar": "",
                "original_category_id": orig_id, "original_category_name": orig_name,
                "original_status": orig_status, "status": STATUS_FAILED,
                "match_score": 0.0, "method": "error", "review_required": 1, "candidates": [],
                "reason": f"classifier_error:{type(exc).__name__}", "note": "",
                "reviewed_by": "", "reviewed_at": None, "created_at": now, "updated_at": now,
            }
            writes.append(new)
            audit("classify_failed", row, old=existing, new=new, note=str(exc)[:500])
            failed += 1
        writes.append(new)

    duration_ms = int((time.time() - started) * 1000)
    now_done = utc_now()
    conn = get_conn()
    try:
        cur = conn.execute(
            """INSERT INTO categorization_runs (import_id, catalog_id, status, processed, total, created_at)
               VALUES (?,?,'running',?,?,?)""",
            (import_id, catalog_id, len(rows), len(rows), now_done),
        )
        run_id = int(cur.lastrowid)
        for item in writes:
            item["run_id"] = run_id
        upsert_sql = """
            INSERT INTO category_results (
                import_id, row_id, catalog_id, run_id, category_id, category_name,
                category_name_en, category_name_ar, original_category_id, original_category_name,
                original_status, status, match_score, method, review_required, candidates_json,
                reason, note, reviewed_by, reviewed_at, created_at, updated_at
            ) VALUES (
                :import_id, :row_id, :catalog_id, :run_id, :category_id, :category_name,
                :category_name_en, :category_name_ar, :original_category_id, :original_category_name,
                :original_status, :status, :match_score, :method, :review_required, :candidates_json,
                :reason, :note, :reviewed_by, :reviewed_at, :created_at, :updated_at
            )
            ON CONFLICT(row_id) DO UPDATE SET
                catalog_id=excluded.catalog_id, run_id=excluded.run_id,
                category_id=excluded.category_id, category_name=excluded.category_name,
                category_name_en=excluded.category_name_en, category_name_ar=excluded.category_name_ar,
                original_category_id=excluded.original_category_id,
                original_category_name=excluded.original_category_name,
                original_status=excluded.original_status, status=excluded.status,
                match_score=excluded.match_score, method=excluded.method,
                review_required=excluded.review_required, candidates_json=excluded.candidates_json,
                reason=excluded.reason, note=excluded.note,
                reviewed_by=excluded.reviewed_by, reviewed_at=excluded.reviewed_at,
                updated_at=excluded.updated_at
        """
        params = []
        for w in writes:
            cand = w.get("candidates")
            params.append({
                "import_id": w["import_id"], "row_id": w["row_id"],
                "catalog_id": w.get("catalog_id") or catalog_id, "run_id": run_id,
                "category_id": w.get("category_id"),
                "category_name": w.get("category_name") or "",
                "category_name_en": w.get("category_name_en") or "",
                "category_name_ar": w.get("category_name_ar") or "",
                "original_category_id": w.get("original_category_id") or "",
                "original_category_name": w.get("original_category_name") or "",
                "original_status": w.get("original_status") or "",
                "status": w.get("status") or STATUS_PENDING_REVIEW,
                "match_score": float(w.get("match_score") or 0.0),
                "method": w.get("method") or "",
                "review_required": 1 if w.get("review_required") else 0,
                "candidates_json": _dumps(cand if isinstance(cand, list) else []),
                "reason": w.get("reason") or "",
                "note": w.get("note") or "",
                "reviewed_by": w.get("reviewed_by") or "",
                "reviewed_at": w.get("reviewed_at"),
                "created_at": w.get("created_at") or now_done,
                "updated_at": w.get("updated_at") or now_done,
            })
        if params:
            conn.executemany(upsert_sql, params)
        if audits:
            rid_rows = q(
                conn, "SELECT id, row_id FROM category_results WHERE import_id=?", (import_id,),
            )
            rid_by_row = {int(r["row_id"]): int(r["id"]) for r in rid_rows}
            conn.executemany(
                """INSERT INTO category_audit
                   (import_id, row_id, result_id, run_id, action, old_category_id, old_status,
                    new_category_id, new_status, method, score, note, user_id, user_name, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                [
                    (
                        a["import_id"], a["row_id"],
                        a.get("result_id") or rid_by_row.get(int(a["row_id"])),
                        run_id, a["action"],
                        a.get("old_category_id"), a.get("old_status"), a.get("new_category_id"),
                        a.get("new_status"), a.get("method"), a.get("score"), a.get("note"),
                        a.get("user_id"), a.get("user_name"), a.get("created_at") or now_done,
                    )
                    for a in audits
                ],
            )
        counts = _result_counts(conn, import_id)
        summary = {
            "catalog_id": catalog_id,
            "catalog_name": cat_row.get("name") or "",
            "total": len(rows),
            "processed": len(rows),
            "counts": counts,
            "validated_existing": validated_existing,
            "auto_classified": auto_classified,
            "pending_review": pending_review,
            "unmatched": unmatched,
            "failed": failed,
            "preserved_manual": preserved_manual,
            "preserved_auto": preserved_auto,
            "flagged_revalidation": flagged_revalidation,
            "duration_ms": duration_ms,
        }
        conn.execute(
            """UPDATE categorization_runs
               SET status='done', processed=?, total=?, summary_json=?, finished_at=? WHERE id=?""",
            (len(rows), len(rows), _dumps(summary), now_done, run_id),
        )
        conn.execute("UPDATE product_imports SET updated_at=? WHERE id=?", (now_done, import_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {
        "id": run_id,
        "import_id": import_id,
        "catalog_id": catalog_id,
        "catalog_name": cat_row.get("name") or "",
        "status": "done",
        "processed": len(rows),
        "total": len(rows),
        "summary": summary,
        "counts": counts,
        "created_at": now_done,
        "finished_at": now_done,
    }


def _result_record(row: dict[str, Any]) -> dict[str, Any]:
    rec = dict(row)
    rec["result_id"] = rec.get("id")
    rec["candidates"] = _loads(rec.get("candidates_json"), [])
    rec["review_required"] = bool(rec.get("review_required"))
    try:
        rec["match_score"] = float(rec.get("match_score") or 0.0)
    except Exception:
        rec["match_score"] = 0.0
    return rec


_RESULT_SELECT = """
    SELECT cr.*, pr.row_index, pr.sku,
           pr.name_en AS name_en, pr.name_ar AS name_ar,
           pr.description_en AS description_en, pr.description_ar AS description_ar
    FROM category_results cr
    JOIN product_import_rows pr ON pr.id = cr.row_id
"""


def get_result(result_id: int) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        row = q1(conn, _RESULT_SELECT + " WHERE cr.id=?", (result_id,))
    finally:
        conn.close()
    return _result_record(row) if row else None


def list_import_results(
    import_id: int,
    *,
    offset: int = 0,
    limit: int = 20,
    status: str = "",
    search: str = "",
    review_only: bool = False,
) -> dict[str, Any]:
    conn = get_conn()
    try:
        imp = q1(conn, "SELECT * FROM product_imports WHERE id=?", (import_id,))
        if not imp:
            raise CategorizationError("import_not_found")
        where = ["cr.import_id=?"]
        args: list[Any] = [import_id]
        status = str(status or "").strip()
        if status in ALL_STATUSES:
            where.append("cr.status=?")
            args.append(status)
        if review_only:
            where.append("cr.review_required=1")
        term = normalize_text(search)
        if term:
            like = f"%{term.lower()}%"
            where.append(
                "(lower(pr.sku) LIKE ? OR lower(pr.name_en) LIKE ? OR lower(pr.name_ar) LIKE ? "
                "OR lower(cr.category_name) LIKE ? OR lower(cr.category_id) LIKE ? "
                "OR lower(pr.category_name_raw) LIKE ?)"
            )
            args.extend([like] * 6)
        where_sql = " AND ".join(where)
        total_row = q1(
            conn,
            f"SELECT COUNT(*) AS n FROM category_results cr JOIN product_import_rows pr ON pr.id=cr.row_id WHERE {where_sql}",
            tuple(args),
        )
        total = int(total_row["n"]) if total_row else 0
        limit = max(1, min(int(limit or 20), 200))
        offset = max(0, int(offset or 0))
        rows = q(
            conn,
            _RESULT_SELECT + f" WHERE {where_sql} ORDER BY pr.row_index LIMIT ? OFFSET ?",
            tuple(args + [limit, offset]),
        )
        counts = _result_counts(conn, import_id)
        rec = _product_import_record(imp)
        rec["latest_run"] = _latest_run(conn, import_id)
        rec["counts"] = counts
    finally:
        conn.close()
    return {
        "import": rec,
        "counts": counts,
        "offset": offset,
        "limit": limit,
        "total": total,
        "rows": [_result_record(r) for r in rows],
    }


def review_result(
    result_id: int,
    *,
    action: str,
    category_id: Any = None,
    note: str = "",
    user: dict[str, Any] | None = None,
) -> dict[str, Any]:
    action = str(action or "").strip().lower()
    if action not in ("approve", "change", "reject"):
        raise CategorizationError("invalid_review_action")
    conn = get_conn()
    try:
        old = q1(conn, "SELECT * FROM category_results WHERE id=?", (result_id,))
        if not old:
            raise CategorizationError("result_not_found")
        if old.get("catalog_id"):
            cat_row = q1(conn, "SELECT id FROM category_catalogs WHERE id=?", (old["catalog_id"],))
        else:
            cat_row = None
        if not cat_row:
            cat_row = q1(conn, "SELECT id FROM category_catalogs WHERE is_active=1 ORDER BY id DESC LIMIT 1")
        if not cat_row:
            cat_row = q1(conn, "SELECT id FROM category_catalogs ORDER BY id DESC LIMIT 1")
        if not cat_row:
            raise CategorizationError("catalog_not_found")
        catalog_id = int(cat_row["id"])
        items = _catalog_map(q(
            conn,
            "SELECT category_id, name_en, name_ar FROM category_catalog_items WHERE catalog_id=?",
            (catalog_id,),
        ))
        now = utc_now()
        note_text = normalize_text(note)[:2000]
        user_name = ""
        if user:
            user_name = user.get("username") or user.get("email") or user.get("name") or ""

        if action == "reject":
            chosen_id = None
            chosen = None
            new_category_name = ""
            new_name_en = ""
            new_name_ar = ""
            new_status = STATUS_UNMATCHED
            new_method = "manual_rejected"
            new_score = 0.0
            review_required = 1
            audit_action = "manual_reject"
            new_reason = "manual_rejected"
        else:
            chosen_id = normalize_category_id(category_id) if category_id not in (None, "") else normalize_category_id(old.get("category_id"))
            if not chosen_id:
                raise CategorizationError("category_required")
            chosen = items.get(chosen_id)
            if not chosen:
                raise CategorizationError("category_not_found")
            new_category_name = normalize_text(chosen.get("name_en")) or normalize_text(chosen.get("name_ar"))
            new_name_en = normalize_text(chosen.get("name_en"))
            new_name_ar = normalize_text(chosen.get("name_ar"))
            new_status = STATUS_MANUALLY_APPROVED
            new_method = "manual_approved" if action == "approve" else "manual_change"
            new_score = 1.0
            review_required = 0
            audit_action = "manual_approve" if action == "approve" else "manual_change"
            new_reason = "manual_approve" if action == "approve" else "manual_change"

        conn.execute(
            """UPDATE category_results SET
                   catalog_id=?, category_id=?, category_name=?, category_name_en=?, category_name_ar=?,
                   status=?, match_score=?, method=?, review_required=?, reason=?, note=?,
                   reviewed_by=?, reviewed_at=?, updated_at=?
               WHERE id=?""",
            (
                catalog_id, chosen_id, new_category_name, new_name_en, new_name_ar,
                new_status, new_score, new_method, review_required, new_reason, note_text,
                user_name, now, now, result_id,
            ),
        )
        conn.execute(
            """INSERT INTO category_audit
               (import_id, row_id, result_id, run_id, action, old_category_id, old_status,
                new_category_id, new_status, method, score, note, user_id, user_name, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                old["import_id"], old["row_id"], result_id, old.get("run_id"), audit_action,
                old.get("category_id"), old.get("status"), chosen_id, new_status,
                new_method, new_score, note_text, (user or {}).get("id"), user_name, now,
            ),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    rec = get_result(result_id)
    assert rec is not None
    return rec


def bulk_review_results(
    import_id: int,
    result_ids: list[int],
    *,
    action: str,
    category_id: Any = None,
    note: str = "",
    user: dict[str, Any] | None = None,
) -> dict[str, Any]:
    updated = 0
    errors: list[dict[str, Any]] = []
    ids = result_ids or []
    if len(ids) > 5000:
        raise CategorizationError("too_many_results")
    conn = get_conn()
    try:
        valid_ids = [
            int(r["id"]) for r in q(
                conn,
                f"SELECT id FROM category_results WHERE import_id=? AND id IN ({','.join('?' for _ in ids)})",
                tuple([import_id] + [int(x) for x in ids]),
            )
        ] if ids else []
    finally:
        conn.close()
    for rid in valid_ids:
        try:
            review_result(rid, action=action, category_id=category_id, note=note, user=user)
            updated += 1
        except CategorizationError as exc:
            errors.append({"result_id": rid, "error": str(exc)})
    return {"updated": updated, "errors": errors}


def list_import_audit(import_id: int, *, result_id: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        if result_id is not None:
            rows = q(
                conn,
                "SELECT * FROM category_audit WHERE import_id=? AND result_id=? ORDER BY id DESC LIMIT ?",
                (import_id, result_id, max(1, min(int(limit or 200), 1000))),
            )
        else:
            rows = q(
                conn,
                "SELECT * FROM category_audit WHERE import_id=? ORDER BY id DESC LIMIT ?",
                (import_id, max(1, min(int(limit or 200), 1000))),
            )
    finally:
        conn.close()
    return rows


def export_import_excel(import_id: int, *, lang: str = "en") -> tuple[bytes, str]:
    conn = get_conn()
    try:
        imp = q1(conn, "SELECT * FROM product_imports WHERE id=?", (import_id,))
        if not imp:
            raise CategorizationError("import_not_found")
        rows = q(conn, "SELECT * FROM product_import_rows WHERE import_id=? ORDER BY row_index", (import_id,))
        results = q(conn, "SELECT * FROM category_results WHERE import_id=?", (import_id,))
        res_by_row = {int(r["row_id"]): r for r in results}
    finally:
        conn.close()
    if not results:
        raise CategorizationError("results_not_found")
    headers = _loads(imp.get("headers_json"), [])
    if not isinstance(headers, list):
        headers = []
    width = max(len(headers), 1)
    use_ar = str(lang or "").lower().startswith("ar")

    wb = Workbook()
    ws = wb.active
    title = re.sub(r"[\[\]:*?/\\]", " ", str(imp.get("sheet_name") or "Products")).strip()[:31] or "Products"
    ws.title = title
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="2F5597")
    new_fill = PatternFill("solid", fgColor="375623")
    headers_out = list(headers) + list(OUTPUT_COLUMNS)
    for col, header in enumerate(headers_out, start=1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = header_font
        cell.fill = new_fill if col > len(headers) else header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[cell.column_letter].width = 20 if col > len(headers) else max(12, min(40, len(str(header or "")) + 4))
    ws.freeze_panes = "A2"

    def pick_name(res: dict[str, Any]) -> str:
        if use_ar:
            return (res.get("category_name_ar") or res.get("category_name_en") or res.get("category_name") or "")
        return (res.get("category_name_en") or res.get("category_name_ar") or res.get("category_name") or "")

    for r_offset, row in enumerate(rows, start=2):
        data = _loads(row.get("data_json"), [])
        if not isinstance(data, list):
            data = []
        for c_idx in range(width):
            val = data[c_idx] if c_idx < len(data) else None
            ws.cell(row=r_offset, column=c_idx + 1, value=val)
        res = res_by_row.get(int(row["id"]))
        base = width
        if not res:
            for j in range(len(OUTPUT_COLUMNS)):
                ws.cell(row=r_offset, column=base + j + 1, value="")
            continue
        candidates = _loads(res.get("candidates_json"), [])
        cand_text = " | ".join(
            f"{c.get('category_id')}: {c.get('name') or c.get('name_en') or c.get('name_ar') or ''} ({c.get('score')})"
            for c in (candidates[:3] if isinstance(candidates, list) else [])
        )
        reason_note = " | ".join(x for x in (res.get("reason") or "", res.get("note") or "") if x)
        values = [
            str(res.get("category_id") or ""),
            pick_name(res),
            round(float(res.get("match_score") or 0.0), 4),
            res.get("method") or "",
            res.get("status") or "",
            "Yes" if res.get("review_required") else "No",
            res.get("original_category_id") or "",
            res.get("original_category_name") or "",
            cand_text,
            reason_note,
            res.get("reviewed_at") or "",
        ]
        for j, val in enumerate(values):
            cell = ws.cell(row=r_offset, column=base + j + 1, value=val)
            if j == 0:
                cell.number_format = "@"
            elif j == 2:
                cell.number_format = "0.0000"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), f"category_results_{import_id}.xlsx"

