# حالة المشروع — Muraqib / LYVO Catalog QA Studio

> **اقرأني أولًا:** هذا الملف هو سجل الحالة الحيّ للمشروع.
> أي وكيل (opencode) يفتح المشروع **يجب أن يقرأ هذا الملف قبل أي شغل**.
> **قاعدة إلزامية:** كل خطوة أو تغيير يتم عمله — يُسجَّل هنا فورًا في قسم
> «سجل التغييرات» بالتاريخ والملفات المتأثرة، ويُحدَّث قسم «اللي فاضل».
> لا تبدأ خطوة جديدة قبل تحديث الحالة بعد الخطوة السابقة.

آخر تحديث: 2026-12-27 (إضافة Playwright fallback لجلب أسعار صفحة نون — متحقق حي على رابط نون)

---

## نظرة عامة
تطبيق Python (FastAPI + SQLite + واجهة vanilla HTML/JS) لتشغيله: `run.py` على
`http://127.0.0.1:8000` والإعدادات في `.env`. يرفع جدول + صور منتجات، يكتشف
الأعمدة تلقائيًا، يفحص الكتالوج (أسماء/أوصاف/أسعار/صور)، يقترح إصلاحات، يسمح
بالمراجعة (Accept/Reject/Edit)، ويصدّر CSV + Excel متعدد الشيتات **مع الحفاظ على
الملف الأصلي بدون أي تعديل**.

---

## اللي خلص ✔ (المراحل A→H)
- [x] **A — Audit:** `GAP_REPORT.md`، تجهيز fixtures في `tests/fixtures/`.
- [x] **B — Ingest:** اكتشاف الأعمدة بالاسم والمحتوى + شاشة تأكيد الـ mapping، تقييم
      الفورمولا آمن، أسعار رقمية، تجميع صور `_1/_2` تحت نفس الـ SKU.
- [x] **C — Reliability:** الحالات `OK | Fix | Needs review | Not checked`،
      سلاسل providers + health + circuit breaker، مصدر findings واحد، الأصل ما يتعدلش.
- [x] **D — Detection:** 5 طبقات (within-row / cross-row / صور محلية+vision / auditor / market).
- [x] **E — Exports:** `findings.csv` (UTF-8 BOM) + Excel (Summary, Products, Issues, Prices, Orphans/Missing).
- [x] **F — Review + Golden + Evaluate:** حفظ golden، حساب precision/recall، detectors ما تقرأش golden.
- [x] **G — UI/Design:** Upload/Progress/Results/Review/Evaluate/Settings، عربي/إنجليزي، RTL/LTR، دارك/لايت، خط Amiri.
- [x] **H — Tests + Selftest + Cosmo:** suite + `python -m app.selftest` + تشغيل Cosmo1155.

### إضافات بعد المراحل
- صفحة Progress بـ SSE + polling fallback، insights panel (low-confidence + OTHER patterns).
- Review feedback loop (rejected/accepted يخفضوا الثقة ويعطوا أمثلة للـ auditor).
- كشف الصور المكررة عبر hash مشترك بين SKUs.
- تصدير Excel لكل منتج + زر "Export all errors (Excel)" شامل.
- **Link Import:** معالجة متوازية + إلغاء + مجلد فريد لكل job + `duration_ms`/`notes`،
      مقيّد: 425s → 3.5s (بدون AI) / 12.3s (بـ AI) على 20 صف.
- **Custom OpenAI-compatible provider** (`CUSTOM_LLM_*`) — Ollama/LM Studio/Mistral/Cerebras.
- **ترجمة مجانية بدون مفتاح** (`app/free_translate.py`) + fallback vision→text في الـ providers.
- **ترجمة بمكتبة `deep-translator`** (2026-12-08): سلسلة layered — HTTP Google →
  `deep-translator` MyMemory → HTTP MyMemory → `deep-translator` Google، مع throttle
  عام (0.22s) لتجنّب rate-limit. المكتبة اختيارية (import محمي) فالتطبيق بيشتغل بدونها.
- **سحب/معالجة الصور** (2026-12-08): fallback عبر **images.weserv.nl** (مجاني/بدون مفتاح)
  لسحب الصور من الهوستات المتعطلة + معالجة Pillow (EXIF rotate, تصغير اختياري، تحويل
  jpg/png مع الحفاظ على الشفافية). يتحكم فيها `LINK_IMAGE_PROXY` / `LINK_IMAGE_PROCESS`
  / `LINK_IMAGE_MAX_DIM`. متحقق live (تنزيل صورة + weserv 200).

---

