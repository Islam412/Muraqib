const i18n = {
  ar: {
    appName: "مُراقِب", appSub: "مراجعة جودة المنتجات بالذكاء الاصطناعي",
    dark: "الوضع الداكن", light: "الوضع الفاتح",
    eyebrow: "جاهز للفحص",
    heroTitle: "ارفع ملف الإكسيل والصور، ودَع مُراقِب يكتشف الأخطاء.",
    heroBody: "يفحص الاسم والوصف بالعربي والإنجليزي، جودة الصورة وصحتها، والسعر مقابل السوق المصري. اسحب الملفات وأفلتها هنا.",
    excelLabel: "ملف الإكسيل", excelHint: ".xlsx — اسحب وأفلت أو اضغط للاختيار",
    imagesLabel: "صور المنتجات", imagesHint: "اسم الملف = SKU — اسحب وأفلت أو اختر ملفات/مجلد",
    pickFolder: "اختيار مجلد صور",
    uploadBtn: "رفع الملفات", startBtn: "ابدأ الفحص", exportBtn: "تصدير Excel",
    statusIdle: "الخادم يعمل — جاهز",
    statusUploading: "جارٍ رفع الملفات...", statusAnalyzing: "جارٍ الفحص (صور + نص + سعر)...",
    statusDone: "اكتمل الفحص.", statusError: "حدث خطأ: ",
    statProducts: "المنتجات", statImages: "الصور المرتبطة", statIssues: "المشكلات",
    resultsTitle: "النتائج", resultsHint: "راجع المشكلات والاقتراحات لكل منتج.",
    allSev: "كل الخطورة", sevHigh: "عالية", sevMed: "متوسطة", sevLow: "منخفضة",
    allTypes: "كل الأنواع",
    thSku: "SKU", thName: "الاسم", thPrice: "السعر", thSeverity: "الخطورة", thType: "النوع", thComment: "التعليق (يشمل فحص الصورة/المطابقة)", thFix: "الحل المقترح",
    empty: "لا توجد بيانات بعد.",
    noExcel: "اختر ملف إكسيل أولاً.",
    batch: "دفعة",
    products: "منتج",
    images: "صورة",
    issues: "مشكلة",
    selected: "تم اختيار",
    dropHere: "أفلت الملفات هنا"
  },
  en: {
    appName: "Muraqib", appSub: "AI-powered product quality review",
    dark: "Dark mode", light: "Light mode",
    eyebrow: "Ready to review",
    heroTitle: "Upload your Excel and images. Let Muraqib find the issues.",
    heroBody: "Checks Arabic/English names and descriptions, image quality and correctness, and price vs. the Egyptian market. Drag & drop files here.",
    excelLabel: "Excel file", excelHint: ".xlsx — drag & drop or click to choose",
    imagesLabel: "Product images", imagesHint: "filename = SKU — drag & drop or choose files/folder",
    pickFolder: "Choose image folder",
    uploadBtn: "Upload files", startBtn: "Start review", exportBtn: "Export Excel",
    statusIdle: "Server running — ready",
    statusUploading: "Uploading files...", statusAnalyzing: "Analyzing (images + text + price)...",
    statusDone: "Review complete.", statusError: "Error: ",
    statProducts: "Products", statImages: "Linked images", statIssues: "Issues",
    resultsTitle: "Results", resultsHint: "Review issues and suggested fixes for each product.",
    allSev: "All severities", sevHigh: "High", sevMed: "Medium", sevLow: "Low",
    allTypes: "All types",
    thSku: "SKU", thName: "Name", thPrice: "Price", thSeverity: "Severity", thType: "Type", thComment: "Comment (incl. image/match check)", thFix: "Suggested fix",
    empty: "No data yet.",
    noExcel: "Choose an Excel file first.",
    batch: "Batch",
    products: "products",
    images: "images",
    issues: "issues",
    selected: "Selected",
    dropHere: "Drop files here"
  }
};

const state = {
  lang: localStorage.getItem("muraqib.lang") || "ar",
  theme: localStorage.getItem("muraqib.theme") || "light",
  excelFile: null,
  imageFiles: [],
  batchId: null,
  batchData: null
};

const $ = (id) => document.getElementById(id);

function t(key) { return (i18n[state.lang] && i18n[state.lang][key]) || key; }

function apply() {
  document.documentElement.lang = state.lang;
  document.documentElement.dir = state.lang === "ar" ? "rtl" : "ltr";
  document.documentElement.dataset.theme = state.theme;
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.dataset.i18n;
    if (key === "dark") el.textContent = state.theme === "dark" ? t("light") : t("dark");
    else el.textContent = t(key);
  });
  $("langBtn").textContent = state.lang === "ar" ? "EN" : "AR";
  // update dynamic option labels
  const sev = $("severityFilter");
  sev.options[0].text = t("allSev"); sev.options[1].text = t("sevHigh"); sev.options[2].text = t("sevMed"); sev.options[3].text = t("sevLow");
  const tf = $("typeFilter");
  if (tf.options.length) tf.options[0].text = t("allTypes");
  localStorage.setItem("muraqib.lang", state.lang);
  localStorage.setItem("muraqib.theme", state.theme);
  if (state.batchData) renderResults();
  updateFileLabels();
}

