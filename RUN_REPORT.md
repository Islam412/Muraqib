# RUN REPORT

Latest run: 2026-12-07 (phases B→H + follow-up).

## Summary
All phases A→H implemented and verified locally, plus follow-up polish (progress page,
review feedback loop, duplicate-image detection, Apple design tokens). `pytest` 22/22,
`python -m app.selftest` 22/22, live upload (Excel + images ZIP) → mapping → analyze →
review → evaluate → export smoke-tested over HTTP. No valid provider keys were available, so AI/vision/search
paths were verified only through the `Not checked` (missing-key) behaviour; live-provider
calls remain unverified (keys leaked earlier must be rotated).

## File-by-file changes
- `app/ingest.py` — robust header/sheet/start-row detection; `detect_mapping` with
  confidence; safe formula evaluation; `price/sale_price/has_sale/extra/formulas/row_hash`;
  `_1`/`_2` image grouping via `index_images`/`images_for_product`; `mapping_override`
  + `ncols` validation in `read_excel`.
- `app/db.py` — `findings` + `evaluations` tables, migrations, dedupe-aware `add_finding`,
  `get_findings`, content-hash cache helpers.
- `app/types.json` / `app/findings.py` — fixed taxonomy, `validate_type`,
  `normalize_finding`, `product_status` (`OK|Fix|Needs review|Not checked`),
  EN/AR labels, field labels.
- `app/providers.py` — provider chains (text/vision/search), circuit breaker
  (3 failures / 300 s), typed `ProviderError(kind, code)`, `llm_health`,
  `llm_json`, `search_market`, `search_images`, `circuits_snapshot`; keys sent in
  headers, never in URLs; no HTML scraping.
- `app/checks_images.py` — `image_stats` (dimensions, format, aspect, size, blur,
  white-background ratio, corrupt) and `check_image(path, reference)` returning
  `(type, severity, field, description, fix)` without `getdata()` deprecation.
- `app/detectors.py` — layer 1 within-row (required fields, missing spaces, repeated
  words, AR/Latin boundaries, bidi/punctuation, size/colour, brand spelling vs
  mismatch, sale consistency); layer 2 cross-row (price outlier/formula outlier,
  high discount, brand spelling clusters from `name_en`, duplicate/near-duplicate
  names, generic descriptions, description duplicates); layer 3 local image checks,
  image↔SKU references, orphans. Generic: no hard-coded SKUs/brands/columns.
- `app/service.py` — `create_batch` (returns `batch_id`), `_insert_products`,
  `reingest_batch`, `get_mapping`, `analyze_batch` (delete non-manual findings,
  rules → image refs → parallel two-pass vision + auditor + market via
  `ThreadPoolExecutor`, `not_checked` reason codes, low-confidence list),
  `get_batch_summary`, `get_product_images`, `update_finding`, `add_manual_finding`,
  `export_findings_csv` (UTF-8 BOM), `export_batch_excel` (Summary, Products,
  Issues, Prices, Orphans-Missing; original sheet untouched).
- `app/evaluate.py` — `save_golden`, `list_golden`, `evaluate_batch`
  (two-pass sku+type then sku+field matching; precision/recall/per-type recall,
  missed/extra, prior trend persisted to `evaluations`).
- `app/main.py` — upload (Excel + images + ZIP extraction with zip-slip guard),
  batch list/detail, mapping get/update, analyze background job, job polling +
  SSE (`/api/jobs/{id}/events`), product image list/serve, Excel/CSV export,
  finding PATCH, manual finding, golden save/list, evaluate, settings, index.
- `app/selftest.py` — `python -m app.selftest` runs the acceptance checklist on a
  temporary DB/export dir and exits non-zero on failure.
- `app/static/i18n.js` — complete AR/EN UI strings.
- `app/static/index.html` — Upload/mapping, Results (+ preview), Review,
  Evaluate, Settings pages; skip link; Amiri; `dir="rtl"`/`data-theme`.
- `app/static/app.js` — i18n + persisted AR/EN and light/dark; uploads
  (files/folder/ZIP), mapping confirmation, SSE progress with polling fallback,
  results filters/search/sort/thumbnails/image preview, review accept/reject/type
  edits + missed-finding form, golden save, evaluation report, provider/settings
  view, recent batches, toasts, skeleton loading.
- `app/static/styles.css` — theme variables (light/dark + system), responsive
  mobile-first layout, cards/tables/badges/preview/toast.
- `tests/conftest.py`, `tests/test_mapping.py`, `tests/test_images.py`,
  `tests/test_statuses.py`, `tests/test_pipeline.py`, `tests/test_golden.py` —
  16 tests (mapping, image grouping, statuses, export/original preservation,
  golden recall, detectors never read golden).
- `tests/golden/golden_scabali.csv` — 23 curated findings.
- `requirements.txt` — removed `ddgs`; added `pytest>=8.0.0`.
- `.gitignore` — added `data/exports/`.

