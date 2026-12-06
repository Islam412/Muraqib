# PROJECT BRIEF — Muraqib / LYVO Catalog QA Studio

## What it does
Upload a spreadsheet + product images (filename without extension = SKU; `_1`, `_2`
are extra images of the same SKU). The app auto-detects columns (any sheet, with or
without a header, any start row), evaluates formula prices safely, then detects catalog
problems in names, descriptions, prices and images, suggests concrete fixes, lets a
reviewer accept/reject/edit findings, and exports the findings as CSV + a multi-sheet
Excel report while leaving the original sheet byte-for-byte untouched.

## Non-negotiables
- Cross-platform (Windows/macOS/Linux), one command: `run.py` / `start.*`.
- No hard-coded SKUs, brands, column letters or example errors.
- Keys only in `.env` (gitignored). Never logged, echoed, committed or shown.
- Cheap local checks first (Pillow, rules), then AI in batches; cache by content hash.
- Original sheet is never modified; results go to new sheets.
- One findings table is the single source of truth for UI, Excel and CSV.
- Technical failures (timeouts, DNS, missing/invalid key, quota) are `Not checked`,
  never product issues and never raw exception text.

## Statuses
`OK` | `Fix` | `Needs review` | `Not checked`.

## Findings columns
`sku, field, type, severity, description, evidence, confidence, source, status`.
`sku="ALL"` for batch-wide findings. Types come from `types.json` (fixed taxonomy);
detectors stay generic and map unknown problems to `OTHER`.

## Detection layers
1. Within-row: name AR vs EN (size/color/brand/model/numbers), name vs description,
   price vs sale_price vs has_sale, text hygiene (repeated words, AR/Latin boundary
   spaces, stray symbols, bidi garbling, typos, empty required fields).
2. Cross-row: learn dominant patterns per column and flag deviations; fuzzy-cluster
   tokens to catch inconsistent brand spellings; price/discount outliers; duplicate or
   near-duplicate names/descriptions/images.
3. Images: local checks relative to the batch + two-pass vision LLM (blind description,
   then compare to the sheet). Never claim unverifiable facts (e.g. size from an image).
4. Open-ended auditor LLM per product; strict JSON; drop findings without evidence;
   confidence < 0.5 goes to a low-confidence list.
5. Market prices only when a search provider is configured: Amazon.eg, Noon, Jumia.

## Exports
- `findings.csv` (UTF-8 BOM): one row per finding.
- Excel: untouched original + Summary, Products, Issues, Prices, Orphans/Missing.
  Comments in the selected UI language.

## Review / evaluate
Accept / reject / edit type per finding + add missed issue. Save as golden
(`tests/golden/golden_<batch>.csv`) and evaluate precision/recall vs a golden file.
Detector code must never read golden files (enforced by a test).

## Providers
- Text: Gemini → Groq → OpenRouter (skip providers without a key).
- Vision: Gemini → Anthropic → OpenAI.
- Market: SERPER (gl=eg, hl=ar) → TAVILY → SERPAPI; else `Not checked`.
- Health check per provider, timeouts, retry with backoff, circuit breaker after 3
  consecutive failures. No search-engine HTML scraping.