## التحقق الحالي (Verification)
- `pytest -q` → **103 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`) (آخر تشغيل 2026-12-27، بعد إضافة 3 اختبارات Playwright fallback في `tests/test_noon_api.py`).
- **نون — Playwright live (2026-12-27):** `_noon_html_page` على رابط `N39168154A` رجّع `price=95.0 EGP` عبر Chrome headless (بعد فشل direct HTML و`r.jina.ai` المحظور 401). Job حي #119 (صف واحد، `use_ai=false`) → `status=done`, `price=95.0`, `page_price=95.0`, `source_price=953.0`, `currency=EGP`, `extraction_source=noon_api+html`, 5 صور، بدون warnings.
- Link Import smoke (5 صفوف، `use_ai=false`، عبر سيرفر 8010): **5/5 ok في 12.35s**،
  `extraction_source=noon_api`، 5 صور/صف، أسماء AR/EN + وصف AR/EN كامل،
  `ai_provider=None` (صفر نداءات DeepSeek).
- Noon JSON API live: 5 SKUs في 0.16–0.75s لكل منتج (بعد ضبط headers).
- `python -m app.selftest` → كان `22/22 PASS` + `ACCEPTANCE CHECKLIST: PASS`.
- Scabali: 28 منتج، 28 اسم عربي، 23 صورة، 5 بدون، 0 orphans، أسعار رقمية.
- Golden Scabali (قياس محدّث 2026-12-23): recall 1.0، precision 0.639 (tp/fp/fn = 23/13/0). الـ 13 FP: `OTHER` (price statistical outlier) 5، `BRAND_SPELLING` 3، `MISSING_SPACE` 3، `BRAND_MISMATCH` 2. (الرقم القديم ~0.35 كان من تشغيل أقدم قبل تحسينات القواعد.)
- Cosmo1155: header row 500، 655 منتج، SKUs ممتلئة، الفحص بدون مفاتيح يكتمل.
- ترجمة live: en→ar و ar→en ناجحة عبر السلسلة الجديدة.
- صور live: تنزيل صورة حقيقية + weserv proxy (200، image/png) ناجح.
- سعر Noon مصر لايف (2026-12-23): المنتج الأول `N39168154A` → `page_price=95.0 EGP` / `price=95.0` من صفحة HTML (عبر `_reader_proxy_page` لما HTML المباشر يعمل timeout)، `extraction_source=noon_api+html`، وصفر سعر من الـ API.
- استيراد لايف كامل (2026-12-24، job 91، `alaa.xlsx` أول 5 صفوف بدون AI): 5/5 ok في 16.3s وأسعار الصفحة: 95 / 129 / 239 / 250 / 200 جنيه (`extraction_source=noon_api+html`).

---

## اللي فاضل ⏳
1. **مفاتيح API:** عمل rotate للمفاتيح المسرّبة + ضبط `.env` + تشغيل live حقيقي لمسارات
   AI/vision/market + إعادة Evaluate (دلوقتي متحقق فقط من سلوك `Not checked` بدون مفاتيح).
   - **DeepSeek:** الكود جاهز (provider + model alias + thinking off + tests)، لكن
     `DEEPSEEK_API_KEY` في `.env` لسه فاضي — محتاج لصق المفتاح وإعادة تشغيل السيرفر
     ثم smoke test على `data/samples/alaa_sample_5.xlsx`.
2. **ضبط Precision:** recall ممتاز لكن ~0.35 — كثير من findings الزائدة من قواعد
   الإملاء/السعر تحتاج ضبط (اختياري لكن مستحسن).
3. **اختبار الـ custom provider لايف:** متحقق منه فقط على fake endpoint، لسه على
   Mistral/Cerebras/Ollama الحقيقي.
4. **قياس زمن/تكلفة Cosmo** (655 منتج + 1153 صورة) بصور ومفاتيح حقيقية.
5. **commits معلّقة:** تغييرات شغّالة **لسه مش متعمولها commit** في `app/link_import.py`،
   `app/providers.py`، `app/free_translate.py`، `requirements.txt`، `.env.example`،
   `tests/test_translate_images.py` (وغيرها)، ومجلدات `data/link_jobs/` artifacts مش نضيفة.
6. **جاري (طلب 2026-12-26 — تجربة أول منتج 2026-12-27):** شيت إكسيل بروابط منتجات
   (نون/أمازون/مواقع تانية) → سحب الاسم/الوصف/السعر من صفحة الرابط + ترجمة AR/EN +
   **اقتراح اسم ووصف تسويقي (marketing copy) وترجمته AR/EN** + تصدير Excel.
   - **تم:** إضافة حقول `marketing_name_ar/en` و`marketing_desc_ar/en` لسكيما الـ AI
     (single + batch)، `_finalize_link_row`، أعمدة Excel، `/rows` API، وجدول نتائج الـ UI
     + i18n. تغيير الاسم/الوصف ليُفضّل اسم صفحة المنتج (`scraped_name`) على اسم الشيت،
     و`ai_needed = use_ai` (لأن التسويق يحتاج LLM). اختبارات جديدة (3) في `test_noon_api.py`.
   - **تجربة أول منتج** (`alla_sample_10/alaa_sample_10.xlsx` — Noon `N39168154A`، job 107):
     السحب ✓ (اسم+وصف من صفحة نون، سعر 95 EGP بدل 953 في الشيت، 5 صور محمّلة)،
     الترجمة AR/EN ✓ (الاسم من صفحة المنتج بعد الإصلاح)، المخرجات في
     `data/link_jobs/107/`.
   - **المتبقي/المعطّل:** التوليد التسويقي لم يعمل: مفتاح DeepSeek في `.env` موجود لكن
     الـ API يرجع **HTTP 402 (رصيد غير كافٍ)**؛ باقي المفاتيح فاضية. Ollama المحلي متاح
     (`qwen2.5-coder:7b`) لكن جرّبناه: بطيء (~40-55s/منتج) وجودته في العربي ضعيفة ومخترعة
     (مثال ترجمة غلط "كتاب صياغة" + ادعاء UV) فمش مناسب كبديل للإنتاج. مطلوب مفتاح شغّال
     (Gemini/Groq/OpenRouter مجاني أو شحن DeepSeek) لاستكمال التسويق. دعم أمازون لسه
     غير مُختبر/غير مضمون.
7. **[x] منجز (طلب retry للنواقص — 2026-12-27):** retry للـ job ولصف محدد مع تخزين
   النواقص/المحاولات في SQLite وإعادة المحاولة للناقص فقط (سعر الصفحة، الترجمة،
   التسويق، الصور).
   - **باك-إند:** جدول `link_failures` + helpers في `app/db.py`، كشف النواقص
     `detect_row_failures` ومزامنة الـ ledger `sync_link_job_failures` وإعادة المحاولة
     `retry_link_job`/`queue_link_retry` في `app/link_import.py` (مع `attempts`،
     `last_attempt_at`، `resolved_at`، وتحديث ملخص الـ job + ملف Excel الناتج)،
     `reset_llm_circuits` + إعادة ضبط host circuit، endpoints
     `POST /api/link-jobs/{id}/retry` و`POST /api/link-jobs/{id}/rows/{row_index}/retry`
     و`GET /api/link-jobs/{id}/failures`، وإظهار `failures/retryable` في `/rows`.
     lazy sync للـ ledger عند فتح job قديم عبر `GET /api/link-jobs/{id}` و`/rows`.
   - **UI:** زر «إعادة محاولة النواقص» في صفحة Link Import (مع عدد النواقص)، وعمود
     «النواقص» في جدول النتائج يعرض badges لكل مرحلة + زر «إعادة المحاولة» لكل صف،
     ومفاتيح i18n عربي/إنجليزي، وتحديث حالة التقدم أثناء retry.
   - **اختبارات:** `tests/test_link_retry.py` (7 اختبارات) + `pytest -q` →
     81 passed, 1 skipped, 1 failed مسبقًا (`test_scabali_end_to_end`) + `node --check`
     ناجح لـ app.js/i18n.js.
8. **[x] منجز (طلب retry للـ job كاملة + الرجوع لأي job من السجل — 2026-12-27):**
   - **Full retry:** `queue_link_retry(..., full=True)` + `_retry_full_link_job` +
     `retry_link_job(..., full=True)` في `app/link_import.py` يعيدون تشغيل كل الصفوف
     من ملف الإكسل الأصلي (بدون تعديل الأصل) مع مسح النتائج/الصور المشتقة وإعادة
     scrape/تحميل/ترجمة/تسويق، ويحافظون على نفس `job_id`، ويجمعون التوكنز مع
     السابق، ويحدّثون `retry_count/last_retry_*` وExcel/Log. endpoint جديد
     `POST /api/link-jobs/{id}/retry-full` (409 أثناء التشغيل، 400 لو الأصل ناقص).
   - **سجل retry:** جدول `link_retry_events` في `app/db.py` يسجّل كل عملية retry
     (scope: job/row/full، الحالة، النواقص قبل/بعد، الصفوف، AI calls، التوكنز،
     الوقت، الخطأ) مع endpoints `GET /api/link-jobs/{id}/retries` و
     `GET /api/link-retries?limit=` (آخر العمليات مع بيانات الـ job).
   - **UI:** زر «إعادة تشغيل الـ job كاملة» (`#linkRetryFullBtn`) بتأكيد قبل التنفيذ،
     عمود «النواقص / المحاولات» في جدول Usage (يعرض عدد النواقص وعدد الـ retries وآخر
     وقت)، وجدول «سجل إعادة المحاولات (Retry log)» في صفحة Usage بأزرار «فتح الـ job»
     لكل عملية (الرجوع لأي job اتعملها retry)، وأزرار retry النواقص/الكاملة مباشرة
     من جدول Usage، مع i18n عربي/إنجليزي.
   - **اختبارات:** 3 اختبارات جديدة في `tests/test_link_retry.py` (full retry يعيد كل
     الصفوف ويحدّث النتائج/السجل، endpoint full retry + إعادة فتح الـ job من السجل/API،
     تسجيل retry للـ job والصف في السجل) → إجمالي 10 في الملف، `pytest -q` →
     84 passed, 1 skipped, 1 failed مسبقًا + `node --check` ناجح.

9. **[x] منجز (طلب Website Import — 2026-12-27):** صفحة جديدة: إدخال لينك موقع → اكتشاف كل المنتجات → سحب اسم/سعر/وصف/صور بدون AI → استيراد وتصدير Excel/صور/ZIP/retry من نفس pipeline.
   - **باك-إند:** `app/website_import.py` (تطبيع الروابط، اكتشاف المنصة: Shopify `/products.json` مع pagination/retry، WooCommerce Store API، sitemap/robots مع فهرسة، ثم crawl HTML محدود كـ fallback؛ `discover_products` للـ preview، `create_website_job` يبني Excel وسيط بروابط المنتجات، `run_website_job` يشغّل `run_link_job` بـ `use_ai=False`، `list_website_jobs`). تحسين `link_import`: دعم عمود Currency في Excel (بدون افتراض EGP لو العمود موجود)، توسيع استخراج السعر النصي لعملات USD/EUR/GBP/ر.س/د.إ. endpoints: `POST /api/website-import/discover`، `POST /api/website-import/jobs`، `GET /api/website-import/jobs`، `POST /api/website-import/jobs/{id}/cancel`، و`/api/link-retries` بيرجع `job_type/site_url`.
   - **UI:** صفحة «استيراد من موقع» في السايدبار: إدخال URL + حد المنتجات + خيار AI (افتراضيًا مقفول)، زر اكتشاف يعرض جدول المنتجات المكتشفة بـ checkboxes (كلها محددة + تحديد الكل)، استيراد المحدد/الكل، شريط تقدم، جدول نتائج (صورة/SKU/رابط/اسم AR-EN/وصف AR-EN/سعر/سعر الصفحة/حالة/نواقص + retry لكل صف)، أزرار تحميل Excel/صور ZIP/Log وإلغاء/retry النواقص/full retry، ورجوع لأي Website job من Usage وسجل retry تلقائيًا للصفحة الصحيحة.
   - **اختبارات:** `tests/test_website_import.py` (11 اختبار: تطبيع/هيورستيك الروابط، Shopify pagination + 429 retry، WooCommerce Store API، sitemap index + فلترة، generic crawl + dedup، إنشاء job/Excel وسيط، اكتشاف تلقائي، أخطاء الإدخال، end-to-end بدون AI + full retry مع الحفاظ على بيانات الموقع، endpoints/قائمة الـ jobs) → 11 passed. `pytest -q` → 95 passed, 1 skipped, 1 failed مسبقًا (`test_scabali_end_to_end`) + `py_compile` + `node --check` ناجح.
   - **حد معروف:** التحقق الحي على `fielgarage.com` / `apexscrubs.com` لم يكتمل من البيئة الحالية (fielgarage `/products.json` رجع 429 وapexscrubs غير قابل للوصول)، فالمسار متحقق باختبارات fixtures؛ التشغيل الحي يحتاج شبكة تسمح بالوصول للموقع.

