# تقرير فحص شامل — مشروع Muraqib / LYVO Catalog QA Studio

> تاريخ الفحص: 2026-12-07  
> نطاق الفحص: كل ملفات الكود والتوثيق والاختبارات والبيانات المرفقة (بدون تحليل محتوى الصور نفسها).  
> حالة Git: شغرة عمل نظيفة (`git status` فارغ)، آخر commits: `ff7eb21 update requirement file` ثم دمج فرع Ahmed.

---

## 1) ملخص تنفيذي

**Muraqib** تطبيق ويب محلي (Local Web App) لمراجعة جودة كتالوج المنتجات:

- يرفع ملف Excel + صور منتجات (اسم الصورة = SKU).
- يكتشف أعمدة الملف تلقائيًا (بدون افتراض أعمدة ثابتة، مع/بدون Header، ومن أي صف بداية).
- يفحص الأسماء (AR/EN)، الأوصاف (AR/EN)، الأسعار، والصور.
- يولّد **findings** موحّدة (المصدر الوحيد للحقيقة) مع severity + evidence + confidence + suggested_fix.
- يعرض النتائج في واجهة عربية/إنجليزية مع مراجعة Accept/Reject/Edit.
- يصدّر CSV + Excel متعدد الصفحات مع **عدم تعديل الملف الأصلي**.
- فيه نظام Golden/Evaluate لقياس precision/recall.
- أُضيف لاحقًا نظام **Link Import**: استيراد منتجات من روابط Amazon/Noon/صور، تنزيل الصور، استخراج/ترجمة الاسم والوصف والسعر، وتصدير Excel + Log.

**الحالة العامة:** المشروع مكتمل وظيفيًا حسب `PROGRESS.md` و`RUN_REPORT.md` (آخر تشغيل موثّق: 22/22 pytest و22/22 selftest)، لكن الفحص الحالي كشف عدة ملاحظات نظافة/جودة وتناقضات توثيق موضّحة في القسم 14.

---

## 2) نظرة عامة على المنتج

| البند | القيمة |
| --- | --- |
| الاسم | Muraqib (مُراقِب) |
| الاستخدام | QA لكتالوج منتجات: أسماء، أوصاف، أسعار، صور |
| المنصات | Windows / macOS / Linux |
| التشغيل | `run.py` عبر `start.bat` / `start.command` / `start.sh` |
| العنوان الافتراضي | `http://127.0.0.1:8000` |
| الواجهة | SPA بدون build (HTML/CSS/JS عادي) |
| اللغة الافتراضية | العربية RTL + تبديل إنجليزي LTR |
| الثيم | Light / Dark / System |
| الخط | Amiri فقط + system-ui fallback |
| التخزين | SQLite + ملفات محلية تحت `data/` |
| AI | Gemini → Groq → OpenRouter (نص)، Gemini → Anthropic → OpenAI (رؤية) |
| البحث/الأسعار | Serper → Tavily → SerpAPI (بدون HTML scraping) |

---

## 3) التقنيات والاعتماديات

### Stack

- **Python 3.10+** (تم الفحص على Python 3.12.0 متاح على الجهاز).
- **FastAPI 0.165.2** + **Starlette 1.10.0** + **Uvicorn 0.55.0**.
- **SQLite** عبر `sqlite3` المدمج (WAL + foreign keys).
- **openpyxl 3.1.5** لقراءة/كتابة Excel.
- **Pillow 13.0.0** لفحص الصور محليًا.
- **httpx 0.29.0** لكل نداءات المزوّدين.
- **python-dotenv 1.2.4** لتحميل `.env`.
- **pytest 9.2.0** للاختبارات.
- واجهة **Vanilla JS** بدون Node/npm.

### ملاحظات على `requirements.txt`

- موجود `ddgs==9.16.1` رغم أن الكود لا يستورده ولا يستخدمه (تم التأكد بالبحث في `app/`). الاعتمادية غير مستخدمة.
- التوثيق يقول إن `ddgs` أُزيل، لكنه ما زال في الملف.
- `pytest` مثبّت بإصدار محدد `9.2.0` بدل `>=8.0.0` المذكور في التوثيق.

### ملفات التشغيل

| الملف | الوظيفة |
| --- | --- |
| `run.py` | ينشئ `.venv` تلقائيًا، يثبّت الاعتماديات عند تغيّر `requirements.txt`، يشغّل uvicorn، ويفتح المتصفح. |
| `start.bat` | غلاف Windows يختار `py -3` / `python` / `python3`. |
| `start.sh` | غلاف Linux/macOS. |
| `start.command` | غلاف macOS للنقر المزدوج. |
| `شغل-مراقب-Muraqib.sh` | غلاف bash إضافي يشغّل `start.sh` وينتظر Enter. |
| `Muraqib.desktop` | اختصار Linux — **يحتوي مسارًا قديمًا** `/run/media/islam/.../LYVO` غير مطابق للمشروع الحالي. |

---

## 4) شجرة المشروع (بدون محتويات الصور)