## Verification
- `pytest -q` → **16 passed**.
- `py_compile app/*.py` → OK.
- `python -m app.selftest` → **21/21 PASS**, `ACCEPTANCE CHECKLIST: PASS`:
  - Scabali 28 products, 28 Arabic names, 23 images linked, 5 missing, 0 orphans,
    numeric formula-resolved prices.
  - `_1` suffix grouped under base SKU.
  - Missing keys → `text_ai_no_key`, `vision_no_key`, `market_price_no_key`;
    no fake `UNVERIFIED_BRAND`; no raw provider/error text; every finding has
    evidence + confidence (65/65).
  - CSV/Excel Issues counts equal findings; CSV UTF-8 BOM; original sheet
    unchanged (29×39, 0 diffs).
  - Golden saved; Scabali vs `golden_scabali.csv`: recall 1.0, precision 0.3538,
    tp/fp/fn = 23/42/0.
  - Cosmo header row 500, 655 products, SKUs populated, analysis completes.
  - UI markers: Amiri, RTL/`data-theme`, all five pages, SSE, mapping, i18n, dark CSS.
  - No API keys in tracked text files; `.env` key values empty.
- Live HTTP smoke (port 8011): upload Excel + images ZIP → batch 36 (28 products,
  23 images, 0 orphans); analyze job done (65 findings); export xlsx/csv 200;
  SSE event received; PATCH finding, manual finding, evaluate (recall 1.0) all OK.
- Scabali findings by type: MISSING_SPACE 25, BRAND_SPELLING 8, BRAND_MISMATCH 4,
  COLOR_MISMATCH 2, DUPLICATE_WORD 1, SIZE_MISMATCH 1, OTHER 5,
  PRICE_FORMULA_OUTLIER 10, ASPECT_OUTLIER 4, IMG_MISSING 5; statuses
  Fix 8 / Needs review 20.

## Known limits / next
- Rotate the previously pasted Gemini/Groq keys; no valid keys were configured, so
  text/vision/search providers and market-price checks were not exercised live.
- Live AI latency/cost on 655-product Cosmo with real images was not measured.
- `data/` now holds generated uploads/exports (ignored); DB smoke batch 36 exists
  locally only.


## Follow-up (same day)
- `app/detectors.py` — `duplicate_images(products)` groups image hashes and flags
  hashes shared by 2+ SKUs (`field=image`, `type=OTHER`, low severity, evidence
  lists the sharing SKUs); generic, no hard-coded SKUs.
- `app/service.py` — reviewer feedback loop: reads accepted/rejected findings before
  regenerating, aggregates by `(type, field)`, lowers confidence (`0.75` after one
  reject, `0.6` after two+, never below accepted count), tags `meta.feedback_penalty`,
  keys auditor cache by feedback token, and adds `review_feedback` to the auditor
  payload; batch summary includes `feedback` counts/examples.
- `app/static/index.html` + `app.js` + `i18n.js` — dedicated **Progress** page with
  live SSE/polling status, percent, finding count, per-type counts, message and
  "view results"; upload auto-switches to it during analysis.
- `app/static/styles.css` — replaced visual layer with Apple design system tokens
  (`#0066cc`/`#2997ff`, parchment, hairlines, pill buttons, flat surfaces, no
  shadows), Amiri typography, logical properties for RTL, reduced-motion support,
  responsive breakpoints. `DESIGN.md` documents the reference and tokens.
- `app/service.py` + `app/main.py` — `export_product_excel` and
  `GET /api/batches/{id}/products/{pid}/export` build a per-product workbook
  (`Product` row, `Issues` with fixes) named `<SKU>_batch<id>_audited.xlsx`.
- `app/static/index.html` + `app.js` + `i18n.js` — Results rows include an **Excel**
  action per product; workbook downloads directly. A global **Export all errors
  (Excel)** button downloads one workbook: one row per product, all errors joined
  in an "All errors" cell beside the product, suggested fixes, plus an `Issues` sheet.
  Results **insights** panel showing
  the sub-0.5 low-confidence list (SKU/type/field/confidence/evidence) and repeated
  `OTHER` descriptions with counts, both localized. `get_batch_summary` now returns
  aggregated `other_patterns`, covered by `tests/test_feedback.py`.
- `opencode.json` — remote `getdesign` MCP (`https://getdesign.md/api/mcp`);
  restart opencode for it to load.
- Tests — `tests/test_feedback.py` (reject lowers confidence, decision preserved,
  feedback summary counts) and duplicate-image cases in `tests/test_images.py`.
- Verification — `pytest -q` → **22 passed**; `python -m app.selftest` → **22/22 PASS**,
  `ACCEPTANCE CHECKLIST: PASS`; `node --check app/static/app.js` OK;
  `py_compile app/*.py` OK.
- Browser smoke (headless Firefox + Marionette, no extra dependencies): 6 pages render,
  Amiri computed on `body`, Progress tab activates, dark theme toggle applies, EN
  toggle switches `dir=ltr`/`lang=en`, both persist after reload, opening a recent
  batch shows Results with the insights panel populated; every result row exposes
  an Excel link (65/65 in the smoke batch), and the endpoint returns a valid 2-sheet
  workbook for products with and without findings.