10. **[x] منجز (طلب التحكم في الـ job: إيقاف مؤقت / متابعة / إلغاء — 2026-12-27):** تحكم كامل في jobs الـ Link Import والـ Website Import (نفس الجداول والـ endpoints).
    - **باك-إند:** خريطة تحكم `_CONTROLS` (`pause`/`cancel`، والإلغاء له الأولوية) + `pause_link_job` و`cancel_link_job` و`queue_link_resume` و`resume_link_job` في `app/link_import.py`. `run_link_job(..., resume=True)` يوقظ الـ job من نقطة التوقف: الصفوف المحفوظة لا تُعاد، الصور/الترجمة/التوكنز المحفوظة تُحافظ، ويستأنف الصفوف المتبقية. `retry_link_job(..., resuming=True)` يستأنف retry الناقص مع `retry_partial` وحدث retry واحد. `_retry_full_link_job(resume=True)` يستأنف full retry عبر `full_retry_meta`. الحالات الجديدة: `paused` + `paused_from` + `phase` (`pausing`/`paused`/`resuming`/`cancelling`).
    - **API:** `POST /api/link-jobs/{id}/pause` و`POST /api/link-jobs/{id}/resume` (مع `/cancel` الحالي يدعم الآن الـ paused ويُلغيه فورًا)، وأكواد الأخطاء 404/409/400 واضحة (`job_not_found`, `job_running`, `job_not_stopped`, `job_paused`, `source_file_missing`). زر/حالة retry بترفض أثناء `paused` (`job_paused`).
    - **UI:** أزرار Pause/Resume/Cancel في صفحتي Link Import و Website Import، إظهار/إخفاء حسب الحالة، واجهة تعرض `paused`/`pausing`/`resuming` في شريط التقدم، واستعادة الحالة من Usage/سجل retry. مفاتيح i18n عربي/إنجليزي جديدة.
    - **اختبارات:** `tests/test_job_control.py` (5 اختبارات: pause/cancel/resume للـ run مع الحفاظ على النتائج، cancel/resume أثناء التشغيل، pause/resume للـ retry الناقص، pause/resume لـ Website Import مع الحفاظ على `job_type=website`، وتحقق حالات/أكواد الـ API) → 5 passed. `pytest -q` → **100 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`) + `py_compile` + `node --check` ناجحين، وإعادة تشغيل سيرفرات 8000/8005 مع تحقق حي من الـ endpoints.

11. **[x] منجز (Playwright fallback لجلب صفحة نون — 2026-12-27):** بعد تحليل فشل الأسعار (direct HTML ReadTimeout + `r.jina.ai` رجّع 401 بسبب حظر الـ IP للطلبات المجهولة)، أُضيف بديل مجاني بمتصفح محلي headless.
    - **ملف جديد:** `app/browser_fetch.py` — `fetch_html(url)` يشغّل Playwright (chrome ثم msedge ثم chromium) مع حجب الصور/الفيديو/الخطوط لتسريع التحميل، semaphore للتحكم في التوازي (افتراضي 2)، timeout، وإعدادات env: `LINK_PLAYWRIGHT`, `LINK_PLAYWRIGHT_CHANNEL`, `LINK_PLAYWRIGHT_TIMEOUT_MS`, `LINK_PLAYWRIGHT_CONCURRENCY`, `LINK_PLAYWRIGHT_HEADLESS`, `LINK_PLAYWRIGHT_EXECUTABLE`.
    - **التكامل:** `app/link_import.py` → `_playwright_fetch_html` + استخدامه كـ fallback أخير داخل `_noon_html_page` بعد direct HTML و reader proxy، مع تسجيل `playwright_failed:<Error>` في warning وعدم كاش الفشل. الاستخراج نفسه من HTML (`_html_price`/`_html_page_fields`) بدون تغيير، و`extraction_source` يفضل `noon_api+html`.
    - **اعتماديات/إعدادات:** `playwright==1.66.1` و`greenlet==3.5.6` في `requirements.txt`؛ إعدادات جديدة في `.env.example`.
    - **اختبارات:** 3 اختبارات جديدة في `tests/test_noon_api.py` (fallback Playwright عند فشل reader، تسجيل فشل Playwright بدون كاش، تعطيل `LINK_PLAYWRIGHT=0`) → `test_noon_api.py` 29 passed، و`pytest -q` → **103 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`) + `py_compile` ناجح.
    - **تحقق حي:** Playwright على رابط نون حقيقي `N39168154A` رجّع 95 EGP واسم/وصف/5 صور؛ وتشغيل API job #119 (صف واحد، `use_ai=false`) انتهى `done` بـ `page_price=95.0 EGP` و`extraction_source=noon_api+html`. تم إعادة تشغيل سيرفرات 8000/8005.

### منجز — الترجمة + سحب/معالجة الصور (2026-12-08)
- **الترجمة:** اتعملت بمكتبة **`deep-translator`** (أضيفت لـ `requirements.txt`) كطبقة
  إضافية: HTTP Google → dt MyMemory → HTTP MyMemory → dt Google (throttled). لو
  المكتبة مش متسطّبة، الكود بيرجع تلقائيًا للـ HTTP endpoints القديمة.
- **الصور:** **سكربت Python** (httpx + Pillow) + **خدمة مجانية** (images.weserv.nl) كـ
  fallback للسحب، مع معالجة Pillow (EXIF/تصغير/تحويل) والتحقق إن الـ payload صورة فعلية.
- الملفات: `app/free_translate.py`، `app/link_import.py`، `requirements.txt`،
  `.env.example`، `tests/test_translate_images.py`.

---

## حدود معروفة (Known limits)
- المفاتيح اللي اتلصقت قبل كده مسرّبة ولازم تتعمل rotate.
- تشغيل Cosmo الـ live بالصور (1153 صورة) ما اتقاسش زمنه/تكلفته.
- `data/` فيه artifacts محلية (متجاهلة في git).
- custom provider متحقق offline فقط.

---

## ملفات مفتاحية
- `run.py` — نقطة التشغيل. `app/main.py` — API. `app/service.py` — منطق الدفعات.
- `app/ingest.py` — اكتشاف الأعمدة/الفورمولا/SKU. `app/detectors.py` — طبقات الكشف.
- `app/providers.py` — سلاسل LLM/vision/search. `app/link_import.py` — استيراد بالروابط.
- `app/free_translate.py` — ترجمة بدون مفتاح. `app/evaluate.py` — precision/recall.
- `app/static/*` — الواجهة (index.html / app.js / i18n.js / styles.css).
- `tests/` — pytest. `tests/golden/golden_scabali.csv` — المرجع الذهبي.

## أوامر سريعة
- تشغيل: `python run.py` (أو `.venv/bin/python run.py`)
- اختبارات: `.venv/bin/python -m pytest -q`
- selftest: `.venv/bin/python -m app.selftest`

---

## سجل التغييرات (Changelog — append-only)
> كل خطوة تتسجل هنا: التاريخ — الوصف — الملفات المتأثرة.

- **2026-12-08 — إنشاء ملف الحالة:** إضافة `STATUS.md` (هذا الملف) لجمع حالة المشروع
  كاملة (خلص/فاضل/حدود/ملفات/تحقق) + سجل تغييرات حيّ يُحدَّث أولًا بأول. — الملفات:
  `STATUS.md` (جديد).
- **2026-12-08 — ربط opencode بالملف:** تحديث `AGENTS.md` و`opencode.json` بحيث يقرأ
  opencode `STATUS.md` تلقائيًا قبل بدء أي شغل داخل المشروع. — الملفات: `AGENTS.md`،
  `opencode.json`.
- **2026-12-08 — تثبيت القاعدة:** تأكيد أن `opencode.json` صالح (JSON سليم) وأن
  `AGENTS.md` + `opencode.json` يشيرون لـ `STATUS.md`. القاعدة سارية: **كل خطوة =
  تحديث فوري لهذا الملف** (Changelog + «اللي فاضل»). — الملفات: `STATUS.md`.
- **2026-12-08 — اتجاه جديد (خطة):** تحديث الحالة بخطة المستخدم: الترجمة تتعمل بـ
  **package Python**، وسحب/معالجة الصور عبر **سكربت Python أو خدمة مجانية**. لسه
  بانتظار تأكيد اختيار المكتبة/الخدمة قبل التنفيذ (بدأت بقسم «خطة قادمة»). — الملفات:
  `STATUS.md`.
- **2026-12-08 — تثبيت `deep-translator`:** `pip install deep-translator==1.11.4` في
  `.venv` (+ requests/bs4/urllib3/charset-normalizer/soupsieve)؛ اختبار live: MyMemory
  يعمل، Google HTTP يعمل، DT Google بيرجّع TooManyRequests (لهذا في throttle). — الملفات:
  `requirements.txt`.
- **2026-12-08 — طبقة الترجمة:** `app/free_translate.py` بقى سلسلة layered (HTTP Google →
  dt MyMemory → HTTP MyMemory → dt Google) + throttle عام 0.22s + import محمي +
  `health()` بيعرض المزوّدين. اختُبر live en↔ar. — الملفات: `app/free_translate.py`.
- **2026-12-08 — سحب/معالجة الصور:** `app/link_import.py` أضاف weserv proxy fallback
  (`_proxy_url`/`_image_proxy`)، معالجة Pillow (`_process_image_bytes`: EXIF، تصغير،
  تحويل jpg/png، رفض غير الصور)، وإعدادات `LINK_IMAGE_*`. اختُبر live: تنزيل صورة +
  weserv 200 + المعالجة. — الملفات: `app/link_import.py`، `.env.example`.
- **2026-12-08 — اختبارات:** إضافة `tests/test_translate_images.py` (11 اختبار: ترجمة
  layered/cache/fail + معالجة صور + proxy fallback). `pytest -q` → **39 passed**. —
  الملفات: `tests/test_translate_images.py`.
- **2026-12-08 — بدء اختبار ميداني:** المستخدم طلب تيست المشروع على ملفات
  `/home/islam/Documents/test-file-Muraqib` (برة: `Link Import.xlsx`؛ جوه مجلد
  `Scabali Storeee`: `Scabali Store.xlsx` + مجلد `photo/`). جاري الفحص والتشغيل
  وإصلاح أي أخطاء. — الملفات: `STATUS.md`.