```text
muraqib/
├─ app/
│  ├─ __init__.py
│  ├─ main.py              FastAPI app + كل الـ routes
│  ├─ service.py           منطق الدفعات والتحليل والتصدير (الأكبر)
│  ├─ ingest.py            قراءة Excel + كشف الأعمدة + تقييم الصيغ + مطابقة الصور
│  ├─ detectors.py         طبقات الاكتشاف 1/2/3 + التكرارات
│  ├─ checks_images.py     فحوصات Pillow المحلية
│  ├─ providers.py         مزوّدو AI/بحث + circuit breaker + fallback
│  ├─ findings.py          Taxonomy + normalize + statuses + labels
│  ├─ evaluate.py          Golden save/list + precision/recall
│  ├─ link_import.py       استيراد المنتجات من الروابط (ميزة إضافية)
│  ├─ db.py                SQLite schema + migrations + cache + link jobs
│  ├─ utils.py             SKU/price/hash helpers
│  ├─ selftest.py          فحص قبول شامل (Scabali + Cosmo)
│  ├─ types.json           قائمة أنواع الـ findings
│  └─ static/
│     ├─ index.html        7 صفحات SPA
│     ├─ app.js            منطق الواجهة (~962 سطر)
│     ├─ i18n.js           نصوص AR/EN
│     └─ styles.css        Apple design tokens + RTL + dark
├─ tests/
│  ├─ conftest.py
│  ├─ test_mapping.py
│  ├─ test_images.py
│  ├─ test_statuses.py
│  ├─ test_pipeline.py
│  ├─ test_golden.py
│  ├─ test_feedback.py
│  ├─ fixtures/
│  │  ├─ Scabali_Store.xlsx
│  │  └─ scabali_images/ (23 صورة)
│  └─ golden/golden_scabali.csv
├─ data/
│  └─ link_jobs/ (نتائج ومخرجات Link Import + صور)
├─ docs/DECISIONS.md      نسخة قديمة/مكررة من سجل القرارات
├─ AGENTS.md              مؤشر تعليمات
├─ CLAUDE.md              بريف المنتج + non-negotiables + roadmap
├─ PROJECT_BRIEF.md       ملخص المواصفات
├─ PROMPT.md              خطة التنفيذ A→H
├─ PROGRESS.md            منجز / تالي / حدود
├─ DECISIONS.md           سجل القرارات الحالي
├─ DESIGN.md              Design system
├─ GAP_REPORT.md          تقرير الفجوات قبل الإصلاح
├─ TEST_RUN.md            جولة اختبارات سابقة
├─ RUN_REPORT.md          تقرير التشغيل والملفات
├─ .env.example           نموذج الإعدادات (بدون مفاتيح)
├─ .gitignore
├─ opencode.json          تسجيل getdesign MCP
├─ requirements.txt
├─ run.py
├─ start.bat / start.sh / start.command
├─ Muraqib.desktop
├─ _tmp_api.py            ملف تجربة مؤقت (متتبع في Git)
└─ شغل-مراقب-Muraqib.sh
```

---

## 5) المعمارية ومسؤولية كل ملف

| الملف | الأسطر | المسؤولية |
| --- | ---: | --- |
| `app/main.py` | 422 | إنشاء FastAPI، رفع الملفات/الصور/ZIP، رفع القيود على multipart، background jobs + SSE، كل REST endpoints، تقديم الواجهة. |
| `app/service.py` | 1190 | `create_batch` / `reingest_batch` / `analyze_batch` / `get_batch_summary` / `update_finding` / manual findings / CSV + كل أنواع تصدير Excel / feedback loop. |
| `app/ingest.py` | 517 | قراءة Excel بـ openpyxl، كشف Sheet وHeader وStart row، تسجيل الأعمدة بالنص والمحتوى، تقييم الصيغ الآمن، تجميع صور `_1/_2`، مطابقة SKU ↔ صورة. |
| `app/detectors.py` | 556 | Layer 1 داخل الصف، Layer 2 مقارنات بين الصفوف، Layer 3 صور محلية، Orphans، Duplicate images. |
| `app/checks_images.py` | 82 | أبعاد/صيغة/Aspect/حجم/Blur (Laplacian)/خلفية بيضاء/ملف تالف. |
| `app/providers.py` | 520 | سلاسل المزوّدين، health، retries/backoff، circuit breaker، JSON parsing، بحث أسعار وصور، إخفاء المفاتيح. |
| `app/findings.py` | 79 | تحميل `types.json`، `validate_type`، `normalize_finding`، `product_status`، تسميات AR/EN. |
| `app/evaluate.py` | 161 | حفظ Golden، قراءته، مطابقة `(sku,type)` ثم `(sku,field)`، precision/recall/per-type/trend. |
| `app/link_import.py` | 696 | قراءة Excel روابط، كشط JSON-LD/Next/meta، تنزيل صور، AI استخراج/ترجمة، مخرجات Excel + CSV Log. |
| `app/db.py` | 271 | Schema + فهارس + migrations خفيفة + cache + helper queries + جداول link jobs. |
| `app/utils.py` | 67 | `sha256`, `normalize_sku`, `parse_price`, `row_hash`, إحصاءات نص. |
| `app/selftest.py` | 188 | فحص قبول end-to-end على DB مؤقت. |
| `app/static/app.js` | 962 | حالة الواجهة، الرفع، Mapping، SSE/polling، النتائج، المراجعة، التقييم، Settings، Link Import. |
| `app/static/i18n.js` | 120 | كل نصوص AR/EN. |
| `app/static/index.html` | 379 | 7 صفحات + Skip link + Amiri + RTL/LTR. |
| `app/static/styles.css` | 376 | Tokens، Dark/Light، Responsive، RTL logical properties. |
| `tests/*` | 316 | 22 اختبارًا موزعة على mapping/images/statuses/pipeline/golden/feedback. |