function setStatus(msg, busy = false) {
  $("status").textContent = msg;
  $("progressWrap").classList.toggle("active", busy);
  $("progressBar").style.width = busy ? "65%" : "0%";
}

function updateFileLabels() {
  $("excelName").textContent = state.excelFile ? state.excelFile.name : t("excelHint");
  $("imagesName").textContent = state.imageFiles.length ? `${t("selected")} ${state.imageFiles.length} ${t("images")}` : t("imagesHint");
}

function isExcel(file) {
  return /\.xlsx?$/i.test(file.name);
}
function isImage(file) {
  return /\.(jpg|jpeg|png|webp|gif|bmp)$/i.test(file.name) || (file.type || "").startsWith("image/");
}

function addFiles(fileList) {
  const files = Array.from(fileList || []);
  for (const f of files) {
    if (isExcel(f)) state.excelFile = f;
    else if (isImage(f)) state.imageFiles.push(f);
  }
  // dedupe images by name+size
  const seen = new Set();
  state.imageFiles = state.imageFiles.filter(f => {
    const k = f.name + "|" + f.size;
    if (seen.has(k)) return false; seen.add(k); return true;
  });
  updateFileLabels();
}

async function traverseDropItems(dataTransfer) {
  const items = dataTransfer?.items;
  if (!items || !items.length) { addFiles(dataTransfer?.files); return; }
  const files = [];
  const walkers = [];
  for (const item of Array.from(items)) {
    const entry = item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
    if (entry) walkers.push(walkEntry(entry, files));
    else if (item.kind === 'file') { const f = item.getAsFile(); if (f) files.push(f); }
  }
  await Promise.all(walkers);
  if (files.length) addFiles(files);
  else addFiles(dataTransfer.files);
}

function walkEntry(entry, out) {
  return new Promise((resolve) => {
    if (!entry) return resolve();
    if (entry.isFile) {
      entry.file((f) => { out.push(f); resolve(); }, () => resolve());
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      const readBatch = () => {
        reader.readEntries(async (entries) => {
          if (!entries || !entries.length) return resolve();
          await Promise.all(entries.map((en) => walkEntry(en, out)));
          readBatch(); // directories can return batches
        }, () => resolve());
      };
      readBatch();
    } else {
      resolve();
    }
  });
}

function setupDropZone(box) {
  box.addEventListener("dragover", (e) => { e.preventDefault(); box.classList.add("drag"); });
  box.addEventListener("dragleave", () => box.classList.remove("drag"));
  box.addEventListener("drop", async (e) => {
    e.preventDefault(); box.classList.remove("drag");
    if (e.dataTransfer) await traverseDropItems(e.dataTransfer);
  });
}

// global drop on hero
function setupGlobalDrop() {
  const hero = document.querySelector(".hero");
  hero.addEventListener("dragover", (e) => { e.preventDefault(); });
  hero.addEventListener("drop", async (e) => {
    if (e.target.closest(".upload-box")) return;
    e.preventDefault();
    if (e.dataTransfer) await traverseDropItems(e.dataTransfer);
  });
}

async function uploadBatch() {
  if (!state.excelFile) { setStatus(t("noExcel")); return; }
  setStatus(t("statusUploading"), true);
  $("uploadBtn").disabled = true;
  try {
    const fd = new FormData();
    fd.append("excel", state.excelFile);
    for (const img of state.imageFiles) fd.append("images", img, img.name);
    const res = await fetch("/api/batches", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || JSON.stringify(data));
    state.batchId = data.batch_id;
    $("analyzeBtn").disabled = false;
    $("exportBtn").disabled = false;
    $("batchInfo").textContent = `${t("batch")} #${state.batchId} — ${state.imageFiles.length} ${t("images")}`;
    setStatus(`${t("statusIdle")} (#${state.batchId})`);
    await loadBatch();
  } catch (e) {
    setStatus(t("statusError") + e.message);
  } finally {
    $("uploadBtn").disabled = false;
    $("progressWrap").classList.remove("active");
  }
}

async function runAnalyze() {
  if (!state.batchId) return;
  setStatus(t("statusAnalyzing"), true);
  $("analyzeBtn").disabled = true;
  $("progressBar").style.width = "10%";
  try {
    const res = await fetch(`/api/batches/${state.batchId}/analyze?use_ai=true&do_price=true`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || JSON.stringify(data));
    await pollJob(data.job_id);
    setStatus(t("statusDone"));
    await loadBatch();
  } catch (e) {
    setStatus(t("statusError") + e.message);
  } finally {
    $("analyzeBtn").disabled = false;
    $("progressWrap").classList.remove("active");
  }
}

async function pollJob(jobId) {
  for (;;) {
    const r = await fetch(`/api/jobs/${jobId}`);
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || "job error");
    $("progressBar").style.width = Math.max(10, j.progress || 10) + "%";
    setStatus(`${t("statusAnalyzing")} (${j.progress || 0}%)`, true);
    if (j.status === "done") return j;
    if (j.status === "error") throw new Error(j.message || "analysis failed");
    await new Promise(res => setTimeout(res, 1200));
  }
}

