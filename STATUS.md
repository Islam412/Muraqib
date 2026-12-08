# حالة المشروع — Muraqib / LYVO Catalog QA Studio

> **اقرأني أولًا:** هذا الملف هو سجل الحالة الحيّ للمشروع.
> أي وكيل (opencode) يفتح المشروع **يجب أن يقرأ هذا الملف قبل أي شغل**.
> **قاعدة إلزامية:** كل خطوة أو تغيير يتم عمله — يُسجَّل هنا فورًا في قسم
> «سجل التغييرات» بالتاريخ والملفات المتأثرة، ويُحدَّث قسم «اللي فاضل».
> لا تبدأ خطوة جديدة قبل تحديث الحالة بعد الخطوة السابقة.

آخر تحديث: 2026-12-08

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
- `pytest -q` → **39 passed** (آخر تشغيل 2026-12-08، بعد إضافة `deep-translator` + الصور).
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