**إجمالي كود Python:** ~4,749 سطر (بدون الاختبارات والواجهة).  
**إجمالي الواجهة:** ~1,837 سطر.

---

## 6) تدفق العمل (Pipeline)

### أ) الرفع والاستيراد

1. `POST /api/batches` يستقبل Excel + صور (ملفات أو ZIP).
2. يحفظ الملفات في `data/uploads/incoming/<uuid>/`.
3. `create_batch`:
   - يقرأ أول Sheet مناسب (مع كشف الصفوف الفارغة/العناوين).
   - يكشف Header إن وُجد.
   - يحسب إحصاءات كل عمود (نسبة غير الفارغ، نسبة العربية/اللاتينية، شكل SKU، شكل السعر...).
   - ينتج `mapping` + `confidence` لكل حقل.
   - يقيّم صيغ الأسعار الآمنة مثل `=19870/2`.
   - يجمّع صور `SKU_1`, `SKU_2` تحت نفس الـ SKU.
   - ينشئ Products + findings مبدئية (`IMG_MISSING`, `IMG_ORPHAN`).
4. الواجهة تعرض **Mapping Confirmation** لتأكيد/تعديل الأعمدة قبل التحليل.
5. `POST /api/batches/{id}/mapping` يعيد الـ ingest عند التعديل.

### ب) التحليل

`POST /api/batches/{id}/analyze` يبدأ Background Job:

| المرحلة | النسبة التقريبية | المحتوى |
| --- | ---: | --- |
| Preparing | 5% | تحميل المنتجات + feedback السابق |
| Rules | 15–30% | Layer 1 + Layer 2 + duplicate images |
| Image checks | 30% | Pillow محليًا + reference للـ batch |
| Vision | 45% | وصف أعمى ثم مقارنة بالاسم (ThreadPool) |
| Auditor | 70% | LLM مفتوح لكل منتج، JSON صارم |
| Market | 85% | أسعار Amazon.eg / Noon / Jumia عند توفر مفتاح بحث |
| Saving | 100% | Summary + Statuses |

- كل finding يمر على `normalize_finding`: نوع من التصنيف، severity صالحة، evidence مطلوب، confidence 0..1.
- confidence < 0.5 → `low_confidence` list منفصلة ولا يدخل النتائج الأساسية.
- أعطال المزوّدين لا تصبح findings؛ تُسجّل كـ `not_checked` reason codes.
- النتائج تُحفظ في جدول `findings` فقط، ومنه تُبنى الواجهة وCSV وExcel.
- التحليل القادم يحذف findings غير اليدوية فقط، ويحتفظ بقرارات المراجع.

### ج) المراجعة والتقييم

- `PATCH /api/findings/{id}` لتغيير status/type/description/fix.
- `POST /api/batches/{id}/findings` لإضافة finding يدوي (Missed issue).
- `POST /api/batches/{id}/golden` لحفظ Golden.
- `POST /api/batches/{id}/evaluate` لحساب precision/recall ومقارنة بالـ Golden.
- Feedback: رفض/قبول متكرر لنوع+حقل يخفّض confidence في التشغيل التالي ولا يتحول لقاعدة SKU.

### د) التصدير

| المخرج | التفاصيل |
| --- | --- |
| `findings.csv` | UTF-8 BOM، أعمدة: sku, field, type, severity, description, evidence, confidence, source, status. |
| Excel الدفعة | يفتح الملف الأصلي **للقراءة فقط** ثم يضيف: `Summary`, `Products`, `Issues`, `Prices`, `Orphans-Missing`، ويترك باقي Sheets كما هي. |
| Excel منتج واحد | `Product` + `Issues` باسم `<SKU>_batch<id>_audited.xlsx`. |
| Excel كل الأخطاء | صفحة `Products & Errors` + صفحة `Issues` قابلة للفلترة، وكل أخطاء المنتج مجمّعة بجانبه. |
| Excel أخطاء فقط | صفحة `Errors` منفصلة. |
| Link Import | `<link_import_id>.xlsx` + `<link_import_id>_log.csv`. |

---

## 7) نموذج البيانات (SQLite)

المسار: `data/db/muraqib.sqlite` (غير موجود حاليًا؛ يُنشأ عند أول تشغيل).

### جداول

| الجدول | الغرض | أعمدة مهمة |
| --- | --- | --- |
| `batches` | دفعة رفع | `excel_name`, `excel_hash`, `excel_path`, `status`, `summary_json` |
| `products` | صف منتج | `row_index`, `sheet_name`, `sku`, `name_en/ar`, `desc_en/ar`, `price`, `sale_price`, `has_sale`, `row_hash`, `image_path`, `image_hash`, `extra_json`, `image_paths_json`, `meta_json` |
| `findings` | **المصدر الوحيد** | `batch_id`, `product_id`, `sku`, `field`, `type`, `severity`, `description`, `evidence`, `confidence`, `source`, `status`, `suggested_fix`, `meta_json` |
| `issues` | جدول قديم للتوافق فقط | لا تُكتب فيه findings الجديدة |
| `analysis_cache` | كاش نتائج AI بالنوع والمفتاح | `cache_key`, `kind`, `payload_json` |
| `price_cache` | كاش أسعار 24 ساعة | `cache_key`, `query`, `payload_json`, `fetched_at` |
| `evaluations` | نتائج التقييم | `golden_name`, `precision`, `recall`, `report_json` |
| `link_jobs` | وظيفة Link Import | `input_name`, `input_path`, `status`, `summary_json` |
| `link_rows` | صف داخل Link Import | `row_index`, `sku`, `source_url`, `image_url`, `status`, `error`, `result_json` |