- **2026-12-09 — دعم DeepSeek Flash:** إضافة provider `deepseek` (OpenAI-compatible،
  `deepseek-flash` = V4.1-Flash، يدعم vision) في مقدمة سلاسل text/vision؛ تطبيع
  الأسماء القديمة (`deepseek-flash-v1`, `deepseek-chat`, …) إلى `deepseek-flash`؛
  تعطيل thinking افتراضيًا لتقليل التكلفة/الزمن (`DEEPSEEK_THINKING=0`)؛
  `DEEPSEEK_BASE_URL` اختياري للـ proxy/testing. أضيفت `tests/test_provider_deepseek.py`
  (4 اختبارات على fake server: key/endpoint/model/thinking/alias). — الملفات:
  `app/providers.py`، `.env.example`، `tests/conftest.py`، `tests/test_provider_deepseek.py`.
- **2026-12-09 — تقليل الاعتماد على DeepSeek:** إعادة ترتيب صف Link Import بحيث
  التعبئة المجانية (ترجمة الاسم بالـ keyless translator + ترجمة الوصف الموجود) تتم
  **قبل** أي نداء LLM؛ الـ AI يُستدعى فقط للنقص الحقيقي (وصف مفقود / صورة فقط /
  فشل ترجمة الاسم). الـ AI يملأ الفراغات فقط ولا يستبدل قيمة أصلية. — الملفات:
  `app/link_import.py`.
- **2026-12-09 — Noon JSON API:** استخراج مجاني بدون مفتاح عبر
  `https://www.noon.com/_vs/nc/mp-customer-catalog-api/api/v1/u/{sku}/p` قبل HTML scrape
  (بيشتغل لما صفحة HTML بتعمل timeout) ويرجّع name/description/specs/images/price/brand
  في ~0.7–1.0s. أضيف `_is_noon_url`/`_noon_sku_from_url`/`_strip_html`/`_noon_specs_text`/
  `_scrape_noon_api` + `tests/test_noon_api.py` (4 اختبارات). — الملفات:
  `app/link_import.py`، `tests/test_noon_api.py`.
- **2026-12-09 — `.env`:** تعطيل Ollama المحلي (غير مثبت على الجهاز) وتعليف
  `CUSTOM_LLM_*`، وإضافة بلوك DeepSeek مع `DEEPSEEK_API_KEY=` فاضي بانتظار المفتاح. — الملفات:
  `.env`.
- **2026-12-09 — تحقق:** `pytest -q` → **46 passed, 1 skipped** بعد إضافة اختبارات
  DeepSeek/Noon. (كان 38 passed قبل إضافتهم.) — الملفات: `tests/*`.
- **2026-12-09 — إصلاح Noon + الترجمة الطويلة (بعد smoke حقيقي):** الـ Noon API كان
  بيرجع `None` فورًا بسبب اسم دالة غلط (`_client`/`http_timeout` بدل `_get_client`/
  `_http_timeout`)؛ اتصلح. كمان الـ endpoint بيرفض الطلبات اللي مش شبه المتصفح، فأضفنا
  `_NOON_HEADERS` (Origin/Referer/sec-fetch-*) — النتيجة live: 5 SKUs في 0.16–0.75s.
  أضفنا `translate_long_text` (تقسيم الوصف ≤450 حرف/قطعة) لتقليل فشل الترجمة المجانية
  وبالتالي تقليل اللجوء لـ DeepSeek. الـ fast path (بدون AI) بقى يجرّب Noon API كمان
  فيجيب الوصف/الصور الإضافية بدون أي تكلفة. — الملفات: `app/link_import.py`،
  `app/free_translate.py`، `tests/test_noon_api.py`، `tests/test_translate_images.py`.
- **2026-12-09 — نتيجة smoke (5 صفوف، بدون AI):** 5/5 ok في **12.35s**، 5 صور/صف،
  أسماء AR/EN + وصف AR/EN، `extraction_source=noon_api`، `ai_provider=None`.
  `pytest -q` → **52 passed, 1 skipped**. — الملفات: `STATUS.md`.
- **2026-12-09 — توفير إضافي في DeepSeek:** صورة المنتج ما تتبعتش للـ LLM إلا لو
  الصف "صورة فقط" (مفيش اسم)، لتوفير vision tokens على الصفوف النصية. — الملفات:
  `app/link_import.py`، `tests/test_noon_api.py`.
- **2026-12-09 — تحقق نهائي:** `py_compile OK` + `pytest -q` → **53 passed, 1 skipped**.
  السيرفر شغّال على 8010 بآخر كود. — الملفات: `STATUS.md`.
- **2026-12-09 — زر تحميل الصور (ZIP باسم SKU):** إضافة endpoint
  `GET /api/link-jobs/{job_id}/images` يبني ZIP للصور المحمّلة بأسماء `<SKU>.<ext>`
  (ولو فيه أكتر من صورة: `<SKU>_1`, `<SKU>_2` ...). زر جديد في صفحة Link Import
  (`Download images (ZIP, SKU names)` / `تحميل الصور (ZIP باسم SKU)`) يظهر بعد اكتمال
  الـ job. متحقق على job 14: ZIP رجّع 200 وبداخله 24 ملف بأسماء SKU. — الملفات:
  `app/link_import.py`, `app/main.py`, `app/static/index.html`, `app/static/app.js`,
  `app/static/i18n.js`, `STATUS.md`.

- **2026-12-09 — Batching لطلبات AI في Link Import:** دمج صفوف الـ AI النصية في طلب واحد
  (افتراضي 10 صفوف/طلب، `LINK_AI_BATCH_SIZE` قابل للضبط 1-20) بدل طلب لكل صف. التنفيذ:
  phase 1 scrape/download/free-fill بالتوازي (بدون LLM) → phase 2 batching للصفوف
  النصية المحتاجة AI عبر `_ai_extract_batch()` → phase 3 finalize+persist؛ صفوف الصورة-فقط
  (vision) تظل طلب/صف. ملخص الـ job يرجع `ai_requests/ai_rows/ai_batch_size`. smoke وهمي
  (25 صف، batch=10): 3 طلبات AI بأحجام 10/10/5. — الملفات: `app/link_import.py`,
  `.env.example`, `STATUS.md`.

- **2026-12-09 — Dedup + قياس توكنز Link Import:** (1) Dedup قبل المعالجة: نفس
  `source_url`/`image_url` (أو SKU) يتعالج مرة واحدة وتُنسخ النتيجة للصفوف المكررة
  (`dedup_of_row_index`) بدون scrape/AI إضافي. (2) تسجيل usage من رد DeepSeek/المزوّد
  (`prompt_tokens/completion_tokens/total_tokens`)؛ للدفعات يتم تقسيمها تقريبًا على
  عدد الصفوف في الدفعة، ويتجمع الإجمالي في ملخص الـ job ويُعرض في UI. smoke وهمي (6 صفوف
  منهم 2 مكرر): `ai_requests=1, ai_rows=4, deduped=2, total_tokens=480`. — الملفات:
  `app/providers.py`, `app/link_import.py`, `app/static/app.js`, `STATUS.md`.

- **2026-12-10 — صفحة الاستهلاك + حفظ العمليات + تكلفة تقديرية + فلاتر:** إضافة تبويب/صفحة
  منفصلة `#usage` لاستهلاك Link Import: جدول بكل العمليات (من DB) مع التاريخ/الملف/الحالة/
  الصفوف/AI requests/التوكنز/التكلفة التقديرية، إجماليات، وفلاتر (اليوم/آخر 7 أيام/آخر 30 يوم/
  هذا الشهر/الشهر الماضي/مخصص + حالة). أزرار لكل عملية: فتح + تحميل Excel/صور ZIP/Log في أي وقت.
  API جديد `GET /api/link-jobs` لقائمة العمليات. التكلفة التقديرية تُحسب من التوكنز عبر
  `AI_COST_PROMPT_PER_1M_USD` و`AI_COST_COMPLETION_PER_1M_USD` (افتراضي 0). تخزين العمليات
  موجود في SQLite (`link_jobs/link_rows`) والملفات على القرص تحت `data/link_jobs/`.
  تحقق: py_compile + pytest 53 passed,1 skipped + node --check. — الملفات:
  `app/main.py`, `app/link_import.py`, `app/providers.py`, `app/static/index.html`,
  `app/static/app.js`, `app/static/i18n.js`, `.env.example`, `STATUS.md`.

- **2026-12-10 — تسريع رفع Link Import + إصلاح سلوك الـ progress:** السبب: الـ progress bar كان يقيس بايتس الإرسال فقط (على localhost يقفز 0→100 فورًا) بينما طلب `/api/link-jobs` كان ينتظر نسخ الملف + قراءة/parse الإكسيل (`create_link_job/read_link_rows`) قبل الرد. الإصلاح: `create_link_job` بقى إنشاء job سريع فقط؛ قراءة الإكسيل انتقلت للخلفية داخل `run_link_job` (phase=parsing ثم processing) مع تحديث `total_rows` بعد الـ parse؛ و`read_link_rows` بقى `openpyxl read_only+data_only` مع streaming. الـ UI يعرض "Processing: preparing file..." لحد ما يظهر total_rows. تحقق: pytest 53 passed,1 skipped + node --check. — الملفات: `app/main.py`, `app/link_import.py`, `app/static/app.js`, `STATUS.md`.