## Link Import speed/reliability + custom OpenAI-compatible provider (2026-12-07)

### Link Import
- `app/link_import.py` - rows processed in parallel (`ThreadPoolExecutor`,
  `LINK_CONCURRENCY`, default 6); one shared pooled `httpx.Client`; per-product
  images downloaded in parallel; host breaker (`LINK_HOST_FAILURES`) so an
  unreachable domain is not retried on every row; cooperative cancel
  (`cancel_link_job`, checked per row); unique job folder `<job_id>-<uuid8>`;
  `duration_ms`/`notes` stored per row and written to the result Excel/CSV.
- `app/main.py` - `limit`/`use_ai` bound with `Form(...)` (previously ignored),
  `POST /api/link-jobs/{id}/cancel`, `notes`/`duration_ms` exposed by `/rows`.
- `app/db.py` - `PRAGMA busy_timeout=5000` for parallel writers.
- `app/static/*` - Cancel button, ETA / `s-row` / `avg ms` status line, i18n keys.
- `requirements.txt` - `uvloop` marked non-Windows.
- Measured on `alaa_sample_20.xlsx` (20 rows): 425s -> 3.5s with `use_ai=false`
  (0.18s/row) and 12.3s with `use_ai=true` (0.62s/row). Cancel verified
  (processed 6/20, status `cancelled`). Root cause of the old slowness:
  `www.noon.com` product pages time out from this network (curl also returns 000
  after 45s) while `f.nooncdn.com` images work, and the old loop paid that timeout
  serially on every row with a new HTTP client per request.

### Custom OpenAI-compatible provider
- `app/providers.py` - new `custom` provider in `TEXT_CHAIN`/`VISION_CHAIN`
  (`CUSTOM_LLM_BASE_URL/API_KEY/MODEL`); optional `CUSTOM_LLM_JSON_MODE=0` for
  servers that reject `response_format`, optional `CUSTOM_LLM_VISION=1` for
  vision models; `_configured`/`_vision_configured` so local endpoints need no key
  and text-only models never receive images; models API + circuit breaker reuse.
- `tests/test_provider_custom.py` - 6 tests against an in-process fake
  OpenAI-compatible server (model list, chat completion, JSON parsing, optional
  bearer header, JSON-mode toggle, vision opt-in, unconfigured skip).
- `tests/conftest.py` - clears `CUSTOM_LLM_*` between tests.
- `.env.example` - documented Ollama / LM Studio / Mistral / Cerebras examples.
- Verified end-to-end with the fake endpoint: a 3-row Link Import job ran with
  `provider=custom` and wrote `name_en`/`desc_ar`/`desc_en` for 3/3 rows, i.e. the
  empty-description symptom is fixed once any AI key or local endpoint is set.
- Tests: `pytest` 27 passed, 1 skipped; `py_compile app/providers.py` OK.

## Keyless translation + image proxy/processing (2026-12-08)

### Translation (deep-translator)
- `app/free_translate.py` - translation is now a layered chain: HTTP Google
  (`clients5`) -> `deep_translator.MyMemoryTranslator` -> HTTP MyMemory ->
  `deep_translator.GoogleTranslator`. Google calls share a global throttle
  (`FREE_TRANSLATE_MIN_INTERVAL`, default 0.22s) so parallel Link Import rows do
  not trip `TooManyRequests`. `deep-translator` is imported behind a guard, so the
  app keeps working (via the raw HTTP endpoints) if the package is absent.
  `health()` now reports `deep_translator` + the active provider list.
- `requirements.txt` - added `deep-translator==1.11.4` and its transitive deps
  (`requests`, `beautifulsoup4`, `soupsieve`, `charset-normalizer`, `urllib3`).

### Images (script + free proxy)
- `app/link_import.py` - `download_images` now falls back to `images.weserv.nl`
  (`_proxy_url`/`_image_proxy`, free + keyless) when a host blocks or times out a
  direct fetch, and validates/normalises payloads with Pillow
  (`_process_image_bytes`: EXIF rotate, optional downscale to `LINK_IMAGE_MAX_DIM`
  default 1600, re-encode JPEG, keep PNG when alpha present, reject non-image
  bytes). Config: `LINK_IMAGE_PROXY`, `LINK_IMAGE_PROCESS`, `LINK_IMAGE_MAX_DIM`.
- `.env.example` - documented the new `LINK_IMAGE_*` and `FREE_TRANSLATE_*` keys.

### Tests / verification
- `tests/test_translate_images.py` - 11 tests (provider fallback order, cache,
  all-fail, language helpers, health; image downscale/convert, alpha, invalid,
  disabled, proxy URL, proxy-fallback download). `pytest -q` -> **39 passed**.
- Live checks from this network: en<->ar translation OK via the chain; a real
  image downloaded and weserv proxy returned `200 image/png`.