### علاقات

- `products.batch_id → batches.id` (CASCADE).
- `findings.batch_id → batches.id` و`findings.product_id → products.id` (CASCADE).
- `link_rows.job_id → link_jobs.id` (CASCADE).
- فهارس على `batch_id`, `sku`, `row_hash`, `type`، وعلى حالات link rows.

---

## 8) واجهة الـ API

### الصحة والإعدادات

| Method | Path | الوظيفة |
| --- | --- | --- |
| GET | `/api/health` | فحص حياة + اسم التطبيق |
| GET | `/api/types` | قائمة أنواع findings |
| GET | `/api/settings` | حالة المزوّدين/الصحة/circuits/العتبات (بدون مفاتيح) |

### الدفعات والتحليل

| Method | Path | الوظيفة |
| --- | --- | --- |
| POST | `/api/batches` | رفع Excel + صور/ZIP |
| GET | `/api/batches` | آخر الدفعات |
| GET | `/api/batches/{id}/mapping` | قراءة الـ Mapping + samples |
| POST | `/api/batches/{id}/mapping` | تأكيد/تعديل الأعمدة وإعادة الـ ingest |
| POST | `/api/batches/{id}/analyze` | بدء تحليل (use_ai / do_price) |
| GET | `/api/jobs/{job_id}` | حالة الوظيفة (Polling) |
| GET | `/api/jobs/{job_id}/events` | SSE للتقدم |
| GET | `/api/batches/{id}` | ملخص الدفعة + المنتجات + findings |
| GET | `/api/batches/{id}/products/{pid}/images` | قائمة صور المنتج |
| GET | `/api/batches/{id}/products/{pid}/image/{index}` | تقديم صورة |

### التصدير

| Method | Path | الوظيفة |
| --- | --- | --- |
| GET | `/api/batches/{id}/export` | Excel الدفعة الكامل |
| GET | `/api/batches/{id}/products/export` | Excel كل المنتجات والأخطاء |
| GET | `/api/batches/{id}/products/{pid}/export` | Excel منتج واحد |
| GET | `/api/batches/{id}/findings.csv` | CSV |
| GET | `/api/batches/{id}/errors.xlsx` | Excel أخطاء فقط |

### المراجعة والتقييم

| Method | Path | الوظيفة |
| --- | --- | --- |
| PATCH | `/api/findings/{fid}` | تعديل finding |
| POST | `/api/batches/{id}/findings` | إضافة finding يدوي |
| POST | `/api/batches/{id}/golden` | حفظ Golden |
| GET | `/api/golden` | قائمة Golden |
| POST | `/api/batches/{id}/evaluate` | تقييم مقابل Golden |

### Link Import

| Method | Path | الوظيفة |
| --- | --- | --- |
| POST | `/api/link-jobs` | رفع Excel روابط + بدء Job (limit / use_ai) |
| GET | `/api/link-jobs/{id}` | حالة الوظيفة + الملخص |
| GET | `/api/link-jobs/{id}/rows` | صفوف النتائج |
| GET | `/api/link-jobs/{id}/export` | Excel الناتج |
| GET | `/api/link-jobs/{id}/log` | CSV Log |

### الواجهة

| Method | Path | الوظيفة |
| --- | --- | --- |
| GET | `/` | `app/static/index.html` |

---

## 9) الاكتشافات: الأنواع والحالات

### Taxonomy (`app/types.json` — 24 نوعًا)

```text
IMG_MISSING, IMG_ORPHAN,
LOW_RESOLUTION, ASPECT_OUTLIER, FILE_TOO_LARGE, BLUR, MULTIPLE_ITEMS, GARBLED_TEXT,
COLOR_MISMATCH, PRODUCT_TYPE_MISMATCH, BRAND_MISMATCH, UNVERIFIED_BRAND,
BRAND_SPELLING, MISSING_SPACE, DUPLICATE_WORD, SIZE_MISMATCH, NAME_EN_AR_MISMATCH,
DESC_GENERIC, DESC_DUPLICATE,
PRICE_FORMULA_OUTLIER, HIGH_DISCOUNT, SALE_INCONSISTENT,
PRICE_ABOVE_MARKET, PRICE_BELOW_MARKET,
OTHER
```

- أي نوع غير معروف → `OTHER`.
- `sku = "ALL"` للمشاكل على مستوى الدفعة.

### Severity

`high` | `medium` | `low` | `info` (الافتراضي `medium` عند قيمة غير صالحة).

### Status

| Status | المعنى |
| --- | --- |
| `OK` | لا مشاكل |
| `Fix` | يوجد finding بـ severity=high |
| `Needs review` | يوجد medium أو low |
| `Not checked` | لم يُفحص بسبب فشل تقني/مفتاح ناقص، وليس عيب منتج |