- **2026-12-10 — تسريع معالجة Link Import (pipelined + parallel AI batches):** تنفيذ طلب "ماشي" لتحسين السرعة: (1) pipeline المعالجة بدل 3 مراحل متسلسلة كاملة — تجهيز الصفوف بالتوازي ويبدأ الـ AI فور جهوز دفعة نصية، مع حفظ فوري لكل صف جاهز؛ (2) تشغيل دفعات AI النصية بالتوازي (`LINK_AI_CONCURRENCY` افتراضي 3، 1-8) مع قفل state؛ (3) تخطي scrape لصفحة المنتج عندما صف المصدر يحتوي بيانات كافية (اسم/سعر + صورة) أو الرابط صورة مباشرة (مع الإبقاء على Noon API المجاني كـ fast path). صفوف image-only/vision تظل طلب/صف. أمان: استثناءات دفعة الـ AI لا تُسقط الصفوف. تحقق: py_compile + pytest 53 passed,1 skipped + smoke وهمي (6 صفوف، 1 مكرر، وصف ناقص): 1 AI request / 5 صفوف / deduped=1 / 750 tokens / 2.44s. uvicorn أُعيد تشغيله على 8000. — الملفات: `app/link_import.py`, `.env.example`, `STATUS.md`.

- **2026-12-10 — ضبط بطء الـ bulk:** ملاحظة المستخدم إن bulk batching بطّأ المعالجة. السبب المحتمل: batch=10 بيكوّن prompt كبير فيستغرق الـ LLM وقت أطول. تعديل افتراضي آمن: `LINK_AI_BATCH_SIZE` من 10→5 (توازن سرعة/تكلفة) مع الإبقاء على التوازي `LINK_AI_CONCURRENCY=3`؛ القيم قابلة للضبط من `.env`. تحقق: py_compile. — الملفات: `app/link_import.py`, `.env.example`, `STATUS.md`.

- **2026-12-10 — ضبط المستخدم للتجربة:** بناءً على طلب المستخدم، تم ضبط `LINK_AI_BATCH_SIZE=1` في `.env` المحلي لتجربة أسرع (طلبات AI أصغر/متوازية) مع الإبقاء على `LINK_AI_CONCURRENCY=3`؛ أُعيد تشغيل uvicorn على 8000 لالتقاط الإعداد. — الملفات: `.env` (محلي)، `STATUS.md`.

- **2026-12-10 — إصلاح صفحة Usage (التحميل + التاريخ):** المستخدم أبلغ أن روابط التحميل في Usage لا تعمل وطلب إضافة التاريخ. تم (1) جعل تحميل Excel/ZIP/Log من Usage/Link Import عبر رابط مباشر (`<a download>` + fallback) بدل fetch->blob الذي كان قد يفشل صامتًا في بعض المتصفحات؛ (2) إظهار تاريخ الإنشاء + تاريخ الانتهاء في جدول Usage وتوضيح عنوان العمود؛ (3) إصلاح مفاتيح i18n العربية/الإنجليزية للتاريخ/العنوان. التحقق: node --check. — الملفات: `app/static/app.js`, `app/static/index.html`, `app/static/i18n.js`, `STATUS.md`.

