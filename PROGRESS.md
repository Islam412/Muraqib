# PROGRESS

## Execution (PROMPT.md A→H)
- [x] Phase A — Audit (`GAP_REPORT.md`); fixtures copied to `tests/fixtures/`.
- [ ] Phase B — Ingest (mapping / formula prices / SKU suffix images).
- [ ] Phase C — Reliability (statuses, providers, single findings source, untouched original).
- [ ] Phase D — Detection layers.
- [ ] Phase E — Exports (findings.csv + Excel sheets).
- [ ] Phase F — Review + golden + evaluate.
- [ ] Phase G — UI/design.
- [ ] Phase H — Tests + selftest + Cosmo run.

## Done before this session
- Export preserves original Excel (openpyxl load + annotate) and writes `<original_name>_audited.xlsx`.
- Audit columns/fills/comments appended; `Product Cards`, `ملخص الفحص`, `Issues`, `Products` sheets.
- DB stores `batches.excel_path`, `products.sheet_name`; ingest stores `sheet_name`/`row_index`.
- Synthetic tests passed (TEST_RUN.md).

## Bugs queued (see GAP_REPORT.md)
- P0: name_ar mapping, formula prices, `_1` image suffix, statuses, technical-failure
  isolation, remove DDGS scraping, untouched original sheet, findings table + CSV.
- P1: provider health/retry/circuit/fallback, ZIP upload, mapping confirmation, SSE,
  layered detectors, market prices.
- P2: review/evaluate/golden, UI redesign, selftest, pytest.

## Next
Phase B: fix `_header_hints` separators + content validation; safe formula evaluation;
SKU suffix image matching; verify Scabali gate (28 / 23 / 5 / 0, Name AR populated).
