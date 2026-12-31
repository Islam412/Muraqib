# حالة المشروع — Muraqib / LYVO Catalog QA Studio

> **اقرأني أولًا:** هذا الملف هو سجل الحالة الحيّ للمشروع.
> أي وكيل (opencode) يفتح المشروع **يجب أن يقرأ هذا الملف قبل أي شغل**.
> **قاعدة إلزامية:** كل خطوة أو تغيير يتم عمله — يُسجَّل هنا فورًا في قسم
> «سجل التغييرات» بالتاريخ والملفات المتأثرة، ويُحدَّث قسم «اللي فاضل».
> لا تبدأ خطوة جديدة قبل تحديث الحالة بعد الخطوة السابقة.

آخر تحديث: 2026-12-31 (إصلاح بطء الاستيراد وفشل تحميل ZIP — سبب البطء كان regex في `_meta_content`/`_itemprop_value` يأخذ وقتًا أُسّيًا على صفحات كبيرة لما الخاصية غير موجودة ويحتجز الـ GIL فيجمّد السيرفر وطلبات الـ API/download؛ تحويل قراءة `<meta>`/`itemprop` لمحلل خطّي + quick-only للاكتشاف الكامل في Website fallback + ZIP stored/atomically written؛ Job #21 اكتمل 276/276 ok في 176 ثانية بدل 13 صف في 8+ دقايق؛ وقبله إصلاح استيراد `apexscrubs.com` (Playwright/JSON/sitemap/كاش reader_proxy)، وإصلاح حذف الـ jobs، وإصلاح الصور، والسايدبار 5 صفحات فقط)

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
- **Template Transfer / نقل بيانات لقالب** (2026-12-28): صفحة مستقلة في السايدبار لرفع
  شيت مصدر + ملف قالب، اختيار الشيت وصف العناوين لكل ملف، خريطة أعمدة (القالب ← المصدر)
  مع مطابقة تلقائية بالاسم، Presets محفوظة، معاينة أول 15 صف، وتصدير Excel بنفس تنسيق
  القالب (عناوين/دمج/عروض أعمدة/ستايلات) مع نسخ القيم للصفوف بالترتيب والحفاظ على
  الأعمدة الثابتة والفورمولات (مع ترجمة مراجع الفورمولا لكل صف)؛ الملفات الأصلية لا تتغير.

---

## التحقق الحالي (Verification)
- **إصلاح بطء الاستيراد وتحميل ZIP (2026-12-31):** `pytest -q` → **150 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)؛ `test_price_fallback.py` + `test_website_import.py` + `test_translate_images.py` → 57 passed؛ `py_compile` ناجح. **تحقق حي:** Job #21 (`https://apexscrubs.com/`، 276 منتج، `website_mode=fallback`، `use_ai=false`) اتعمل له resume بعد الإصلاح → **done 276/276 ok، 0 errors، 0 failures** في **176 ثانية** (`discovered_fallback` 262، `playwright` 8، `reader_proxy` 5، `jsonld/next/meta` 1)، متوسط زمن الصفوف الجديدة 3.95s (max 27.6s)، كل الصفوف فيها name/desc AR+EN وسعر صفحة وصور (918 صورة)، والأسعار مطابقة للاكتشاف (0 اختلاف). اختبار ميداني على 5 منتجات غير مكاشة → 5/5 ok في 5.12s؛ و30 منتج → 30/30 ok في 21.6s. تحميل ZIP لـ job 21 (117MB / 918 ملف) عبر 8000 رجع 200 في ~1.7s، وتحميلين متوازيين رجعوا 200 وملفين سليمين (testzip=None)، وExcel/LYVO رجعوا 200، و`/api/health` فضل `ok` أثناء الشغل؛ السيرفران 8000/8005 محدّثين وشغّالين على آخر كود.
- **إصلاح apexscrubs.com (2026-12-30):** `pytest -q` → **148 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)؛ `tests/test_website_import.py` + `tests/test_price_fallback.py` + `tests/test_noon_api.py` → 63 passed؛ `py_compile` ناجح لـ `app/browser_fetch.py`/`app/link_import.py`/`app/website_import.py`. **تحقق حي:** الاكتشاف على `https://apexscrubs.com/` رجّع platform=shopify و276 منتج (بأسماء/أسعار/أوصاف/صور) من `shopify_products_json`؛ Job #16 (5 منتجات، `website_mode=fallback`، بدون AI) انتهى `done` 5/5 ok بأسماء وأوصاف AR/EN وأسعار 325/300/1050/... EGP وصور 5/4/... لكل منتج؛ وبعد إصلاح الكاش (رفض نتيجة reader_proxy بدون اسم/وصف) Job #18 (White Classic Scrub) رجّع السعر الصحيح **700 EGP** (`jsonld/next/meta`) ووصف AR/EN وصورتين بدل السعر القديم 3000. السيرفرات 8000/8005 أُعيد تشغيلها و`/api/health` رجع `ok` وlogin 200 على البورتين، وتم حذف job 17 (اللي كان محتفظ بالسعر القديم 3000 من الكاش) عبر API.
- `pytest -q` (سابق 2026-12-29) → **141 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`) (آخر تشغيل 2026-12-29؛ `tests/test_job_delete.py` 7 passed بعد اختبارات الحذف/الـ SQLite lock/الـ recovery؛ `tests/test_translate_images.py` 21 passed و`tests/test_website_import.py` 21 passed؛ `test_price_fallback.py` 6 passed؛ `test_noon_api.py` 29 passed). `py_compile` و`node --check app.js/i18n.js` ناجحان، وسيرفرات 8000/8005 أُعيد تشغيلها و`/api/health` رجع `ok` (والتحقق الحي: حذف job 3 رجع 200 والمجلد/الصفوف اختفت، وjobs 3/9 المعلّقة اتحوّلت `error / interrupted` تلقائيًا عند التشغيل، والحذف متاح تاني من API/UI).
- Template Transfer (2026-12-28): `inspect_transfer`/`preview_transfer`/`export_transfer` متحققة باختبارات (اكتشاف الشيت/صف العناوين، نسخ الصفوف مع تخطي الفارغ، الحفاظ على الدمج/الستايل/عرض العمود/الشيتات التانية، ترجمة الفورمولا لكل صف، Presets CRUD) + تحقق حي على سيرفرات 8000/8005: login 200، `/api/template-transfer/presets` 200، inspect/preview/export 200 مع فورمولا `=C2*D2` صحيحة في الملف الناتج، والصفحة موجودة في `/`.
- إصلاح السعر (2026-12-28): live `scrape_product_page` على drcosmo → `191.75 EGP` من JSON-LD؛ retry لصف #8 في job 2 (fielgarage، كان `host_blocked` وبدون page_price) → بقى `page_price=190.0 EGP` من `reader_proxy`.
- Website Import (2026-12-28): direct mode بيستخدم بيانات الاكتشاف (اسم/سعر/عملة/صورة/وصف) ويثري الوصف الناقص من صفحة المنتج فقط، ويترجم AR/EN بدون AI؛ fallback mode بيفتح الصفحة أولًا ويستخدم الاكتشاف للمفقود — متحقق باختبارات (17 passed) وبـ `node --check` + `py_compile` + تحقق حي أن السيرفرين 8000/8005 بيرجعوا الـ checkbox و`website_mode` وزر تحميل Excel للمنتجات المكتشفة وزر/endpoint قالب LYVO و`POST /api/website-import/export` (200، xlsx بصفوف صحيحة) و`GET /api/link-jobs/124/export?template=lyvo` (200، 1662 صف + الهيدر الصحيح).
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

12. **[x] منجز (Website Import — الاستيراد المباشر من الاكتشاف + fallback — 2026-12-28):** خيار «استيراد بيانات الاكتشاف مباشرة» بجانب السلوك الافتراضي (صفحة المنتج أولًا + fallback للاكتشاف).
    - **الاكتشاف والإكسل الوسيط (`app/website_import.py`):** اكتشاف الوصف من Shopify (`body_html`) وWooCommerce (`description`/`short_description`) وتخزينه في `products`، وإضافة أعمدة `Image` و`Description` للإكسل الوسيط. `create_website_job(discovered_only=...)` يخزّن `website_mode` (`discovered`/`fallback`) في summary ويرجّعه في الرد.
    - **خط الاستيراد (`app/link_import.py`):** قراءة `Description`/`Image` من صف المصدر (`source_description`/`image_url`)، و`_prepare_link_row` يدعم `website_mode`: `discovered` يستخدم اسم/سعر/عملة/صورة/وصف الاكتشاف بدون كشط الصفحة، ولو الوصف (أو أي حقل أساسي) ناقص يجلب صفحة المنتج ويكمّل الناقص فقط بدون تجاوز بيانات الاكتشاف (`extraction_source=discovered+...`)؛ `fallback` يكشط الصفحة أولًا ويستخدم الاكتشاف للمفقود (اسم/وصف/صورة) مع `extraction_source=...+discovered_fallback`؛ والترجمة AR/EN مجانية بدون AI.
    - **API/UI (`app/main.py`, `app/static/*`):** `/api/website-import/jobs` يقبل `website_mode` أو `discovered_only` (ويقبل `direct`/`discovered_only` كأسماء)، وإضافة checkbox `webUseDiscovered` + تلميح الوضع + إرسال `website_mode/discovered_only` وعرض الوضع في شريط حالة الـ job، مع مفاتيح i18n عربي/إنجليزي.
    - **اختبارات/تحقق:** 3 اختبارات جديدة في `tests/test_website_import.py` (direct بدون كشط + ترجمة AR/EN + full retry يحافظ على الوضع، إثراء الوصف الناقص من الصفحة مع أولوية بيانات الاكتشاف، fallback مع فشل/نجاح الصفحة + ledger النواقص) → 14 passed في الملف، و`pytest -q` → **106 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)، `py_compile` و`node --check` ناجحان، وإعادة تشغيل/تحقق حي من 8000/8005.

13. **[x] إصلاح مشكلة الصور (Link/Website Import — 2026-12-29):**
    - **فلترة placeholder/SVG:** إضافة `_is_placeholder_image_url`/`_split_image_cell`/`_clean_image_urls`/`_is_svg_payload` في `app/link_import.py`؛ `read_link_rows` يقرأ عدة صور في خلية `Image` (سطر جديد/`|`/مسافات) ويستبعد placeholder، و`_process_image_bytes` يرفض SVG وأي صورة أصغر من 40px (زي placeholder نوون 22×22)، و`download_images`/`_html_page_fields`/`_scrape_noon_api` بيفلتروا placeholder.
    - **أولوية الصور:** في `_prepare_link_row` صور الصفحة/API بقت مقدمة على صورة الشيت؛ صورة الشيت/الاكتشاف بتستخدم كـ fallback فقط لو الصفحة/API مفيهاش صور (ووضع fallback بيضيف صور الاكتشاف بعد صور الصفحة).
    - **Website Import كل الصور:** الاكتشاف بيجمع كل صور Shopify (`images` + `featured_image`)، WooCommerce (`images`)، وروابط HTML (أول `img` حقيقي مع تخطي placeholder/lazy) ويخزنها في `images`؛ الإكسل الوسيط يكتبها مفصولة بسطر جديد في عمود `Image`؛ وضع `discovered` يستخدم كل الصور و`fallback` يدمجها مع صور الصفحة.
    - **Naming موحّد:** المجلد المحلي والـ ZIP الاتنين: أول صورة `SKU.ext` ثم `SKU_1.ext`, `SKU_2.ext`... (بدون `-1`؛ اللاحقات `-1/-2` في Website Import هي SKU/تكرار SKU مش ترقيم صور). `build_images_zip` و`/rows` و`lyvo_template._main_image` بيتخطوا placeholder القديم.
    - **اختبارات/تحقق:** 5 اختبارات جديدة في `tests/test_translate_images.py` + 4 في `tests/test_website_import.py` (فلترة placeholder/SVG/الصغيرة، naming `SKU`/`SKU_1`، ZIP، `/rows`/LYVO، أولوية صور الصفحة، fallback صورة الشيت، صور Shopify/Woo/HTML المتعددة، خلية الإكسل متعددة الصور، direct mode كل الصور، fallback merge) → 21+21 passed؛ `pytest -q` → **138 passed, 1 skipped, 1 failed مسبقًا**؛ `py_compile`/`node --check` ناجحان؛ إعادة تشغيل سيرفرات 8000/8005 و`/api/health` → `ok`. ملاحظة: job 3/job 4 القديمين لسه فيهم artifacts placeholder/صورة واحدة لحد إعادة الاستيراد أو full retry.

14. **[x] منجز (إصلاح حذف الـ jobs — 2026-12-29):** المستخدم أبلغ أن حذف job لا يعمل؛ التشخيص أثبت أن السبب ليس زرار الحذف نفسه بل SQLite lock + workers قديمة/معلّقة.
   - **السبب الجذري:** (1) `run_link_job` كان يفتح `work_conn = get_conn()` ومعاملته بـ commit/close على المسار الناجح فقط، فأي استثناء كان يترك transaction/اتصال مفتوح ويمنع أي كتابة (بما فيها login والحذف) — ظهر `sqlite3.OperationalError: database is locked` و`POST /api/auth/login` كان يرجع 500؛ (2) كان فيه 3 نسخ uvicorn شغّالة على 8000 ونسخة قديمة على 8005 لأن Windows يسمح بإعادة ربط نفس البورت، ونسخ قديمة/معلّقة كانت بتفضل شغّالة وتحجز الـ DB؛ (3) worker كان بيكمل بعد حذف الـ job ويكتب صفوف/مجلدات يتيمة؛ (4) الـ jobs اللي اتعمل لها pause/cancel في جلسة سابقة أو السيرفر قفل وهي شغّالة تفضل `running` للأبد.
   - **الإصلاح (`app/link_import.py`):** إغلاق وrollback لكل الاتصالات المفتوحة في مسار الخطأ (`work_conn`/`conn`) قبل أي تحديث؛ `_save_row_progress` يتحقق من وجود الـ job ويرفع `job_deleted` لو اتحذف (والـ worker يخرج بهدوء ويشيل أي artifacts اتجدّدت)؛ `_remove_path_quiet` بيعيد المحاولة 4 مرات (Windows file handles)؛ تتبع `worker_pid` + `heartbeat_at` في summary لكل الـ jobs (run/retry/full retry/resume)؛ دالة `recover_interrupted_jobs()` بتحوّل أي job لسه `running/pending/queued` ومعاه `worker_pid` ميت (أو legacy من غير pid وعدّى عليها `LINK_STALE_JOB_SECONDS` افتراضي 300 ثانية) إلى `error` + `phase=interrupted` وتقفل الـ retry events المعلّقة. `_pid_alive()` فحص liveness آمن على Windows/POSIX.
   - **`app/db.py`:** `get_conn` بقى `timeout=30.0` و`PRAGMA busy_timeout=30000` بدل 5 ثواني.
   - **`app/main.py`:** `_startup` ينادي `recover_interrupted_jobs()` (مع try/except) فأن أي jobs معلّقة قديمة تتحول `error/interrupted` عند التشغيل وتقدر تتحذف أو تعمل لها full retry.
   - **`run.py`:** قبل التشغيل يفحص `/api/health` و`_port_in_use`؛ لو فيه نسخة Muraqib شغّالة على البورت يفتحها ويخرج بدون تشغيل نسخة مكررة، ولو البورت محجوز ببرنامج تاني يطبع رسالة ويخرج بكود 1.
   - **`app/static/app.js`:** تحسين رسالة الخطأ لو `data.detail` مش موجودة (تستخدم `statusText` كبديل بدل رسالة عامة).
   - **اختبارات/تحقق:** 3 اختبارات جديدة في `tests/test_job_delete.py` (worker يتوقف بهدوء عند حذف الـ job أثناء التشغيل والـ DB يفضل قابل للكتابة؛ `_save_row_progress` يرفض job محذوف؛ `recover_interrupted_jobs` يسترد الـ dead/legacy فقط ويسيب الـ live) → 7 passed، ومع `test_link_retry.py` → 17 passed؛ `pytest -q` → **141 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)؛ `py_compile` و`node --check app.js/i18n.js` ناجحان. **تحقق حي:** تم قتل النسخ القديمة وإعادة تشغيل 8000 و8005؛ الـ startup سجّل `marked interrupted job(s) as error: [3, 9]`؛ login 200 على البورتين؛ job 3 اتحذف عبر `DELETE /api/link-jobs/3` → 200 والمجلد/الصفوف اختفت؛ تنظيف مجلدات orphan `5` و`8`؛ المتبقي: jobs 1, 2, 4, 7 done وjob 9 error/interrupted. — الملفات: `app/link_import.py`, `app/db.py`, `app/main.py`, `run.py`, `app/static/app.js`, `tests/test_job_delete.py`, `STATUS.md`.

15. **[ ] جديد (طلب 2026-12-30 — تخطيط فقط، بدون تنفيذ كود):** خيار لرفع شيت Excel وتقسيمه لأجزاء (Split).
    - **مقترح (للنقاش):** صفحة/أداة «تقسيم شيت»: رفع الملف → اختيار الشيت وصف العناوين → اختيار طريقة التقسيم (عدد صفوف لكل جزء / عدد أجزاء متساوية / حسب قيمة عمود مثل البراند أو القسم / نطاق صفوف) → معاينة عدد الأجزاء → تحميل ZIP بملفات Excel + manifest بالملخص.
    - **نقاط فنية:** تكرار صف العناوين في كل جزء، عدم تعديل الأصل، خيار الحفاظ على التنسيق والفورمولات (إعادة استخدام ترجمة مراجع الفورمولا من `template_transfer`) أو نسخ القيم فقط، أسماء ملفات آمنة على ويندوز، التعامل مع الدمج/الصور/الشيتات المتعددة، وربما «Split & Import» لتشغيل الأجزاء في Link/Website Import.
    - **محتاج قرار المستخدم:** طريقة التقسيم الأساسية، حفظ التنسيق أم لا، ملف ZIP بأجزاء منفصلة أم شيتات في ملف واحد، مكان الصفحة في السايدبار (سادس صفحة)، وهل يحتاج استيراد تلقائي للأجزاء. لم يُعدَّل أي كود. — الملفات: `STATUS.md`.

16. **[x] منجز (2026-12-30 — إصلاح استيراد `apexscrubs.com` — الاسم والوصف والسعر والصور):** الموقع Shopify وكان بيفشل بسبب rate limiting (429) على `products.json` وصفحات المنتجات + حظر `r.jina.ai` (401) من الـ IP ده؛ و`reader_proxy` كان أحيانًا يرجع صفحة بدون اسم/وصف بسعر غلط (3000) ويتخزن في الكاش.
    - **`app/browser_fetch.py`:** `_fetch_page(..., want_html=True)` + `fetch_text()` ترجّع النص الخام (JSON) بدل HTML عارض المتصفح؛ `fetch_html` كما هو.
    - **`app/website_import.py`:** `_http_json_fallback` (reader proxy → Playwright `fetch_text`) لـ Shopify عند 429/403/أخطاء الشبكة؛ `_load_json_text` يقبل JSON خام/داخل code fence/داخل `<pre>` HTML؛ سعر Shopify من أرخص variant متاح؛ `_xml_url_entries`/`_discover_sitemap` بيقرأوا `<image:title>`/`<image:loc>` فالمعاينة تبقى فيها أسماء/صور حتى لو products.json محظور.
    - **`app/link_import.py`:** `_reader_proxy_page(url, as_html=True)` بيطلب `X-Return-Format: html`؛ `scrape_product_page` يعمل fallback لـ Playwright HTML عند فشل المباشر/الحظر، ولو HTML مفيهوش اسم ويبقى رابط `/products/<handle>` يدمج `/products/<handle>.json` ثم `.js` (مباشر/reader/Playwright)، وسعر Playwright fallback بشرط المصدر != playwright؛ `_is_failed_scrape` بيرفض الكاش اللي بدون اسم/وصف (مع إعادة الجلب ومسح الكاش القديم)؛ `_prepare_link_row` في وضع fallback بيتخطى كشط صفحة المنتج لو الاكتشاف فيه اسم+وصف+سعر+صور والـ host محظور ويسجّل `discovered_fallback`.
    - **اختبارات/تحقق:** 6 اختبارات جديدة في `tests/test_website_import.py` و`tests/test_price_fallback.py` (منها `_load_json_text` مع `<pre>`/fence، fallback المتصفح عند 429، sitemap image title/loc، discovered_fallback عند الحظر، Playwright عند 429، دمج Shopify JSON، وتحديث كاش reader_proxy القديم) → 63 passed في الملفات الثلاثة و**148 passed, 1 skipped, 1 failed مسبقًا** في السويت الكاملة؛ تحقق حي: اكتشاف 276 منتج على apexscrubs.com، Job #16 (5/5 ok) وJob #18 (White Classic Scrub 700 EGP، وصف AR/EN، صورتين) وكلاهما بدون AI؛ إعادة تشغيل 8000/8005 وhealth ok. — الملفات: `app/browser_fetch.py`, `app/website_import.py`, `app/link_import.py`, `tests/test_website_import.py`, `tests/test_price_fallback.py`, `STATUS.md`.

17. **[x] منجز (2026-12-31 — إصلاح بطء الاستيراد وفشل تحميل ZIP):**
    - **السبب الجذري:** `_meta_content`/`_itemprop_value` كانوا بيستخدموا regex بـ `[^>]+`/`.*?` على HTML كبير (صفحة apex عبر reader_proxy ~495KB)؛ لما الخاصية المطلوبة (مثل `product:price:amount`) غير موجودة كان الـ backtracking ياخد دقايق ويحتجز GIL، فيجمّد worker الاستيراد ويجمّد uvicorn event loop حتى طلبات `/api/link-jobs/21/images` والـ health (ومن هنا `Couldn't download - Network issue`).
    - **الإصلاح (`app/link_import.py` + `app/main.py`):** محلل خطّي `_html_tag_attrs` لقراءة `<meta>`/`itemprop` بدون backtracking؛ سياق `_scrape_ctx.quick_only` لصفوف Website fallback اللي عندها بيانات اكتشاف كاملة (اسم/وصف/سعر/صور) فتجرب الطلب المباشر السريع بس وتتخطى reader_proxy/Playwright/Shopify JSON البطيئين، وتستخدم `discovered_fallback` لو الطلب المباشر اترفض/محظور؛ `build_images_zip` بقى `ZIP_STORED` (الصور مضغوطة أصلًا) ويكتب لملف temp فريد ثم `os.replace` (مع fallback لمسار فريد لو الملف مفتوح لتحميل متوازي)، وendpoint `/images` بينضّف الملف المؤقت ده بعد انتهاء التحميل مع تثبيت اسم التنزيل.
    - **اختبارات:** اختبارات جديدة في `tests/test_price_fallback.py` (أداء `_meta_content`/`_html_price` على HTML كبير مع خاصية غائبة) و`tests/test_website_import.py` (fallback كامل الاكتشاف يتخطى reader_proxy/Playwright ويطلع `discovered_fallback` بدون failures) → 57 passed للملفات الثلاثة، و`pytest -q` → 150 passed, 1 skipped, 1 failed مسبقًا.
    - **تحقق حي:** Job #21 اكتمل 276/276 ok في 176 ثانية (كان 13 صف في 8+ دقايق)، ZIP 117MB/918 صورة في ~1.7s (متوازي 2 تحميل 200 وسليمين والمؤقتات اتنضفت)، Excel/LYVO 200، والسيرفران 8000/8005 شغّالين على آخر كود. — الملفات: `app/link_import.py`, `app/main.py`, `tests/test_price_fallback.py`, `tests/test_website_import.py`, `STATUS.md`.

18. **[~] جاري (طلب 2026-12-31 — تحميل Google Sheet باللينكات — أول خطوة فقط):** المستخدم طلب تحميل Google Sheet (`1nfJFntJ_l4Tskt67torX_g0mMdCUcIB1jLf3Nvnbmpk`) باللينكات اللي جواه، تمهيدًا لاستيرادها زي شيت Alaa El-Din + تسمية الصور بالـ SKU (`SKU`/`SKU_1`).
    - **تم التنزيل:** المجلد `C:\Users\lyvoo\OneDrive\Desktop\work\google_sheet_links\`:
      - `google_sheet_links.xlsx` (727,949 بايت — تصدير Google الأصلي كما هو، مصدر بدون تعديل)
      - `google_sheet_links.csv` (547,123 بايت — نفس البيانات CSV UTF-8)
      - `source_MT_Best.xlsx` (5,048,202 بايت — ملف Google المرتبط اللي فيه روابط المنتجات الفعلية، فيه 24 شيت؛ شيت `MT Best` فيه 6528 صف/رابط)
      - `google_sheet_links_resolved.xlsx` (328,772 بايت — نسخة جاهزة بأعمدة `SKU / Product URL / Product name (sheet) / Cost price / Image URL / Product name (from MT Best if blank)`)
      - `links.txt` (143,168 بايت — 4474 رابط فريد)
    - **محتوى الشيت:** شيت واحد `Sheet1`، 4477 صف بيانات (4474 ASIN فريد + 3 مكررين: `B0HLXPLF27`, `B0HM7FJC29`, `B0DG2V21D5`)، كلها **أمازون مصر (amazon.eg / m.media-amazon.com)**. الأعمدة: `product link, ASIN, Cost Price, Titel, Link image, Image`.
    - **اللينكات:** عمود `product link` في تصدير Google قيمته `Link` (مش URL) لأنه فورمولا `=HYPERLINK(CONCAT("https://amazon.eg/dp/",B2),"Link")` في شيت `MT Best` بالمصدر المرتبط؛ الصيغة مؤكدة لكل الـ 6528 صف (كلها `https://amazon.eg/dp/`) → الرابط = `https://amazon.eg/dp/<ASIN>`. اتأكد إن 4476 من 4477 ASIN موجودين في `MT Best`؛ `B0C6LHPZMN` موجود بس في شيت `Amazon Bank` (مش في MT Best)، والصفين اللي فيهم عمود اللينك=`0` هما `B0C6LHPZMN` و`B0CHNB9KFY`.
    - **ملاحظات بيانات:** 1513 صف عنوانه فاضي في الشيت الأصلي (اتملّى 1463 منهم من `MT Best` وسيبنا 50 فاضيين)؛ وعمود `Image` في الشيت فورمولا `=IMAGE(E)` (مش URL)، بينما `Link image` فيه URL مباشر لـ `m.media-amazon.com` لكل الصفوف (4473 من hosts دي).
    - **التالي (لما المستخدم يأكد):** استيراد الشيت بمسار Link Import (يحتاج ضبط أعمدة/إعادة تسمية `Product link`/`ASIN`/`Titel` عشان اكتشاف الأعمدة في `app/link_import.py` يشوف الاسم والـ SKU والرابط — `Cost Price` بيتكشف كـ price و`Link image` كـ image، لكن مفيش `name`/`sku` حاليًا) + دعم أمازون لسه غير مختبر (محتاج بروكسي/حل حجب). لم يُعدَّل أي كود برمجي.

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
- المواقع اللي اكتشافها من sitemap فقط (مثل drcosmo.net) لسه معاينتها قبل الاستيراد بدون اسم/سعر/صورة/وصف؛ البيانات بتتجاب وقت الاستيراد (وضع direct بيجيب الناقص من صفحة المنتج).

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
- **2026-12-28 — تشخيص drcosmo.net (بدون تعديل كود):** الموقع Next.js عربي بدون Shopify/Woo API (`/products.json` 404 وWoo Store API ReadTimeout)، والاكتشاف بيجيب **1662 منتج** من `sitemap` (روابط فقط بدون اسم/سعر/صورة) — لذلك جدول المعاينة قبل الاستيراد بيظهر صورة وسعر «-» لكل المنتجات (والاسم بيرجع للرابط). تشغيل حي job #122 (5 منتجات، `use_ai=false`) أكد أن مرحلة الاستيراد الفعلية بتسحب من صفحة المنتج عبر JSON-LD: أسعار 310.5 / 518.5 / 180 / 369 / 249 EGP، و3–5 صور محمّلة لكل منتج، وأسماء AR/EN مترجمة، بدون warnings (`extraction_source=jsonld/next/meta`)، و`image_url` من `/rows` وصور `/image` شغالة. النتيجة: الباك-إند شغال للموقع؛ النقص في **المعاينة** لأن بيانات sitemap مفيهاش أسعار/صور. — الملفات: `STATUS.md`.

- **2026-12-28 — Website Import: خيار الاستيراد المباشر من الاكتشاف + fallback + إثراء الوصف وترجمة AR/EN:**
  - **الاكتشاف (`app/website_import.py`):** Shopify (`body_html`) وWooCommerce (`description`/`short_description`) بقوا يرجعوا `description` في المنتجات المكتشفة، والإكسل الوسيط به أعمدة `SKU, Product URL, Name, Price, Currency, Image, Description`. `create_website_job(discovered_only=...)` يضيف `website_mode` (`discovered`/`fallback`) و`discovered_only` للـ summary والرد.
  - **الاستيراد (`app/link_import.py`):** `read_link_rows` بيقرأ `source_description` و`image_url` من صفوف الإكسل؛ `run_link_job` يمرّر `website_mode` للصفوف (بدون كسر توقيع `_prepare_link_row` القديم — عبر `_website_mode` في نسخة الصف). وضع `discovered`: يستخدم اسم/وصف/سعر/عملة/صورة الاكتشاف مباشرة، وإذا كان أي حقل أساسي أو الوصف ناقصًا يجلب صفحة المنتج ويكمّل الناقص فقط بدون تجاوز قيم الاكتشاف (`extraction_source=discovered+...`، مع تحذير `enrich_failed` لو فشل الإثراء مع بيانات كافية)؛ وضع `fallback`: يكشط الصفحة أولًا ويستخدم بيانات الاكتشاف للمفقود (اسم/وصف/صورة) مع `extraction_source=...+discovered_fallback` وتسجيل `scrape_warning` عند فشل الصفحة؛ الترجمة AR/EN تتم مجانًا عبر `free_translate` بدون AI. وضع `discovered` بيحفظ `page_price` من سعر الاكتشاف (`price` النهائي = سعر الاكتشاف).
  - **API/UI (`app/main.py`, `app/static/*`):** `/api/website-import/jobs` يقبل `website_mode=discovered|fallback` أو `discovered_only=true|false` أو `mode=direct|discovered_only`؛ صفحة Website Import فيها checkbox `webUseDiscovered` («استيراد بيانات الاكتشاف مباشرة...») + تلميح الوضع، `startWebsiteJob` يرسل `website_mode`/`discovered_only`، وشريط حالة الـ job يعرض الوضع (direct/fallback) بعد الرد وبعد فتح job قديم؛ مفاتيح i18n عربي/إنجليزي (`websiteUseDiscovered`/`websiteModeHint`/`websiteModeDirect`/`websiteModeFallback`). تعطيل checkboxes أثناء التشغيل.
  - **اختبارات/تحقق:** تحديث `tests/test_website_import.py` (وصف Shopify/Woo في الاكتشاف، أعمدة الإكسل الجديدة، وضع/`discovered_only` في الـ summary والـ API payload، direct mode بدون كشط مع ترجمة AR/EN + full retry محافظ على الوضع، إثراء الوصف الناقص من الصفحة مع أولوية الاسم/السعر/الصورة للاكتشاف، fallback مع فشل الصفحة/نجاحها + ledger النواقص) → **14 passed**، `pytest -q` → **106 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)؛ `py_compile` و`node --check` ناجحان؛ تم إيقاف/إعادة تشغيل سيرفرات 8000/8005 والتحقق الحي من `/api/health` وlogin `super` و`/api/website-import/jobs` ووجود `webUseDiscovered` و`website_mode` في `app.js`/`i18n.js`. — الملفات: `app/website_import.py`, `app/link_import.py`, `app/main.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `tests/test_website_import.py`, `STATUS.md`.

- **2026-12-28 — إصلاح «السعر مش بيرجع» في مواقع بدون حماية (وتحديدًا سعر الصفحة):**
  - **الأسباب:** (1) circuit breaker الـ host كان بيقفل الدومين نهائيًا بعد فشلين فقط (`LINK_HOST_FAILURES=2`) من غير كولداون ولا رجوع، فمع concurrency 6 أي تعثر مؤقت/rate-limit بسيط يخلي كل الصفوف الباقية `host_blocked` وبدون `page_price`؛ (2) المواقع اللي بترندر السعر بالـ JS (Next/Nuxt/Vue/Redux) مكنش ليها Playwright fallback (كان لنون فقط)؛ (3) الاستخراج كان محدود (JSON-LD أول offer فقط بدون `priceSpecification`/offers متعددة، مفيش `og:price:amount`/microdata، مفيش `__INITIAL_STATE__`/`window.__INITIAL_STATE__`، و`_text_page_price` كان بيفهم `1,250` غلط كـ 1.25 ومش بيدعم أرقام عربية/`L.E`/`LE`/`KWD`)؛ (4) نتيجت scrape بدون سعر كانت بتتحفظ في الكاش للأبد (`_is_failed_scrape` كان بيتجاهل `scraped_price=None` لو مفيش warning).
  - **الإصلاح (`app/link_import.py`):** host circuit breaker بقى بكولداون (`LINK_HOST_COOLDOWN=30s`، default failures 4) ويرجع يجرب تلقائيًا بعد الكولداون؛ عند host_blocked بيجرب `reader_proxy` بدل الفشل الفوري؛ generic sites بقت تستخدم Playwright fallback لو السعر مش موجود في HTML الثابت (ومع `LINK_PLAYWRIGHT_SETTLE_MS=700` في `app/browser_fetch.py` لانتظار hydrate السعر)؛ توسيع `_html_price`/`_jsonld_product`/`_text_page_price` (offers متعددة/`priceSpecification`، `og:price:amount`، microdata `itemprop=price`، state JSON إضافي، عملات/أرقام عربية، إصلاح الآلاف)؛ السعر الناقص مبقاش يتحفظ في الكاش نهائيًا مع warning `price_not_found`.
  - **إعدادات/اختبارات/تحقق:** تحديث `.env.example` (`LINK_HOST_FAILURES=4`, `LINK_HOST_COOLDOWN=30`, `LINK_PLAYWRIGHT_SETTLE_MS=700` + توضيح reader proxy/Playwright). إضافة `tests/test_price_fallback.py` (6 اختبارات: صيغ/عملات text price، og/microdata/JSON-LD/state JSON، كولداون circuit breaker، Playwright fallback للسعر الـ JS مع الكاش، عدم كاش السعر الناقص، reader proxy عند host_blocked) → 6 passed، و`pytest -q` → **119 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)؛ `py_compile` ناجح؛ إعادة تشغيل 8000/8005 وتحقق live (fielgarage retry صف #8 رجّع 190 EGP من reader_proxy، drcosmo رجّع 191.75 EGP). — الملفات: `app/link_import.py`, `app/browser_fetch.py`, `.env.example`, `tests/test_price_fallback.py` (جديد), `STATUS.md`.

- **2026-12-28 — قالب LYVO: `productid` فاضي:** بناءً على طلب المستخدم، اتشال توليد الـ `productid` (MD5) من `app/lyvo_template.py` — الدالة بقت `_blank_product_ids` وبتخلي العمود فاضي لكل الصفوف في تصدير Discovered Preview وتصدير نتائج أي Link/Website job. تحديث اختبارات `tests/test_website_import.py` (17 passed)، `py_compile` ناجح، إعادة تشغيل سيرفرات 8000/8005 وتحقق حي أن `productid` فاضي في ملف الـ xlsx. — الملفات: `app/lyvo_template.py`, `tests/test_website_import.py`, `STATUS.md`.

- **2026-12-28 — حذف الـ jobs (فردي + مسح الكل) ومسح الـ jobs الحالية:** إضافة حذف كامل لأي job من Link Import أو Website Import (DB + الملفات + الصور + الملف الأصلي).
  - **باك-إند:** `delete_link_job(job_id)` و`delete_all_link_jobs()` في `app/link_import.py` — بيحذفوا `link_jobs`/`link_rows`/`link_failures`/`link_retry_events` مع صفوفهم، ومجلد الـ job (`data/link_jobs/<dir>` أو `<id>`) ومجلد الرفع (`data/uploads/link_jobs/...`)؛ الحذف الكلي بيصفّر `sqlite_sequence` وينضّف أي مجلدات orphan؛ لو الـ job نشط بيتسجل cancel قبل الحذف. endpoints: `DELETE /api/link-jobs/{job_id}` (404 لو مش موجود)، `DELETE /api/link-jobs` (حذف الكل)، و`DELETE /api/website-import/jobs/{job_id}` (يتحقق `job_type=website`).
  - **واجهة:** زر «حذف الـ job» (`linkDeleteBtn` / `webDeleteBtn`) في صفحتي Link Import وWebsite Import، زر «حذف» لكل job في جدول Usage، وزر «مسح كل الـ jobs» (`usageClearAllBtn`) بجانب Refresh، مع تأكيد قبل الحذف، تصفير واجهة الـ job المحذوف من الحالة/localStorage، ومفاتيح i18n عربي/إنجليزي.
  - **اختبارات:** `tests/test_job_delete.py` (4 اختبارات: حذف job فردي مع الـ DB والملفات وعدم المساس بغيره، حذف job نشط يسجّل cancel، endpoint حذف Website مع التحقق من النوع، مسح الكل مع orphan dirs وتصفير sequence) → 4 passed، و`pytest -q` → **113 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)؛ `py_compile` و`node --check` ناجحان.
  - **مسح فعلي:** بعد إعادة تشغيل سيرفرات 8000/8005 تم تنفيذ `DELETE /api/link-jobs` ومسح **125 job** قديم (كل الجداول = 0 و`data/link_jobs` و`data/uploads/link_jobs` فاضيين)، والتحقق الحي من 404 لـ job غير موجود و`deleted: 0` عند إعادة المسح. — الملفات: `app/link_import.py`, `app/main.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `tests/test_job_delete.py` (جديد), `STATUS.md`.

- **2026-12-28 — تصدير بقالب LYVO (خيار ثاني):** إضافة خيار تصدير Excel بقالب LYVO (`Products` / شيت `Worksheet`) بنفس أعمدة القالب الـ41 بالترتيب (`productid … productsitelink`).
  - **وحدة جديدة:** `app/lyvo_template.py` — `LYVO_HEADERS` (مصدر واحد للأعمدة)، `link_job_to_lyvo_rows` (mapping من نتائج Link/Website Import: الأسماء/الأوصاف AR-EN، الوصف التسويقي كـ short_description لو الوصف الأساسي موجود، السعر النهائي بصيغة `0.00`، أول صورة من scraped/downloaded كـ `MainImageLink`، الرابط المصدر كـ `productsitelink`، `productid` hex فريد 13 حرف)، `discovered_items_to_lyvo_rows` (يكتشف لغة الاسم/الوصف عربي/إنجليزي تلقائيًا)، `lyvo_excel_bytes`/`link_job_lyvo_bytes`. القيم الافتراضية للقالب (Active/10/0.00/quantavailtype… إلخ) قابلة للضبط عبر env `LYVO_*` والـ vendor/collection فاضيين افتراضيًا لحد ما يتضبطوا.
  - **باك-إند:** `export_discovered_products(products, template="lyvo")` في `app/website_import.py`؛ `POST /api/website-import/export` يقبل `template`/`format` (`lyvo` → `discovered_products_lyvo.xlsx`)؛ `GET /api/link-jobs/{job_id}/export?template=lyvo` يرجع `link_import_{id}_lyvo.xlsx` لنتائج أي Link/Website job.
  - **واجهة:** أزرار «تحميل المنتجات المكتشفة (قالب LYVO)» (`webExportPreviewLyvoBtn`) جمب زر الاكتشاف، و«تحميل Excel (قالب LYVO)» في نتائج Link Import (`linkExportLyvoBtn`) وWebsite Import (`webExportLyvoBtn`) + زر `LYVO` في جدول Usage، مع مفاتيح i18n عربي/إنجليزي (`websiteExportPreviewLyvo`/`linkDownloadLyvoExcel`).
  - **إعدادات/اختبارات/تحقق:** إضافة متغيرات `LYVO_*` في `.env.example`؛ اختباران جديدان في `tests/test_website_import.py` (قالب LYVO للأسماء المكتشفة عربي/إنجليزي + endpoint، وقالب LYVO لنتائج job) → 17 passed في الملف، `pytest -q` → **109 passed, 1 skipped, 1 failed مسبقًا**؛ `py_compile` و`node --check` ناجحان؛ إعادة تشغيل سيرفرات 8000/8005 مع تحقق حي من الـ endpoints والأزرار وحفظ القالب. — الملفات: `app/lyvo_template.py` (جديد), `app/website_import.py`, `app/main.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `.env.example`, `tests/test_website_import.py`, `STATUS.md`.

- **2026-12-28 — Website Import: زر تحميل Excel للمنتجات المكتشفة (sitemap/preview):** بعد سؤال المستخدم عن مكان زر الـ export للمنتجات الراجعة من sitemap، أُضيف زر `webExportPreviewBtn` («تحميل المنتجات المكتشفة (Excel)») في كارت «المنتجات المكتشفة» بجانب «تحديد الكل» ويظهر لما يكون فيه منتجات مكتشفة؛ بيصدّر كل المنتجات المعروضة في المعاينة بنفس أعمدة إكسل الاستيراد (`SKU, Product URL, Name, Price, Currency, Image, Description`) مع توليد SKU فريد وتجاهل الروابط غير الصالحة. **الباك-إند:** `export_discovered_products()` في `app/website_import.py` (إعادة استخدام `_coerce_item`/`_derive_sku`/`_unique_sku` + `_write_products_sheet` المشتركة مع `_build_synthetic_excel`) وendpoint جديد `POST /api/website-import/export` في `app/main.py` بيرجع xlsx (400 لو مفيش منتجات). **الواجهة:** `exportWebPreview()` في `app.js` (POST → blob → تنزيل `discovered_products.xlsx`) + مفاتيح i18n عربي/إنجليزي (`websiteExportPreview`/`websiteExportPreviewDone`). ملاحظة: زراير تصدير نتيجة الاستيراد (`webExportBtn`/`webImagesBtn`/`webLogBtn`) موجودة برضه وبتظهر بعد بدء الاستيراد من نفس الصفحة. **اختبارات/تحقق:** اختبار جديد `test_export_discovered_products_excel_and_endpoint` (قراءة الـ xlsx، تخطي الروابط الغلط، SKU فريد للمكرر، 400 للطلبات الفاضية، التحقق من الـ StreamingResponse) → 15 passed في الملف، `pytest -q` → **107 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)، `py_compile`/`node --check` ناجحان، وإعادة تشغيل سيرفرات 8000/8005 مع تحقق حي من الـ endpoint (200 + xlsx) ووجود الزر في الصفحة و`exportWebPreview` في `app.js`. — الملفات: `app/website_import.py`, `app/main.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `tests/test_website_import.py`, `STATUS.md`.

- **2026-12-28 — Template Transfer (نقل بيانات لقالب):** صفحة مستقلة جديدة لرفع شيت مصدر + قالب Excel، تحديد الشيت وصف العناوين لكل ملف، بناء خريطة أعمدة (القالب ← المصدر) مع مطابقة تلقائية بالاسم، حفظ/تطبيق/حذف Presets، معاينة أول 15 صف بشكل القالب، ثم تصدير Excel يحافظ على التنسيق والعناوين المدمجة وعروض الأعمدة والشيتات التانية والأعمدة الثابتة والفورمولات (مع ترجمة مراجع الفورمولا لكل صف) وينسخ قيم الأعمدة المختارة صف بصف ويتخطى الصفوف الفارغة؛ الأصليان بدون تعديل.
  - **وحدة جديدة (`app/template_transfer.py`):** `inspect_transfer` (قراءة stream للـ source وقراءة القالب بدون إنشاء خلايا وهمية، اكتشاف صف العناوين تلقائيًا مع إمكانية التحديد اليدوي)، `preview_transfer` (قيم الأعمدة المربوطة + القيم الافتراضية/الفورمولات من صف النمط مع ترجمة المراجع)، `export_transfer` (حذف صفوف البيانات القديمة، نسخ ستايلات وارتفاع صف النمط، كتابة القيم/الفورمولات المترجمة، دعم `.xlsm` عبر `keep_vba`، أخطاء domain واضحة زي `unsupported_file`/`invalid_workbook`/`sheet_not_found`/`invalid_mapping`/`no_mapping`/`no_source_rows`)، ودوال Presets (`list_template_presets`، `save_template_preset` upsert بالاسم case-insensitive، `delete_template_preset`).
  - **DB (`app/db.py`):** جدول `template_presets` (name, name_key UNIQUE, template_headers_json, entries_json, created_at, updated_at) داخل `init_db()`.
  - **API (`app/main.py`):** `POST /api/template-transfer/inspect`، `POST /api/template-transfer/preview`، `POST /api/template-transfer/export` (StreamingResponse xlsx/xlsm)، و`GET`/`POST`/`DELETE /api/template-transfer/presets(.{id})`.
  - **UI (`app/static/index.html`, `app.js`, `i18n.js`, `styles.css`):** تاب «نقل بيانات لقالب» في السايدبار + كارت رفع الملفين + اختيار الشيت/صف العناوين + Preset bar (اختيار/تطبيق/حفظ/حذف) + جدول خريطة الأعمدة بـ dropdown لكل عمود قالب + أزرار Auto match/Clear/Preview/Download Excel + جدول المعاينة والتنبيهات، مع حالات تعطيل الأزرار أثناء الطلب وإبطال المعاينة عند تغيير الخريطة، ومفاتيح i18n عربي/إنجليزي وأكواد أخطاء `ttErr_*`.
  - **اختبارات/تحقق:** `tests/test_template_transfer.py` (9 اختبارات: اكتشاف الشيت/العناوين، أخطاء التحقق، المعاينة/الافتراضيات/ترجمة الفورمولا، مصدر فارغ، الحفاظ على التنسيق والدمج والعرض والشيت التانية وتنظيف الصفوف القديمة، قالب بدون صف نمط، أخطاء الخريطة/التصدير، Presets CRUD + endpoints) → 9 passed؛ `pytest -q` → **128 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)؛ `py_compile` و`node --check` ناجحان؛ إعادة تشغيل سيرفرات 8000/8005 وتحقق حي من inspect/preview/export/presets. — الملفات: `app/template_transfer.py` (جديد), `app/db.py`, `app/main.py`, `app/static/index.html`, `app/static/app.js`, `app/static/i18n.js`, `app/static/styles.css`, `tests/test_template_transfer.py` (جديد), `STATUS.md`.

- **2026-12-28 — إخفاء الصفحات القديمة من السايدبار (إبقاء 5 صفحات):** بناءً على طلب المستخدم، السايدبار بقى يعرض فقط: «استيراد بالروابط (Link Import)» + «استيراد من موقع (Website Import)» + «نقل بيانات لقالب (Template Transfer)» + «الاستهلاك (Usage)» + «Settings». تم حذف أزرار تابات Upload / Progress / Results / Review / Evaluate من `index.html` مع إبقاء أقسام الصفحات والـ APIs والكود القديم في الخلفية بدون حذف (لتجنب كسر الاختبارات/المسارات المشتركة)، وتعيين Link Import كصفحة افتراضية (active) وتحديث initial topbar title/subtitle. في `app.js`: `state.page = "link-import"`، إضافة `VISIBLE_PAGES` وحماية داخل `showPage()` بتحويل أي صفحة مخفية أو hash قديم تلقائيًا إلى `link-import`، وتحديث fallback عناوين الـ topbar لـ Link Import. **تحقق:** `node --check` ناجح لـ `app.js`/`i18n.js`، وفحص حي على 8000/8005 أكد أن التابات المعروضة هي الخمسة المطلوبة فقط وأن `page-link-import` هو الـ active، ووجود `VISIBLE_PAGES` في `app.js`. — الملفات: `app/static/index.html`, `app/static/app.js`, `STATUS.md`.

- **2026-12-28 — تشخيص مشكلة الصور (بدون تعديل كود):** فحص job 3 (`alaa.xlsx` — Noon Link Import) أظهر أن **374/1247 صف** في عمود «الصورة الرئيسية» قيمته `media-placeholder.svg`، وإن 224 صف من 581 المعالجة اتخزن لهم placeholder كأول صورة (`SKU.png` 710 بايت/22×22) والصور الحقيقية بقت `SKU_1.jpg`...؛ السبب `_prepare_link_row` بيحط صورة الشيت في أول `scraped_images` قبل صور الصفحة/API، والـ proxy بيحوّل الـ SVG لـ PNG فيتقبل. فحص job 4 (apexscrubs Website Import) أكد 276 صف بصور مختلفة وصحيحة لكن **صورة واحدة لكل منتج** لأن الاكتشاف/pipeline بياخد أول صورة فقط. أسماء `-1` في job 4 هي جزء من SKU مش ترقيم صور؛ الكود بيستخدم `_1` للصور المتعددة. — الملفات: `STATUS.md` (تشخيص فقط).

- **2026-12-29 — إصلاح مشكلة الصور (placeholder/صور متعددة/naming):**
  - **`app/link_import.py`:** helpers `_is_placeholder_image_url` (SVG/placeholder/data:/tokens)، `_split_image_cell`، `_clean_image_urls`، `_is_svg_payload`، `_MIN_IMAGE_DIM=40`؛ `_process_image_bytes` يرفض SVG والصغيرة؛ `download_images` و`_html_page_fields` و`_scrape_noon_api` و`_expected_image_urls` وretry merge بيفلتروا placeholder؛ `read_link_rows` يقرأ `image_urls` متعددة؛ `_prepare_link_row` يرجّح صور الصفحة/API ويستخدم صورة الشيت/الاكتشاف كـ fallback فقط (fallback mode يدمج صور الاكتشاف بعد صور الصفحة، discovered mode يستخدم كل الصور)؛ `build_images_zip` naming `SKU.ext` ثم `SKU_1.ext`, `SKU_2.ext` ويتخطى placeholder.
  - **`app/website_import.py`:** `_normalize_product_item` يدعم `images` قائمة كاملة (فلترة placeholder)؛ Shopify يجمع كل `images` + `featured_image`، WooCommerce كل `images`، `_extract_page_links` يجمع كل `img` حقيقي لكل رابط (ولما `src` placeholder يكمل `data-src`/`srcset`)؛ `_write_products_sheet` يكتب الصور مفصولة بـ `\n` في خلية `Image`.
  - **`app/main.py` + `app/lyvo_template.py`:** `/rows` و`_main_image` بيتخطوا placeholder القديم في `downloaded_images`/`scraped_images`.
  - **اختبارات/تحقق:** إضافة 9 اختبارات (5 في `tests/test_translate_images.py` + 4 في `tests/test_website_import.py`) تغطي الفلترة والـ naming وZIP و`/rows`/LYVO وأولوية صور الصفحة وExcel متعدد الصور وShopify/Woo/HTML multi-image وdirect/fallback. النتيجة: الملفان 21 passed لكل واحد؛ `pytest -q` → **138 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)؛ `py_compile` و`node --check app.js/i18n.js` ناجحان؛ إعادة تشغيل سيرفرات 8000/8005 وتحقّق `/api/health` (`ok`). — الملفات: `app/link_import.py`, `app/website_import.py`, `app/main.py`, `app/lyvo_template.py`, `tests/test_translate_images.py`, `tests/test_website_import.py`, `STATUS.md`.

- **2026-12-29 — إصلاح مشكلة حذف الـ jobs (SQLite lock + workers معلّقة + سيرفرات مكررة):**
  - **تشخيص:** `POST /api/auth/login` كان 500 بـ `sqlite3.OperationalError: database is locked`، وفيه 3 نسخ uvicorn على 8000 (28 ديسمبر + 9:23 ص + 2:05 م) ونسخة قديمة على 8005؛ Windows سمح بالربط المكرر على نفس البورت. الـ workers القديمة كانت شغّالة في الخلفية وحابسة الـ SQLite write lock، والـ jobs 3 (pausing منذ 28 ديسمبر) و9 (processing) عالقين `running` للأبد. حذف job شغّال كان بيتم من الـ DB بينما الـ worker يكمّل ويكتب صفوف/مجلدات يتيمة (مثال مجلد `8`). تم قتل العمليات القديمة `7572/21596/9488/7616` مؤقتًا وتحرر الـ DB (login 200).
  - **`app/link_import.py`:** إغلاق/rollback لكل الاتصالات المفتوحة في مسار خطأ `run_link_job`؛ فحص وجود الـ job داخل `_save_row_progress` (يرفع `job_deleted`) ومعالجة الخروج الهادئ ومسح الـ artifacts في مسار الحذف؛ `_remove_path_quiet` بـ 4 محاولات؛ تتبع `worker_pid`/`heartbeat_at` في summary لكل مسارات التشغيل؛ `_pid_alive` + `_parse_iso_ts` + `recover_interrupted_jobs()` اللي بتحوّل الـ jobs المعلّقة (pid ميت أو legacy بدون pid وعدّى `LINK_STALE_JOB_SECONDS=300`) إلى `error/interrupted` وتقفل أحداث retry العالقة.
  - **`app/db.py`:** `timeout=30.0` و`busy_timeout=30000` في `get_conn`.
  - **`app/main.py`:** استدعاء `recover_interrupted_jobs()` في `_startup` مع حماية try/except.
  - **`run.py`:** فحص `/api/health` (`_is_muraqib_health`) و`_port_in_use` قبل الإقلاع؛ لو Muraqib شغّال يفتح الرابط ويخرج بدون نسخة جديدة، ولو البورت مشغول ببرنامج تاني يخرج برسالة واضحة.
  - **`app/static/app.js`:** رسالة خطأ الحذف تستخدم `statusText` كبديل لو الـ API ما رجّعش `detail`.
  - **اختبارات/تحقق:** `tests/test_job_delete.py` 3 اختبارات جديدة (worker يتوقف عند حذف job أثناء التشغيل والـ DB يفضل قابل للكتابة؛ `_save_row_progress` يرفض job محذوف؛ `recover_interrupted_jobs` يسترد dead/legacy فقط) → 7 passed؛ مع `test_link_retry.py` 17 passed؛ `pytest -q` → **141 passed, 1 skipped, 1 failed مسبقًا** (`test_scabali_end_to_end`)؛ `py_compile` و`node --check app.js/i18n.js` ناجحان؛ تم قتل كل العمليات القديمة وإعادة تشغيل 8000 (PID 2288) و8005 (PID 21468)؛ الـ startup سجّل `marked interrupted job(s) as error: [3, 9]`؛ login 200 على 8000/8005؛ حذف job 3 عبر API رجع `{"deleted":3}` والمجلد والصفوف اختفت؛ تنظيف orphan dirs `5` و`8`؛ `/api/health` = `{"status":"ok","name":"Muraqib"}`. — الملفات: `app/link_import.py`, `app/db.py`, `app/main.py`, `run.py`, `app/static/app.js`, `tests/test_job_delete.py`, `STATUS.md`.

- **2026-12-30 — طلب جديد (تخطيط فقط، بدون تنفيذ كود): تقسيم شيت Excel (Split):** المستخدم طلب رأي واقتراحات حول خيار لرفع شيت إكسيل وتقسيمه لأجزاء. تم اقتراح: صفحة تقسيم (رفع → اختيار الشيت/العناوين → طريقة التقسيم بعدد صفوف/عدد أجزاء/قيمة عمود/نطاق → معاينة → ZIP + manifest)، مع خيار حفظ التنسيق والفورمولات أو القيم فقط، تكرار صف العناوين، عدم تعديل الأصل، وربما Split & Import. بانتظار قرار المستخدم قبل التنفيذ. — الملفات: `STATUS.md`.
- **2026-12-31 — إصلاح بطء الاستيراد وفشل تحميل ZIP:** التشخيص أثبت أن `_meta_content` regex كان بيعمل catastrophic backtracking على صفحة apex (~495KB) لما `product:price:amount` مش موجود (اختبار `_html_page_fields` وقف >10s؛ `_meta_content` لوحدها وقفت)، والـ GIL اتحجز فجمّد worker الـ job (13 صف/8+ دقايق) وجمّد uvicorn ففشل تحميل `link_import_21_images.zip`. الإصلاح: `_html_tag_attrs` + قراءة `<meta>`/`itemprop` خطيًا في `app/link_import.py`، `quick_only` مع fallback كامل الاكتشاف (يتخطى reader_proxy/Playwright/Shopify JSON ويستخدم `discovered_fallback` لو المباشر فشل/محظور)، وZIP `ZIP_STORED` + temp/atomic replace. أُضيف اختباران (`test_price_fallback.py`، `test_website_import.py`) → 57 passed للملفات الثلاثة، `pytest -q` → 150 passed, 1 skipped, 1 failed مسبقًا (`test_scabali_end_to_end`)، `py_compile` ناجح. تحقق حي: resume لـ Job #21 → 276/276 ok, 0 failures في 176s، كل الحقول AR/EN والأسعار والصور مكتملة ومطابقة للاكتشاف، ZIP 117MB/918 صورة 200 في ~1.7s (تحميلين متوازيين سليمين والمؤقتات اتنضفت)، Excel/LYVO 200، إعادة تشغيل 8000/8005 وhealth ok. — الملفات: `app/link_import.py`, `app/main.py`, `tests/test_price_fallback.py`, `tests/test_website_import.py`, `STATUS.md`.
- **2026-12-30 — إصلاح استيراد `apexscrubs.com` (الاسم/الوصف/السعر/الصور):** الموقع كان بيرجع 429 للطلبات المباشرة و`r.jina.ai` محظور 401، فاتضاف Playwright raw-text/HTML fallback للاكتشاف (Shopify products.json) وكشط صفحات المنتجات (مع دمج Shopify product JSON لو HTML ناقص اسم)، وقراءة `image:title`/`image:loc` من sitemap، ودعم `reader_proxy` HTML عبر `X-Return-Format`؛ وكمان `_is_failed_scrape` بقى يرفض كاش `reader_proxy` القديم اللي بدون اسم/وصف (كان مخزّن سعر غلط 3000 لصفحة White Classic Scrub الفعلية 700). اختبارات جديدة (6) → 63 passed في `test_website_import.py`/`test_price_fallback.py`/`test_noon_api.py` و**148 passed, 1 skipped, 1 failed مسبقًا** في السويت؛ تحقق حي: اكتشاف 276 منتج على apexscrubs.com، Job #16 (5/5 ok بأسماء/أوصاف AR-EN وأسعار وصور)، Job #18 (White Classic Scrub 700 EGP + وصف AR-EN + صورتين)، وإعادة تشغيل 8000/8005 مع health ok. — الملفات: `app/browser_fetch.py`, `app/website_import.py`, `app/link_import.py`, `tests/test_website_import.py`, `tests/test_price_fallback.py`, `STATUS.md`.
- **2026-12-31 — تحميل Google Sheet باللينكات (أول خطوة فقط):** تم تنزيل الشيت المطلوب (`1nfJFntJ_l4Tskt67torX_g0mMdCUcIB1jLf3Nvnbmpk`) بالملف واللينكات في `C:\Users\lyvoo\OneDrive\Desktop\work\google_sheet_links\` — `google_sheet_links.xlsx` (الأصلي كما هو، 727KB) + `google_sheet_links.csv` (547KB) + `source_MT_Best.xlsx` (الملف المرتبط 5MB اللي فيه صيغة اللينك الحقيقية `https://amazon.eg/dp/<ASIN>` في شيت `MT Best` لكل 6528 صف) + `google_sheet_links_resolved.xlsx` (نسخة جاهزة: SKU / Product URL / name / cost / image / اسم مكمّل من MT Best) + `links.txt` (4474 رابط فريد). الشيت الأصلي فيه 4477 صف (4474 ASIN فريد + 3 مكررين) كلها أمازون مصر (`m.media-amazon.com` للصور)؛ 4476 ASIN موجودين في `MT Best` و`B0C6LHPZMN` بس في `Amazon Bank`؛ عنوان فاضي في 1513 صف (اتملّى 1463 منهم من MT Best)؛ عمود `Image` فورمولا `=IMAGE(E)` و`product link` قيمته `Link` بدل URL في التصدير. لم يُعدَّل أي كود. — الملفات: `C:\Users\lyvoo\OneDrive\Desktop\work\google_sheet_links\*` (بيانات محلية)، `STATUS.md`.
