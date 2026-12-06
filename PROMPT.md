You are working on the EXISTING project "Muraqib / LYVO Catalog QA Studio"
(Python app, run with run.py, served at http://127.0.0.1:8000, config in .env).
Do NOT rebuild from scratch. Inspect the codebase (app/, run.py, requirements.txt,
CLAUDE.md, PROGRESS.md, DECISIONS.md, TEST_RUN.md), then fix and extend it until every
item below passes. Data changes on every run (any spreadsheet, any columns, any images):
NOTHING may be hard-coded (no SKUs, brands, column letters, or example errors).

== SECURITY (non-negotiable) ==
- Never print, log, commit or echo API keys; mask them in logs and in the UI.
- Keys live only in .env (already present, already in .gitignore). If a key is invalid,
  report the provider's error code, not the key.
- Do not call any service not listed in this prompt.

== MEMORY ==
Keep AGENTS.md (pointer), PROJECT_BRIEF.md (this spec condensed), PROGRESS.md
(done / next / bugs), DECISIONS.md (choices and why). Read them first, update them
after every phase. Never redo finished work.

== EXECUTION ==
Run the phases below IN ORDER in this single session. After each phase: run its tests,
commit (git, message "phase X: ..."), update PROGRESS.md. If a phase gate fails, fix it
before moving on; stop and report only if blocked by something I must provide
(e.g. an invalid key). Prefer the simplest reasonable assumption (log it in
DECISIONS.md) over asking me questions. At the end write RUN_REPORT.md with: what
changed (file by file), test results, the acceptance checklist (pass/fail), known
limits, and the exact start command.

== PHASE A — AUDIT ==
Write GAP_REPORT.md: architecture map, how column mapping / checks / export work,
dependencies, dead code, missing env handling, missing tests, every bug you can
confirm by running the app on tests/fixtures. Add a prioritized backlog to PROGRESS.md.
Then continue to Phase B.

== PHASE B — INGEST ==
B1. Column mapping is wrong: for Scabali_Store.xlsx, name_ar is read as empty (Products
    sheet shows Name AR = None, NAME_MISSING for 28/28) although the source column
    name_ar contains Arabic text. Fix: map by header name AND by content (script/language
    detection, non-empty ratio); never map a field to a >90%-empty column when another
    column holds that language; add a mapping-confirmation screen. Must work with or
    without a header row and any start row (Cosmo1155.xlsx has no header, data from
    row 501).
B2. Price cells may be formulas (=19870/2): evaluate them (cached values, or safe
    arithmetic evaluation); unreadable -> Not checked.
B3. SKU/image matching: filename without extension; suffixes _1, _2 are extra images of
    the SAME SKU (SCST1009_1.jpeg -> SCST1009), never orphans; support jpg/jpeg/png/webp;
    ZIP upload; orphan images and products without images reported separately.
Gate: Scabali -> 28 products, 23 SKUs with images (26 files incl. _1 variants as
needed), 5 missing, 0 orphans, Name AR populated for all 28.

== PHASE C — RELIABILITY ==
C1. Statuses: OK | Fix | Needs review | Not checked. Technical failures (timeouts, DNS,
    missing/invalid keys, quota) are NEVER product issues, never "Fix", and never appear as
    raw exception text in comments; they produce Not checked with a short human reason.
C2. Remove all search-engine HTML scraping (DuckDuckGo/Yahoo/Brave). Prices only via
    SERPER (gl=eg, hl=ar) -> TAVILY -> SERPAPI when a key exists; else Not checked.
C3. Provider health check before each batch (one cheap call per provider), request
    timeouts, retries with backoff, circuit breaker (stop a provider after 3 consecutive
    failures), provider fallback: text = Gemini -> Groq -> OpenRouter; vision = Gemini ->
    Anthropic -> OpenAI (skip providers without a key). Use models from .env; if a model
    name returns "not found", list the provider's models via API, choose the closest
    current one, and log it in DECISIONS.md.
C4. Original sheet is NEVER modified (no appended columns, values or widths unchanged);
    results go to new sheets. UI counters, Excel and findings.csv come from ONE findings
    table (single source of truth).
C5. Parallel processing with a concurrency limit, resumable runs, cache by content hash
    (never re-process unchanged rows/images), SSE progress, schema-validated LLM JSON,
    low temperature.
Gate: run with the Gemini key removed -> zero issues of type "unverified" and zero raw
errors; statuses show Not checked. Run with keys -> real findings.

== PHASE D — DETECTION (discover problems by itself, no predefined list) ==
Layer 1 within-row: name_ar vs name_en (size, color, brand, model, numbers), name vs
 description (e.g. a brand spelled differently in name and description), price vs
 sale_price vs has_sale; text hygiene (repeated words, missing space at Arabic/Latin
 boundary, stray symbols, bidi garbling, typos, empty required fields).
Layer 2 cross-row anomalies: learn each column's dominant pattern (format, case,
 formula structure, aspect ratio, resolution, file size) and flag deviations; fuzzy
 cluster tokens across rows to find inconsistent spellings of the same brand/term
 (majority spelling = suggestion; list all variants); price/discount outliers and
 inconsistent discount policy; duplicate/near-duplicate names, descriptions, images.
