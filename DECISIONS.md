# DECISIONS

- 2026-12-05: Project name "Muraqib". Stack: Python/FastAPI + SQLite + vanilla HTML/JS. Cross-platform launcher via `run.py`.
- 2026-12-06: Export must preserve the original uploaded Excel file. Implementation loads the original workbook with `openpyxl` (not pandas) and appends audit columns/comments; original cells/merged ranges/styles/formulas are not rewritten.
- 2026-12-06: Keep generated `Product Cards` as an additional sheet in the same exported workbook, plus `ملخص الفحص`/`Issues`/`Products` for review.
- 2026-12-06: Store `excel_path` in `batches` and `sheet_name`/original `row_index` in `products` so issues map back to the exact uploaded row; add lightweight SQLite migrations for existing DBs.
- 2026-12-06: During reruns preserve ingest mapping/metadata in `batches.summary_json` (merge analysis results instead of overwriting whole summary).
