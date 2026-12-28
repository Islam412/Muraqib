from __future__ import annotations

import copy
import io
import json
import math
import re
from datetime import date, datetime, time as dt_time, timedelta
from typing import Any

from openpyxl import load_workbook
from openpyxl.formula.translate import Translator
from openpyxl.utils import get_column_letter

from .db import get_conn, utc_now

ALLOWED_EXTENSIONS = (".xlsx", ".xlsm")
SAMPLE_ROWS = 12
SAMPLE_COLUMNS = 60
MAX_HEADER_ROW = 1000
MAX_COLUMNS = 500
MAX_DATA_ROWS = 200_000
MAX_FILE_BYTES = 120 * 1024 * 1024
MAX_TEMPLATE_DELETE_ROWS = 100_000


class TemplateTransferError(ValueError):
    """Domain error whose message is a stable machine-readable code."""


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    return False


def _cell_label(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _json_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return str(value)
        return value
    if isinstance(value, (datetime, date, dt_time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _validate_upload(data: bytes, filename: str) -> str:
    name = (filename or "").strip()
    lower = name.lower()
    if not lower.endswith(ALLOWED_EXTENSIONS):
        raise TemplateTransferError("unsupported_file")
    if not data:
        raise TemplateTransferError("empty_file")
    if len(data) > MAX_FILE_BYTES:
        raise TemplateTransferError("file_too_large")
    return name


def _open_source(data: bytes, filename: str):
    _validate_upload(data, filename)
    try:
        return load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise TemplateTransferError("invalid_workbook") from exc


def _open_template(data: bytes, filename: str, *, keep_vba: bool = False):
    _validate_upload(data, filename)
    try:
        return load_workbook(io.BytesIO(data), data_only=False, keep_vba=bool(keep_vba))
    except Exception as exc:
        raise TemplateTransferError("invalid_workbook") from exc


def _close_book(wb) -> None:
    try:
        wb.close()
    except Exception:
        pass


def _pick_sheet(wb, requested: str | None):
    names = list(wb.sheetnames or [])
    if not names:
        raise TemplateTransferError("sheet_not_found")
    if requested is not None and str(requested).strip() != "":
        if requested not in names:
            raise TemplateTransferError("sheet_not_found")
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
        raise TemplateTransferError("invalid_header_row") from exc
    if row < 1 or row > MAX_HEADER_ROW:
        raise TemplateTransferError("invalid_header_row")
    return row


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _serialize_row(row: list[Any] | tuple[Any, ...], limit: int = SAMPLE_COLUMNS) -> list[Any]:
    values = list(row or [])
    if len(values) > limit:
        values = values[:limit]
    return [_json_value(v) for v in values]


def _last_non_blank_index(values: list[Any] | tuple[Any, ...]) -> int:
    last = 0
    for idx, value in enumerate(values or [], start=1):
        if not _is_blank(value):
            last = idx
    return last


def _suggested_header_row(sample_rows: list[list[Any]]) -> int:
    first_non_empty = 0
    for idx, row in enumerate(sample_rows, start=1):
        non_empty = sum(1 for value in row[:SAMPLE_COLUMNS] if not _is_blank(value))
        if non_empty >= 2:
            return idx
        if non_empty >= 1 and not first_non_empty:
            first_non_empty = idx
    return first_non_empty or 1


def _read_sheet_sample(ws, *, header_row: int | None, source_mode: bool) -> dict[str, Any]:
    """Read a sheet's sheet-level information.

    In `source_mode` (read-only workbook) rows are streamed with iter_rows;
    otherwise (template workbook in normal mode) cells are read directly.
    """
    sheet_max_row = getattr(ws, "max_row", None) or 0
    sheet_max_column = getattr(ws, "max_column", None) or 0

    if header_row is None:
        scan_limit = SAMPLE_ROWS
    else:
        scan_limit = max(header_row, SAMPLE_ROWS)

    rows_raw: list[list[Any]] = []
    if source_mode:
        try:
            iterator = ws.iter_rows(min_row=1, max_row=scan_limit, values_only=True)
            for row in iterator:
                rows_raw.append(list(row or []))
                if len(rows_raw) >= scan_limit:
                    break
        except Exception as exc:
            raise TemplateTransferError("invalid_workbook") from exc
    else:
        # Read existing cells directly so inspecting a template never creates
        # blank cells in rows that the exporter later needs to delete.
        cells_map = getattr(ws, "_cells", {}) or {}
        max_col = min(sheet_max_column or 1, MAX_COLUMNS)
        for r in range(1, scan_limit + 1):
            row = []
            for c in range(1, max_col + 1):
                cell = cells_map.get((r, c))
                row.append(cell.value if cell is not None else None)
            rows_raw.append(row)

    sample_rows = rows_raw[:SAMPLE_ROWS]
    suggested = _suggested_header_row(sample_rows)

    if header_row is None:
        header_row = suggested
    else:
        header_row = _parse_header_row(header_row, suggested)

    if sheet_max_row and header_row > sheet_max_row and header_row > 1:
        raise TemplateTransferError("invalid_header_row")

    while len(rows_raw) < header_row:
        rows_raw.append([])
    header_values = rows_raw[header_row - 1] if header_row - 1 < len(rows_raw) else []

    # Determine the last column worth exposing. Include header cells, sample data
    # cells and (for templates) the first data/pattern row so static columns with
    # a blank header remain visible and can be mapped.
    last_col = _last_non_blank_index(header_values)
    for row in sample_rows:
        last_col = max(last_col, _last_non_blank_index(row))
    if not source_mode:
        pattern_row = header_row + 1
        if pattern_row <= (sheet_max_row or pattern_row):
            max_col = min(sheet_max_column or 1, MAX_COLUMNS)
            cells_map = getattr(ws, "_cells", {}) or {}
            pattern_values = [
                cells_map[(pattern_row, c)].value if (pattern_row, c) in cells_map else None
                for c in range(1, max_col + 1)
            ]
            last_col = max(last_col, _last_non_blank_index(pattern_values))
        else:
            pattern_values = []
    else:
        pattern_values = []

    if last_col > MAX_COLUMNS:
        raise TemplateTransferError("too_many_columns")
    if last_col == 0:
        last_col = min(max(len(header_values), len(rows_raw[0]) if rows_raw else 0), 1)

    columns: list[dict[str, Any]] = []
    for col in range(1, last_col + 1):
        raw_header = header_values[col - 1] if col - 1 < len(header_values) else None
        columns.append({
            "index": col,
            "letter": get_column_letter(col),
            "header": _cell_text(raw_header),
        })

    return {
        "sheet": getattr(ws, "title", "") or "",
        "header_row": header_row,
        "suggested_header_row": suggested,
        "max_row": int(sheet_max_row or 0),
        "max_column": int(sheet_max_column or last_col),
        "columns": columns,
        "sample_rows": [_serialize_row(row) for row in sample_rows],
    }


def inspect_transfer(
    source_data: bytes,
    source_filename: str,
    template_data: bytes,
    template_filename: str,
    *,
    source_sheet: str | None = None,
    source_header_row: Any = None,
    template_sheet: str | None = None,
    template_header_row: Any = None,
) -> dict[str, Any]:
    def _header_override(value: Any) -> int | None:
        if value is None or (isinstance(value, str) and value.strip() == ""):
            return None
        return _parse_header_row(value, 0)

    source_wb = _open_source(source_data, source_filename)
    try:
        source_names = list(source_wb.sheetnames or [])
        src_sheet_name = _pick_sheet(source_wb, source_sheet)
        src_ws = source_wb[src_sheet_name]
        src_info = _read_sheet_sample(src_ws, header_row=_header_override(source_header_row), source_mode=True)
    finally:
        _close_book(source_wb)

    template_wb = _open_template(template_data, template_filename)
    try:
        template_names = list(template_wb.sheetnames or [])
        tpl_sheet_name = _pick_sheet(template_wb, template_sheet)
        tpl_ws = template_wb[tpl_sheet_name]
        tpl_info = _read_sheet_sample(tpl_ws, header_row=_header_override(template_header_row), source_mode=False)
    finally:
        _close_book(template_wb)

    src_info["sheets"] = source_names
    src_info["filename"] = source_filename
    tpl_info["sheets"] = template_names
    tpl_info["filename"] = template_filename
    return {"source": src_info, "template": tpl_info}


def _coerce_mapping(mapping: Any) -> dict[int, int]:
    """Accept a list of {target, source} entries or a {target: source} object."""
    if isinstance(mapping, str):
        text = mapping.strip()
        if not text:
            mapping = []
        else:
            try:
                mapping = json.loads(text)
            except Exception as exc:
                raise TemplateTransferError("invalid_mapping") from exc
    entries: list[tuple[Any, Any]] = []
    if mapping is None:
        mapping = []
    if isinstance(mapping, dict):
        for target, source in mapping.items():
            if source is None or str(source).strip() == "":
                continue
            entries.append((target, source))
    elif isinstance(mapping, list):
        for item in mapping:
            if not isinstance(item, dict):
                raise TemplateTransferError("invalid_mapping")
            source = item.get("source")
            if source is None or str(source).strip() == "":
                continue
            entries.append((item.get("target"), source))
    else:
        raise TemplateTransferError("invalid_mapping")

    result: dict[int, int] = {}
    for target, source in entries:
        try:
            t = int(str(target).strip())
            s = int(str(source).strip())
        except Exception as exc:
            raise TemplateTransferError("invalid_mapping") from exc
        if t < 1 or s < 1:
            raise TemplateTransferError("invalid_mapping")
        if t in result:
            raise TemplateTransferError("invalid_mapping")
        result[t] = s
    if not result:
        raise TemplateTransferError("no_mapping")
    return result


def _validate_mapping_bounds(
    mapping: dict[int, int],
    *,
    template_columns: list[dict[str, Any]],
    template_max_col: int,
    source_columns: list[dict[str, Any]],
    source_max_col: int,
) -> None:
    template_allowed = max((c["index"] for c in template_columns), default=0)
    source_allowed = max((c["index"] for c in source_columns), default=0)
    for target, source in mapping.items():
        if target > template_allowed or source > source_allowed:
            raise TemplateTransferError("invalid_mapping")


def _mapping_label(entry: dict[str, Any], fallback_n: int) -> str:
    label = str(entry.get("header") or "").strip()
    return label or f"Column {fallback_n}"


def _source_sheet_context(source_data: bytes, source_filename: str, sheet: str | None, header_row: Any):
    wb = _open_source(source_data, source_filename)
    try:
        sheet_name = _pick_sheet(wb, sheet)
        ws = wb[sheet_name]
        info = _read_sheet_sample(ws, header_row=_parse_header_row(header_row, 1), source_mode=True)
        return wb, ws, sheet_name, info
    except Exception:
        _close_book(wb)
        raise


def _open_template_context(template_data: bytes, template_filename: str, sheet: str | None, header_row: Any, *, keep_vba: bool = False):
    wb = _open_template(template_data, template_filename, keep_vba=keep_vba)
    try:
        sheet_name = _pick_sheet(wb, sheet)
        ws = wb[sheet_name]
        info = _read_sheet_sample(ws, header_row=_parse_header_row(header_row, 1), source_mode=False)
        return wb, ws, sheet_name, info
    except Exception:
        _close_book(wb)
        raise


def _read_source_rows(ws, header_row: int):
    for row in ws.iter_rows(min_row=header_row + 1, values_only=True):
        yield list(row or [])


def preview_transfer(
    source_data: bytes,
    source_filename: str,
    template_data: bytes,
    template_filename: str,
    *,
    source_sheet: str | None = None,
    source_header_row: Any = 1,
    template_sheet: str | None = None,
    template_header_row: Any = 1,
    mapping: Any,
    preview_limit: int = 15,
) -> dict[str, Any]:
    limit = max(1, min(int(preview_limit or 15), 100))
    mapping_by_target = _coerce_mapping(mapping)

    source_wb, src_ws, src_sheet_name, src_info = _source_sheet_context(
        source_data, source_filename, source_sheet, source_header_row
    )
    try:
        template_wb, tpl_ws, tpl_sheet_name, tpl_info = _open_template_context(
            template_data, template_filename, template_sheet, template_header_row, keep_vba=False
        )
        try:
            _validate_mapping_bounds(
                mapping_by_target,
                template_columns=tpl_info["columns"],
                template_max_col=int(tpl_info.get("max_column") or 0),
                source_columns=src_info["columns"],
                source_max_col=int(src_info.get("max_column") or 0),
            )

            # Template defaults come from the first row below the header (pattern row).
            pattern_row = int(tpl_info["header_row"]) + 1
            pattern_values: dict[int, Any] = {}
            tpl_max_col = max(
                int(tpl_info.get("max_column") or 0),
                max((c["index"] for c in tpl_info["columns"]), default=0),
            )
            tpl_max_col = min(tpl_max_col, MAX_COLUMNS)
            for col in range(1, tpl_max_col + 1):
                value = tpl_ws.cell(row=pattern_row, column=col).value
                if not _is_blank(value):
                    pattern_values[col] = value

            total_rows = 0
            source_preview: list[list[Any]] = []
            src_header_row = int(src_info["header_row"])
            for row in _read_source_rows(src_ws, src_header_row):
                if not any(not _is_blank(v) for v in row):
                    continue
                total_rows += 1
                if total_rows > MAX_DATA_ROWS:
                    raise TemplateTransferError("too_many_rows")
                if len(source_preview) < limit:
                    source_preview.append(row)

            columns = tpl_info["columns"]
            out_rows: list[list[Any]] = []
            tpl_header_row = int(tpl_info["header_row"])
            for row_idx, row in enumerate(source_preview):
                preview_row_number = tpl_header_row + 1 + row_idx
                out_row: list[Any] = []
                for column in columns:
                    col_index = int(column["index"])
                    if col_index in mapping_by_target:
                        src_col = mapping_by_target[col_index]
                        value = row[src_col - 1] if src_col - 1 < len(row) else None
                    else:
                        value = pattern_values.get(col_index)
                        if isinstance(value, str) and value.startswith("="):
                            value = _translate_formula(value, col_index, pattern_row, preview_row_number)
                    out_row.append(_json_value(value))
                out_rows.append(out_row)

            warnings: list[str] = []
            if total_rows == 0:
                warnings.append("source_empty")

            return {
                "source": {
                    "filename": source_filename,
                    "sheet": src_sheet_name,
                    "header_row": src_header_row,
                },
                "template": {
                    "filename": template_filename,
                    "sheet": tpl_sheet_name,
                    "header_row": int(tpl_info["header_row"]),
                },
                "columns": columns,
                "headers": [c["header"] for c in columns],
                "rows": out_rows,
                "preview_limit": limit,
                "source_rows": total_rows,
                "mapped_columns": len(mapping_by_target),
                "template_columns": len(columns),
                "warnings": warnings,
            }
        finally:
            _close_book(template_wb)
    finally:
        _close_book(source_wb)


def _translate_formula(value: Any, col_index: int, pattern_row: int, out_row: int) -> Any:
    if not (isinstance(value, str) and value.startswith("=")):
        return value
    if out_row == pattern_row:
        return value
    letter = get_column_letter(col_index)
    try:
        origin = f"{letter}{pattern_row}"
        dest = f"{letter}{out_row}"
        return Translator(value, origin=origin).translate_formula(dest)
    except Exception:
        return value


def export_transfer(
    source_data: bytes,
    source_filename: str,
    template_data: bytes,
    template_filename: str,
    *,
    source_sheet: str | None = None,
    source_header_row: Any = 1,
    template_sheet: str | None = None,
    template_header_row: Any = 1,
    mapping: Any,
) -> tuple[bytes, dict[str, Any]]:
    mapping_by_target = _coerce_mapping(mapping)

    source_wb, src_ws, src_sheet_name, src_info = _source_sheet_context(
        source_data, source_filename, source_sheet, source_header_row
    )
    try:
        keep_vba = str(template_filename or "").lower().endswith(".xlsm")
        template_wb, tpl_ws, tpl_sheet_name, tpl_info = _open_template_context(
            template_data, template_filename, template_sheet, template_header_row, keep_vba=keep_vba
        )
        try:
            _validate_mapping_bounds(
                mapping_by_target,
                template_columns=tpl_info["columns"],
                template_max_col=int(tpl_info.get("max_column") or 0),
                source_columns=src_info["columns"],
                source_max_col=int(src_info.get("max_column") or 0),
            )

            header_row = int(tpl_info["header_row"])
            pattern_row = header_row + 1

            # Determine the widest column worth writing/carrying over.
            columns_max = max((c["index"] for c in tpl_info["columns"]), default=0)
            mapping_max = max(mapping_by_target.keys(), default=0)
            cells = getattr(tpl_ws, "_cells", {}) or {}
            pattern_value_max = 0
            for (r, c), cell in list(cells.items()):
                if r == pattern_row and not _is_blank(getattr(cell, "value", None)):
                    pattern_value_max = max(pattern_value_max, c)
            max_col = max(columns_max, mapping_max, pattern_value_max)
            max_col = min(max_col, MAX_COLUMNS)
            if max_col <= 0:
                raise TemplateTransferError("invalid_mapping")

            # Capture the pattern row (values, formulas and styles) before deleting it.
            pattern_values: dict[int, Any] = {}
            pattern_styles: dict[int, Any] = {}
            for col in range(1, max_col + 1):
                cell = cells.get((pattern_row, col))
                if cell is None:
                    continue
                value = cell.value
                if not _is_blank(value):
                    pattern_values[col] = value
                if getattr(cell, "has_style", False):
                    pattern_styles[col] = copy.copy(cell._style)
            row_dim = tpl_ws.row_dimensions.get(pattern_row) if hasattr(tpl_ws, "row_dimensions") else None
            pattern_height = getattr(row_dim, "height", None) if row_dim is not None else None

            # Delete existing data rows below the header (pattern row + old data rows).
            last_meaningful_row = header_row
            has_pattern_cells = False
            for (r, c), cell in list(cells.items()):
                if r <= header_row:
                    continue
                if r == pattern_row:
                    has_pattern_cells = True
                if not _is_blank(getattr(cell, "value", None)):
                    last_meaningful_row = max(last_meaningful_row, r)
            if has_pattern_cells:
                last_meaningful_row = max(last_meaningful_row, pattern_row)
            delete_count = max(0, last_meaningful_row - header_row)
            if delete_count > MAX_TEMPLATE_DELETE_ROWS:
                raise TemplateTransferError("template_too_large")
            if delete_count:
                for rng in list(tpl_ws.merged_cells.ranges):
                    if rng.min_row > header_row:
                        tpl_ws.unmerge_cells(str(rng))
                tpl_ws.delete_rows(pattern_row, delete_count)

            written = 0
            skipped_empty = 0
            out_row = header_row + 1
            src_header_row = int(src_info["header_row"])
            for row in _read_source_rows(src_ws, src_header_row):
                if not any(not _is_blank(v) for v in row):
                    skipped_empty += 1
                    continue
                if written >= MAX_DATA_ROWS:
                    raise TemplateTransferError("too_many_rows")
                for col in range(1, max_col + 1):
                    cell = tpl_ws.cell(row=out_row, column=col)
                    style = pattern_styles.get(col)
                    if style is not None:
                        cell._style = copy.copy(style)
                    if col in mapping_by_target:
                        src_col = mapping_by_target[col]
                        value = row[src_col - 1] if src_col - 1 < len(row) else None
                        cell.value = value
                    elif col in pattern_values:
                        value = _translate_formula(pattern_values[col], col, pattern_row, out_row)
                        cell.value = value
                if pattern_height is not None:
                    tpl_ws.row_dimensions[out_row].height = pattern_height
                written += 1
                out_row += 1

            if written == 0:
                raise TemplateTransferError("no_source_rows")

            buf = io.BytesIO()
            template_wb.save(buf)
            return buf.getvalue(), {
                "rows_written": written,
                "skipped_empty": skipped_empty,
                "mapped_columns": len(mapping_by_target),
                "source_sheet": src_sheet_name,
                "template_sheet": tpl_sheet_name,
                "header_row": header_row,
            }
        finally:
            _close_book(template_wb)
    finally:
        _close_book(source_wb)


# ---------------------------------------------------------------------------
# Mapping presets (persisted in SQLite: template_presets)
# ---------------------------------------------------------------------------

def _preset_from_row(row) -> dict[str, Any]:
    try:
        headers = json.loads(row["template_headers_json"] or "[]")
    except Exception:
        headers = []
    try:
        entries = json.loads(row["entries_json"] or "[]")
    except Exception:
        entries = []
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "template_headers": headers if isinstance(headers, list) else [],
        "entries": entries if isinstance(entries, list) else [],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_template_presets() -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM template_presets ORDER BY name COLLATE NOCASE, id ASC"
        ).fetchall()
        return [_preset_from_row(r) for r in rows]
    finally:
        conn.close()


def _clean_preset_entries(entries: Any) -> list[dict[str, Any]]:
    if not isinstance(entries, list):
        raise TemplateTransferError("invalid_mapping")
    cleaned: list[dict[str, Any]] = []
    for item in entries:
        if not isinstance(item, dict):
            raise TemplateTransferError("invalid_mapping")
        target_header = str(item.get("target_header") or "").strip()
        source_header = str(item.get("source_header") or "").strip()
        if not target_header and not source_header:
            continue
        try:
            target_index = int(item.get("target_index")) if item.get("target_index") is not None else None
        except Exception:
            target_index = None
        try:
            source_index = int(item.get("source_index")) if item.get("source_index") is not None else None
        except Exception:
            source_index = None
        cleaned.append({
            "target_header": target_header,
            "target_index": target_index,
            "source_header": source_header,
            "source_index": source_index,
        })
    if not cleaned:
        raise TemplateTransferError("no_mapping")
    return cleaned


def save_template_preset(name: Any, template_headers: Any, entries: Any) -> dict[str, Any]:
    clean_name = str(name or "").strip()
    if not clean_name:
        raise TemplateTransferError("preset_name_required")
    if len(clean_name) > 120:
        clean_name = clean_name[:120]
    headers = [str(h or "").strip() for h in (template_headers or [])] if isinstance(template_headers, list) else []
    clean_entries = _clean_preset_entries(entries)
    name_key = clean_name.lower()
    now = utc_now()
    conn = get_conn()
    try:
        existing = conn.execute(
            "SELECT id FROM template_presets WHERE name_key=?", (name_key,)
        ).fetchone()
        payload_headers = json.dumps(headers, ensure_ascii=False)
        payload_entries = json.dumps(clean_entries, ensure_ascii=False)
        if existing:
            preset_id = int(existing["id"])
            conn.execute(
                "UPDATE template_presets SET name=?, template_headers_json=?, entries_json=?, updated_at=? WHERE id=?",
                (clean_name, payload_headers, payload_entries, now, preset_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO template_presets(name, name_key, template_headers_json, entries_json, created_at, updated_at)"
                " VALUES(?,?,?,?,?,?)",
                (clean_name, name_key, payload_headers, payload_entries, now, now),
            )
            preset_id = int(cur.lastrowid)
        conn.commit()
        row = conn.execute("SELECT * FROM template_presets WHERE id=?", (preset_id,)).fetchone()
        return _preset_from_row(row)
    finally:
        conn.close()


def delete_template_preset(preset_id: int) -> bool:
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM template_presets WHERE id=?", (int(preset_id),))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()
