# حالة المشروع — Muraqib / LYVO Catalog QA Studio

> **اقرأني أولًا:** هذا الملف هو سجل الحالة الحيّ للمشروع.
> أي وكيل (opencode) يفتح المشروع **يجب أن يقرأ هذا الملف قبل أي شغل**.
> **قاعدة إلزامية:** كل خطوة أو تغيير يتم عمله — يُسجَّل هنا فورًا في قسم
> «سجل التغييرات» بالتاريخ والملفات المتأثرة، ويُحدَّث قسم «اللي فاضل».
> لا تبدأ خطوة جديدة قبل تحديث الحالة بعد الخطوة السابقة.

آخر تحديث: 2026-12-12 (جلسة auth/superuser + users)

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
- `pytest -q` → **52 passed, 1 skipped** (آخر تشغيل 2026-12-09، بعد اختبارات DeepSeek/Noon/الترجمة الطويلة).
- Link Import smoke (5 صفوف، `use_ai=false`، عبر سيرفر 8010): **5/5 ok في 12.35s**،
  `extraction_source=noon_api`، 5 صور/صف، أسماء AR/EN + وصف AR/EN كامل،
  `ai_provider=None` (صفر نداءات DeepSeek).
- Noon JSON API live: 5 SKUs في 0.16–0.75s لكل منتج (بعد ضبط headers).
- `python -m app.selftest` → كان `22/22 PASS` + `ACCEPTANCE CHECKLIST: PASS`.
- Scabali: 28 منتج، 28 اسم عربي، 23 صورة، 5 بدون، 0 orphans، أسعار رقمية.
- Golden Scabali: recall 1.0، precision ~0.35 (tp/fp/fn = 23/42/0).
- Cosmo1155: header row 500، 655 منتج، SKUs ممتلئة، الفحص بدون مفاتيح يكتمل.
- ترجمة live: en→ar و ar→en ناجحة عبر السلسلة الجديدة.
- صور live: تنزيل صورة حقيقية + weserv proxy (200، image/png) ناجح.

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