### طبقات الاكتشاف

**Layer 1 — داخل الصف**
- حقول مطلوبة ناقصة.
- تكرار كلمات، مسافة مفقودة بين عربي/لاتيني، رموز غريبة، Bidi.
- تطابق الاسم AR/EN: مقاس/لون/براند/موديل/أرقام.
- الاسم مقابل الوصف.
- تناسق `price` / `sale_price` / `has_sale`.

**Layer 2 — بين الصفوف**
- Price outliers باستخدام Median + MAD.
- صيغ أسعار لم تُقيَّم.
- خصومات عالية أو شاذة عن نمط الدفعة.
- تجميع أسماء البراندات المتشابهة (difflib ≥ 0.86) واقتراح الكتابة الأكثر شيوعًا.
- أسماء مكررة.
- أوصاف مكررة حرفيًا.
- أوصاف Generic عبر shingles مشتركة.

**Layer 3 — الصور**
- الدقة، الصيغة، Aspect Ratio، الحجم، Blur، الخلفية البيضاء، التلف.
- مقارنة بالـ batch reference.
- Vision LLM: وصف أعمى ثم مقارنة بالاسم (correct/wrong/uncertain + evidence).
- كشف النص المشوّه/المُعدّل.
- صور مكررة عبر hash بين SKUs مختلفة.
- Orphans / Missing.

**Layer 4 — Auditor**
- LLM مفتوح لكل منتج: يذكر كل مشكلة يراها محرر كتالوج، مع اقتباس القيمة وإصلاح مقترح.
- JSON صارم + رفض أي finding بلا evidence.

**Layer 5 — Market**
- Amazon.eg / Noon / Jumia عبر Search API.
- Median + فرق ±20% تقريبًا.
- لا تخمين بدون مصدر.

---

## 10) المزوّدون والإعدادات

### سلاسل المزوّدين

| النوع | السلسلة |
| --- | --- |
| Text | Gemini → Groq → OpenRouter |
| Vision | Gemini → Anthropic → OpenAI |
| Search | Serper → Tavily → SerpAPI |

### آليات الحماية

- فحص صحة لكل مزوّد (TTL = 600 ثانية).
- Timeout = 60 ثانية افتراضيًا.
- إعادة محاولة مع Backoff.
- Circuit Breaker: بعد 3 أخطاء متتالية → توقف 300 ثانية.
- الأخطاء مُصنّفة: `auth | quota | model | timeout | network | http | parse | disabled`.
- المفاتيح تُرسل في Headers وليست في الـ URL.
- لا يوجد HTML scraping للبحث (تمت إزالته من مسار الأسعار).
- إخفاء المفاتيح في الـ logs/الواجهة.

### متغيرات `.env` (من `.env.example`)

| المجموعة | المتغيرات |
| --- | --- |
| AI | `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` |
| Models | `GEMINI_MODEL`, `GROQ_MODEL`, `OPENROUTER_MODEL`, `OPENAI_MODEL`, `ANTHROPIC_MODEL` |
| Search | `SERPER_API_KEY`, `TAVILY_API_KEY`, `SERPAPI_API_KEY` |
| App | `APP_HOST`, `APP_PORT` |
| Settings | `SEARCH_PROVIDER`, `SEARCH_COUNTRY`, `SEARCH_LANG`, `PRICE_TOLERANCE_PERCENT`, `MAX_PRICE_LOOKUPS`, `ALLOW_HTML_SCRAPING`, `TEXT_PROVIDER_ORDER`, `VISION_PROVIDER_ORDER`, `MAX_CONCURRENCY`, `REQUEST_TIMEOUT_SECONDS`, `MAX_RETRIES`, `CIRCUIT_BREAKER_FAILURES`, `CACHE_ENABLED` |
| Images | `IMG_MIN_WIDTH`, `IMG_MIN_HEIGHT`, `IMG_MAX_FILE_KB`, `IMG_BLUR_MIN`, `IMG_ASPECT_TOLERANCE` |
| UI | `DEFAULT_LANG`, `DEFAULT_THEME` |

> **حاليًا لا يوجد ملف `.env` في مساحة العمل** (`Test-Path .env` = False). يوجد فقط `.env.example`. لذلك أي تحليل الآن سيعمل بمنطق "Not checked" للمزوّدين.

---

## 11) ميزة Link Import (إضافة أحدث من باقي التوثيق)

### الوظيفة

رفع Excel يحتوي روابط منتجات/صور، ثم:

1. كشف الأعمدة: SKU، الاسم، السعر، رابط المنتج، رابط الصورة.
2. لكل صف:
   - إذا كان الرابط صورة → تنزيلها مباشرة.
   - إذا كان صفحة منتج → محاولة استخراج:
     - JSON-LD (`@type: Product`),
     - `__NEXT_DATA__` (مفيد لـ Noon)،
     - OpenGraph / Meta tags.
   - كاش للصفحات.
   - تنزيل حتى 5 صور.
   - AI اختياري لاستخراج/ترجمة `name_ar`, `name_en`, `desc_ar`, `desc_en` + brand/color/confidence.
3. كتابة النتائج في DB ثم إخراج:
   - Excel: `data/link_jobs/<id>/link_import_<id>.xlsx`.
   - Log CSV: `..._log.csv`.

