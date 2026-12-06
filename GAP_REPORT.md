# GAP REPORT — Muraqib / LYVO Catalog QA Studio

Audit date: 2026-12-07. Inspected `app/`, `run.py`, `requirements.txt`, memory docs and
ran the ingest path on the real fixtures (`tests/fixtures/Scabali_Store.xlsx` + 23
images) and the stored Cosmo upload.

## Architecture map
- `run.py` — bootstraps `.venv`, installs deps, starts `uvicorn app.main:app`, opens browser.
- `app/main.py` — FastAPI app. Upload (`POST /api/batches`), analyze job, poll
  (`GET /api/jobs/{id}`), batch detail, export, static UI. Multipart limits patched.
- `app/ingest.py` — `openpyxl` (read_only, data_only) → samples rows → scores columns →
  builds product dicts; `index_images` / `match_image_for_product`.
- `app/service.py` — `create_batch`, `run_image_checks` (Pillow + optional vision),
  `run_text_checks` (rules + optional LLM), `run_price_checks`, `analyze_batch`,
  `get_batch_summary`, `export_batch_excel`. Contains duplicated/dead provider helpers.
- `app/providers.py` — text/vision provider calls (Gemini/Groq/OpenRouter/OpenAI/
  Anthropic), market search (Serper/Tavily/DDGS), image search.
- `app/checks_images.py` — Pillow local quality checks.
- `app/db.py` — SQLite schema (`batches`, `products`, `issues`, caches) + migrations.
- `app/static/*` — single-page vanilla JS UI (upload, poll, results table).
- `app/utils.py` — SKU/price/text helpers.

## How it works today
1. Upload saves Excel + images under `data/uploads/incoming/<uuid>/`.
2. `create_batch` ingests the first worksheet only, maps 6 fields, matches images by
   SKU/name, inserts products + `IMG_MISSING`/`IMG_ORPHAN` issues.
3. Analyze deletes prior auto issues, runs image → text → price checks, stores counts.
4. Export re-opens the original workbook, **writes audit columns/comments/fills into the
   original sheet**, then adds report sheets.

## Confirmed bugs (reproduced on fixtures)
1. **Name AR empty (Scabali).** `_header_hints` patterns use `name\s*ar`; the header is
   `name_ar`, so the underscore prevents a match. Result: `mapping['name_ar']=None`,
   `name_ar` empty for **28/28** products, producing bogus `NAME_MISSING`.
   Fix: allow `[\s_\-]*` separators and validate by content.
2. **Formula prices lost.** Workbook is read with `data_only=True`; formula cells with no
   cached value return `None` (`=19870/2`, `=7830/2`, …). Prices/sale prices are silently
   dropped. Fix: cached value first, else safe arithmetic evaluation.
3. **`_1`/`_2` images become orphans.** `index_images` normalizes `SCST1009_1` to
   `SCST1009_1`, which never equals the SKU, so extra images are reported as orphans
   instead of attached to the product.
4. **No ZIP upload.** Only the first worksheet is read; upload endpoint accepts only
   separate image files; no archive support.
5. **Statuses wrong.** Only `OK|Fix|Review`; no `Needs review` / `Not checked`.
   `IMG_MATCH_UNVERIFIED` is emitted as a product issue even when no AI key exists.
6. **Technical failures leak as product issues.** Provider errors/quota/timeout can
   become findings; some paths can surface raw exception text.
7. **Search-engine scraping still present.** `_ddgs_search` / `_ddgs_images`
   (DuckDuckGo) are wired in fallbacks; prices must only use Serper→Tavily→SerpAPI.
8. **Original sheet is modified.** `_annotate_original_sheet` appends columns, cell
   comments and fills to the uploaded sheet — violates “original sheet never modified”.
9. **No findings source of truth / no findings.csv.** UI and Excel both read `issues`;
   there is no single findings table, no CSV, no confidence/evidence columns.
10. **Providers lack resilience.** No health check, no retry/backoff, no circuit breaker;
    text fallback order includes OpenAI/Anthropic; vision order not per spec; model
    “not found” is not handled.
11. **Gemini key in URL query string** (`...?key=...`) — can leak via proxies/logs.
12. **Hard-coded fallback layout** in `ingest.read_excel` (“common Cosmo layout B,C,D,
    F,G,M”) violates “no hard-coded columns”.
13. **Cosmo (no header, data from row 501).** Mapping sample uses the first non-empty
    rows; title/merged rows can poison detection. Needs header-less content mapping and
    start-row handling.
14. **Dead/duplicated code** in `service.py` (`_openai_json`, `_anthropic_json`,
    `_openai_vision_json`, `_anthropic_vision_json`, `_extract_price_items`).
15. **No tests / no selftest**, no `pytest` in requirements.
16. **UI gaps:** no mapping confirmation, no SSE, no image preview, no review/evaluate/
    settings pages, strings inline instead of i18n files, no skeleton loaders.

## Missing environment handling
- `.env` absent on first run; no warning when keys are missing/invalid.
- No distinction between “not configured” and “configured but failing”.

## Missing tests
- Mapping (header/no-header/formula), SKU suffix parsing, statuses, exports, golden
  scoring, and “detectors never read golden files”.

## Prioritized backlog
P0: mapping fix, formula prices, SKU suffix images, statuses, technical-failure isolation,
remove scraping, untouched original sheet, findings table + CSV.
P1: provider health/retry/circuit/fallback, ZIP upload, mapping confirmation, SSE,
layered detectors, market prices.
P2: review/evaluate/golden, UI redesign (Amiri, RTL/LTR, dark/light), selftest, pytest.
