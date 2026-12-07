# DECISIONS

- 2026-12-05: Project name "Muraqib". Stack: Python/FastAPI + SQLite + vanilla HTML/JS. Cross-platform launcher via `run.py`.
- 2026-12-06: Export must preserve the original uploaded Excel file. Implementation loads the original workbook with `openpyxl` (not pandas) and appends audit columns/comments; original cells/merged ranges/styles/formulas are not rewritten.
- 2026-12-06: Keep generated `Product Cards` as an additional sheet in the same exported workbook, plus `ملخص الفحص`/`Issues`/`Products` for review.
- 2026-12-06: Store `excel_path` in `batches` and `sheet_name`/original `row_index` in `products` so issues map back to the exact uploaded row; add lightweight SQLite migrations for existing DBs.
- 2026-12-06: During reruns preserve ingest mapping/metadata in `batches.summary_json` (merge analysis results instead of overwriting whole summary).
- 2026-12-07: New findings pipeline replaces ad-hoc issue dicts; `findings` table is the only source for UI, CSV and Excel. Types come from `app/types.json`; unknown detector output maps to `OTHER`.
- 2026-12-07: Column mapping is auto-detected and exposed for confirmation/override before analysis (`POST /api/batches/{id}/mapping`); re-ingest deletes and rebuilds products/findings for the batch only.
- 2026-12-07: Technical failures are recorded as `not_checked` reason codes (`text_ai_no_key`, `vision_no_key`, `market_price_no_key`, `*_disabled`) and never become findings; provider details stay out of UI/export text.
- 2026-12-07: Image filenames group by base SKU with `_N` variants; original uploaded workbook is loaded only for read and report sheets are appended, never editing existing cells.
- 2026-12-07: Analysis runs as a background job with SSE progress and polling fallback; AI calls are parallel per product with two-pass vision (blind describe → compare) plus an auditor pass.
- 2026-12-07: Golden files live under `tests/golden/` and are read only by `app/evaluate.py`; a test enforces detectors never reference golden data. Evaluation matches by (sku, type) then (sku, field).
- 2026-12-07: UI is a dependency-free SPA with AR/EN strings in `static/i18n.js`, RTL/LTR and light/dark persisted in localStorage, Amiri for Arabic; keys/thresholds shown masked/read-only in Settings.
- 2026-12-07: Reviewer feedback is aggregate-only by `(type, field)` — never SKU-specific — and only lowers confidence/guides the auditor; it does not auto-approve or hide findings, and rejected rows keep their `rejected` status across re-analysis.
- 2026-12-07: Duplicate images are detected by content hash shared across different SKUs, reported as low-severity `OTHER` findings with the sharing SKUs as evidence (same SKU with `_N` variants is not a duplicate).
- 2026-12-07: Apple design tokens live in `app/static/styles.css` and are documented in `DESIGN.md`; Amiri remains the only UI font (system fallback), surfaces stay flat with hairline borders and pill actions.
- 2026-12-07: `opencode.json` registers the remote `getdesign` MCP at `https://getdesign.md/api/mcp` for design reference; config changes require an opencode restart.
- 2026-12-07: Low-confidence findings stay out of the main findings list but are surfaced in a Results insights panel; repeated OTHER descriptions are aggregated by `get_batch_summary` into `other_patterns`. Both are read from the batch summary API, not duplicated in a new table.
- 2026-12-07: Per-product Excel export is a separate two-sheet workbook (`Product` and `Issues`) generated from the batch summary; it never rewrites the original uploaded workbook, and the full-batch report endpoint remains unchanged.