### الواجهة

- صفحة `Link Import` ضمن الـ SPA.
- اختيار ملف Excel.
- خيار `Use AI`.
- حد الصفوف (الافتراضي 20).
- شريطا تقدم: Upload + Processing.
- أزرار تحميل Excel والـ Log.

### ملاحظات على التنفيذ

- يقرأ **أول Sheet فقط**.
- يعتمد على Regex لكشط HTML (ليس متصفحًا).
- يوجد hard-code لمضيف `nooncdn.com` عند بناء روابط الصور من مسارات Noon.
- يكتب المسار المطلق للملف المدخل داخل `link_jobs.input_path`.
- يجلب روابط من ملف المستخدم عبر `httpx` (مناسب لتطبيق محلي، لكنه سطح مخاطرة SSRF إن فُتح على شبكة).

---

## 12) الواجهة والتصميم

### الصفحات (SPA)

1. **Upload** — Excel + صور/مجلد/ZIP + Mapping Confirmation.
2. **Link Import** — استيراد من الروابط.
3. **Progress** — تقدم SSE + Polling fallback + عدّادات.
4. **Results** — جدول + فلاتر + بحث + ترتيب + معاينة صورة + Insights.
5. **Review** — Accept / Reject / تعديل النوع / إضافة مشكلة فائتة / حفظ Golden.
6. **Evaluate** — اختيار Golden + عرض Precision/Recall/Per-type/Missed/Extra.
7. **Settings** — حالة المزوّدين، circuits، عتبات للقراءة فقط.

### التصميم

- Apple design tokens في `styles.css` ومطابقة `DESIGN.md`.
- Canvas/Parchment/Ink/Muted/Hairline/Primary.
- Pills للأزرار، Radius 18px للكروت، بدون ظلال.
- Amiri للنص العربي/اللاتيني.
- Logical CSS properties للـ RTL.
- Dark/Light يحترم `prefers-color-scheme` + اختيار المستخدم.
- Skeleton loaders + Toasts + `aria-live` + Skip link.
- الحالة تظهر لونًا **ونصًا** معًا.

### تفاصيل تقنية

- `state.lang` و`state.theme` محفوظان في `localStorage`.
- SSE عبر `EventSource`، مع Polling كبديل.
- الصور تُقدّم من endpoint خاص، والمسارات المحلية مخفية عن الـ UI/التقارير.

---

## 13) الاختبارات والبيانات المرجعية

### الاختبارات (22 اختبارًا)

| الملف | يغطي |
| --- | --- |
| `test_mapping.py` | Scabali mapping، أسعار الصيغ، Cosmo بدون Header من صف 501، تقييم الصيغ، Mapping override. |
| `test_images.py` | تجميع `_1` تحت الـ SKU، بوابة Scabali، Orphans، الصور المكررة. |
| `test_statuses.py` | الحالات الأربع، الـ rejected لا يؤثر، نوع غير معروف → OTHER، تنظيف evidence. |
| `test_pipeline.py` | end-to-end على Scabali، تطابق المصدر الواحد، عدم تعديل الملف الأصلي. |
| `test_golden.py` | أن كود الـ detectors لا يقرأ Golden ولا يستورد evaluate. |
| `test_feedback.py` | خفض confidence بعد الرفض، حفظ القرار، ملخص feedback، تجميع OTHER. |

### البيانات

- `tests/fixtures/Scabali_Store.xlsx` — 28 منتجًا.
- `tests/fixtures/scabali_images/` — 23 صورة (SCST1000…).
- `tests/golden/golden_scabali.csv` — 24 سطرًا (Header + 23 finding).
- نتائج موثقة سابقًا: recall = 1.0، precision = 0.3538، tp/fp/fn = 23/42/0.

### كيف تشغّل الاختبارات

```bash
python -m pytest -q
python -m app.selftest
```

> لا توجد `.venv` ولا اعتماديات مثبّتة عالميًا حاليًا (`fastapi` غير موجود في Python 3.12). تشغيل `run.py` مرة واحدة سيثبّتها، أو `pip install -r requirements.txt`.

> **ملاحظة مهمة:** `python -m app.selftest` يتوقف فورًا إذا لم يجد `Cosmo1155.xlsx` في مسار محلي ثابت:
> `data/uploads/incoming/1115d03a332746758b511ccee814ef07/Cosmo1155.xlsx`
> وهذا الملف غير موجود في مساحة العمل الحالية (لا يوجد `data/uploads` أصلًا). لذلك الـ selftest لن يعمل على نسخة نظيفة.

---

## 14) الجودة والمخاطر والملاحظات (Scan Findings)

### أولوية عالية

1. **2932 ملفًا من `data/link_jobs` متتبَّع في Git** (صور + Excel + Logs)، من إجمالي 3004 ملف في المستودع. `.gitignore` لا يستثني `data/link_jobs/`. هذا يضخّم المستودع وقد يحتوي بيانات منتجات.
2. **`python -m app.selftest` غير قابل للتشغيل على نسخة نظيفة** بسبب اعتماده على `Cosmo1155.xlsx` في مسار محلي غير متتبع.
3. **`_tmp_api.py` متتبع** ويحتوي مسارًا شخصيًا: `C:\Users\lyvoo\OneDrive\Desktop\work\alaa.xlsx`.
4. **`Muraqib.desktop`** يشير إلى `/run/media/islam/1C95FAA833129ACA/project/LYVO` (مسار جهاز قديم) بدل مسار المشروع الحالي.
5. **لا يوجد `.env`** حاليًا؛ أي تشغيل الآن سيعطي `Not checked` لكل فحص AI/سوق. هذا سلوك مقصود لكن يجب توضيحه للمستخدم.

