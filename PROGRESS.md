# PROGRESS

## Execution (PROMPT.md A→H)
- [x] Phase A — Audit (`GAP_REPORT.md`); fixtures copied to `tests/fixtures/`.
- [x] Phase B — Ingest (mapping / formula prices / SKU suffix images).
- [x] Phase C — Reliability (statuses, providers, single findings source, untouched original).
- [x] Phase D — Detection layers.
- [x] Phase E — Exports (findings.csv + Excel sheets).
- [x] Phase F — Review + golden + evaluate.
- [x] Phase G — UI/design.
- [x] Phase H — Tests + selftest + Cosmo run.

## Done before this session
- Export preserves original Excel (openpyxl load + annotate) and writes `<original_name>_audited.xlsx`.
- Audit columns/fills/comments appended; `Product Cards`, `ملخص الفحص`, `Issues`, `Products` sheets.
- DB stores `batches.excel_path`, `products.sheet_name`; ingest stores `sheet_name`/`row_index`.
- Synthetic tests passed (TEST_RUN.md).

## Done this session
- Ingest: `mapping_override`, confidence, safe formula eval, numeric prices, `_1/_2` grouping.
- Findings single source of truth: `findings` table + `types.json` + `findings.py` statuses.
- Providers: text/vision/search chains, typed errors, health, circuit breaker, no scraping.
- Detectors: within-row (names/desc/price/sale/colour/size/brand spelling), cross-row
  (price/formula outliers, high discount, brand clusters, duplicates/generic desc),
  local image checks + references + orphans.
- Service: batch create/reingest/analyze (parallel AI two-pass + auditor + market),
  not-checked reasons, low-confidence list, summary, image serving, review edits,
  manual findings, CSV + Excel exports (original preserved).
- Evaluate: golden save/list, two-pass scoring (precision/recall/per-type/missed/extra/trend).
- API: Excel/images/ZIP upload, mapping confirm, background analyze job + SSE, exports,
  PATCH/manual findings, golden, evaluate, settings.
- UI: Upload/mapping, Progress (live job status), Results+preview, Review, Evaluate,
  Settings; AR/EN RTL/LTR, light/dark, Amiri, SSE progress with polling fallback,
  skeleton loading, toasts; Apple design tokens in `DESIGN.md`.
- Review feedback loop: rejected (type, field) patterns lower confidence on
  re-analysis and are passed to the auditor; summary exposes feedback counts.
- Duplicate-image detection: identical image hashes reused across SKUs are flagged
  as low-severity `OTHER` findings with shared-SKU evidence.
- Results insights panel: low-confidence findings and repeated `OTHER` descriptions
  are now surfaced in the UI (English/Arabic), satisfying the review visibility gate.
- Per-product **Excel** button beside every Results row; downloads a two-sheet
  workbook (`Product` + `Issues`) named `<SKU>_batch<id>_audited.xlsx`.
- Global **Export all errors (Excel)** button: one workbook with every product in a
  row, all its errors consolidated in an "All errors" cell beside the name, plus
  `Suggested fixes` and a filterable `Issues` sheet.
- Tests: 22 pytest (mapping/images/statuses/pipeline/golden/feedback/no-golden-in-detectors)
  and `app/selftest.py` (22 checks).

## Verified acceptance
- Scabali: 28 products, 28 Arabic names, 23 images, 5 missing, 0 orphans; prices numeric.
- No keys → `Not checked` (`text_ai_no_key`, `vision_no_key`, `market_price_no_key`);
  no fake `UNVERIFIED_BRAND`; no raw errors; all findings have evidence + confidence.
- CSV/Excel counts match; UTF-8 BOM; original sheet unchanged (29×39, 0 diffs).
- Golden Scabali: recall 1.0, precision 0.3538, tp/fp/fn 23/42/0.
- Cosmo: header row 500, 655 products, SKUs, full no-key analysis completes.
- API smoke: upload ZIP → mapping → analyze (SSE) → export → PATCH/manual → evaluate.
- `pytest` 22/22; `python -m app.selftest` 22/22; `py_compile` OK.
- Headless Firefox smoke: 6 pages, Amiri, Progress, dark/EN toggles persist, recent
  batch opens Results with insights; no browser console errors observed.

## Known limits
- Previously pasted provider keys are leaked and must be rotated; no live provider test.
- Cosmo live AI run with 1,153 images not timed/costed.
- `data/` holds local smoke artifacts (ignored).
- The new `custom` provider is verified against an in-process fake endpoint only; no live call to Mistral/Cerebras/Ollama yet.

## Next
- Rotate keys, set `.env`, run a small live AI/vision/market pass and re-run evaluate.
- Set `GROQ_API_KEY`/`OPENROUTER_API_KEY` (free tiers) or `CUSTOM_LLM_BASE_URL` (Ollama/LM Studio/Mistral/Cerebras) in `.env` to fill `name_en`/`desc_ar`/`desc_en` in Link Import without Gemini.
- Optionally tune precision (current extra findings come from broad spelling/price rules).
