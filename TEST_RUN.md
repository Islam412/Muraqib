# Muraqib test run (2026-12-06)

## Environment / setup
- Project: /run/media/islam/1C95FAA833129ACA/project/LYVO
- Cleared caches (DB): analysis_cache_deleted=1315, price_cache_deleted=1522
- Removed app/__pycache__

## Fixes applied before/for this test
1. UI linked-images count was using `p.image_path` but API returns `image_file` (path hidden) -> fixed to `p.image_path || p.image_file` in `app/static/app.js`.
2. Excel column auto-detection failed on small/structured sheets (null mapping) because score threshold was fixed at 5.0 and no header hints -> added header-hint detection + dynamic min score in `app/ingest.py`.
3. Scan slowness/hang: web image reference search and DDGS fallbacks ran during bulk checks even without paid keys -> limited image web-ref to when SERPER/TAVILY key exists, removed DDGS image fallback in bulk path, avoided DDGS market fallback when no paid key configured (`app/providers.py`, `app/service.py`).
4. Progress appeared stuck -> added progress callback updates in `analyze_batch` and wired job progress updates in `app/main.py`.
5. Stale uvicorn process on port 8000 (pid 33411) was killed before restart.

## Test 1: syntax/compile
Command:
  python -m py_compile app/main.py app/service.py app/ingest.py app/providers.py && echo OK
Output:
  OK

## Test 2: column detection sanity (small sheet with header row)
Command (inline python):
  read_excel('/tmp/muraqib_testdata2/products.xlsx')
Output:
  {'sku': 1, 'name_en': 2, 'name_ar': 3, 'desc_en': 5, 'desc_ar': 6, 'price': 12}
  3 2

## Test 3: end-to-end API test (Excel + SKU-named image)
Setup:
- Created Excel with no header rows, header at row 5: SKU, Name EN, Name AR, Desc EN, Desc AR, Price
- Rows:
  - COSM4416, Topface Mascara Black, توب فيس ماسكارا اسود, desc..., 250
  - COSM9999, Missing Image Product, منتج بدون صورة, short desc, 100
- Created image file named COSM4416.jpg (1200x1200)

Command (inline python, FastAPI TestClient):
  POST /api/batches (excel + COSM4416.jpg)
  POST /api/batches/{id}/analyze?use_ai=false&do_price=false
  poll /api/jobs/{job_id}
  GET /api/batches/{id}
  GET /api/batches/{id}/export

Output:
  upload 200 {'batch_id': 24}
  analyze_start 200 {'job_id': '15250f2ec278', 'batch_id': 24, 'status': 'queued'}
  job done 100 done
  batch_status done
  products 2
  product COSM4416 image_file= COSM4416.jpg price= 250.0
  product COSM9999 image_file= None price= 100.0
  issues_count 4
  issue_types Counter({'DESC_WEAK': 2, 'IMG_MATCH_UNVERIFIED': 1, 'IMG_MISSING': 1})
  ISSUE COSM9999 DESC_WEAK | desc_ar | Arabic description is too short
  ISSUE COSM9999 DESC_WEAK | desc_en | English description is too short
  ISSUE COSM4416 IMG_MATCH_UNVERIFIED | image | SKU COSM4416: 1200x1200px, 22.6KB, blur=215.85. Local quality checked; product-image match not AI-verified. Reference web image: not checked (no search API key).
  ISSUE COSM9999 IMG_MISSING | image | No image found for product (matched by SKU/name)
  export 200 application/vnd.openxmlformats-officedocument.spreadsheetml.sheet 11626
  sheets ['Sheet', 'ملخص الفحص', 'Product Cards', 'Issues', 'Products']
  cards_header ['Row', 'SKU', 'Overall Status', 'Product Comment (All Errors)', 'Name EN', 'Name EN Comment', 'Name EN Suggested Fix', 'Name AR']
  card [6, 'COSM4416', 'Review', '[الصورة/Image] SKU COSM4416: 1200x1200px, 22.6KB, blur=215.85. Local quality checked; product-image match not AI-verified. Reference web image: not checked (no search API key).', 'Topface Mascara Black', None, None, 'توب فيس ماسكارا اسود']
  card [7, 'COSM9999', 'Fix', '[الوصف/Description] Arabic description is too short | [الوصف/Description] English description is too short | [الصورة/Image] No image found for product (matched by SKU/name)', 'Missing Image Product', None, None, 'منتج بدون صورة']

Result: PASS (SKU-named image linked correctly; missing image reported correctly; export generated)

## Test 4: 40-product batch (progress + no-hang check)
Setup:
- 40 rows (COSM5001..COSM5040) with matching JPG images named by SKU.
- Ran analyze_batch(..., use_ai=False, do_price=False) directly with progress callback.

Output:
  prog 20 image checks
  prog 65 text checks
  prog 85 price checks
  prog 95 saving
  prog 100 done
  res 40 {'checked': 0}
  products 40 linked 40 issues 40

Result: PASS (all 40 images linked by SKU; analysis completed with progress; no hang)

## Notes
- AI/web-reference checks are skipped when API keys are not configured; this is expected and keeps scan fast.
- For full AI/market checks, configure keys in .env (GEMINI_API_KEY/GROQ_API_KEY/OPENAI_API_KEY and SERPER_API_KEY/TAVILY_API_KEY).
- Existing old batch records in DB were not deleted (only caches cleared).

## Test 5: Export Excel format fix
Command (inline python, FastAPI TestClient): create batch, analyze (use_ai=false, do_price=false), export.

Checks/output:
  sheets ['Product Cards', 'Issues', 'Products List', 'ملخص الفحص', 'Products']
  - No empty default sheet.
  - No name collision with original "Products" sheet (report uses "Products List").
  - Report sheets formatted: freeze=A2, bold header, header fill FFE9EEF5, auto-filter/widths.
  - Product Cards: widths A-D [8.0, 14.0, 14.0, 45.0], status cell colored (Review=FFFFF3CD), issue comment/fix cells colored by severity.
  - COSM9999 row: status Fix (FFF8D7DA), desc_en_comment_fill FFFFF8E1, image comment present.
  - Summary sheet has Metric/Value + totals + issue counts.
  - Original source sheet preserved (not restyled): header bold False/fill 00000000, original values intact (row5 header/SKU..., B6=COSM4416).

Result: PASS