### أولوية متوسطة

6. **`ddgs==9.16.1` ما زال في `requirements.txt`** رغم عدم استخدامه ورغم أن التوثيق يقول إنه أُزيل.
7. **تناقض توثيق:** `RUN_REPORT.md` يقول إن `pytest` 22/22 وselftest 22/22، لكن الفحص الحالي لم يُعِد التشغيل (لا اعتماديات).
8. **`SERPAPI_KEY` مقابل `SERPAPI_API_KEY`:** `app/selftest.py` يستخدم `SERPAPI_KEY` في قائمة المفاتيح، بينما `providers.py` و`.env.example` يستخدمان `SERPAPI_API_KEY`. قد يسبب اختبار "لا مفاتيح" نتيجة خاطئة إذا كان SerpAPI فقط مُعدًّا.
9. **`docs/DECISIONS.md`** نسخة قديمة/مكررة من `DECISIONS.md` وقد تسبب التباسًا.
10. **`requirements.txt` يثبّت `pytest==9.2.0`** بينما التوثيق يذكر `>=8.0.0`.
11. **`@app.on_event("startup")`** نمط قديم في FastAPI؛ يفضّل `lifespan` مستقبلًا (لا يمنع التشغيل حاليًا).

### أولوية منخفضة

12. **Link Import يقيد نفسه بأول Sheet** ولا يمر على باقي الأوراق.
13. **Hard-code لمضيف `nooncdn.com`** داخل `_next_data_product` (ميزة Link Import فقط).
14. **HTML scraping بـ Regex** في Link Import، هشّ مقابل تغيّر صفحات المواقع، لكنه ليس مسار الأسعار الرسمي.
15. **`types.json` يحتوي `UNVERIFIED_BRAND`** بينما التصميم يمنع إصدارها عند غياب المفاتيح؛ الكود الحالي يحترم ذلك (اختبار موجود)، لكن النوع باقٍ في التصنيف.
16. **`index.html` يحتوي نصوصًا احتياطية inline** بجانب `data-i18n`؛ ليست مشكلة لكنها ازدواجية صيانة.
17. **`data/` و`app/__pycache__`** غير موجودين حاليًا، لكن `.gitignore` يغطي `data/uploads`, `data/db`, `data/exports` فقط ولا يغطي `data/link_jobs`.

### نقاط قوة مؤكدة

- لا توجد مفاتيح API مكتوبة في الكود أو ملفات التوثيق (`grep` لم يجد أنماط مفاتيح).
- لا توجد مسارات OS-specific في منطق التطبيق (يستخدم `pathlib`).
- كل الـ findings تمر على schema وتنظيف.
- الملف الأصلي لا يُعدّل (اختبار + selftest).
- تقنيات الفشل معزولة عن findings.
- الواجهة تعمل بدون build ولا Node.
- RTL/LTR وDark/Light وAmiri مطبقة.
- الـ taxonomy مصدر واحد (`types.json`) والاختبارات تمنع قراءة Golden من الـ detectors.

---

## 15) التوثيق: ماذا يوجد وأين

| الملف | الحالة |
| --- | --- |
| `CLAUDE.md` | محدّث نسبيًا: الهدف، non-negotiables، roadmap، حالة مختصرة. |
| `PROJECT_BRIEF.md` | ملخص جيد للمواصفات والطبقات والمزوّدين. |
| `PROMPT.md` | خطة A→H الأصلية + معايير القبول. |
| `PROGRESS.md` | Done / Verified / Known limits / Next. |
| `DECISIONS.md` | سجل القرارات الحالي (append-only). |
| `DESIGN.md` | Design system. |
| `GAP_REPORT.md` | تقرير الفجوات قبل الإصلاح (تاريخي). |
| `TEST_RUN.md` | جولة اختبارات 2026-12-06 (تاريخية). |
| `RUN_REPORT.md` | أحدث تقرير تشغيل وملفات وتحقّق. |
| `docs/DECISIONS.md` | **قديم/مكرر** — لا يطابق `DECISIONS.md`. |
| `README.md` | **غير موجود** — لا يوجد دليل تشغيل سريع مستقل. |

**فجوة توثيقية:** ميزة **Link Import** غير مذكورة في `PROJECT_BRIEF.md` ولا `CLAUDE.md` ولا `PROGRESS.md` ولا `RUN_REPORT.md` (فقط في الواجهة والكود). هذا التقرير يوثّقها لأول مرة.

---

## 16) أوامر سريعة

```bash
# تشغيل واحد (ينشئ .venv ويثبّت الاعتماديات)
python run.py

# Windows
start.bat

# Linux/macOS
./start.sh

# macOS double-click
./start.command

# اختبارات
python -m pytest -q

# فحص قبول شامل (يحتاج Scabali + Cosmo)
python -m app.selftest

# فحص Syntax
python -m py_compile app/*.py

# فحص JS
node --check app/static/app.js
```

---

## 17) فهرس الملفات الكامل