- **2026-12-09 ? Link Import: results table + image preview + pagination + import/export:** Added a results table in the Link Import page showing image thumbnail, SKU, Name (AR/EN), Description (AR/EN), and status, with Prev/Next pagination (`GET /api/link-jobs/{id}/rows?offset&limit`). Added `GET /api/link-jobs/{id}/image?name=...` for row image preview. Import/Export buttons confirmed: upload+Start (import) and Download result Excel / Download images ZIP (SKU names) / Download log CSV (export). Files: `app/main.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `STATUS.md`.

- **2026-12-09 ? Rollback:** Reverted the last UI-only cost-saving popup questionnaire (user clarified they wanted questions for them, not a UI popup). Link Import table/image/ZIP fixes remain. ? files: `app/static/index.html`, `app/static/app.js`, `app/static/styles.css`, `app/static/i18n.js`, `STATUS.md`.
- **2026-12-12 — تحسين ستايل الزراير والـ responsive:** توحيد ستايل كل الزراير/الأزرار (`.primary/.btn-secondary/.pill/.export-mini`) بحالات hover/active/disabled واضحة، وإضافة ستايلات ناقصة (`.hidden`, `.progress-track/.progress-fill`, `.stats-grid`, `.data-table`, `.usage-filters`) وتحسين تنسيق الفورم/الجداول. ضبط responsive لكل الشاشات (980/733/480px): سايدبار off-canvas، لفّ الفلاتر والأكشنز، جداول بتمرير أفقي، وشبكات إحصائيات متجاوبة. — الملفات: `app/static/styles.css`, `STATUS.md`.
- **2026-12-12 — Authentication + admin seed:** إضافة نظام تسجيل دخول أدمن (جلسة cookie + حماية `/api/*` ما عدا health/login/me) مع جداول `users/sessions` في SQLite، هاش كلمات مرور PBKDF2، وseed أدمن عند أول تشغيل من `.env` (`ADMIN_EMAIL/ADMIN_PASSWORD/ADMIN_NAME`) + أمر `python -m app.seed_admin --force`. واجهة تسجيل دخول/خروج + مفاتيح i18n. تم seeding أدمن افتراضي محليًا (`admin@muraqib.local` / `admin1234`) واختبار API (401 بدون دخول، login ok، me ok، batches ok). — الملفات: `app/auth.py`, `app/db.py`, `app/main.py`, `app/seed_admin.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `app/static/styles.css`, `.env.example`, `STATUS.md`.

- **2026-12-12 — Login sidebar + superuser + إدارة المستخدمين:** إخفاء الـ sidebar/الـ topbar في صفحة تسجيل الدخول (`body.auth-mode` + JS). دعم دور `superuser` (is_super) وترقية admin seed/`seed_admin` لإنشاء superuser. إضافة endpoints: تغيير كلمة المرور للمستخدم (`POST /api/auth/change-password`)، وإدارة المستخدمين للأدمن (`GET/POST /api/admin/users`, `PATCH /api/admin/users/{id}`) مع صلاحيات (permissions) ودور/هاتف. عند إنشاء حساب: إرسال بيانات الدخول Email (SMTP) وWhatsApp (Twilio) عند توافر الإعدادات. واجهة Settings: قسم "حسابي" لتغيير الباسورد + قسم "Users & access" للأدمن لإنشاء حساب وتحديد صلاحيات. تحديث schema (`users.phone/permissions_json/is_super/must_change_password`) + `.env.example`. — الملفات: `app/db.py`, `app/auth.py`, `app/main.py`, `app/seed_admin.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `app/static/styles.css`, `.env.example`, `STATUS.md`.

- **2026-12-12 — إنشاء حساب superuser مطلوب:** تم إنشاء/تحديث حساب superuser (admin) بالبريد المطلوب مع كل الصلاحيات (`*`, is_super=1, role=superuser) في قاعدة البيانات المحلية؛ وتم التحقق من تسجيل الدخول برمجيًا. — الملفات: `data/db/muraqib.sqlite` (محلي), `STATUS.md`.

- **2026-12-23 — تشغيل على port 8005 + superadmin `super`:** بناءً على طلب المستخدم: (1) تحديث/تأكيد حساب superuser باسم مستخدم `super` وكلمة مرور `super` (البريد الموجود `super@gmail.com`، `role=superuser`, `is_super=1`, `permissions=["*"]`) بعد أن كان الاسم `super` محجوزًا لحساب موجود فتمت إعادة ضبط كلمة مروره وصلاحياته. (2) تشغيل uvicorn على `http://127.0.0.1:8005` (بدون إيقاف الخدمات الأخرى). التحقق: `/api/health` OK + `POST /api/auth/login` بـ `super/super` → 200 + `/api/auth/me` → superuser + `/api/batches` → 200. — الملفات: `data/db/muraqib.sqlite` (محلي), `STATUS.md`.

- **2026-12-23 — عمود مستقل لسعر نوون (`noon_price`):** سعر Noon API بقى يُحفظ في حقل/عمود خاص باسم `noon_price` منفصل عن `price` (السعر الأصلي/النهائي) في نتيجة الصف وملف Excel الناتج وواجهة نتائج الاستيراد و`/api/link-jobs/{id}/rows`، دون استبدال السعر الموجود. أُضيفت أعمدة `Price` و`Noon price` لجدول النتائج + مفاتيح i18n عربي/إنجليزي. التحقق: اختبارات جديدة في `tests/test_noon_api.py` (9 passed) + live على Noon (`noon_price=17.0` مقابل `price=999.0` من صف المصدر) + `node --check` + إعادة تشغيل السيرفر على 8005. ملاحظة: `test_pipeline.py::test_scabali_end_to_end` فاشل مسبقًا (يتوقع شيتات `Product`/`Issues` بينما `_product_workbook` ينتج شيت `Worksheet` واحد؛ ملفات `service.py`/`test_pipeline.py` لم تُعدَّل). — الملفات: `app/link_import.py`, `app/main.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `tests/test_noon_api.py`, `STATUS.md`.

- **2026-12-23 — تعديل اسم العمود لـ `page_price` + إصلاح سعر الصفحة:** بناءً على توضيح المستخدم (الروابط من مواقع متعددة، والأسعار المطلوبة هي سعر الصفحة الفعلي مش سعر ملف الإكسل): استُبدل `noon_price`/«Noon price» بـ `page_price`/«سعر الصفحة» (عام لكل المصادر: Noon API + JSON-LD/Next/meta لأي موقع)، و`price` النهائي بقى يفضّل `scraped_price` (سعر الصفحة) على `source_price` مع الاحتفاظ بـ `source_price` في Excel. كمان اتصلح bug في `scrape_product_page` كان بيمنع استخراج/تخزين سعر Noon في المسار الكامل (`cache_set` بـ signature غلط + ناقص `commit`)، وأُضيف اختبار regression. التحقق: `pytest -q` → 58 passed, 1 skipped, 1 failed مسبقًا (`test_scabali_end_to_end`) + live Noon (`source_price=999.0`, `price=17.0`, `page_price=17.0`) + `node --check` + سيرفر 8005 محدّث. — الملفات: `app/link_import.py`, `app/main.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `tests/test_noon_api.py`, `STATUS.md`.

- **2026-12-23 — تشخيص وإصلاح سعر المنتج الأول (17 بدل 95/953):** السبب إن Noon JSON API العام (`.../api/v1/u/{sku}/p`) بيخدم **كتالوج الإمارات (AED)** حتى لروابط `egypt-ar` (عنوان الـ meta بيقول `Best Price UAE | Dubai, Abu Dhabi`)، فكان بيرجّع أول عرض `17` AED ويتوسم خطأ بـ `EGP` بسبب اعتماد اللغة في الرابط، فبيطيّح سعر الشيت المصري (953). الإصلاح: (1) كشف عملة الـ API الفعلية من الرد + احترام `?o=<offer_code>` لاختيار العرض المطابق للرابط؛ (2) لو عملة الـ API مختلفة عن عملة متجر الرابط (مثل AED مقابل EGP)، **ما ننشرش الرقم الغلط** ونضيف تحذير `noon_api_currency_mismatch:AED_vs_EGP` في `notes`، فيرجع `price` لسعر الشيت و`page_price` فاضي بدل 17؛ (3) مسح كاش Noon القديم الملوث في DB. حدود معروفة: صفحة Noon مصر HTML بتعمل timeout متكرر، فالسعر المصري الدقيق مش متاح حاليًا عبر الـ API المجاني ده. التحقق: 4 اختبارات جديدة في `tests/test_noon_api.py` → 13 passed، و`pytest -q` → 61 passed, 1 skipped, 1 failed مسبقًا + سيرفر 8005 محدّث. — الملفات: `app/link_import.py`, `tests/test_noon_api.py`, `data/db/muraqib.sqlite` (كاش), `STATUS.md`.

- **2026-12-23 — قياس دقة شامل (تشخيص فقط بدون تعديل كود):** أُعيد تشغيل Evaluate على Golden Scabali: `precision 0.639 / recall 1.0` (23 TP / 13 FP / 0 FN)، والـ FP موزّعة: `OTHER` outlier سعر 5، `BRAND_SPELLING` 3، `MISSING_SPACE` 3، `BRAND_MISMATCH` 2. كمان رُصدت حدود دقة Link Import (عملة افتراضية EGP، تحذيرات لا تغيّر `status=ok`، dedup بالـ URL قبل SKU، غياب مصدر سعر مصر، اعتماد الوصف الناقص/الصورة فقط على AI). حُدّث رقم الدقة في قسم التحقق. — الملفات: `STATUS.md`.

- **2026-12-23 — استخراج سعر الصفحة من HTML (سكرابينج واعي بالعملة):** أُضيف `_html_price` (يفحص `__NEXT_DATA__` بأولوية `?o=<offer_code>` ثم عملة المتجر، ثم JSON-LD، ثم meta `product:price:amount/currency`) و`_noon_html_urls`/`_noon_html_price` (مسار SSR `/egypt-ar/_vs/nc/.../u/{sku}/p` أولًا ثم الرابط المباشر، مع حماية `_host_is_blocked`). `scrape_product_page` بقى يدمج سعر HTML المصري مع اسم/صور API لما عملة الـ API مختلفة، والأصل `noon_api+html`، مع رفض أي سعر بعملة غير متطابقة. التحقق: 4 اختبارات جديدة في `tests/test_noon_api.py` → 17 passed، و`pytest -q` → 65 passed, 1 skipped, 1 failed مسبقًا + سيرفر 8005 محدّث. حدود: Noon كان بيعمل ReadTimeout متقطع أثناء الاختبار الحي، فالتحقق الأخير على HTML صناعي (مطابق لبنية الصفحة اللي اتجبت فعليًا قبل كده بحجم ~401KB). أُضيفت إعادة محاولة واحدة للـ timeout الشبكي داخل `_noon_html_price`. — الملفات: `app/link_import.py`, `tests/test_noon_api.py`, `STATUS.md`.

- **2026-12-23 — السعر من صفحة HTML فقط (تنفيذ طلب المستخدم):** `_scrape_noon_api` بقى **لا يُرجع أي سعر أو عملة** إطلاقًا (بيقتصر على الاسم/الوصف/الصور/البراند). كل الأسعار بتتاخد حصريًا من HTML عبر `_html_page_fields`/`_html_price` (Offer المطابق لـ `?o=` → عملة المتجر → JSON-LD → meta)، و`_noon_html_page` بيجيب HTML مرة واحدة ويستخدمه للسعر والمعلومات معًا. لو HTML فشل，`scraped_price` يفضل `None` (قاعدة `price` ترجع لسعر الشيت) مع تحذير `html_fetch_failed:...` بدل أي رقم من الـ API. التحقق: تحديث اختبارات `tests/test_noon_api.py` + اختبار جديد يضمن عدم استخدام سعر الـ API عند فشل HTML → 18 passed، و`pytest -q` → 66 passed, 1 skipped, 1 failed مسبقًا + سيرفر 8005 محدّث. — الملفات: `app/link_import.py`, `tests/test_noon_api.py`, `STATUS.md`.

- **2026-12-23 — نجاح لايف للمنتج الأول (95 EGP) + بروكسي قراءة للصفحة:** بعد استقرار النت، المنتج `N39168154A` أعطى `scraped_price=95.0`, `currency=EGP`, `page_price=95.0`, `price=95.0`, `extraction_source=noon_api+html`, `warning=None` (بدل 17 AED). السبب إن HTML المباشر من Noon مصر لسه بيعمل `ReadTimeout`، فأُضيف `_text_page_price` (يقرأ `جنيه 95.00` من نص الصفحة) و`_html_proxy` + `_reader_proxy_page` (افتراضي `https://r.jina.ai/`، قابل للتعطيل بـ `LINK_HTML_PROXY=off`) كـ fallback مجاني، مع تقليل زمن المحاولة المباشرة إلى 6s/رابط. التحقق: 3 اختبارات جديدة (نص الصفحة، fallback البروكسي، تعطيله) → 21 passed في `test_noon_api.py`، و`pytest -q` → 69 passed, 1 skipped, 1 failed مسبقًا + سيرفر 8005 محدّث. حدود: `f.nooncdn.com` و`images.weserv.nl` كانا بيعملوا ConnectTimeout في نفس الاختبار، فتحميل الصور فشل مؤقتًا بسبب النت. — الملفات: `app/link_import.py`, `tests/test_noon_api.py`, `.env.example`, `STATUS.md`.

- **2026-12-24 — إلغاء أي سعر من الـ API في كل المسارات:** المسار السريع `_prepare_link_row` (بدون AI لما صف المصدر فيه صورة+اسم/سعر) كان لسه بياخد `scraped_price` من `_scrape_noon_api`؛ اتعدّل يجيب السعر من صفحة HTML عبر `_noon_html_page`/`_html_page_fields` فقط (والـ API للاسم/الوصف/الصور). كذلك سياق `price` المبعوت للـ AI بقى يفضّل سعر الصفحة على سعر الشيت. اختباران جديدان (المسار السريع يستخدم 95 EGP من الصفحة وليس 17 من الـ API، وعند فشل الصفحة يرجع لسعر الشيت 953 وليس 17) → `test_noon_api.py` 23 passed، والسيرفر 8005 اتحدّث. — الملفات: `app/link_import.py`, `tests/test_noon_api.py`, `STATUS.md`.

- **2026-12-24 — إصلاح «السعر مش راجع من الموقع» في jobs 88/89:** السبب كان اتنين: (1) الاستيراد بالصفوف اللي فيها صورة+اسم+سعر وبدون AI بيدخل المسار السريع اللي كان لسه بياخد السعر من `_scrape_noon_api` (None) قبل إصلاحه؛ (2) `analysis_cache` كان محتفظ بنتائج scrape فاشلة قديمة (12-23) بـ `html_fetch_failed:ReadTimeout` و`scraped_price=None`، و`scrape_product_page` كان بيرجّعها للأبد. الإصلاح: `_is_failed_scrape` — الكاش الفاشل بيتجاهل/يتمسح ولا بيتخزن تاني (`scrape_product_page`)، ومسحنا 4 entries فاشلة قديمة. تحقق: إعادة تشغيل السيرفر + استيراد لايف جديد (job 91، `alaa.xlsx` limit=5، بدون AI) → 5/5 ok في 16.3s: `N39168154A=95`, `N30517603A=129`, `N18305082A=239`, `N30493701A=250`, `N32595883A=200` جنيه من صفحة HTML (`extraction_source=noon_api+html`)، و`test_noon_api.py` 23 passed. — الملفات: `app/link_import.py`, `STATUS.md`.

- **2026-12-26 — طلب جديد (تخطيط فقط، بدون تنفيذ كود): المستخدم عايز شيت إكسيل بروابط منتجات (نون/أمازون/مواقع تانية) يتسحب منها الاسم والوصف والسعر ويتترجموا AR/EN + اقتراح اسم ووصف تسويقي (marketing) وترجمتهم، والتجربة الأول على منتج واحد.** تم توضيح المفهوم للمستخدم وشرح الموجود (سحب نون + scrape عام + ترجمة AR/EN) والناقص (حقول/prompt التسويق + دعم أمازون المحتمل يحتاج بروكسي/حل حجب) وطلب شيت/لينكات التجربة + تأكيد معنى «ترويجين». لم يُعدَّل أي كود. — الملفات: STATUS.md.

- **2026-12-27 — حقول التسويق + تجربة أول منتج (job 107):** إضافة `marketing_name_ar/en` و`marketing_desc_ar/en` لسكيما الـ AI الفردي والدفعات، `_finalize_link_row`، أعمدة Excel، `/api/link-jobs/{id}/rows`، وواجهة النتائج + i18n (13 عمود). الاسم/الوصف الآن يُفضّلان اسم صفحة المنتج (`scraped_name`) على اسم الشيت، والـ AI يُطلب دائمًا عند `use_ai=True` (لتوليد التسويق). اختبارات: 3 جديدة في `test_noon_api.py` → 26 passed؛ `pytest -q` → 74 passed, 1 skipped، و1 failed مسبقًا (`test_scabali_end_to_end`). تجربة على أول منتج من `alla_sample_10\alaa_sample_10.xlsx` (`N39168154A`، نون مصر): سحب ✓ (الاسم/الوصف من الصفحة، السعر 95 EGP من الصفحة بدل 953 في الشيت، 5 صور)، ترجمة AR/EN ✓، لكن **التسويق لم يتولد**: DeepSeek رجع HTTP 402 (رصيد غير كافٍ)، وباقي المفاتيح فاضية؛ Ollama المحلي (`qwen2.5-coder:7b`) جرّب وكان بطيء (~40-55s/منتج) وجودته العربية ضعيفة/مخترعة فمش مقبول. مخرجات التجربة: `data/link_jobs/107/link_import_107.xlsx` + `data/link_jobs/107/images/N39168154A/`. — الملفات: `app/link_import.py`, `app/main.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `tests/test_noon_api.py`, `STATUS.md`.

- **2026-12-27 — باك-إند retry للنواقص (job + صف محدد) + ledger في SQLite:** إضافة جدول `link_failures` (stages: price/translation/marketing/images، status open/resolved، attempts/last_attempt_at/resolved_at) و helpers (`link_failure_upsert`, `link_failure_attempt`, `link_failure_resolve`, `link_failure_resolve_stale`, `link_failures_list`, `link_failure_counts`) في `app/db.py`. في `app/link_import.py`: `_finalize_link_row` بقى يخزّن `page_warning`/`scrape_error`، وإضافة `detect_row_failures` + `sync_link_job_failures` (kشف نواقص السعر/الترجمة/التسويق/الصور ومزامنتها مع `summary_json`) + `_save_row_progress` بيسجّل الـ ledger لكل صف (مع استبعاد المكرر dedup) + `queue_link_retry`/`retry_link_job` (retry للناقص فقط: يعيد scrape للسعر فقط، يحمّل الصور الناقصة فقط، يملأ الترجمة المجانية/AI والتسويق الناقص فقط، يحتفظ بالقيم السليمة، يزيد attempts، يحلّ resolved، يحدّث Excel الناتج، يعيد المحاولات للـ duplicates، ويحدّث ملخص الـ job). إضافة `reset_llm_circuits` في `app/providers.py` وإعادة ضبط host circuit/كاش scrape الفاشل. في `app/main.py`: `POST /api/link-jobs/{id}/retry`، `POST /api/link-jobs/{id}/rows/{row_index}/retry`، `GET /api/link-jobs/{id}/failures`، وإظهار `failures/failed_items/retryable` في `/rows`. تحقق: `tests/test_link_retry.py` (7 اختبارات: كشف النواقص، الـ ledger resolve، retry صف محدد مع الحفاظ على الصفوف السليمة، retry الـ job للترجمة/التسويق/الصور الناقصة فقط، فشل retry وزيادة attempts، endpoints/queue/409/400، وpropagation للـ dedup) → 7 passed. — الملفات: `app/db.py`, `app/link_import.py`, `app/providers.py`, `app/main.py`, `tests/test_link_retry.py`, `STATUS.md`.

- **2026-12-27 — UI retry للنواقص + lazy ledger sync + تحقق كامل:** إضافة زر «إعادة محاولة النواقص» (`#linkRetryBtn`) وعداد النواقص في شريط الحالة، وعمود «النواقص» في جدول نتائج Link Import يعرض badges لكل مرحلة (سعر/ترجمة/تسويق/صور) + زر retry لكل صف معطل أثناء التشغيل، وربط `retryLinkJob()` بـ endpoints الـ retry مع polling وتحديث الحالة، وإضافة مفاتيح i18n عربي/إنجليزي. في `app/main.py`: مزامنة الـ ledger تلقائيًا (lazy) عند فتح job قديم غير مُزامن عبر `GET /api/link-jobs/{id}` و`/rows`. تحقق: `node --check` لـ `app.js` و`i18n.js` ناجح، `pytest -q` → 81 passed, 1 skipped, 1 failed مسبقًا (`test_scabali_end_to_end`). — الملفات: `app/main.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `STATUS.md`.

- **2026-12-27 — Full job retry + سجل retry في Usage + الرجوع لأي job:** إضافة جدول `link_retry_events` و helpers (`link_retry_event_create/update`, `link_retry_events_list`) في `app/db.py`. في `app/link_import.py`: `queue_link_retry(..., full=True)` و`retry_link_job(..., full=True)` + `_retry_full_link_job` (إعادة تشغيل كل الصفوف من الإكسل الأصلي بعد مسح النتائج/الصور المشتقة، تجميع التوكنز، تحديث `retry_count`/`last_retry_*`، تسجيل الحدث، وتحديث Excel/Log)، وتسجيل أحداث retry للـ job/الصف كذلك، و`_clear_cancel`. في `app/main.py`: `POST /api/link-jobs/{id}/retry-full`، `GET /api/link-jobs/{id}/retries`، `GET /api/link-retries`. في الواجهة: زر «إعادة تشغيل الـ job كاملة» مع تأكيد، عمود «النواقص / المحاولات» في جدول Usage، جدول «سجل إعادة المحاولات (Retry log)» بأزرار فتح الـ job، وأزرار retry مباشرة من Usage، ومفاتيح i18n. اختبارات: 3 جديدة في `tests/test_link_retry.py` (إجمالي 10). تحقق: `node --check` ناجح + `pytest -q` → 84 passed, 1 skipped, 1 failed مسبقًا (`test_scabali_end_to_end`). — الملفات: `app/db.py`, `app/link_import.py`, `app/main.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `tests/test_link_retry.py`, `STATUS.md`.

- **2026-12-27 — طلب جديد (تخطيط فقط، بدون تنفيذ كود): صفحة جديدة لإدخال لينك موقع وسحب كل المنتجات منه (اسم/سعر/وصف/صور) وتحويلها لاستيراد زي Link Import.** تم شرح الفكرة والسيناريوهات (Shopify/WooCommerce/Salla/Zid/مواقع عادية/مواقع JS/حماية Cloudflare) والمقترح المعماري (اكتشاف المنصة → جمع روابط المنتجات من API/Sitemap/تصفح الأقسام → استخراج البيانات → إعادة استخدام pipeline الموجود) وطلب أمثلة مواقع + عدد المنتجات المتوقع قبل البدء. لم يُعدَّل أي كود. — الملفات: `STATUS.md`.

- **2026-12-27 — Website Import (خطوة 1 — باك-إند الاكتشاف):** إضافة `app/website_import.py`: `normalize_site_url`، اكتشاف المنصة (Shopify products.json مع pagination وretry على 429، WooCommerce Store API، sitemap/robots مع sitemap index، ثم crawl HTML محدود مع استخراج روابط JSON-LD)، `discover_products` للـ preview، `create_website_job` (Excel وسيط داخل مجلد الـ job بروابط المنتجات + بيانات أولية للاسم/السعر/العملة، بدون AI) و`run_website_job` (يشغّل نفس pipeline الاستيراد بـ `use_ai=False` تلقائيًا) و`list_website_jobs`، مع حفظ `job_type=website/site_url/platform` في summary الـ link job. تحسينات مشتركة في `link_import`: عمود `Currency` يُقرأ كـ `source_currency` ويمنع افتراض EGP افتراضيًا لو العمود موجود، وتوسيع استخراج السعر من النص ليشمل USD/EUR/GBP/د.إ/ر.س والرموز ($/€/£). تحقق: `py_compile` ناجح. — الملفات: `app/website_import.py` (جديد)، `app/link_import.py`، `STATUS.md`.

- **2026-12-27 — Website Import (خطوة 2 — API):** إضافة endpoints محمية بنفس middleware: `POST /api/website-import/discover` (معاينة الاكتشاف مع `limit`/`max_products`)، `POST /api/website-import/jobs` (إنشاء job من URL أو عناصر مختارة + تشغيل خلفي)، `GET /api/website-import/jobs` (سجل jobs المواقع)، `POST /api/website-import/jobs/{id}/cancel`. الـ jobs تستخدم نفس `/api/link-jobs/{id}` و`/rows` و`/retry` و`/export`/`/images`/`/log` لأنها مخزنة في نفس الجداول مع `job_type=website`، و`/api/link-retries` بقى يرجع `job_type`/`site_url` لكل job. تحقق: `py_compile` ناجح. — الملفات: `app/main.py`، `STATUS.md`.

- **2026-12-27 — Website Import (خطوة 3 — واجهة الصفحة):** إضافة تاب «استيراد من موقع» (`website-import`) وصفحة كاملة في `app/static/index.html`: إدخال الرابط والحد وخيار AI (افتراضيًا بدون)، شريط تقدم، جدول المنتجات المكتشفة مع تحديد الكل/فردي، جدول نتائج (صورة/SKU/رابط/اسم AR-EN/وصف AR-EN/سعر/سعر الصفحة/حالة/نواقص مع retry لكل صف)، أزرار Excel/ZIP/Log/Cancel/Retry missing/Retry full. في `app/static/app.js`: حالة `web*` مستقلة، `discoverWebsite`/`startWebsiteJob`/`pollWebJob`/`loadWebRows`/`retryWebJob`/`cancelWebsiteJob`، ربط فتح أي job من Usage أو سجل retry بالصفحة الصحيحة حسب `job_type`، واستعادة آخر website job من localStorage. مفاتيح i18n عربي/إنجليزي جديدة (+ `prev`/`next` الناقصين). `.env.example`: إعدادات `WEBSITE_MAX_PRODUCTS/MAX_PAGES/MAX_SITEMAPS/HTTP_TIMEOUT`. إصلاح مسار مجلد الـ job مع `_allocate_job_dir` وتصفية sitemap للمنتجات. تحقق: `node --check` لـ app.js/i18n.js ناجح. — الملفات: `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `app/website_import.py`, `.env.example`, `STATUS.md`.

- **2026-12-27 — Website Import (خطوة 4 — اختبارات + تحقق نهائي):** إضافة `tests/test_website_import.py` بـ 11 اختبار يغطي الاكتشاف (Shopify pagination/429، WooCommerce، sitemap index، generic crawl/dedup)، إنشاء الـ job/Excel الوسيط، الـ API endpoints وقائمة jobs المواقع، وتشغيل end-to-end بدون AI مع التحقق من عدم استدعاء AI ومن سعر/عملة الصفحة والترجمة المجانية وتحديث Excel، وfull retry مع الحفاظ على `job_type=website/site_url/platform`. النتيجة: `pytest tests/test_website_import.py -q` → 11 passed، و`pytest -q` → **95 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`). — الملفات: `tests/test_website_import.py` (جديد)، `STATUS.md`.

- **2026-12-27 — إصلاح «PROGRESS مش بيتحرك» أثناء retry + «NOT FOUND» في صفحة استيراد الموقع:**
  - **تقدّم الـ retry:** المشكلة لم تكن نت؛ الـ API لم يكن يخزّن عدّاد تقدّم للـ retry، والواجهة كانت تثبّت الشريط على 50% وتعرض `last_retry_rows` (يبقى 0 حتى النهاية). الحل: `queue_link_retry` و`retry_link_job` أصبحا يخزّنان `retry_total`/`retry_processed`/`retry_current_row` في summary الـ job ويحدّثانها بعد كل صف، و`pollLinkJob`/`pollWebJob` يحسبان النسبة ديناميكيًا ويعرضان `(processed/total)`.
  - **NOT FOUND:** السيرفران الشغّالان على 8000/8005 كانا أقدم من كود Website Import (بدأوا قبل إضافة مسارات `/api/website-import/*`) فكانا يرجعان 404 Not Found. تم إيقافهما وإعادة تشغيلهما بنفس الأوامر والمنافذ؛ التحقق: `/api/website-import/jobs` → 200 و`/api/website-import/discover` برابط غير صالح → 400 (وليس 404) على المنفذين. مطلوب عمل refresh للصفحة (Ctrl+F5) لتحميل `app.js` الجديد.
  - **تحقق:** `pytest tests/test_link_retry.py tests/test_website_import.py -q` → 21 passed، و`pytest -q` → **95 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)، مع `py_compile` و`node --check` ناجحين. — الملفات: `app/link_import.py`, `app/static/app.js`, `tests/test_link_retry.py`, `STATUS.md`.

- **2026-12-27 — التحكم الكامل في الـ jobs (Pause / Resume / Cancel):**
  - **الباك-إند (`app/link_import.py`):** خريطة تحكم موحّدة `_CONTROLS` مع `_set_control`/`_job_control`/`_clear_control` (alias `_clear_cancel`)؛ `pause_link_job` (يسجّل `pause` + phase `pausing`)، `cancel_link_job` (للـ running يعلّم `cancel` + `cancelling`، وللـ paused يحدّث الحالة `cancelled` فورًا)، `queue_link_resume` (يتحقق أن الـ job متوقف ثم يحوّله `running` + phase `resuming` ويحفظ `paused_from`)، و`resume_link_job` (يوزّع حسب `paused_from`: `run` / `retry` / `full`). `run_link_job` يدعم `resume=True`: يحمّل الصفوف المحفوظة ويحافظ على العدّادات/التوكنز ويتخطى المكرر المحفوظ، ويستجيب لطلب pause/cancel بين الصفوف وبمراقبة الـ executor كل 0.25s. `retry_link_job(..., resuming=True)` يستأنف retry الناقص عبر `retry_partial` (يحفظ الصفوف/التوكنز/الحدث)، و`_retry_full_link_job(resume=True)` يستأنف full retry عبر `full_retry_meta` مع الحفاظ على التوكنز السابقة. `queue_link_retry` يرفض الـ paused (`job_paused`).
  - **API (`app/main.py`):** `POST /api/link-jobs/{id}/pause` و`POST /api/link-jobs/{id}/resume`، وتحديث `/cancel` ليعمل على الـ paused ويرجع 409 لحالة غير قابلة للإلغاء، مع تحويل أخطاء `ValueError` إلى 404/409/400. نفس الـ endpoints تغطي Website Import (لأنها نفس الجداول + `job_type=website`).
  - **الواجهة (`app/static/*`):** أزرار `linkPauseBtn`/`linkResumeBtn` و`webPauseBtn`/`webResumeBtn` في `index.html`، منطق الحالة والـ polling في `app.js` (إظهار Pause/Cancel أثناء التشغيل، Cancel/Resume عند paused، منع retry/full-retry أثناء paused أو التشغيل، عرض `pausing`/`paused`/`resuming` في شريط التقدم، إعادة استئناف polling عند فتح job نشط من Usage)، ومفاتيح i18n عربي/إنجليزي (`linkPause`/`linkPausing`/`linkPaused`/`linkResume`/`linkResuming`/`linkPauseFailed`/`linkResumeFailed`).
  - **الاختبارات والتحقق:** `tests/test_job_control.py` (5 اختبارات) → 5 passed؛ `pytest -q` → **100 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)؛ `py_compile` و`node --check` ناجحان؛ إعادة تشغيل سيرفرات 8000/8005 والتحقق الحي من `/api/health` و`/api/auth/login` و`/api/website-import/jobs` و404 على pause/resume لـ job غير موجود وتحديث `app.js`. — الملفات: `app/link_import.py`, `app/main.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `tests/test_job_control.py` (جديد), `STATUS.md`.

- **2026-12-27 — Playwright fallback لجلب صفحة نون (بعد تحليل فشل الأسعار):** التشخيص أظهر أن `www.noon.com` المباشر يعمل ReadTimeout من الشبكة الحالية وأن `r.jina.ai` يرجع HTTP 401 (حظر الـ IP للطلبات المجهولة)، مع circuit breaker `LINK_HOST_FAILURES=2` يعطّل المحاولات المباشرة بعد فشلين. الحل: إضافة `app/browser_fetch.py` (Playwright + Chrome/Edge المحلي headless، حجب الصور/الفيديو/الخطوط، semaphore للتوازي، مهلة وإعدادات env) وربطه في `_noon_html_page` كـ fallback أخير بعد reader proxy؛ تحديث `requirements.txt` (`playwright==1.66.1`, `greenlet==3.5.6`) و`.env.example`؛ إضافة 3 اختبارات في `tests/test_noon_api.py` (29 passed) و`pytest -q` → **103 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)؛ تحقق حي على رابط نون `N39168154A` عبر job #119 API: `page_price=95.0 EGP`, `price=95.0`, `source_price=953.0`, `extraction_source=noon_api+html`, 5 صور؛ إعادة تشغيل سيرفرات 8000/8005. — الملفات: `app/browser_fetch.py` (جديد), `app/link_import.py`, `requirements.txt`, `.env.example`, `tests/test_noon_api.py`, `STATUS.md`.