Layer 3 images: local checks relative to the batch (resolution, aspect/orientation,
 file size, blur, background, format, compression) + vision LLM in two passes:
 (1) BLIND description (product type, dominant colors, visible brand/text, number of
 distinct items, view), (2) compare with the sheet's name -> correct | wrong |
 uncertain, with confidence and one-line evidence. Flag garbled printed text (possible
 AI-edited image). Never claim unverifiable things (e.g. size from an image).
Layer 4 open-ended auditor: per product give the LLM the row, image findings and batch
 stats; ask "list every problem a careful catalog editor would find; cite exact field
 and quoted values; suggest a concrete fix; return nothing if fine". Strict JSON.
 Drop findings without evidence; confidence < 0.5 goes to a separate low-confidence list.
Layer 5 market prices (only with a configured search provider): Amazon.eg, Noon, Jumia;
 store price, URL, date, match confidence; never guess.
Descriptions: review AR+EN for generic/template text repeated across products, wrong
tone/audience, missing details; propose an improved product-specific description in
 both languages without inventing materials, claims or specs.
Gate: Phase D recall target measured in Phase F.

== PHASE E — EXPORTS ==
E1. findings.csv (UTF-8 BOM): sku,field,type,severity,description,evidence,confidence,
    source,status. One row per issue; sku="ALL" for batch-wide issues. `type` from a
    fixed taxonomy in types.json: IMG_MISSING, IMG_ORPHAN, LOW_RESOLUTION, ASPECT_OUTLIER,
    FILE_TOO_LARGE, BLUR, MULTIPLE_ITEMS, GARBLED_TEXT, COLOR_MISMATCH,
    PRODUCT_TYPE_MISMATCH, BRAND_MISMATCH, UNVERIFIED_BRAND, BRAND_SPELLING, MISSING_SPACE,
    DUPLICATE_WORD, SIZE_MISMATCH, NAME_EN_AR_MISMATCH, DESC_GENERIC, DESC_DUPLICATE,
    PRICE_FORMULA_OUTLIER, HIGH_DISCOUNT, SALE_INCONSISTENT, PRICE_ABOVE_MARKET,
    PRICE_BELOW_MARKET, OTHER. Types are labels only; detectors stay generic; unknown
    problems -> OTHER + description (surface frequent OTHER descriptions in the UI).
E2. Excel report: original sheet untouched + sheets Summary, Products (one row per SKU,
    all comments), Issues (same columns as findings.csv), Prices, Orphans/Missing.
    Comments in the selected UI language. No long wrapped text in main sheets.

== PHASE F — REVIEW + GOLDEN + EVALUATE ==
Review screen: Accept / Reject / Edit type per finding + "Add missed issue" form.
"Save as golden" writes tests/golden/golden_<batch>.csv (sku,field,type,severity,
description). "Evaluate" compares findings.csv with a chosen golden file: match on
(sku,type) then (sku,field) partial; report precision, recall, per-type recall, missed
and extra lists, and a trend across runs. Detector code must never read golden files
(enforce with a test). Rejected/accepted patterns lower confidence of repeat false
positives and feed the auditor prompt as examples; never turn them into SKU rules.
Gate: Scabali vs tests/golden/golden_scabali.csv -> recall >= 80% with evidence on
every finding. Extra findings are listed for my manual review (some may be correct).

== PHASE G — UI / DESIGN ==
Use the getdesign MCP server and apply the Apple design system from getdesign.md
(configure in opencode.json: "mcp": {"getdesign": {"type": "remote",
"url": "https://getdesign.md/api/mcp", "enabled": true}}; adapt to the installed
opencode version if the schema differs). Font: Amiri (Google Fonts, Arabic + Latin,
system-ui fallback). Arabic (default, RTL) and English (LTR) with persistent toggle;
Light/Dark via CSS variables (system default + toggle); all strings in i18n files; fast,
minimal, accessible, mobile-first, skeleton loaders. Pages: Upload (+ mapping
confirmation), Progress (SSE), Results (filter/search/sort, image preview beside the
row data), Review, Evaluate, Settings (provider status, thresholds).

== PHASE H — TESTS + RUN ==
- pytest suite covering mapping, formulas, SKU parsing, statuses, exports, golden
  scoring, and "detectors never read golden files".
- One command to start (update run.py / start.sh), plus `python -m app.selftest` that
  runs Scabali end to end and prints the acceptance checklist.
- Also run Cosmo1155.xlsx (no header, data from row 501) with ZERO code changes.

== FINAL ACCEPTANCE (print as pass/fail in RUN_REPORT.md) ==
1. Scabali: 28 products, 23 with images, 5 without, 0 orphans, _1 suffix handled.
2. Name AR populated; no "Arabic name is missing"; no raw error strings anywhere.
3. Missing keys/timeouts -> Not checked, never Fix; invalid key reported by code only.
4. Original sheet unchanged; UI counts == Excel == findings.csv.
5. Recall >= 80% vs golden_scabali.csv; every finding has evidence + confidence.
6. Cosmo1155.xlsx processes without code changes.
7. Arabic/English, dark/light, Amiri font all working.
8. No key appears in any log, file, commit or page.
