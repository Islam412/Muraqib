from __future__ import annotations

import html
import io
import json
import math
import re
from datetime import date, datetime, time as dt_time, timedelta
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from .cat_text import normalize_arabic, normalize_name_key, normalize_text

ROOT = Path(__file__).resolve().parent.parent
ALLOWED_EXTENSIONS = (".xlsx", ".xlsm")
MAX_FILE_BYTES = 120 * 1024 * 1024
MAX_HEADER_ROW = 1000
MAX_COLUMNS = 500
MAX_DATA_ROWS = 200_000
SAMPLE_ROWS = 12

CATEGORY_FIELDS = ["id", "name_en", "name_ar", "description_en", "description_ar"]
PRODUCT_FIELDS = [
    "sku",
    "name_en",
    "name_ar",
    "description_en",
    "description_ar",
    "category_id",
    "category_name",
    "extra_text",
]

_FIELD_ALIASES: dict[str, list[str]] = {
    "id": ["id", "categoryid", "collectionid", "refcollectionid", "catid"],
    "sku": ["sku", "code", "productcode", "itemcode", "skucode", "productsku"],
    "name_en": ["nameen", "productnameen", "englishname", "englishproductname", "titleen", "nameenglish"],
    "name_ar": ["namear", "productnamear", "arabicname", "arabicproductname", "titlear", "namearabic"],
    "description_en": [
        "descriptionen", "productdescriptionen", "descen", "shortdescriptionen", "detailsen", "descriptionenglish",
    ],
    "description_ar": [
        "descriptionar", "productdescriptionar", "descar", "shortdescriptionar", "detailsar", "descriptionarabic",
    ],
    "category_id": [
        "refcollectionid", "collectionid", "categoryid", "catid", "collection", "refcollection",
        "categorycode", "collectioncode",
    ],
    "category_name": ["collectionname", "categoryname", "catname", "collectiontitle", "category"],
    "extra_text": ["tags", "tag", "keywords", "shortdescriptionen", "shortdescriptionar", "shortdescription", "itemtype", "brand", "vendorname"],
}


class ExcelParseError(ValueError):
    """Machine-readable parsing error code."""


def is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return normalize_text(value) == ""
    return False


def cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return ""
        if value.is_integer():
            return str(int(value))
        return str(value)
    if isinstance(value, (datetime, date, dt_time)):
        return value.isoformat()
    return normalize_text(value)


def clean_rich_text(value: Any) -> str:
    """Plain text from a cell, stripping simple HTML tags/entities."""
    text = cell_text(value)
    if not text:
        return ""
    if "<" in text and ">" in text:
        text = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        text = html.unescape(text)
    return normalize_text(text)


def normalize_category_id(value: Any) -> str:
    """Category IDs are TEXT; strip whitespace/NBSP and Excel '.0' suffixes only."""
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return ""
        if value.is_integer():
            return str(int(value))
        return str(value)
    text = normalize_text(value)
    if re.fullmatch(r"-?\d+\.0+", text):
        text = text.split(".", 1)[0]
    return text