### الجذر

```text
.env.example              نموذج المفاتيح (فارغ)
.gitignore                يستثني .venv, .env, data/db, data/uploads, data/exports
AGENTS.md                 مؤشر تعليمات
CLAUDE.md                 بريف المنتج
DECISIONS.md              سجل القرارات
DESIGN.md                 Design system
GAP_REPORT.md             تقرير الفجوات
Muraqib.desktop           اختصار Linux (مسار قديم)
PROGRESS.md               التقدم
PROJECT_BRIEF.md          ملخص المنتج
PROMPT.md                 خطة A→H
RUN_REPORT.md             تقرير التشغيل
TEST_RUN.md               اختبارات سابقة
_tmp_api.py               سكربت تجربة مؤقت
opencode.json             getdesign MCP
requirements.txt          الاعتماديات
run.py                    المشغّل
start.bat                 غلاف Windows
start.command             غلاف macOS
start.sh                  غلاف Linux
شغل-مراقب-Muraqib.sh       غلاف bash إضافي
```

### `app/`

```text
__init__.py               فارغ
checks_images.py          فحص الصور المحلي
db.py                     SQLite
detectors.py              قواعد الاكتشاف
evaluate.py               Golden/Evaluate
findings.py               Taxonomy/Statuses
ingest.py                 Excel/Mapping/Images
link_import.py            Link Import
main.py                   FastAPI + Routes
providers.py              AI/Search Providers
selftest.py               Acceptance selftest
service.py                Pipeline + Exports
types.json                أنواع الـ findings
utils.py                  Helpers
static/app.js             SPA Logic
static/i18n.js            AR/EN Strings
static/index.html         SPA Shell
static/styles.css         Design + Themes
```

### `tests/`

```text
conftest.py               Fixtures (tmp DB, Scabali)
test_feedback.py          Feedback loop
test_golden.py            Detectors لا تقرأ Golden
test_images.py            Images/Orphans/Duplicates
test_mapping.py           Mapping/Formulas/Cosmo
test_pipeline.py          End-to-end
test_statuses.py          Statuses/Taxonomy
fixtures/Scabali_Store.xlsx
fixtures/scabali_images/  23 صورة
golden/golden_scabali.csv 24 سطرًا
```

### `data/`

```text
data/link_jobs/1..26/     مخرجات Link Import
data/link_jobs/_test_mixed.xlsx
```

> لا يوجد `data/db` ولا `data/uploads` ولا `data/exports` حاليًا؛ تُنشأ عند التشغيل.

---

## 18) خلاصة معايير القبول (من التقارير السابقة)

| # | المعيار | الحالة الموثقة |
| --- | --- | --- |
| 1 | Scabali: 28 منتجًا، 23 صورة، 5 بدون، 0 orphans، `_1` تعمل | PASS |
| 2 | Name AR مملوء، لا NAME_MISSING خاطئ، لا نصوص أخطاء خام | PASS |
| 3 | غياب المفاتيح/Timeout → Not checked وليس Fix | PASS |
| 4 | الملف الأصلي غير متغير، UI = Excel = CSV | PASS |
| 5 | Recall ≥ 80% مقابل Golden وكل finding له evidence + confidence | PASS (recall 1.0) |
| 6 | Cosmo1155.xlsx بدون تعديل كود | PASS (655 منتجًا) |
| 7 | عربي/إنجليزي + Dark/Light + Amiri | PASS |
| 8 | لا مفتاح يظهر في Log/ملف/Commit/صفحة | PASS |

**لكن:** هذه الحالات مأخوذة من `RUN_REPORT.md` و`PROGRESS.md`، ولم تُعَد في هذا الفحص بسبب غياب `.venv` والاعتماديات و`Cosmo1155.xlsx`.

---

## 19) التوصيات التالية (مرتبة)

1. إضافة `data/link_jobs/` إلى `.gitignore` وإزالة الملفات المتتبعة من الفهرس (`git rm -r --cached data/link_jobs`) بعد أخذ نسخة احتياطية.
2. حذف `_tmp_api.py` أو نقله إلى `scripts/` مع تمرير المسار كوسيط بدل Hard-code.
3. إصلاح `Muraqib.desktop` لاستخدام مسار نسبي أو تعليمات توليد ديناميكية.
4. جعل `selftest` يتخطى Cosmo برسالة واضحة بدل `return 1` إذا لم يوجد الملف، أو إضافة Fixture صغير للـ Cosmo.
5. توحيد اسم مفتاح SerpAPI بين `selftest.py` و`providers.py` (`SERPAPI_API_KEY`).
6. إزالة `ddgs` من `requirements.txt` نهائيًا أو استخدامه فعليًا.
7. حذف/تحديث `docs/DECISIONS.md` المكرر.
8. إضافة `README.md` قصير: المتطلبات، التشغيل، المفاتيح، الاختبارات، وحدود النظام.
9. توثيق Link Import في `PROJECT_BRIEF.md` و`PROGRESS.md`.
10. التفكير في تقييد Link Import على نطاقات مسموحة أو تعطيل الطلبات الشبكية افتراضيًا إن كان التطبيق سيُستخدم على شبكة مشتركة.

---

*نهاية التقرير — تم إنشاؤه آليًا بعد فحص الكود والتوثيق والاختبارات وبيانات المستودع.*
