# Decisions (append-only)

- 2026-12-05: Project name = Muraqib (مُراقِب).
- 2026-12-05: Stack = Python 3.10+ / FastAPI + SQLite + vanilla HTML/CSS/JS served by FastAPI. No Node/build step.
- 2026-12-05: Cross-platform launch via `run.py`; OS wrappers `start.bat`, `start.command`, `start.sh`.
- 2026-12-05: UI = Apple-style (getdesign reference), Amiri font only, AR/EN toggle with RTL/LTR, dark/light toggle.
- 2026-12-05: Data is variable per upload. Column detection is content-based (no header; data starts ~row 501 in sample). SKU = image filename stem.
- 2026-12-05: Persistence = SQLite keyed by hashes (file/row/image) to avoid re-running AI. Cheap Pillow checks before AI.
- 2026-12-05: Price sources target Amazon.eg / Noon / Jumia via search API with 24h cache; store source link + timestamp.
- 2026-12-05: Ground truth for QA accuracy = manual comments in Cosmo1155.xlsx columns H/N.

- 2026-12-05: Implemented MVP end-to-end (M0-M7). Image analysis uses Pillow + optional OpenAI/Anthropic vision; text uses rules + optional AI; prices use Serper/SerpAPI with 24h cache and fallback to PRICE_UNKNOWN when no key.
- 2026-12-05: Upload supports drag-drop and folder picker; analysis runs as background job with polling progress to keep UI responsive.
- 2026-12-05: Rerunning analysis clears prior auto-detected issues for the batch to prevent duplicate/stale results; manual statuses can be extended later.
