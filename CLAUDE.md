# Muraqib (مُراقِب) — Product QA Automation

## Goal
Web app: upload Excel + product images (filename = SKU) -> detect issues in name AR/EN, description AR/EN, image quality/correctness, and price vs Egypt market (Amazon.eg / Noon / Jumia) -> suggest fixes -> export commented Excel.

## Non-negotiables
- Runs on Windows + macOS + Linux. No OS-specific paths/commands in app code; always use `pathlib`.
- One-click run: `start.bat` (Win), `start.command` (macOS), `start.sh` (Linux) all call `run.py` using the best available Python launcher (`py`/`python`/`python3`).
- UI: Arabic + English (RTL/LTR toggle), Dark/Light mode, Apple-style design (getdesign MCP), Amiri font only.
- Data changes every upload: NO hardcoded columns or SKUs.
- Excel has NO header; data starts around row ~501. Columns observed (Cosmo1155.xlsx): B=SKU, C=name EN, D=name AR, F=desc EN, G=desc AR, M=price. Auto-detect columns by content, never by fixed index alone.
- SKU = image filename without extension (e.g. COSM4416.jpg -> COSM4416). Support jpg/png/webp.
- Persist all analysis in SQLite keyed by content hash (file hash + row hash + image hash). Never re-run AI if hash unchanged.
- Cheap checks first (Pillow), then AI in batches. Show progress; never freeze UI.
- API keys in `.env` only (never in code). Provide `.env.example`.
- Flag orphan images (image with no product row) and missing images (row with no image).

## Issue types (each: severity + comment + suggested_fix)
PRICE_HIGH, PRICE_LOW, PRICE_UNKNOWN,
NAME_MISMATCH_AR_EN, NAME_TYPO, NAME_MISSING,
DESC_GENERIC, DESC_DUPLICATE, DESC_MISSING, DESC_WEAK,
IMG_LOW_RES, IMG_BLURRY, IMG_WRONG_PRODUCT, IMG_TEXT_OVERLAY, IMG_BAD_ASPECT, IMG_MISSING, IMG_ORPHAN

## Ground truth
Cosmo1155.xlsx manual review: column H has comments (e.g. "السعر مرتفع", "الصورة صغيرة", "الصورة خطا"), column N has tags (photo / Wrong photo). Use to measure AI accuracy.

## Roadmap (do in order, stop for approval after each)
- [ ] M0 Prep: repo skeleton, CLAUDE.md, .env.example, requirements.txt, run.py + start scripts.
- [ ] M1 Foundation: FastAPI + SQLite schema + static UI shell (Apple/getdesign, Amiri, AR/EN RTL/LTR, dark/light).
- [ ] M2 Ingest: upload Excel+images, auto-detect columns (no header), map SKU<->image, show orphans/missing, compute hashes.
- [ ] M3 Image checks (no AI): dimensions, size KB, aspect, format, blur score (Laplacian), background/text-overlay heuristic; store results.
- [ ] M4 AI checks: name AR/EN validation, desc quality + rewrite suggestion, image-vs-product verification (vision); batch + hash cache.
- [ ] M5 Price check: search Amazon.eg/Noon/Jumia via search API, cache 24h, compare vs Excel price, label high/low/ok with source link.
- [ ] M6 Results UI: table with filters (by issue/severity/status), accept/reject/edit suggestion, manual comment.
- [ ] M7 Export & ship: export Excel (summary + details + comments sheets), cross-platform smoke test, finalize start scripts.

## Current status
- Done: M0-M7 MVP + fixes: upload limits removed (Starlette Request.form patch), pixel-based image rules (no KB false positives), name mismatch rule no longer flags Arabic transliteration (only real size/number conflicts; AI handles ambiguous cases), IMG_MISSING recorded on analyze, price check runs for all products with median/+/-20% and Serper/Tavily/ddgs fallback, AI provider fallback (Gemini/Groq/OpenRouter/OpenAI/Anthropic), Product Cards export (per-field comment+suggested+overall status), local paths hidden from report/UI.
- In progress: real-world validation on Cosmo1155.xlsx + ground truth H/N (file not in workspace).
- Next: add `.env` keys (GEMINI_API_KEY or GROQ_API_KEY, SERPER_API_KEY/TAVILY_API_KEY), run real file, compare false positives vs H/N, then tune matching/vision batching.

## Decisions log (append-only)
- 2026-12-05: Project named "Muraqib". Stack: Python/FastAPI + SQLite + vanilla HTML/JS served by FastAPI. Cross-platform launcher via run.py. Memory = this CLAUDE.md + SQLite hash cache.