def json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, (datetime, date, dt_time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    try:
        return str(value)
    except Exception:
        return None


def validate_upload(data: bytes, filename: str) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ExcelParseError("unsupported_file")
    if not data:
        raise ExcelParseError("empty_file")
    if len(data) > MAX_FILE_BYTES:
        raise ExcelParseError("file_too_large")
    return ext


def _open_workbook(data: bytes, filename: str):
    validate_upload(data, filename)
    try:
        return load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise ExcelParseError("invalid_workbook") from exc


def _close(wb) -> None:
    try:
        wb.close()
    except Exception:
        pass


def _pick_sheet(wb, requested: str | None) -> str:
    names = list(wb.sheetnames or [])
    if not names:
        raise ExcelParseError("sheet_not_found")
    if requested is not None and str(requested).strip() != "":
        if requested not in names:
            raise ExcelParseError("sheet_not_found")
        return requested
    active = getattr(wb, "active", None)
    active_name = getattr(active, "title", None)
    if active_name in names:
        return active_name
    return names[0]


def _parse_header_row(value: Any, default: int = 1) -> int:
    if value is None or str(value).strip() == "":
        return default
    try:
        row = int(str(value).strip())
    except Exception as exc:
        raise ExcelParseError("invalid_header_row") from exc
    if row < 1 or row > MAX_HEADER_ROW:
        raise ExcelParseError("invalid_header_row")
    return row


def _last_nonblank(row: list[Any] | tuple[Any, ...]) -> int:
    last = 0
    for idx, val in enumerate(row or [], start=1):
        if not is_blank(val):
            last = idx
    return last


def _suggested_header_row(rows: list[list[Any]]) -> int:
    first_nonempty = 0
    for idx, row in enumerate(rows, start=1):
        nonempty = sum(1 for val in row[:MAX_COLUMNS] if not is_blank(val))
        if nonempty >= 2:
            return idx
        if nonempty >= 1 and not first_nonempty:
            first_nonempty = idx
    return first_nonempty or 1


def _norm_header(value: Any) -> str:
    text = normalize_arabic(cell_text(value).lower())
    return re.sub(r"[^a-z0-9\u0600-\u06ff]+", "", text)


def auto_map(kind: str, columns: list[dict[str, Any]]) -> dict[str, int]:
    fields = CATEGORY_FIELDS if kind == "categories" else PRODUCT_FIELDS
    # Normalise headers, but do not map id to category_id from product file or vice versa.
    normalized = [(col["index"], _norm_header(col.get("header"))) for col in columns]
    mapping: dict[str, int] = {}
    used: set[int] = set()

    # Pass 1: exact alias matches in field priority order.
    for field in fields:
        aliases = _FIELD_ALIASES.get(field, [])
        for alias in aliases:
            found = None
            for idx, norm in normalized:
                if idx in used or not norm:
                    continue
                if norm == alias:
                    found = idx
                    break
            if found is not None:
                mapping[field] = found
                used.add(found)
                break

    # Pass 2: conservative substring hints for unmapped fields.
    hints = {
        "sku": ("sku", "itemcode", "productcode"),
        "name_en": ("nameen", "englishname", "titleen"),
        "name_ar": ("namear", "arabicname", "titlear"),
        "description_en": ("descriptionen", "descen", "description"),
        "description_ar": ("descriptionar", "descar"),
        "category_id": ("collectionid", "categoryid", "catid"),
        "category_name": ("collectionname", "categoryname", "catname"),
        "extra_text": ("tags", "keywords", "shortdescription", "itemtype"),
        "id": ("categoryid", "collectionid"),
    }
    for field in fields:
        if field in mapping:
            continue
        for hint in hints.get(field, ()):
            found = None
            for idx, norm in normalized:
                if idx in used or not norm:
                    continue
                if hint in norm:
                    found = idx
                    break
            if found is not None:
                mapping[field] = found
                used.add(found)
                break
    return mapping


def _serialize_row(row: list[Any], width: int) -> list[Any]:
    values = [json_safe(v) for v in list(row[:width])]
    if len(values) < width:
        values.extend([None] * (width - len(values)))
    return values


def inspect_workbook(
    data: bytes,
    filename: str,
    kind: str,
    *,
    sheet: str | None = None,
    header_row: Any = None,
) -> dict[str, Any]:
    wb = _open_workbook(data, filename)
    try:
        names = list(wb.sheetnames or [])
        sheet_name = _pick_sheet(wb, sheet)
        ws = wb[sheet_name]
        it = ws.iter_rows(values_only=True)
        initial: list[list[Any]] = []
        for _ in range(SAMPLE_ROWS):
            try:
                initial.append(list(next(it) or []))
            except StopIteration:
                break

        suggested = _suggested_header_row(initial)
        parsed_header = _parse_header_row(header_row, suggested)

        def stream():
            for i, row in enumerate(initial, start=1):
                yield i, row
            i = len(initial)
            for row in it:
                i += 1
                yield i, list(row or [])

        header_values: list[Any] | None = None
        sample_rows: list[list[Any]] = []
        data_rows = 0
        last_col = 0
        seen_rows = 0
        for row_num, row in stream():
            seen_rows = row_num
            if row_num < parsed_header:
                continue
            if row_num == parsed_header:
                header_values = row
                last_col = max(last_col, _last_nonblank(row))
                continue
            nz = _last_nonblank(row)
            if nz == 0:
                continue
            if nz > MAX_COLUMNS:
                raise ExcelParseError("too_many_columns")
            last_col = max(last_col, nz)
            data_rows += 1
            if len(sample_rows) < SAMPLE_ROWS:
                sample_rows.append(row)
        if header_values is None and parsed_header > 1 and parsed_header > seen_rows:
            raise ExcelParseError("invalid_header_row")
        if header_values is None:
            header_values = []
        if last_col > MAX_COLUMNS:
            raise ExcelParseError("too_many_columns")
        if last_col == 0:
            last_col = 1
        columns = []
        for col in range(1, last_col + 1):
            raw = header_values[col - 1] if col - 1 < len(header_values) else None
            columns.append({
                "index": col,
                "letter": get_column_letter(col),
                "header": cell_text(raw),
            })
        samples = [_serialize_row(row, last_col) for row in sample_rows]
        return {
            "kind": kind,
            "filename": filename,
            "sheets": names,
            "sheet": sheet_name,
            "header_row": parsed_header,
            "suggested_header_row": suggested,
            "columns": columns,
            "sample_rows": samples,
            "total_rows": data_rows,
            "mapping": auto_map(kind, columns),
        }
    finally:
        _close(wb)


def load_sheet(
    data: bytes,
    filename: str,
    *,
    sheet: str | None = None,
    header_row: Any = None,
) -> dict[str, Any]:
    wb = _open_workbook(data, filename)
    try:
        names = list(wb.sheetnames or [])
        sheet_name = _pick_sheet(wb, sheet)
        ws = wb[sheet_name]
        it = ws.iter_rows(values_only=True)
        initial: list[list[Any]] = []
        for _ in range(SAMPLE_ROWS):
            try:
                initial.append(list(next(it) or []))
            except StopIteration:
                break
        suggested = _suggested_header_row(initial)
        parsed = _parse_header_row(header_row, suggested)

        header_values: list[Any] | None = None
        rows: list[list[Any]] = []

        def stream():
            for i, row in enumerate(initial, start=1):
                yield i, row
            i = len(initial)
            for row in it:
                i += 1
                yield i, list(row or [])

        for row_num, row in stream():
            if row_num < parsed:
                continue
            if row_num == parsed:
                header_values = row
                continue
            if header_values is None:
                continue
            rows.append(row)
        if header_values is None:
            if parsed > 1:
                raise ExcelParseError("invalid_header_row")
            header_values = []

        cleaned: list[list[Any]] = []
        last_col = _last_nonblank(header_values)
        if last_col > MAX_COLUMNS:
            raise ExcelParseError("too_many_columns")
        count = 0
        for row in rows:
            nz = _last_nonblank(row)
            if nz == 0:
                continue
            if nz > MAX_COLUMNS:
                raise ExcelParseError("too_many_columns")
            count += 1
            if count > MAX_DATA_ROWS:
                raise ExcelParseError("too_many_rows")
            last_col = max(last_col, nz)
            cleaned.append(row)
        if last_col == 0:
            last_col = 1
        header_json = [_serialize_row(header_values, last_col)]
        data_json = [_serialize_row(row, last_col) for row in cleaned]
        columns = []
        for col in range(1, last_col + 1):
            raw = header_json[0][col - 1] if col - 1 < len(header_json[0]) else None
            columns.append({
                "index": col,
                "letter": get_column_letter(col),
                "header": cell_text(raw),
            })
        return {
            "filename": filename,
            "sheets": names,
            "sheet": sheet_name,
            "header_row": parsed,
            "header_cells": header_json[0],
            "rows": data_json,
            "total_rows": len(data_json),
            "columns": columns,
        }
    finally:
        _close(wb)


def coerce_mapping(mapping: Any, allowed_fields: list[str], max_col: int) -> dict[str, int]:
    if isinstance(mapping, str):
        text = mapping.strip()
        if not text:
            mapping = {}
        else:
            try:
                mapping = json.loads(text)
            except Exception as exc:
                raise ExcelParseError("invalid_mapping") from exc
    if mapping is None:
        mapping = {}
    if not isinstance(mapping, dict):
        raise ExcelParseError("invalid_mapping")
    result: dict[str, int] = {}
    for field, value in mapping.items():
        if field not in allowed_fields:
            continue
        if value is None or str(value).strip() == "":
            continue
        try:
            col = int(str(value).strip())
        except Exception as exc:
            raise ExcelParseError("invalid_mapping") from exc
        if col < 1 or col > max_col:
            raise ExcelParseError("invalid_mapping")
        result[field] = col
    return result


def column_value(row: list[Any], col: int | None) -> Any:
    if not col or col < 1 or col > len(row):
        return None
    return row[col - 1]