async function loadBatch() {
  if (!state.batchId) return;
  const res = await fetch(`/api/batches/${state.batchId}`);
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "load failed");
  state.batchData = data;
  renderStats();
  populateTypeFilter();
  renderResults();
}

function renderStats() {
  const d = state.batchData;
  if (!d) return;
  const products = d.products || [];
  const issues = d.issues || [];
  const linked = products.filter(p => p.image_path || p.image_file).length;
  $("statProducts").textContent = products.length;
  $("statImages").textContent = linked;
  $("statIssues").textContent = issues.filter(i => i.status !== "resolved").length;
}

function populateTypeFilter() {
  const d = state.batchData; if (!d) return;
  const types = Array.from(new Set((d.issues || []).map(i => i.issue_type))).sort();
  const sel = $("typeFilter");
  const current = sel.value || "all";
  sel.innerHTML = `<option value="all">${t("allTypes")}</option>` + types.map(tp => `<option value="${esc(tp)}">${esc(tp)}</option>`).join("");
  sel.value = types.includes(current) ? current : "all";
}

function esc(s) {
  return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}

function severityBadge(sev) {
  const cls = sev === "high" ? "sev-high" : sev === "medium" ? "sev-medium" : "sev-low";
  const label = sev === "high" ? t("sevHigh") : sev === "medium" ? t("sevMed") : t("sevLow");
  return `<span class="badge ${cls}">${esc(label)}</span>`;
}

function renderResults() {
  const d = state.batchData;
  const body = $("resultsBody");
  if (!d) { body.innerHTML = `<tr><td colspan="7" class="empty">${esc(t("empty"))}</td></tr>`; return; }
  const sevFilter = $("severityFilter").value;
  const typeFilter = $("typeFilter").value;
  const productById = new Map((d.products || []).map(p => [p.id, p]));
  let issues = (d.issues || []).filter(i => i.status !== "resolved");
  if (sevFilter !== "all") issues = issues.filter(i => i.severity === sevFilter);
  if (typeFilter !== "all") issues = issues.filter(i => i.issue_type === typeFilter);

  if (!issues.length) {
    body.innerHTML = `<tr><td colspan="7" class="empty">${esc(t("empty"))}</td></tr>`;
    return;
  }
  body.innerHTML = issues.map(i => {
    const p = productById.get(i.product_id) || {};
    const name = state.lang === "ar" ? (p.name_ar || p.name_en || "") : (p.name_en || p.name_ar || "");
    const price = p.price != null ? Number(p.price).toLocaleString(state.lang === "ar" ? "ar-EG" : "en-US") : "—";
    return `<tr>
      <td class="mono">${esc(i.sku || p.sku || "—")}</td>
      <td>${esc(name || "—")}</td>
      <td>${esc(price)}</td>
      <td>${severityBadge(i.severity)}</td>
      <td class="mono">${esc(i.issue_type)}</td>
      <td>${esc(i.comment || "")}</td>
      <td>${esc(i.suggested_fix || "")}</td>
    </tr>`;
  }).join("");
}

function wire() {
  $("langBtn").addEventListener("click", () => { state.lang = state.lang === "ar" ? "en" : "ar"; apply(); });
  $("themeBtn").addEventListener("click", () => { state.theme = state.theme === "dark" ? "light" : "dark"; apply(); });

  $("excelInput").addEventListener("change", (e) => addFiles(e.target.files));
  $("imagesInput").addEventListener("change", (e) => addFiles(e.target.files));
  $("folderInput").addEventListener("change", (e) => addFiles(e.target.files));
  $("pickFolderBtn").addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); $("folderInput").click(); });
  $("imagesDrop").addEventListener("click", (e) => { if (e.target.id === 'pickFolderBtn') { e.preventDefault(); } });

  const boxes = document.querySelectorAll(".upload-box");
  setupDropZone(boxes[0]);
  setupDropZone(boxes[1]);
  setupGlobalDrop();

  // also allow dropping anywhere on page
  document.addEventListener("dragover", (e) => { if (e.dataTransfer?.types?.includes("Files")) e.preventDefault(); });
  document.addEventListener("drop", async (e) => {
    if (e.target.closest(".upload-box") || e.target.closest(".hero")) return;
    if (e.dataTransfer?.files?.length || e.dataTransfer?.items?.length) { e.preventDefault(); await traverseDropItems(e.dataTransfer); }
  });

  $("uploadBtn").addEventListener("click", uploadBatch);
  $("analyzeBtn").addEventListener("click", runAnalyze);
  $("exportBtn").addEventListener("click", () => {
    if (!state.batchId) return;
    window.location.href = `/api/batches/${state.batchId}/export`;
  });
  $("severityFilter").addEventListener("change", renderResults);
  $("typeFilter").addEventListener("change", renderResults);
}

wire();
apply();

fetch("/api/health").then(r=>r.json()).catch(() => { $("status").textContent = state.lang === "ar" ? "تعذر الاتصال بالخادم" : "Cannot reach server"; });
