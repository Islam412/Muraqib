const I18N = window.I18N;
let TYPES = ["OTHER"];
const MAPPING_FIELDS = ["sku","name_en","name_ar","desc_en","desc_ar","price","sale_price","has_sale"];

const state = {
  lang: localStorage.getItem("muraqib.lang") || "ar",
  theme: localStorage.getItem("muraqib.theme") || "light",
  page: "link-import",
  excelFile: null,
  imageFiles: [],
  batchId: null,
  batchData: null,
  mappingData: null,
  jobSource: null,
  job: null,
  linkJobId: null,
  linkJobPoll: null,
  linkRunning: false,
  linkRetryInFlight: false,
  webJobId: null,
  webJobPoll: null,
  webRunning: false,
  webRetryInFlight: false,
  webDiscovering: false,
  webPreview: null,
  webPreviewSelected: new Set(),
  webRowsOffset: 0,
  webRowsLimit: 20,
  webRowsTotal: 0,
  ttSourceFile: null,
  ttTemplateFile: null,
  ttInspect: null,
  ttMapping: {},
  ttPreview: null,
  ttPreviewSig: null,
  ttPresets: [],
  ttBusy: false,
  ttReqSeq: 0,
  activeJobKind: "link",
  user: null,
  authReady: false
};

const $ = (id) => document.getElementById(id);

function t(key) {
  const pack = I18N[state.lang] || I18N.ar;
  return pack[key] || I18N.ar[key] || key;
}

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function toast(message, kind) {
  let el = $("toast");
  if (!el) {
    el = document.createElement("div");
    el.id = "toast";
    el.className = "toast";
    el.setAttribute("role", "status");
    el.setAttribute("aria-live", "polite");
    document.body.appendChild(el);
  }
  el.textContent = message;
  el.dataset.kind = kind || "info";
  el.classList.add("show");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => el.classList.remove("show"), 4200);
}

const _nativeFetch = window.fetch.bind(window);
window.fetch = async (...args) => {
  const res = await _nativeFetch(...args);
  try {
    const url = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
    if (res.status === 401 && url.includes("/api/") && !url.includes("/api/auth/")) {
      state.user = null;
      showLogin(t("authRequired"));
    }
  } catch {}
  return res;
};

function showLogin(message) {
  state.user = null;
  state.authReady = true;
  document.body.classList.add("auth-mode");
  const lv = $("loginView");
  const main = $("main");
  const topbar = document.querySelector(".main-topbar");
  const sidebar = $("sidebar");
  if (lv) lv.classList.remove("hidden");
  if (main) main.classList.add("hidden");
  if (topbar) topbar.classList.add("hidden");
  if (sidebar) sidebar.classList.add("hidden");
  const lo = $("logoutBtn"); if (lo) lo.classList.add("hidden");
  const su = $("sidebarUser"); if (su) su.textContent = "";
  const err = $("loginError");
  if (err) { err.textContent = message || ""; err.classList.toggle("hidden", !message); }
  syncSidebarStatus(t("authRequired"));
}

function showApp() {
  state.authReady = true;
  document.body.classList.remove("auth-mode");
  const lv = $("loginView");
  const main = $("main");
  const topbar = document.querySelector(".main-topbar");
  const sidebar = $("sidebar");
  if (lv) lv.classList.add("hidden");
  if (main) main.classList.remove("hidden");
  if (topbar) topbar.classList.remove("hidden");
  if (sidebar) sidebar.classList.remove("hidden");
  const lo = $("logoutBtn"); if (lo) lo.classList.toggle("hidden", !state.user);
  const su = $("sidebarUser"); if (su) su.textContent = state.user ? `${t("signedInAs")} ${state.user.username || state.user.email}${state.user.is_super?" (superuser)":(state.user.is_admin?" (admin)":"")}` : "";
  applyRoleUi();
}

async function refreshAuth() {
  try {
    const res = await _nativeFetch("/api/auth/me", { credentials: "same-origin" });
    const data = await res.json().catch(() => ({}));
    if (data && data.authenticated && data.user) {
      state.user = data.user;
      showApp();
      return true;
    }
  } catch {}
  showLogin();
  return false;
}

async function loginSubmit(e) {
  e.preventDefault();
  const identifier = ($("loginIdentity")?.value || "").trim();
  const password = $("loginPassword")?.value || "";
  const btn = $("loginBtn");
  const err = $("loginError");
  if (err) { err.textContent = ""; err.classList.add("hidden"); }
  if (btn) btn.disabled = true;
  try {
    const res = await _nativeFetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({ identifier, password })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("loginError"));
    state.user = data.user || null;
    showApp();
    await bootAfterAuth();
  } catch (e2) {
    if (err) { err.textContent = t("loginError"); err.classList.remove("hidden"); }
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function logout() {
  try { await _nativeFetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }); } catch {}
  state.user = null;
  showLogin();
}

function applyRoleUi() {
  const admin = !!(state.user && (state.user.is_admin || state.user.is_super));
  const card = $("adminUsersCard");
  if (card) card.classList.toggle("hidden", !admin);
}

async function loadUsers() {
  const body = $("usersBody");
  if (!body) return;
  try {
    const res = await _nativeFetch('/api/admin/users', {credentials:'same-origin'});
    const data = await res.json().catch(()=>({}));
    if (!res.ok) throw new Error(data.detail || t('statusError'));
    const users = data.users || [];
    body.innerHTML = users.length ? users.map(u => `<tr>
      <td class="mono">${esc(u.username||'')}</td>
      <td>${esc(u.name||'')}</td>
      <td class="mono">${esc(u.email||'')}</td>
      <td class="mono">${esc(u.phone||'')}</td>
      <td>${esc(u.role||'')}${u.is_super?' ⭐':''}</td>
      <td class="small">${esc((u.permissions||[]).join(', '))}</td>
      <td>${u.is_active ? esc(t('ok')) : esc(t('status'))+': off'}</td>
    </tr>`).join('') : `<tr><td colspan="7" class="muted">${esc(t('noData'))}</td></tr>`;
  } catch (e) {
    body.innerHTML = `<tr><td colspan="7" class="muted">${esc(t('statusError'))}</td></tr>`;
  }
}

async function submitCreateUser(e) {
  e.preventDefault();
  const msg = $("createUserMsg"); if (msg) msg.textContent = '';
  const payload = {
    username: $("newUserUsername").value.trim().toLowerCase(),
    name: $("newUserName").value.trim(),
    email: $("newUserEmail").value.trim(),
    phone: $("newUserPhone").value.trim(),
    password: $("newUserPassword").value,
    role: $("newUserRole").value,
    permissions: $("newUserPerms").value.split(',').map(s=>s.trim()).filter(Boolean),
    login_url: window.location.origin + window.location.pathname
  };
  try {
    const res = await _nativeFetch('/api/admin/users', {method:'POST', headers:{'Content-Type':'application/json'}, credentials:'same-origin', body: JSON.stringify(payload)});
    const data = await res.json().catch(()=>({}));
    if (!res.ok) throw new Error(data.detail || t('statusError'));
    const n = data.notify || {};
    const em = n.email && n.email.sent ? `${t('notifyEmail')}: ${t('sent')}` : `${t('notifyEmail')}: ${t('notSent')}${n.email&&n.email.error?` (${n.email.error})`:''}`;
    const wa = n.whatsapp && n.whatsapp.sent ? `${t('notifyWhatsapp')}: ${t('sent')}` : `${t('notifyWhatsapp')}: ${t('notSent')}${n.whatsapp&&n.whatsapp.error?` (${n.whatsapp.error})`:''}`;
    if (msg) msg.textContent = `${t('userCreated')} ${em} | ${wa}`;
    $("createUserForm").reset();
    await loadUsers();
  } catch (err) {
    if (msg) msg.textContent = err.message || t('statusError');
  }
}

async function submitChangePassword(e) {
  e.preventDefault();
  const msg = $("pwMsg"); if (msg) msg.textContent='';
  const oldPw = $("curPw").value;
  const n1 = $("newPw").value;
  const n2 = $("newPw2").value;
  if (n1 !== n2) { if (msg) msg.textContent = t('passwordMismatch'); return; }
  try {
    const res = await _nativeFetch('/api/auth/change-password', {method:'POST', headers:{'Content-Type':'application/json'}, credentials:'same-origin', body: JSON.stringify({old_password: oldPw, new_password: n1})});
    const data = await res.json().catch(()=>({}));
    if (!res.ok) throw new Error(data.detail || t('statusError'));
    if (msg) msg.textContent = t('passwordChanged');
    $("changePwForm").reset();
  } catch (err) {
    if (msg) msg.textContent = err.message || t('statusError');
  }
}

function applyI18n() {
  const isAr = state.lang === "ar";
  document.documentElement.lang = state.lang;
  document.documentElement.dir = isAr ? "rtl" : "ltr";
  document.documentElement.dataset.theme = state.theme;
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.dataset.i18n;
    el.textContent = key === "dark" ? t(state.theme === "dark" ? "light" : "dark") : t(key);
  });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
    el.placeholder = t(el.dataset.i18nPlaceholder);
  });
  $("langBtn").textContent = isAr ? "EN" : "AR";
  const sev = $("severityFilter");
  if (sev) {
    sev.options[0].text = t("allSeverities");
    sev.options[1].text = t("sevHigh");
    sev.options[2].text = t("sevMed");
    sev.options[3].text = t("sevLow");
  }
  const sf = $("statusFilter");
  if (sf) {
    sf.options[0].text = t("allStatuses");
    sf.options[1].value = "OK"; sf.options[1].text = t("ok");
    sf.options[2].value = "Fix"; sf.options[2].text = t("fix");
    sf.options[3].value = "Needs review"; sf.options[3].text = t("needsReview");
    sf.options[4].value = "Not checked"; sf.options[4].text = t("notChecked");
  }
  const typeSel = $("typeFilter");
  if (typeSel) typeSel.options[0].text = t("allTypes");
  localStorage.setItem("muraqib.lang", state.lang);
  localStorage.setItem("muraqib.theme", state.theme);
  updateFileLabels();
  if (state.batchData) { renderStats(); renderResults(); renderReview(); }
  if (state.mappingData) renderMapping(state.mappingData);
  if (state.ttInspect) { renderTTPresetOptions(); renderTTMapping(); renderTTInspectMeta(); }
  if (state.ttPreview) renderTTPreview();
  updateTopbar();
  const st = $("status");
  if (st) syncSidebarStatus(st.textContent || t("statusIdle"));
}

function setStatus(message, busy) {
  const el = $("status");
  if (el) el.textContent = message;
  $("progressWrap").classList.toggle("active", !!busy);
  if (!busy) $("progressBar").style.width = "0%";
}

function setProgress(pct, message) {
  const width = Math.max(4, Math.min(100, pct || 0)) + "%";
  $("progressBar").style.width = width;
  const bar = $("jobBar");
  if (bar) bar.style.width = width;
  if (message) setStatus(message, true);
}

function jobStatusLabel(status) {
  if (status === "queued") return t("jobQueued");
  if (status === "running") return t("jobRunning");
  if (status === "done") return t("jobDone");
  if (status === "error") return t("jobFailed");
  return t("noJob");
}

function renderProgress() {
  const job = state.job;
  const statusEl = $("jobStatus");
  if (!statusEl) return;
  if (!job) {
    statusEl.textContent = t("noJob");
    $("jobPercent").textContent = "0%";
    $("jobFindings").textContent = "â€”";
    $("jobMessage").textContent = "â€”";
    $("jobTypes").textContent = "";
    $("jobResultsBtn").disabled = true;
    return;
  }
  const pct = Math.max(0, Math.min(100, job.progress || 0));
  statusEl.textContent = jobStatusLabel(job.status);
  $("jobPercent").textContent = pct + "%";
  $("jobMessage").textContent = job.message || "â€”";
  const result = job.result || {};
  $("jobFindings").textContent = result.findings_count != null ? result.findings_count : "â€”";
  const types = result.by_type || {};
  $("jobTypes").textContent = Object.keys(types).length
    ? Object.entries(types).map(([k, v]) => `${k}: ${v}`).join(" Â· ")
    : "";
  $("jobResultsBtn").disabled = !(state.batchId && job.status === "done");
}

function applyJob(job) {
  state.job = job || null;
  if (job) setProgress(job.progress || 0, `${t("statusAnalyzing")} (${job.progress || 0}%)`);
  renderProgress();
}

function updateFileLabels() {
  $("excelName").textContent = state.excelFile ? state.excelFile.name : t("excelHint");
  const images = state.imageFiles.filter((f) => !/\.zip$/i.test(f.name)).length;
  const zips = state.imageFiles.filter((f) => /\.zip$/i.test(f.name)).length;
  const parts = [];
  if (images) parts.push(`${images} ${t("images")}`);
  if (zips) parts.push(`${zips} ${t("zipHint")}`);
  $("imagesName").textContent = parts.length ? `${t("selected")} ${parts.join(" + ")}` : t("imagesHint");
}

const isExcel = (f) => /\.xlsx?$/i.test(f.name);
const isImage = (f) => /\.(jpg|jpeg|png|webp|gif|bmp)$/i.test(f.name) || (f.type || "").startsWith("image/");
const isZip = (f) => /\.zip$/i.test(f.name);

function addFiles(fileList) {
  for (const f of Array.from(fileList || [])) {
    if (isExcel(f)) state.excelFile = f;
    else if (isZip(f) || isImage(f)) state.imageFiles.push(f);
  }
  const seen = new Set();
  state.imageFiles = state.imageFiles.filter((f) => {
    const key = f.name + "|" + f.size;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  updateFileLabels();
}

async function walkEntry(entry, out) {
  if (!entry) return;
  if (entry.isFile) {
    await new Promise((resolve) => entry.file((f) => { out.push(f); resolve(); }, resolve));
  } else if (entry.isDirectory) {
    const reader = entry.createReader();
    for (;;) {
      const batch = await new Promise((resolve) => reader.readEntries(resolve, () => resolve([])));
      if (!batch.length) break;
      await Promise.all(batch.map((en) => walkEntry(en, out)));
    }
  }
}

async function traverseDrop(dataTransfer) {
  const items = dataTransfer && dataTransfer.items;
  if (!items || !items.length) { addFiles(dataTransfer && dataTransfer.files); return; }
  const files = [];
  const walkers = [];
  for (const item of Array.from(items)) {
    const entry = item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
    if (entry) walkers.push(walkEntry(entry, files));
    else if (item.kind === "file") { const f = item.getAsFile(); if (f) files.push(f); }
  }
  await Promise.all(walkers);
  addFiles(files.length ? files : (dataTransfer && dataTransfer.files));
}

function setupDropZone(box) {
  if (!box) return;
  box.addEventListener("dragover", (e) => { e.preventDefault(); box.classList.add("drag"); });
  box.addEventListener("dragleave", () => box.classList.remove("drag"));
  box.addEventListener("drop", async (e) => {
    e.preventDefault();
    box.classList.remove("drag");
    if (e.dataTransfer) await traverseDrop(e.dataTransfer);
  });
}

async function uploadBatch() {
  if (!state.excelFile) { setStatus(t("noExcel")); toast(t("noExcel"), "error"); return; }
  setStatus(t("statusUploading"), true);
  $("uploadBtn").disabled = true;
  try {
    const fd = new FormData();
    fd.append("excel", state.excelFile, state.excelFile.name);
    for (const img of state.imageFiles) fd.append("images", img, img.name);
    const res = await fetch("/api/batches", { method: "POST", body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("statusError"));
    state.batchId = data.batch_id;
    state.batchData = null;
    state.mappingData = data;
    updateTopbar();
    $("analyzeBtn").disabled = false;
    $("batchInfo").textContent = `${t("batch")} #${state.batchId} â€” ${data.total_products ?? 0} ${t("products")} â€” ${data.images_received ?? 0} ${t("images")}`;
    renderMapping(data);
    $("mappingCard").hidden = false;
    setStatus(`${t("statusIdle")} (#${state.batchId})`);
    await loadRecent();
  } catch (e) {
    setStatus(t("statusError"));
    toast(e.message, "error");
  } finally {
    $("uploadBtn").disabled = false;
    $("progressWrap").classList.remove("active");
  }
}

function renderMapping(data) {
  const grid = $("mappingGrid");
  const headers = data.headers || [];
  const mapping = data.mapping || {};
  grid.innerHTML = MAPPING_FIELDS.map((field) => {
    const options = [`<option value="">${esc(t("none"))}</option>`].concat(
      headers.map((h, i) => `<option value="${i}" ${Number(mapping[field]) === i ? "selected" : ""}>${esc(h || "col_" + (i + 1))}</option>`)
    );
    return `<label><span>${esc(t("field" + field.charAt(0).toUpperCase() + field.slice(1).replace(/_([a-z])/g, (_, c) => c.toUpperCase())))}</span>
      <select class="pill select" data-field="${esc(field)}">${options.join("")}</select></label>`;
  }).join("");
  const sample = data.sample || [];
  $("mappingSample").innerHTML = sample.length
    ? sample.map((p) => `<tr>
        <td class="mono">${esc(p.sku || "â€”")}</td>
        <td>${esc(p.name_en || "â€”")}</td>
        <td>${esc(p.name_ar || "â€”")}</td>
        <td>${esc(p.price ?? "â€”")}</td>
      </tr>`).join("")
    : `<tr><td colspan="4" class="empty">${esc(t("noData"))}</td></tr>`;
}

async function confirmMapping() {
  if (!state.batchId) return;
  const mapping = {};
  document.querySelectorAll("#mappingGrid select[data-field]").forEach((sel) => {
    mapping[sel.dataset.field] = sel.value === "" ? null : Number(sel.value);
  });
  $("confirmMappingBtn").disabled = true;
  try {
    const res = await fetch(`/api/batches/${state.batchId}/mapping`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mapping })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("statusError"));
    const full = await fetch(`/api/batches/${state.batchId}/mapping`).then((r) => r.json()).catch(() => data);
    state.mappingData = full;
    state.batchData = null;
    renderMapping(full);
    toast(t("mappingTitle"), "ok");
    await runAnalyze();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    $("confirmMappingBtn").disabled = false;
  }
}

async function runAnalyze() {
  if (!state.batchId) return;
  setStatus(t("statusAnalyzing"), true);
  setProgress(8, t("statusAnalyzing"));
  $("analyzeBtn").disabled = true;
  state.job = { job_id: null, status: "queued", progress: 2, message: t("jobQueued") };
  renderProgress();
  showPage("progress");
  try {
    const res = await fetch(`/api/batches/${state.batchId}/analyze?use_ai=true&do_price=true`, { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("statusError"));
    state.job.job_id = data.job_id;
    await watchJob(data.job_id);
    setStatus(t("statusDone"));
    await loadBatch();
    showPage("results");
  } catch (e) {
    state.job = { ...(state.job || {}), status: "error", progress: 100, message: t("statusError") };
    renderProgress();
    setStatus(t("statusError"));
    toast(e.message || t("statusError"), "error");
  } finally {
    $("analyzeBtn").disabled = false;
    $("progressWrap").classList.remove("active");
  }
}

function watchJob(jobId) {
  return new Promise((resolve, reject) => {
    if (state.jobSource) state.jobSource.close();
    let settled = false;
    const finish = (fn, value) => {
      if (settled) return;
      settled = true;
      if (state.jobSource) state.jobSource.close();
      fn(value);
    };
    const source = new EventSource(`/api/jobs/${jobId}/events`);
    state.jobSource = source;
    source.onmessage = (event) => {
      let job;
      try { job = JSON.parse(event.data); } catch { return; }
      applyJob(job);
      setProgress(job.progress || 5, `${t("statusAnalyzing")} (${job.progress || 0}%)`);
      if (job.status === "done") finish(resolve, job);
      else if (job.status === "error") finish(reject, new Error(t("statusError")));
    };
    source.onerror = () => {
      source.close();
      if (!settled) pollJob(jobId).then((j) => finish(resolve, j), (e) => finish(reject, e));
    };
  });
}

async function pollJob(jobId) {
  for (let i = 0; i < 600; i += 1) {
    const r = await fetch(`/api/jobs/${jobId}`);
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(t("statusError"));
    applyJob(j);
    setProgress(j.progress || 5, `${t("statusAnalyzing")} (${j.progress || 0}%)`);
    if (j.status === "done") return j;
    if (j.status === "error") throw new Error(t("statusError"));
    await new Promise((res) => setTimeout(res, 1200));
  }
  throw new Error(t("statusError"));
}

async function loadTypes() {
  try {
    const res = await fetch("/api/types");
    const data = await res.json();
    if (Array.isArray(data.types) && data.types.length) TYPES = data.types;
  } catch { /* keep fallback */ }
}

async function loadBatch() {
  await typesReady;
  if (!state.batchId) return;
  const res = await fetch(`/api/batches/${state.batchId}`);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || t("statusError"));
  state.batchData = data;
  renderStats();
  renderInsights();
  populateFilters();
  renderResults();
  renderReview();
  $("batchInfo").textContent = `${t("batch")} #${state.batchId} â€” ${(data.batch && data.batch.excel_name) || ""}`;
}

function productFor(finding) {
  if (!state.batchData || !finding.product_id) return null;
  return (state.batchData.products || []).find((p) => p.id === finding.product_id) || null;
}

function statusLabel(status) {
  return status === "OK" ? t("ok")
    : status === "Fix" ? t("fix")
    : status === "Not checked" ? t("notChecked")
    : status === "Needs review" ? t("needsReview")
    : t("needsReview");
}

function statusClass(status) {
  return status === "OK" ? "ok"
    : status === "Fix" ? "fix"
    : status === "Not checked" ? "not"
    : "needs";
}

function severityLabel(sev) {
  return sev === "high" ? t("sevHigh") : sev === "medium" ? t("sevMed") : t("sevLow");
}

function badge(text, cls) {
  return `<span class="badge ${cls}">${esc(text)}</span>`;
}

function renderStats() {
  const d = state.batchData;
  if (!d) return;
  const products = d.products || [];
  const counts = d.counts || {};
  const statuses = counts.statuses || {};
  $("statProducts").textContent = products.length;
  $("statImages").textContent = products.filter((p) => (p.image_files || []).length).length;
  $("statFindings").textContent = counts.findings || 0;
  $("statFix").textContent = statuses.Fix || 0;
  $("statNotChecked").textContent = statuses["Not checked"] || 0;
}

function renderInsights() {
  const d = state.batchData;
  const lowBox = $("lowConfidenceList");
  const otherBox = $("otherPatternsList");
  if (!d || !lowBox || !otherBox) return;
  const low = (d.summary && d.summary.low_confidence) || [];
  lowBox.innerHTML = low.length
    ? low.map((f) => `<div class="pattern-item">
        <div class="row"><span class="mono">${esc(f.sku || "ALL")}</span>
          ${badge(f.type || "OTHER", "st-needs")}
          <span class="muted small">${esc(f.field || "â€”")} Â· ${esc(t("confidence"))} ${Math.round((f.confidence || 0) * 100)}%</span></div>
        <div class="small">${esc(f.description || "")}</div>
        ${f.evidence ? `<div class="muted small">${esc(f.evidence)}</div>` : ""}
      </div>`).join("")
    : `<p class="muted small">${esc(t("noneLow"))}</p>`;

  const patterns = (d.other_patterns || []).slice(0, 12);
  otherBox.innerHTML = patterns.length
    ? patterns.map((p) => `<div class="pattern-item">
        <div class="row"><span class="small grow">${esc(p.description)}</span>${badge(`${p.count} ${t("occurrences")}`, "st-not")}</div>
      </div>`).join("")
    : `<p class="muted small">${esc(t("noneOther"))}</p>`;
}

function activeFindings() {
  return (state.batchData && state.batchData.findings || []).filter((f) => f.status !== "rejected");
}

function populateFilters() {
  const types = Array.from(new Set(activeFindings().map((f) => f.type))).sort();
  const sel = $("typeFilter");
  const current = sel.value || "all";
  sel.innerHTML = `<option value="all">${esc(t("allTypes"))}</option>` +
    types.map((tp) => `<option value="${esc(tp)}">${esc(tp)}</option>`).join("");
  sel.value = types.includes(current) ? current : "all";
}

function renderResults() {
  const body = $("resultsBody");
  if (!body) return;
  const d = state.batchData;
  if (!d) {
    body.innerHTML = `<tr><td colspan="10" class="empty">${esc(t("noData"))}</td></tr>`;
    return;
  }
  const sev = $("severityFilter").value;
  const type = $("typeFilter").value;
  const status = $("statusFilter").value;
  const sort = $("sortSelect").value;
  const search = ($("searchInput").value || "").trim().toLowerCase();
  const products = new Map((d.products || []).map((p) => [p.id, p]));

  let rows = activeFindings().filter((f) => {
    if (sev !== "all" && f.severity !== sev) return false;
    if (type !== "all" && f.type !== type) return false;
    const p = products.get(f.product_id) || {};
    const pstatus = p.status || "OK";
    if (status !== "all" && pstatus !== status) return false;
    if (search) {
      const hay = [f.sku, p.sku, p.name_en, p.name_ar, f.type, f.field].join(" ").toLowerCase();
      if (!hay.includes(search)) return false;
    }
    return true;
  });

  const sevRank = { high: 0, medium: 1, low: 2 };
  if (sort === "sku") rows.sort((a, b) => String(a.sku || "").localeCompare(String(b.sku || "")));
  else rows.sort((a, b) => (sevRank[a.severity] ?? 3) - (sevRank[b.severity] ?? 3));

  $("resultsMeta").textContent = `${rows.length} / ${activeFindings().length}`;
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="10" class="empty">${esc(t("empty"))}</td></tr>`;
    return;
  }
  body.innerHTML = rows.map((f) => {
    const p = products.get(f.product_id) || {};
    const name = state.lang === "ar" ? (p.name_ar || p.name_en || "") : (p.name_en || p.name_ar || "");
    const hasImage = (p.image_files || []).length > 0;
    const imageCell = hasImage
      ? `<button class="preview-btn" type="button" data-preview="${esc(p.id)}" data-finding="${esc(f.id)}" aria-label="${esc(t("preview"))}">
           <img class="thumb" loading="lazy" src="/api/batches/${esc(state.batchId)}/products/${esc(p.id)}/image/0" alt="${esc(name)}" />
         </button>`
      : "â€”";
    const st = p.status || "OK";
    return `<tr>
      <td class="mono">${esc(f.sku || p.sku || "â€”")}<div class="muted small">${esc(name)}</div></td>
      <td>${badge(statusLabel(st), "st-" + statusClass(st))}</td>
      <td>${imageCell}</td>
      <td class="mono">${esc(f.field || "â€”")}</td>
      <td class="mono">${esc(f.type)}</td>
      <td>${badge(severityLabel(f.severity), "sev-" + esc(f.severity))}</td>
      <td>${esc(f.description || "")}</td>
      <td class="muted">${esc(f.evidence || "")}</td>
      <td class="muted">${esc(f.suggested_fix || "")}</td>
      <td>${p.id ? `<a class="pill export-mini" href="/api/batches/${esc(state.batchId)}/products/${esc(p.id)}/export" download title="${esc(t("exportProduct"))}">Excel</a>` : "â€”"}</td>
    </tr>`;
  }).join("");
}

async function preview(productId, findingId) {
  const panel = $("previewPanel");
  const body = $("previewBody");
  const product = (state.batchData.products || []).find((p) => String(p.id) === String(productId));
  $("previewTitle").textContent = product ? (state.lang === "ar" ? (product.name_ar || product.name_en) : (product.name_en || product.name_ar)) || product.sku : t("preview");
  panel.hidden = false;
  body.innerHTML = `<p class="muted">${esc(t("statusAnalyzing"))}</p>`;
  try {
    const res = await fetch(`/api/batches/${state.batchId}/products/${productId}/images`);
    const images = await res.json();
    if (!images.length) { body.innerHTML = `<p class="muted">${esc(t("noData"))}</p>`; return; }
    body.innerHTML = images.map((img) =>
      `<img loading="lazy" src="/api/batches/${state.batchId}/products/${productId}/image/${img.index}" alt="${esc(img.name)}" />`
    ).join("");
  } catch {
    body.innerHTML = `<p class="muted">${esc(t("statusError"))}</p>`;
  }
}

function renderReview() {
  const list = $("reviewList");
  if (!list) return;
  if (!state.batchData) {
    list.innerHTML = `<p class="muted">${esc(t("noData"))}</p>`;
    return;
  }
  const rows = activeFindings();
  if (!rows.length) {
    list.innerHTML = `<p class="muted">${esc(t("empty"))}</p>`;
    return;
  }
  const typeOptions = (current) => TYPES.map((tp) => `<option value="${tp}" ${tp === current ? "selected" : ""}>${tp}</option>`).join("");
  list.innerHTML = rows.map((f) => {
    const p = productFor(f);
    const name = p ? (state.lang === "ar" ? (p.name_ar || p.name_en) : (p.name_en || p.name_ar)) : "";
    return `<div class="review-item" data-id="${esc(f.id)}">
      <div class="row">
        <span class="mono">${esc(f.sku || "ALL")}</span>
        ${name ? `<span class="grow">${esc(name)}</span>` : ""}
        ${badge(f.type, "st-needs")}
        ${badge(severityLabel(f.severity), "sev-" + esc(f.severity))}
      </div>
      <div>${esc(f.description || "")}</div>
      ${f.evidence ? `<div class="muted small">${esc(f.evidence)}</div>` : ""}
      <div class="row">
        <label class="grow"><span class="muted small">${esc(t("editType"))}</span>
          <select class="pill select" data-act="type">${typeOptions(f.type)}</select>
        </label>
        <button class="pill" type="button" data-act="accept">${esc(t("accept"))}</button>
        <button class="pill" type="button" data-act="reject">${esc(t("reject"))}</button>
      </div>
    </div>`;
  }).join("");
}

async function patchFinding(id, body) {
  const res = await fetch(`/api/findings/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });
  if (!res.ok) throw new Error(t("statusError"));
  await loadBatch();
}

async function submitMissed(event) {
  event.preventDefault();
  if (!state.batchId) { toast(t("noData"), "error"); return; }
  const form = event.target;
  const body = {
    sku: form.sku.value.trim(),
    field: form.field.value.trim(),
    type: form.type.value,
    severity: form.severity.value,
    description: form.description.value.trim(),
    evidence: form.evidence.value.trim(),
    suggested_fix: form.suggested_fix.value.trim()
  };
  if (!body.description) return;
  try {
    const res = await fetch(`/api/batches/${state.batchId}/findings`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    });
    if (!res.ok) throw new Error(t("statusError"));
    form.reset();
    populateMissedTypes();
    await loadBatch();
    toast(t("add"), "ok");
  } catch (e) {
    toast(e.message, "error");
  }
}

function populateMissedTypes() {
  const sel = $("missedType");
  if (!sel || sel.options.length) return;
  sel.innerHTML = TYPES.map((tp) => `<option value="${tp}">${tp}</option>`).join("");
}

async function saveGolden() {
  if (!state.batchId) { toast(t("noData"), "error"); return; }
  try {
    const res = await fetch(`/api/batches/${state.batchId}/golden`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({})
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("statusError"));
    toast(t("savedGolden") + " " + (data.name || ""), "ok");
    await loadGoldenList();
  } catch (e) {
    toast(e.message, "error");
  }
}

async function loadGoldenList() {
  const sel = $("goldenSelect");
  if (!sel) return;
  try {
    const res = await fetch("/api/golden");
    const files = await res.json();
    sel.innerHTML = files.length
      ? files.map((g) => `<option value="${esc(g.name)}">${esc(g.name)} (${g.rows})</option>`).join("")
      : `<option value="">${esc(t("noData"))}</option>`;
  } catch {
    sel.innerHTML = `<option value="">${esc(t("noData"))}</option>`;
  }
}

async function runEvaluate() {
  if (!state.batchId) { toast(t("noData"), "error"); return; }
  const golden = $("goldenSelect").value;
  if (!golden) { toast(t("noData"), "error"); return; }
  $("evaluateBtn").disabled = true;
  const report = $("evaluateReport");
  report.innerHTML = `<p class="muted">${esc(t("statusAnalyzing"))}</p>`;
  try {
    const res = await fetch(`/api/batches/${state.batchId}/evaluate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ golden })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("statusError"));
    renderEvaluation(data);
  } catch (e) {
    report.innerHTML = `<p class="muted">${esc(t("statusError"))}</p>`;
    toast(e.message, "error");
  } finally {
    $("evaluateBtn").disabled = false;
  }
}

function renderEvaluation(r) {
  const pct = (v) => `${Math.round((Number(v) || 0) * 1000) / 10}%`;
  const perType = Object.entries(r.per_type_recall || {}).map(([k, v]) =>
    `<tr><td class="mono">${esc(k)}</td><td>${pct(v)}</td></tr>`
  ).join("");
  const prior = (r.prior || []).map((p) =>
    `<tr><td>${esc(p.created_at || "")}</td><td>${pct(p.precision)}</td><td>${pct(p.recall)}</td></tr>`
  ).join("");
  const list = (rows) => rows.length
    ? `<table class="mini-table"><thead><tr><th>${esc(t("sku"))}</th><th>${esc(t("type"))}</th><th>${esc(t("description"))}</th></tr></thead><tbody>` +
      rows.map((x) => `<tr><td class="mono">${esc(x.sku || "ALL")}</td><td class="mono">${esc(x.type || "")}</td><td>${esc(x.description || "")}</td></tr>`).join("") +
      "</tbody></table>"
    : `<p class="muted">${esc(t("noData"))}</p>`;
  $("evaluateReport").innerHTML = `
    <div class="metrics">
      <div class="metric"><span>${esc(t("precision"))}</span><b>${pct(r.precision)}</b></div>
      <div class="metric"><span>${esc(t("recall"))}</span><b>${pct(r.recall)}</b></div>
      <div class="metric"><span>TP / FP / FN</span><b>${r.tp} / ${r.fp} / ${r.fn}</b></div>
      <div class="metric"><span>${esc(t("goldenFile"))}</span><b class="small">${esc(r.golden)}</b></div>
    </div>
    <details open><summary>${esc(t("perType"))}</summary>
      <table class="mini-table"><tbody>${perType || `<tr><td>${esc(t("noData"))}</td></tr>`}</tbody></table>
    </details>
    <details><summary>${esc(t("missed"))} (${(r.missed || []).length})</summary>${list(r.missed || [])}</details>
    <details><summary>${esc(t("extra"))} (${(r.extra || []).length})</summary>${list(r.extra || [])}</details>
    <details><summary>${esc(t("trend"))}</summary>
      <table class="mini-table"><thead><tr><th>${esc(t("status"))}</th><th>${esc(t("precision"))}</th><th>${esc(t("recall"))}</th></tr></thead>
      <tbody>${prior || `<tr><td colspan="3" class="muted">${esc(t("noData"))}</td></tr>`}</tbody></table>
    </details>`;
}

async function loadSettings() {
  try {
    const res = await fetch("/api/settings");
    const data = await res.json();
    const health = data.health || {};
    const rows = ["text", "vision", "search"].map((kind) => {
      const configured = data.providers ? !!data.providers[kind] : false;
      const h = health[kind] || {};
      const ok = h.ok === true;
      const circuit = (data.circuits || {})[kind];
      const circuitText = circuit
        ? `${circuit.failures ?? 0}${circuit.open ? " Â· " + (circuit.retry_in_s ?? 0) + "s" : ""}`
        : "â€”";
      return `<tr><td>${esc(t(kind + "Provider"))}</td>
        <td>${configured ? "âœ“" : "â€”"}</td>
        <td>${ok ? badge(t("healthy"), "st-ok") : "â€”"}</td>
        <td class="mono small">${esc(circuitText)}</td></tr>`;
    }).join("");
    $("providerRows").innerHTML = rows;
    $("thresholdsBox").textContent = JSON.stringify(data.thresholds || {}, null, 2);
  } catch {
    $("providerRows").innerHTML = `<tr><td colspan="4" class="muted">${esc(t("statusError"))}</td></tr>`;
  }
}

async function loadRecent() {
  const box = $("recentList");
  if (!box) return;
  try {
    const res = await fetch("/api/batches");
    const rows = await res.json();
    box.classList.remove("skeleton-block");
    box.setAttribute("aria-busy", "false");
    box.innerHTML = rows.length
      ? rows.map((b) => `<div class="recent-item">
          <div><b>#${b.id}</b> ${esc(b.excel_name || "")} <span class="muted small">${esc(b.created_at || "")} â€” ${b.products} ${esc(t("products"))} â€” ${b.findings} ${esc(t("findings"))}</span></div>
          <button class="pill" type="button" data-open="${b.id}">${esc(t("loadBatch"))}</button>
        </div>`).join("")
      : `<p class="muted">${esc(t("noData"))}</p>`;
  } catch {
    box.classList.remove("skeleton-block");
    box.innerHTML = `<p class="muted">${esc(t("statusError"))}</p>`;
  }
}

function setSidebar(open) {
  document.body.classList.toggle("sidebar-open", !!open);
  const btn = $("menuBtn");
  if (btn) btn.setAttribute("aria-expanded", open ? "true" : "false");
}

function updateTopbar() {
  const title = $("pageTitle");
  const eyebrow = $("pageEyebrow");
  const subtitle = $("pageSubtitle");
  const pageKey = { "link-import": "navLinkImport", "website-import": "navWebsiteImport", "template-transfer": "navTemplateTransfer", usage: "navUsage", settings: "navSettings" }[state.page] || "navLinkImport";
  const subKey = { "link-import": "linkImportHint", "website-import": "websiteImportHint", "template-transfer": "templateTransferHint", usage: "usageHint", settings: "settingsHint" }[state.page] || "linkImportHint";
  if (title) title.textContent = t(pageKey);
  if (eyebrow) eyebrow.textContent = t("eyebrow");
  if (subtitle) subtitle.textContent = t(subKey);
  const chip = $("topbarBatchValue");
  if (chip) chip.textContent = state.batchId ? `#${state.batchId}` : "â€”";
}

function syncSidebarStatus(message) {
  const el = $("sidebarStatus");
  if (el) el.textContent = message;
}

const VISIBLE_PAGES = new Set(["link-import", "website-import", "template-transfer", "usage", "settings"]);

function showPage(page) {
  if (!VISIBLE_PAGES.has(page)) page = "link-import";
  state.page = page;
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.page === page));
  document.querySelectorAll(".page-section").forEach((s) => s.classList.toggle("active", s.id === "page-" + page));
  try { if (location.hash !== '#' + page) history.replaceState(null, '', '#' + page); } catch {}
  updateTopbar();
  setSidebar(false);
  if (page === "results" || page === "review") {
    if (state.batchId && !state.batchData) loadBatch().catch(() => toast(t("statusError"), "error"));
  }
  if (page === "progress") renderProgress();
  if (page === "evaluate") loadGoldenList();
  if (page === "settings") loadSettings();
  if (page === "upload") loadRecent();
  if (page === "link-import") { if (state.linkJobId) { loadLinkRows().catch(()=>{}); pollLinkJob().catch(()=>{}); } }
  if (page === "website-import") { if (state.webJobId) { loadWebRows().catch(()=>{}); pollWebJob().catch(()=>{}); } }
  if (page === "template-transfer") loadTemplatePresets().catch(() => {});
  if (page === "usage") loadUsage().catch(() => {});
}


function setLinkUploadProgress(pct, label) {
  const bar = $("linkUploadBar");
  const txt = $("linkUploadLabel");
  if (bar) bar.style.width = Math.max(0, Math.min(100, pct)) + "%";
  if (txt) txt.textContent = label || `Upload: ${Math.round(pct)}%`;
}

function setLinkProcessProgress(pct, label) {
  const bar = $("linkJobBar");
  const txt = $("linkProcessLabel");
  if (bar) bar.style.width = Math.max(0, Math.min(100, pct)) + "%";
  if (txt) txt.textContent = label || `Processing: ${Math.round(pct)}%`;
}

async function downloadLinkJobFile(kind, jobId = null) {
  const jid = jobId ?? state.linkJobId;
  if (!jid) { toast(t('noData') || 'No link job selected', 'error'); return; }
  const map = {
    log:    { url: `/api/link-jobs/${jid}/log`,    btn: jobId ? null : $("linkLogBtn"),    fallback: `link_import_${jid}_log.csv` },
    images: { url: `/api/link-jobs/${jid}/images`, btn: jobId ? null : $("linkImagesBtn"), fallback: `link_import_${jid}_images.zip` },
    excel:  { url: `/api/link-jobs/${jid}/export`, btn: jobId ? null : $("linkExportBtn"), fallback: `link_import_${jid}.xlsx` },
    lyvo:   { url: `/api/link-jobs/${jid}/export?template=lyvo`, btn: jobId ? null : $("linkExportLyvoBtn"), fallback: `link_import_${jid}_lyvo.xlsx` },
  };
  const cfg = map[kind] || map.excel;
  const btn = cfg.btn;
  if (btn) btn.disabled = true;
  try {
    // Direct navigation is the most reliable way to trigger browser download.
    const a = document.createElement('a');
    a.href = cfg.url;
    a.download = cfg.fallback;
    a.rel = 'noopener';
    document.body.appendChild(a);
    a.click();
    a.remove();
  } catch (err) {
    try { window.open(cfg.url, '_blank'); } catch {}
    toast(err.message || 'Download failed', 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function uploadLinkJobFile(file, limit, useAi) {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    fd.append("excel", file);
    fd.append("limit", String(limit));
    fd.append("use_ai", useAi ? "true" : "false");
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/link-jobs");
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) {
        const pct = (e.loaded / e.total) * 100;
        setLinkUploadProgress(pct, `Upload: ${pct.toFixed(0)}% (${Math.round(e.loaded/1024)} KB / ${Math.round(e.total/1024)} KB)`);
      } else {
        setLinkUploadProgress(50, 'Upload: ...');
      }
    };
    xhr.onerror = () => reject(new Error("Upload failed"));
    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText || '{}'); } catch {}
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else reject(new Error(data.detail || "Link job failed"));
    };
    xhr.send(fd);
  });
}

function setLinkRunning(on, allowCancel = true) {
  state.linkRunning = !!on;
  const start = $("linkStartBtn");
  const cancel = $("linkCancelBtn");
  const pause = $("linkPauseBtn");
  const resume = $("linkResumeBtn");
  if (start) start.disabled = !!on;
  if (cancel) {
    cancel.classList.toggle("hidden", !(on && allowCancel));
    cancel.disabled = false;
  }
  if (pause) {
    pause.classList.toggle("hidden", !(on && allowCancel));
    pause.disabled = false;
  }
  if (resume) resume.classList.add("hidden");
}

function syncLinkControlButtons(status) {
  const st = String(status || "");
  const active = ["running", "pending", "queued"].includes(st);
  const paused = st === "paused";
  const hasJob = !!state.linkJobId;
  const pause = $("linkPauseBtn");
  if (pause) {
    pause.classList.toggle("hidden", !(hasJob && active));
    pause.disabled = !(hasJob && active);
  }
  const cancel = $("linkCancelBtn");
  if (cancel) {
    cancel.classList.toggle("hidden", !(hasJob && (active || paused)));
    cancel.disabled = false;
  }
  const resume = $("linkResumeBtn");
  if (resume) {
    const canResume = hasJob && ["paused", "cancelled", "error"].includes(st);
    resume.classList.toggle("hidden", !canResume);
    resume.disabled = !canResume;
  }
}

async function aiProviderReady() {
  try {
    const res = await fetch("/api/settings");
    if (!res.ok) return true;
    const data = await res.json();
    return !!(data && data.providers && data.providers.text);
  } catch {
    return true; // don't block the import if settings can't be read
  }
}

async function startLinkJob() {
  if (state.linkRunning) return;
  const input = $("linkExcelInput");
  const file = input && input.files ? input.files[0] : null;
  if (!file) { toast(t("noExcel"), "error"); return; }
  setLinkRunning(true);
  setStatus("Link import: uploading...");
  setLinkUploadProgress(0, 'Upload: 0%');
  setLinkProcessProgress(0, 'Processing: 0%');
  $("linkJobMeta").textContent = '';
  $("linkExportBtn").classList.add("hidden");
  const lbtnLyvoStart = $("linkExportLyvoBtn"); if (lbtnLyvoStart) lbtnLyvoStart.classList.add("hidden");
  $("linkImagesBtn").classList.add("hidden");
  $("linkLogBtn").classList.add("hidden");
  const lbtnDelStart = $("linkDeleteBtn"); if (lbtnDelStart) lbtnDelStart.classList.add("hidden");
  const rbtnStart = $("linkRetryBtn"); if (rbtnStart) rbtnStart.classList.add("hidden");
  const fbtnStart = $("linkRetryFullBtn"); if (fbtnStart) fbtnStart.classList.add("hidden");
  state.linkRetryInFlight = false;
  try {
    const limit = Number(($("linkLimit") && $("linkLimit").value) || 0);
    const useAi = $("linkUseAi") && $("linkUseAi").checked;
    if (useAi && !(await aiProviderReady())) toast(t("aiNotConfigured"), "error");
    const data = await uploadLinkJobFile(file, limit, useAi);
    setLinkUploadProgress(100, 'Upload: 100%');
    setLinkProcessProgress(0, 'Processing: preparing file...');
    state.linkJobId = data.job_id;
    try { localStorage.setItem('muraqib_link_job_id', String(data.job_id)); } catch {}
    state.linkRowsOffset = 0;
    state.linkRowsLimit = 20;
    state.linkRowsTotal = 0;
    const lrb = $("linkRowsBody"); if (lrb) lrb.innerHTML = `<tr><td colspan="17" class="empty">${esc(t("loading") || "Loading...")}</td></tr>`;
    $("linkJobStatus").textContent = `Job #${data.job_id} queued`;
    const rowsLabel = (data.total_rows == null) ? '...' : data.total_rows;
    $("linkJobMeta").textContent = `Rows: ${rowsLabel} (limit=${data.limit ?? 'all'}, ai=${data.use_ai ? 'on' : 'off'})`;
    if (state.linkJobPoll) { clearInterval(state.linkJobPoll); state.linkJobPoll = null; }
    await pollLinkJob();
    if (state.linkRunning && !state.linkJobPoll) state.linkJobPoll = setInterval(pollLinkJob, 1500);
  } catch (err) {
    toast(err.message || "Link import failed", "error");
    setStatus(t("statusError"));
    setLinkRunning(false);
  }
}

function fmtDuration(sec) {
  if (!isFinite(sec) || sec < 0) return "";
  if (sec < 60) return `${Math.round(sec)}s`;
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return `${m}m ${s}s`;
}


function esc(s){ return String(s ?? '').replace(/[&<>"']/g, c=>({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[c])); }

function failureStageLabel(stage) {
  const map = {
    price: "failurePrice",
    translation: "failureTranslation",
    marketing: "failureMarketing",
    images: "failureImages",
  };
  return t(map[stage] || stage);
}

function stockStatusLabel(v) {
  const s = String(v || "").trim().toLowerCase();
  if (!s) return "";
  if (s === "instock") return t("stockInstock") || "In stock";
  if (s === "outofstock") return t("stockOutofstock") || "Out of stock";
  return v;
}

function stockStatusCell(v) {
  if (v == null || v === "") return '<span class="muted">-</span>';
  const s = String(v).trim().toLowerCase();
  const label = esc(stockStatusLabel(v));
  const color = s === "instock" ? "#15803d" : (s === "outofstock" ? "#b91c1c" : "inherit");
  return `<span style="color:${color};font-weight:600">${label}</span>`;
}

function renderRowFailures(r, running = state.linkRunning) {
  const fails = Array.isArray(r.failures) ? r.failures : [];
  if (!fails.length) return '<span class="muted small">-</span>';
  const stageCounts = {};
  for (const f of fails) {
    const st = f.stage || 'other';
    stageCounts[st] = (stageCounts[st] || 0) + 1;
  }
  const title = fails.map(f => `${failureStageLabel(f.stage)}: ${f.reason_code || f.target || ''}`).join('\n');
  const badges = Object.keys(stageCounts).map(st =>
    `<span class="pill" title="${esc(title)}" style="font-size:11px;padding:2px 6px;margin:1px">${esc(failureStageLabel(st))}${stageCounts[st] > 1 ? ' ×' + stageCounts[st] : ''}</span>`
  ).join(' ');
  const btn = r.retryable
    ? `<button type="button" class="btn-secondary small" data-retry-row="${esc(r.row_index)}" ${running ? 'disabled' : ''}>${esc(t("linkRetryRow"))}</button>`
    : '';
  return `<div style="display:flex;flex-wrap:wrap;gap:4px;align-items:center">${badges}${btn}</div>`;
}

async function retryLinkJob(scope = "job", rowIndex = null) {
  if (!state.linkJobId || state.linkRunning) return;
  if (scope === "full" && !window.confirm(t("linkRetryFullConfirm"))) return;
  const url = scope === "full"
    ? `/api/link-jobs/${state.linkJobId}/retry-full`
    : (scope === "row"
      ? `/api/link-jobs/${state.linkJobId}/rows/${encodeURIComponent(rowIndex)}/retry`
      : `/api/link-jobs/${state.linkJobId}/retry`);
  try {
    const res = await fetch(url, { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("linkRetryFailed"));
    state.linkRetryInFlight = true;
    setLinkRunning(true, true);
    const queuedMsg = scope === "full" ? t("linkRetrying") : t("linkRetryQueued");
    setStatus(queuedMsg);
    toast(queuedMsg, "info");
    if (state.linkJobPoll) { clearInterval(state.linkJobPoll); state.linkJobPoll = null; }
    await pollLinkJob();
    if (state.linkRunning && !state.linkJobPoll) state.linkJobPoll = setInterval(pollLinkJob, 1200);
  } catch (err) {
    state.linkRetryInFlight = false;
    toast(err.message || t("linkRetryFailed"), "error");
  }
}

async function pauseLinkJob() {
  if (!state.linkJobId) return;
  const btn = $("linkPauseBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch(`/api/link-jobs/${state.linkJobId}/pause`, { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("linkPauseFailed"));
    setStatus(t("linkPausing"));
    const st = $("linkJobStatus"); if (st) st.textContent = t("linkPausing");
    if (state.linkJobPoll) { clearInterval(state.linkJobPoll); state.linkJobPoll = null; }
    await pollLinkJob();
    if (state.linkRunning && !state.linkJobPoll) state.linkJobPoll = setInterval(pollLinkJob, 800);
  } catch (err) {
    toast(err.message || t("linkPauseFailed"), "error");
    if (btn) btn.disabled = false;
  }
}

async function resumeLinkJob() {
  if (!state.linkJobId) return;
  const btn = $("linkResumeBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch(`/api/link-jobs/${state.linkJobId}/resume`, { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("linkResumeFailed"));
    state.linkRetryInFlight = false;
    setLinkRunning(true, true);
    setStatus(t("linkResuming"));
    toast(t("linkResuming"), "info");
    if (state.linkJobPoll) { clearInterval(state.linkJobPoll); state.linkJobPoll = null; }
    await pollLinkJob();
    if (state.linkRunning && !state.linkJobPoll) state.linkJobPoll = setInterval(pollLinkJob, 1500);
  } catch (err) {
    toast(err.message || t("linkResumeFailed"), "error");
  }
}

function syncLinkRetryButtons(dataStatus, summary) {
  const failedCount = Number((summary || {}).failed_items_total || 0);
  const idle = !state.linkRunning && !["running", "pending", "queued", "paused"].includes(String(dataStatus || ""));
  const retryBtn = $("linkRetryBtn");
  if (retryBtn) {
    const canRetry = idle && dataStatus === "done" && failedCount > 0;
    retryBtn.classList.toggle("hidden", !canRetry);
    retryBtn.disabled = !canRetry;
    if (canRetry) retryBtn.textContent = `${t("linkRetryJob")} (${failedCount})`;
  }
  const fullBtn = $("linkRetryFullBtn");
  if (fullBtn) {
    const canFull = idle && ["done", "cancelled", "error"].includes(String(dataStatus || ""));
    fullBtn.classList.toggle("hidden", !canFull);
    fullBtn.disabled = !canFull;
  }
}

async function loadLinkRows() {
  if (!state.linkJobId) return;
  state._linkRowsLastFetch = Date.now();
  const offset = state.linkRowsOffset || 0;
  const limit = state.linkRowsLimit || 20;
  let res, data;
  try {
    res = await fetch(`/api/link-jobs/${state.linkJobId}/rows?offset=${offset}&limit=${limit}`);
    data = await res.json().catch(() => ({}));
  } catch (e) {
    const body = $("linkRowsBody");
    if (body) body.innerHTML = `<tr><td colspan="17" class="empty">Failed to load rows (is server running?)</td></tr>`;
    return;
  }
  if (!res.ok) {
    const body = $("linkRowsBody");
    if (body) body.innerHTML = `<tr><td colspan="17" class="empty">${esc(data.detail || 'Failed to load rows')}</td></tr>`;
    return;
  }
  const allRows = data.rows || [];
  // backward-compat: old API had no pagination fields
  const total = Number(data.total != null ? data.total : allRows.length);
  const rows = (data.total != null) ? allRows : allRows.slice(offset, offset + limit);
  state.linkRowsTotal = total;
  const body = $("linkRowsBody");
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="17" class="empty">${esc(t("noData"))}</td></tr>`;
  } else {
    body.innerHTML = rows.map(r => {
      let imgUrl = r.image_url || '';
      if (!imgUrl && Array.isArray(r.downloaded_images) && r.downloaded_images.length) {
        const first = r.downloaded_images[0];
        const name = (first && typeof first === 'object') ? (first.name || (first.path || '').split(/[\\/]/).pop()) : String(first || '').split(/[\\/]/).pop();
        if (name) imgUrl = `/api/link-jobs/${state.linkJobId}/image?name=${encodeURIComponent(name)}`;
      }
      const img = imgUrl ? `<img src="${esc(imgUrl)}" alt="" style="width:48px;height:48px;object-fit:cover;border-radius:6px;border:1px solid #ddd;background:#f7f7f7" loading="lazy" onerror="this.style.display='none'" />` : `<span class="muted small">-</span>`;
      const nameAr = esc(r.name_ar || '');
      const nameEn = esc(r.name_en || '');
      const descAr = esc((r.desc_ar || '').slice(0, 140));
      const descEn = esc((r.desc_en || '').slice(0, 140));
      const mNameAr = esc(r.marketing_name_ar || '');
      const mNameEn = esc(r.marketing_name_en || '');
      const mDescAr = esc((r.marketing_desc_ar || '').slice(0, 140));
      const mDescEn = esc((r.marketing_desc_en || '').slice(0, 140));
      const status = esc(r.status || '');
      const sku = esc(r.sku || '');
      const failuresCell = renderRowFailures(r);
      return `<tr>
        <td>${img}</td>
        <td>${sku}</td>
        <td title="${nameAr}">${nameAr || '<span class="muted">-</span>'}</td>
        <td title="${nameEn}">${nameEn || '<span class="muted">-</span>'}</td>
        <td title="${esc(r.desc_ar || '')}" style="max-width:260px;white-space:normal">${descAr || '<span class="muted">-</span>'}</td>
        <td title="${esc(r.desc_en || '')}" style="max-width:260px;white-space:normal">${descEn || '<span class="muted">-</span>'}</td>
        <td title="${mNameAr}">${mNameAr || '<span class="muted">-</span>'}</td>
        <td title="${mNameEn}">${mNameEn || '<span class="muted">-</span>'}</td>
        <td title="${esc(r.marketing_desc_ar || '')}" style="max-width:260px;white-space:normal">${mDescAr || '<span class="muted">-</span>'}</td>
        <td title="${esc(r.marketing_desc_en || '')}" style="max-width:260px;white-space:normal">${mDescEn || '<span class="muted">-</span>'}</td>
        <td>${r.price != null ? esc(r.price) : '<span class="muted">-</span>'}</td>
        <td>${r.sale_price != null ? esc(r.sale_price) : '<span class="muted">-</span>'}</td>
        <td>${r.page_price != null ? esc(r.page_price) : '<span class="muted">-</span>'}</td>
        <td>${r.quantity != null ? esc(r.quantity) : '<span class="muted">-</span>'}</td>
        <td>${stockStatusCell(r.stock_status)}</td>
        <td>${status}</td>
        <td style="min-width:150px">${failuresCell}</td>
      </tr>`;
    }).join('');
  }
  const meta = $("linkRowsMeta");
  const pageInfo = $("linkPageInfo");
  const from = total ? offset + 1 : 0;
  const to = Math.min(offset + rows.length, total);
  if (meta) meta.textContent = total ? `${from}-${to} / ${total}` : '';
  if (pageInfo) pageInfo.textContent = total ? `${Math.floor(offset/limit)+1} / ${Math.max(1, Math.ceil(total/limit))}` : '';
  const prev = $("linkPrevBtn"); const next = $("linkNextBtn");
  if (prev) prev.disabled = offset <= 0;
  if (next) next.disabled = (offset + limit) >= total;
}

let _usageCache = [];
let _retryLogCache = [];

function _usageDateOf(job){ return job.created_at || (job.summary && job.summary.finished_at) || ''; }

function _usageRangeBounds(){
  const v = $("usageRange")?.value || 'all';
  const now = new Date();
  const startOfDay = (d)=> new Date(d.getFullYear(), d.getMonth(), d.getDate(), 0,0,0,0);
  const endOfDay = (d)=> new Date(d.getFullYear(), d.getMonth(), d.getDate(), 23,59,59,999);
  let from=null, to=null;
  if (v==='today'){ from=startOfDay(now); to=endOfDay(now); }
  else if (v==='7d'){ to=endOfDay(now); from=new Date(startOfDay(now).getTime()-6*86400000); }
  else if (v==='30d'){ to=endOfDay(now); from=new Date(startOfDay(now).getTime()-29*86400000); }
  else if (v==='this_month'){ from=new Date(now.getFullYear(), now.getMonth(), 1,0,0,0,0); to=endOfDay(new Date(now.getFullYear(), now.getMonth()+1, 0)); }
  else if (v==='last_month'){ from=new Date(now.getFullYear(), now.getMonth()-1, 1,0,0,0,0); to=endOfDay(new Date(now.getFullYear(), now.getMonth(), 0)); }
  else if (v==='custom'){
    const f=$("usageFrom")?.value; const tv=$("usageTo")?.value;
    if (f) from=new Date(f+'T00:00:00');
    if (tv) to=new Date(tv+'T23:59:59');
  }
  return {from,to};
}

function _syncUsageRangeInputs(){
  const v = $("usageRange")?.value || 'all';
  const custom = v === 'custom';
  ["usageFrom","usageTo"].forEach(id=>{ const el=$(id); if (el) { el.disabled = !custom; el.style.opacity = custom ? '1' : '0.6'; } });
}

function renderUsage(){
  const tbody = $("usageTbody"); if (!tbody) return;
  const statusF = $("usageStatus")?.value || 'all';
  const {from,to} = _usageRangeBounds();
  const rows = (_usageCache||[]).filter(j=>{
    if (statusF !== 'all' && (j.status||'') !== statusF) return false;
    if (from || to){
      const ds = _usageDateOf(j);
      const d = ds ? new Date(ds) : null;
      if (!d || isNaN(d.getTime())) return false;
      if (from && d < from) return false;
      if (to && d > to) return false;
    }
    return true;
  });

  let totalRows=0, pt=0, ct=0, ttok=0, cost=0;
  for (const j of rows){
    const s=j.summary||{};
    totalRows += Number(s.total_rows||0);
    pt += Number(s.prompt_tokens||0);
    ct += Number(s.completion_tokens||0);
    ttok += Number(s.total_tokens||0);
    cost += Number(s.estimated_cost_usd||0);
  }
  const set = (id,val)=>{ const el=$(id); if(el) el.textContent=val; };
  set("usageJobsCount", String(rows.length));
  set("usageRowsCount", String(totalRows));
  set("usageTokensTotal", String(ttok));
  set("usageCostTotal", `$${cost.toFixed(6)}`);
  set("usageMeta", `prompt: ${pt} | completion: ${ct} | total: ${ttok} | ${rows.length} job(s)`);

  if (!rows.length){
    tbody.innerHTML = `<tr><td colspan="10" class="muted">${esc(t('noData'))}</td></tr>`;
    return;
  }
  tbody.innerHTML = rows.map(j=>{
    const s=j.summary||{};
    const fmtD = (v)=> (v||'').replace('T',' ').replace('Z','').slice(0,19);
    const created = fmtD(j.created_at||'');
    const finished = fmtD(s.finished_at||'');
    const dateHtml = `${esc(created)}${finished ? `<div class="muted small" title="finished">→ ${esc(finished)}</div>` : ''}`;
    const rowsTxt = `${s.processed ?? 0}/${s.total_rows ?? 0} (ok ${s.ok ?? 0} / err ${s.errors ?? 0} / dup ${s.deduped ?? 0})`;
    const failed = Number(s.failed_items_total || 0);
    const retryCount = Number(s.retry_count || 0);
    const lastRetry = fmtD(s.last_retry_at || '');
    const retryCell = `${failed ? `<span class="pill" style="font-size:11px;padding:2px 6px">${failed}</span>` : '0'} / ${retryCount}${lastRetry ? `<div class="muted small" title="last retry">↻ ${esc(lastRetry)}</div>` : ''}`;
    const aiTxt = `${s.ai_requests ?? 0} / ${s.ai_rows ?? 0} / ${s.ai_batch_size ?? '-'}`;
    const tokTxt = `${s.prompt_tokens ?? 0} / ${s.completion_tokens ?? 0} / ${s.total_tokens ?? 0}`;
    const costTxt = `$${Number(s.estimated_cost_usd||0).toFixed(6)}`;
    const hasOut = !!s.output_xlsx;
    const isIdle = !["running", "pending", "queued"].includes(String(j.status || ""));
    const canRetryMissing = isIdle && j.status === "done" && failed > 0;
    const canRetryFull = isIdle;
    return `<tr>
      <td>#${j.id}</td>
      <td style="white-space:nowrap">${dateHtml}</td>
      <td title="${esc(j.input_name||'')}">${esc((j.input_name||'').slice(0,42))}</td>
      <td>${esc(j.status||'')}</td>
      <td style="white-space:nowrap">${retryCell}</td>
      <td>${esc(rowsTxt)}</td>
      <td>${esc(aiTxt)}</td>
      <td>${esc(tokTxt)}</td>
      <td>${esc(costTxt)}</td>
      <td style="white-space:nowrap">
        <button class="btn-secondary small" data-uj="open" data-id="${j.id}">${esc(t('open'))}</button>
        ${canRetryMissing ? `<button class="btn-secondary small" data-uj="retry" data-id="${j.id}">${esc(t('linkRetryJob'))}</button>` : ''}
        ${canRetryFull ? `<button class="btn-secondary small" data-uj="full" data-id="${j.id}">${esc(t('linkRetryFull'))}</button>` : ''}
        <button class="btn-secondary small" data-uj="excel" data-id="${j.id}" ${hasOut?'':'disabled'}>Excel</button>
        <button class="btn-secondary small" data-uj="lyvo" data-id="${j.id}">LYVO</button>
        <button class="btn-secondary small" data-uj="images" data-id="${j.id}">ZIP</button>
        <button class="btn-secondary small" data-uj="log" data-id="${j.id}">Log</button>
        <button class="btn-secondary small" data-uj="delete" data-id="${j.id}">${esc(t('usageDeleteJob'))}</button>
      </td>
    </tr>`;
  }).join('');
}

function _retryScopeLabel(scope) {
  const map = { job: "usageRetryScopeJob", row: "usageRetryScopeRow", full: "usageRetryScopeFull" };
  return t(map[scope] || scope);
}

function renderRetryLog() {
  const tbody = $("usageRetryTbody"); if (!tbody) return;
  const fmtD = (v)=> (v||'').replace('T',' ').replace('Z','').slice(0,19);
  const meta = $("usageRetryMeta");
  if (meta) meta.textContent = _retryLogCache.length ? `${t('usageRetryLogHint')} (${_retryLogCache.length})` : t('usageRetryLogHint');
  if (!_retryLogCache.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted">${esc(t('noData'))}</td></tr>`;
    return;
  }
  tbody.innerHTML = _retryLogCache.map(e => {
    const scope = esc(e.scope || 'job');
    const rowTxt = e.row_index != null ? `#${esc(e.row_index)}` : '-';
    const jobInfo = e.job || {};
    const jobLabel = `#${esc(e.job_id)}${jobInfo.input_name ? ` <span class="muted small">${esc(String(jobInfo.input_name).slice(0, 28))}</span>` : ''}`;
    const statusTxt = e.status === 'queued' || e.status === 'running' ? t('usageRetryRunning') : esc(e.status || '');
    const dateTxt = `${esc(fmtD(e.requested_at))}${e.finished_at ? `<div class="muted small">→ ${esc(fmtD(e.finished_at))}</div>` : ''}`;
    const failTxt = `${e.failures_before ?? 0} → ${e.failures_after ?? 0}`;
    const extra = [`${t('usageRowsCol')}: ${e.retried_rows ?? 0}`];
    if (e.ai_calls) extra.push(`AI: ${e.ai_calls}`);
    if (e.total_tokens) extra.push(`tokens: ${e.total_tokens}`);
    return `<tr>
      <td>${esc(e.id)}</td>
      <td>${jobLabel}</td>
      <td style="white-space:nowrap">${dateTxt}</td>
      <td>${esc(_retryScopeLabel(e.scope || 'job'))}</td>
      <td>${rowTxt}</td>
      <td title="${esc(e.error || '')}">${statusTxt}${e.error ? `<div class="muted small">${esc(String(e.error).slice(0, 50))}</div>` : ''}</td>
      <td style="white-space:nowrap">${esc(failTxt)}<div class="muted small">${esc(extra.join(' | '))}</div></td>
      <td style="white-space:nowrap">
        <button class="btn-secondary small" data-rj="${e.job_id}">${esc(t('usageRetryOpen'))}</button>
      </td>
    </tr>`;
  }).join('');
}

function resetLinkJobView() {
  if (state.linkJobPoll) { clearInterval(state.linkJobPoll); state.linkJobPoll = null; }
  state.linkJobId = null;
  state.linkRunning = false;
  state.linkRetryInFlight = false;
  state.linkRowsOffset = 0;
  state.linkRowsTotal = 0;
  state._linkRowsLastFetch = 0;
  try { localStorage.removeItem('muraqib_link_job_id'); } catch {}
  ["linkExportBtn", "linkExportLyvoBtn", "linkImagesBtn", "linkLogBtn", "linkRetryBtn", "linkRetryFullBtn", "linkDeleteBtn", "linkPauseBtn", "linkResumeBtn", "linkCancelBtn"].forEach((id) => {
    const el = $(id);
    if (el) el.classList.add("hidden");
  });
  setLinkRunning(false);
  setLinkProcessProgress(0, "Processing: 0%");
  if ($("linkJobStatus")) $("linkJobStatus").textContent = "";
  if ($("linkJobMeta")) $("linkJobMeta").textContent = "";
  if ($("linkRowsBody")) $("linkRowsBody").innerHTML = `<tr><td colspan="17" class="empty">${esc(t("noData"))}</td></tr>`;
  if ($("linkRowsMeta")) $("linkRowsMeta").textContent = "";
  if ($("linkPageInfo")) $("linkPageInfo").textContent = "";
}

function resetWebJobView() {
  if (state.webJobPoll) { clearInterval(state.webJobPoll); state.webJobPoll = null; }
  state.webJobId = null;
  state.webRunning = false;
  state.webRetryInFlight = false;
  state.webRowsOffset = 0;
  state.webRowsTotal = 0;
  state._webRowsLastFetch = 0;
  try { localStorage.removeItem('muraqib_web_job_id'); } catch {}
  ["webRetryBtn", "webRetryFullBtn", "webDeleteBtn", "webCancelBtn", "webPauseBtn", "webResumeBtn"].forEach((id) => {
    const el = $(id);
    if (el) el.classList.add("hidden");
  });
  setWebRunning(false);
  setWebOutputButtons(false);
  setWebProcessProgress(0, "Processing: 0%");
  if ($("webJobStatus")) $("webJobStatus").textContent = "";
  if ($("webJobMeta")) $("webJobMeta").textContent = "";
  if ($("webRowsBody")) $("webRowsBody").innerHTML = `<tr><td colspan="14" class="empty">${esc(t("noData"))}</td></tr>`;
  if ($("webRowsMeta")) $("webRowsMeta").textContent = "";
  if ($("webPageInfo")) $("webPageInfo").textContent = "";
}

async function deleteLinkJobById(id) {
  const jid = Number(id || 0);
  if (!jid) return false;
  if (!window.confirm(t("deleteJobConfirm").replace("{id}", String(jid)))) return false;
  try {
    const res = await fetch(`/api/link-jobs/${jid}`, { method: "DELETE" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const fallback = res.status === 404 ? t("jobDeleteFailed") : (res.statusText || t("jobDeleteFailed"));
      throw new Error(data.detail || fallback);
    }
    if (state.linkJobId === jid) resetLinkJobView();
    if (state.webJobId === jid) resetWebJobView();
    if (state.page === "usage") await loadUsage().catch(() => {});
    toast(t("jobDeleted"), "success");
    return true;
  } catch (err) {
    toast(err.message || t("jobDeleteFailed"), "error");
    return false;
  }
}

async function deleteAllJobs() {
  if (!window.confirm(t("deleteAllJobsConfirm"))) return;
  const btn = $("usageClearAllBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch("/api/link-jobs", { method: "DELETE" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("jobDeleteFailed"));
    resetLinkJobView();
    resetWebJobView();
    await loadUsage().catch(() => {});
    toast(`${t("allJobsDeleted")} (${data.deleted ?? 0})`, "success");
  } catch (err) {
    toast(err.message || t("jobDeleteFailed"), "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function openUsageJob(id) {
  let job = null;
  try {
    const res = await fetch(`/api/link-jobs/${id}`);
    if (res.ok) job = await res.json();
  } catch {}
  const summary = (job && job.summary) || {};
  if (summary.job_type === "website") {
    state.activeJobKind = "website";
    if (state.webJobPoll) { clearInterval(state.webJobPoll); state.webJobPoll = null; }
    state.webRetryInFlight = false;
    state.webRunning = false;
    state.webJobId = id;
    state.webRowsOffset = 0;
    state.webRowsLimit = state.webRowsLimit || 20;
    try { localStorage.setItem('muraqib_web_job_id', String(id)); } catch {}
    if ($("webUrl") && !$("webUrl").value && summary.site_url) $("webUrl").value = summary.site_url;
    state.webRunning = ["running", "pending", "queued"].includes(String((job && job.status) || ""));
    showPage('website-import');
    await pollWebJob().catch(()=>{});
    await loadWebRows().catch(()=>{});
    if (state.webRunning && !state.webJobPoll) state.webJobPoll = setInterval(pollWebJob, 1500);
    return;
  }
  state.activeJobKind = "link";
  if (state.linkJobPoll) { clearInterval(state.linkJobPoll); state.linkJobPoll = null; }
  state.linkRetryInFlight = false;
  state.linkRunning = false;
  state.linkJobId = id;
  try { localStorage.setItem('muraqib_link_job_id', String(id)); } catch {}
  showPage('link-import');
  await pollLinkJob().catch(()=>{});
  await loadLinkRows().catch(()=>{});
}

async function loadRetryLog() {
  try {
    const res = await fetch('/api/link-retries?limit=200');
    if (!res.ok) return;
    const data = await res.json().catch(()=>({}));
    _retryLogCache = data.events || [];
    renderRetryLog();
  } catch (e) {
    console.error(e);
  }
}

async function loadUsage(){
  try {
    const [res, retryRes] = await Promise.all([
      fetch('/api/link-jobs?limit=1000'),
      fetch('/api/link-retries?limit=200').catch(() => null),
    ]);
    const data = await res.json().catch(()=>({}));
    if (!res.ok) throw new Error(data.detail || 'Failed to load jobs');
    _usageCache = data.jobs || [];
    renderUsage();
    if (retryRes && retryRes.ok) {
      const rd = await retryRes.json().catch(()=>({}));
      _retryLogCache = rd.events || [];
    }
    renderRetryLog();
  } catch (e) {
    console.error(e);
    const tbody = $("usageTbody");
    if (tbody) tbody.innerHTML = `<tr><td colspan="10" class="muted">${esc(e.message || 'Failed')}</td></tr>`;
  }
}

function bindUsageActions(){
  const tbody = $("usageTbody");
  if (tbody && !tbody.dataset.bound) {
    tbody.dataset.bound = '1';
    tbody.addEventListener('click', async (e) => {
      const btn = e.target.closest('button[data-uj]');
      if (!btn) return;
      const id = Number(btn.dataset.id);
      const action = btn.dataset.uj;
      if (!id) return;
      if (action === 'open') {
        await openUsageJob(id);
        return;
      }
      if (action === 'retry' || action === 'full') {
        await openUsageJob(id);
        state.linkRunning = false;
        state.webRunning = false;
        if (state.activeJobKind === 'website') {
          await retryWebJob(action === 'full' ? 'full' : 'job', null);
        } else {
          await retryLinkJob(action === 'full' ? 'full' : 'job', null);
        }
        return;
      }
      if (action === 'delete') {
        await deleteLinkJobById(id);
        return;
      }
      if (action === 'excel' || action === 'lyvo' || action === 'images' || action === 'log') {
        await downloadLinkJobFile(action, id);
      }
    });
  }
  const rtbody = $("usageRetryTbody");
  if (rtbody && !rtbody.dataset.bound) {
    rtbody.dataset.bound = '1';
    rtbody.addEventListener('click', async (e) => {
      const btn = e.target.closest('button[data-rj]');
      if (!btn) return;
      const id = Number(btn.dataset.rj);
      if (!id) return;
      await openUsageJob(id);
    });
  }
  $("usageRefreshBtn")?.addEventListener('click', () => loadUsage());
  $("usageClearAllBtn")?.addEventListener('click', deleteAllJobs);
  $("usageRetryRefreshBtn")?.addEventListener('click', () => loadRetryLog());
  $("usageApplyBtn")?.addEventListener('click', () => renderUsage());
  $("usageResetBtn")?.addEventListener('click', () => {
    if ($("usageRange")) $("usageRange").value = 'all';
    if ($("usageStatus")) $("usageStatus").value = 'all';
    if ($("usageFrom")) $("usageFrom").value = '';
    if ($("usageTo")) $("usageTo").value = '';
    _syncUsageRangeInputs();
    renderUsage();
  });
  $("usageRange")?.addEventListener('change', () => { _syncUsageRangeInputs(); if ($("usageRange").value !== 'custom') renderUsage(); });
  $("usageStatus")?.addEventListener('change', () => renderUsage());
  _syncUsageRangeInputs();
}

async function pollLinkJob() {
  if (!state.linkJobId) return;
  try {
    const res = await fetch(`/api/link-jobs/${state.linkJobId}`);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Failed to load link job");
    const summary = data.summary || {};
    const jobStatus = String(data.status || "");
    const activeStatus = ["running", "pending", "queued"].includes(jobStatus);
    if (activeStatus) setLinkRunning(true, true);
    const total = Number(summary.total_rows || data.row_count || 0);
    const processed = Number(summary.processed || 0);
    const pct = total > 0 ? Math.min(100, Math.round((processed / total) * 100)) : (jobStatus === "done" ? 100 : 0);
    const phase = summary.phase;
    const retrying = jobStatus === "running" && String(phase || "").startsWith("retry");
    const retryTotal = Number(summary.retry_total || 0);
    const retryDone = Number(summary.retry_processed || 0);
    const retryPct = retryTotal > 0 ? Math.min(99, Math.round((retryDone / retryTotal) * 100)) : 0;
    let procLabel;
    if (jobStatus === "paused") {
      procLabel = `${t("linkPaused")} (${processed}/${total || "?"})`;
    } else if (phase === "pausing") {
      procLabel = t("linkPausing");
    } else if (phase === "cancelling") {
      procLabel = t("linkCancelling");
    } else if (phase === "resuming") {
      procLabel = t("linkResuming");
    } else if (retrying) {
      procLabel = retryTotal > 0 ? `${t("linkRetrying")} (${retryDone}/${retryTotal})` : t("linkRetrying");
    } else if (total > 0) {
      procLabel = `Processing: ${pct}% (${processed}/${total})`;
    } else {
      procLabel = (phase === 'parsing' || phase === 'uploaded' || phase === 'queued_parse') ? 'Processing: preparing file...' : `Processing: ${pct}% (${processed}/${total || '?'})`;
    }
    setLinkProcessProgress(retrying ? retryPct : pct, procLabel);
    $("linkJobStatus").textContent = `Job #${data.id} - ${jobStatus} (${processed}/${total})`;
    syncLinkControlButtons(jobStatus);
    if (activeStatus && !state.linkJobPoll) {
      state.linkJobPoll = setInterval(pollLinkJob, 1500);
    }

    const parts = [`ok: ${summary.ok ?? 0}`, `errors: ${summary.errors ?? 0}`];
    if (summary.avg_ms) parts.push(`avg ${Math.round(summary.avg_ms)}ms/row`);
    if (summary.concurrency) parts.push(`${summary.concurrency} workers`);
    if (summary.deduped) parts.push(`dedup: ${summary.deduped}`);
    if (summary.ai_requests != null) parts.push(`AI req: ${summary.ai_requests} (${summary.ai_rows ?? 0} rows, batch ${summary.ai_batch_size ?? '-'})`);
    if (summary.total_tokens) parts.push(`tokens: ${summary.total_tokens} (p${summary.prompt_tokens ?? 0}/c${summary.completion_tokens ?? 0})`);
    if (summary.estimated_cost_usd) parts.push(`cost: $${Number(summary.estimated_cost_usd).toFixed(6)}`);
    if (summary.output_xlsx) parts.push("Excel ready");
    if (summary.failed_items_total != null) parts.push(`${t("linkFailedItems")}: ${summary.failed_items_total}`);
    if (summary.retry_count) parts.push(`retries: ${summary.retry_count}`);

    syncLinkRetryButtons(data.status, summary);

    // ETA from the observed throughput of this job.
    let eta = "";
    const started = summary.started_at ? Date.parse(summary.started_at) : NaN;
    if (isFinite(started) && processed > 0 && processed < total) {
      const elapsed = Math.max(0, (Date.now() - started) / 1000);
      const perRow = elapsed / processed;
      eta = ` | ~${fmtDuration(perRow * (total - processed))} left`;
      parts.push(`${perRow.toFixed(1)}s/row`);
    }
    $("linkJobMeta").textContent = parts.join(" | ") + eta;

    // refresh rows table while running/done
    if (!state._linkRowsLastFetch || (Date.now() - state._linkRowsLastFetch) > 2000 || data.status === "done" || data.status === "cancelled") {
      loadLinkRows().catch(()=>{});
    }

    const ldel = $("linkDeleteBtn");
    if (ldel && state.linkJobId) ldel.classList.remove("hidden");

    // show download buttons whenever rows exist (even during running)
    if (state.linkJobId && (processed > 0 || data.status === "done" || data.status === "cancelled")) {
      $("linkExportBtn").classList.remove("hidden");
      if ($("linkExportLyvoBtn")) $("linkExportLyvoBtn").classList.remove("hidden");
      $("linkImagesBtn").classList.remove("hidden");
      $("linkLogBtn").classList.remove("hidden");
      $("linkExportBtn").onclick = () => downloadLinkJobFile('excel');
      if ($("linkExportLyvoBtn")) $("linkExportLyvoBtn").onclick = () => downloadLinkJobFile('lyvo');
      $("linkImagesBtn").onclick = () => downloadLinkJobFile('images');
      $("linkLogBtn").onclick = () => downloadLinkJobFile('log');
    }

    if (jobStatus === "done" || jobStatus === "cancelled" || jobStatus === "paused") {
      if (state.linkJobPoll) { clearInterval(state.linkJobPoll); state.linkJobPoll = null; }
      setLinkRunning(false);
      if (jobStatus === "done") {
        setLinkProcessProgress(100, `Processing: 100% (${processed}/${total || processed})`);
      }
      loadLinkRows().catch(()=>{});
      if (jobStatus === "paused") {
        setStatus(t("linkPaused"));
        toast(t("linkPaused"), "info");
        if ($("linkJobMeta")) $("linkJobMeta").textContent = `${t("linkPaused")} (${processed}/${total || "?"})`;
      } else if (jobStatus === "cancelled") {
        state.linkRetryInFlight = false;
        setStatus(t("linkCancelled"));
        toast(t("linkCancelled"), "info");
      } else if (state.linkRetryInFlight) {
        state.linkRetryInFlight = false;
        setStatus(t("linkRetryDone"));
        toast(t("linkRetryDone"), "success");
      } else {
        setStatus("Link import done.");
        toast("Link import done", "success");
      }
      syncLinkControlButtons(jobStatus);
      syncLinkRetryButtons(jobStatus, summary);
    } else if (jobStatus === "error") {
      if (state.linkJobPoll) { clearInterval(state.linkJobPoll); state.linkJobPoll = null; }
      state.linkRetryInFlight = false;
      setLinkRunning(false);
      $("linkJobMeta").textContent = `error: ${summary.error || 'unknown'}`;
      setStatus(t("statusError"));
      syncLinkControlButtons("error");
      syncLinkRetryButtons("error", summary);
    }
  } catch (err) {
    console.warn(err);
  }
}

async function cancelLinkJob() {
  if (!state.linkJobId) return;
  const btn = $("linkCancelBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch(`/api/link-jobs/${state.linkJobId}/cancel`, { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Cancel failed");
    $("linkJobStatus").textContent = data.status === "cancelled" ? t("linkCancelled") : t("linkCancelling");
    setStatus(data.status === "cancelled" ? t("linkCancelled") : t("linkCancelling"));
    if (data.status === "cancelled") {
      if (state.linkJobPoll) { clearInterval(state.linkJobPoll); state.linkJobPoll = null; }
      await pollLinkJob();
    } else if (!state.linkJobPoll) {
      state.linkJobPoll = setInterval(pollLinkJob, 800);
    }
  } catch (err) {
    toast(err.message || "Cancel failed", "error");
    if (btn) btn.disabled = false;
  }
}

// ---------------------------------------------------------------------------
// Website Import
// ---------------------------------------------------------------------------

function setWebRunning(on, allowCancel = true) {
  state.webRunning = !!on;
  const start = $("webStartBtn");
  const discover = $("webDiscoverBtn");
  const cancel = $("webCancelBtn");
  const pause = $("webPauseBtn");
  const resume = $("webResumeBtn");
  const useAi = $("webUseAi");
  const useDisc = $("webUseDiscovered");
  if (start) start.disabled = !!on;
  if (discover) discover.disabled = !!on || state.webDiscovering;
  if (useAi) useAi.disabled = !!on;
  if (useDisc) useDisc.disabled = !!on;
  if (cancel) {
    cancel.classList.toggle("hidden", !(on && allowCancel));
    cancel.disabled = false;
  }
  if (pause) {
    pause.classList.toggle("hidden", !(on && allowCancel));
    pause.disabled = false;
  }
  if (resume) resume.classList.add("hidden");
}

function syncWebControlButtons(status) {
  const st = String(status || "");
  const active = ["running", "pending", "queued"].includes(st);
  const paused = st === "paused";
  const hasJob = !!state.webJobId;
  const pause = $("webPauseBtn");
  if (pause) {
    pause.classList.toggle("hidden", !(hasJob && active));
    pause.disabled = !(hasJob && active);
  }
  const cancel = $("webCancelBtn");
  if (cancel) {
    cancel.classList.toggle("hidden", !(hasJob && (active || paused)));
    cancel.disabled = false;
  }
  const resume = $("webResumeBtn");
  if (resume) {
    const canResume = hasJob && ["paused", "cancelled", "error"].includes(st);
    resume.classList.toggle("hidden", !canResume);
    resume.disabled = !canResume;
  }
}

function setWebProcessProgress(pct, label) {
  const bar = $("webJobBar");
  const txt = $("webProcessLabel");
  if (bar) bar.style.width = Math.max(0, Math.min(100, pct)) + "%";
  if (txt) txt.textContent = label || `Processing: ${Math.round(pct)}%`;
}

function setWebOutputButtons(show) {
  ["webExportBtn", "webExportLyvoBtn", "webImagesBtn", "webLogBtn"].forEach((id) => {
    const el = $(id);
    if (el) el.classList.toggle("hidden", !show);
  });
}

function syncWebRetryButtons(dataStatus, summary) {
  const failedCount = Number((summary || {}).failed_items_total || 0);
  const idle = !state.webRunning && !["running", "pending", "queued", "paused"].includes(String(dataStatus || ""));
  const retryBtn = $("webRetryBtn");
  if (retryBtn) {
    const canRetry = idle && dataStatus === "done" && failedCount > 0 && !!state.webJobId;
    retryBtn.classList.toggle("hidden", !canRetry);
    retryBtn.disabled = !canRetry;
    if (canRetry) retryBtn.textContent = `${t("linkRetryJob")} (${failedCount})`;
  }
  const fullBtn = $("webRetryFullBtn");
  if (fullBtn) {
    const canFull = idle && !!state.webJobId && ["done", "cancelled", "error"].includes(String(dataStatus || ""));
    fullBtn.classList.toggle("hidden", !canFull);
    fullBtn.disabled = !canFull;
  }
}

function updateWebSelectAllState() {
  const sa = $("webSelectAll");
  if (!sa) return;
  const total = Array.isArray(state.webPreview && state.webPreview.products) ? state.webPreview.products.length : 0;
  const picked = state.webPreviewSelected ? state.webPreviewSelected.size : 0;
  sa.checked = total > 0 && picked === total;
  sa.indeterminate = picked > 0 && picked < total;
}

function renderWebPreview() {
  const data = state.webPreview;
  const card = $("webPreviewCard");
  const body = $("webPreviewBody");
  if (!data || !card || !body) return;
  card.classList.remove("hidden");
  const products = Array.isArray(data.products) ? data.products : [];
  const meta = $("webPreviewMeta");
  if (meta) {
    const bits = [
      `${t("websitePlatform")}: ${data.platform || "-"}`,
      `${t("websiteDiscoveredTotal")}: ${data.total ?? products.length}`,
      `${t("websiteCurrency")}: ${data.currency || "-"}`,
      `${data.duration_ms ?? 0}ms`,
    ];
    if (Array.isArray(data.sources) && data.sources.length) bits.push(`${t("websiteSources")}: ${data.sources.join(", ")}`);
    if (data.truncated) bits.push(`displayed ${products.length}`);
    meta.textContent = bits.join(" · ");
  }
  const expBtn = $("webExportPreviewBtn");
  if (expBtn) expBtn.classList.toggle("hidden", !products.length);
  const expLyvoBtn = $("webExportPreviewLyvoBtn");
  if (expLyvoBtn) expLyvoBtn.classList.toggle("hidden", !products.length);
  const warn = $("webPreviewWarnings");
  if (warn) {
    const parts = [];
    if (Array.isArray(data.warnings) && data.warnings.length) parts.push(data.warnings.join(" · "));
    warn.textContent = parts.join(" · ");
  }
  if (!products.length) {
    body.innerHTML = `<tr><td colspan="8" class="empty">${esc(t("websiteNoProducts"))}</td></tr>`;
    updateWebSelectAllState();
    return;
  }
  body.innerHTML = products.map((p, i) => {
    const checked = state.webPreviewSelected && state.webPreviewSelected.has(i) ? "checked" : "";
    const img = p.image
      ? `<img src="${esc(p.image)}" alt="" style="width:44px;height:44px;object-fit:cover;border-radius:6px;border:1px solid #ddd;background:#f7f7f7" loading="lazy" onerror="this.style.display='none'" />`
      : `<span class="muted small">-</span>`;
    const url = String(p.url || "");
    const name = p.name || url;
    const price = p.price != null ? `${esc(p.price)} ${esc(p.currency || data.currency || "")}` : '<span class="muted">-</span>';
    const salePrice = p.sale_price != null ? `${esc(p.sale_price)} ${esc(p.currency || data.currency || "")}` : '<span class="muted">-</span>';
    const qty = p.quantity != null ? esc(p.quantity) : '<span class="muted">-</span>';
    return `<tr>
      <td><input type="checkbox" data-web-idx="${i}" ${checked} /></td>
      <td>${img}</td>
      <td style="max-width:320px;white-space:normal" title="${esc(name)}">${esc(name)}</td>
      <td style="white-space:nowrap">${price}</td>
      <td style="white-space:nowrap">${salePrice}</td>
      <td>${qty}</td>
      <td>${stockStatusCell(p.stock_status)}</td>
      <td style="max-width:360px;white-space:normal"><a href="${esc(url)}" target="_blank" rel="noopener">${esc(url)}</a></td>
    </tr>`;
  }).join("");
  updateWebSelectAllState();
}

async function exportWebPreview(template = "standard") {
  const data = state.webPreview;
  const products = Array.isArray(data && data.products) ? data.products : [];
  if (!products.length) {
    toast(t("websiteNoProducts"), "error");
    return;
  }
  const isLyvo = String(template || "").toLowerCase() === "lyvo";
  const btn = $(isLyvo ? "webExportPreviewLyvoBtn" : "webExportPreviewBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch("/api/website-import/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: data.url || state.webPreviewInput || "",
        platform: data.platform || null,
        template: isLyvo ? "lyvo" : "standard",
        products,
      }),
    });
    if (!res.ok) {
      let msg = t("statusError");
      try {
        const j = await res.json();
        msg = j.detail || msg;
      } catch {}
      throw new Error(msg);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = isLyvo ? "discovered_products_lyvo.xlsx" : "discovered_products.xlsx";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    toast(t("websiteExportPreviewDone"), "success");
  } catch (err) {
    toast(err.message || t("statusError"), "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function discoverWebsite() {
  if (state.webDiscovering || state.webRunning) return;
  const urlEl = $("webUrl");
  const url = String((urlEl && urlEl.value) || "").trim();
  if (!url) { toast(t("websiteUrlRequired"), "error"); return; }
  state.webDiscovering = true;
  const btn = $("webDiscoverBtn");
  if (btn) { btn.disabled = true; btn.textContent = t("websiteDiscovering"); }
  setStatus(t("websiteDiscovering"));
  try {
    const limit = Math.max(0, Number(($("webLimit") && $("webLimit").value) || 0) || 0);
    const res = await fetch("/api/website-import/discover", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, limit }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("statusError"));
    state.webPreview = data;
    state.webPreviewInput = url;
    const prods = Array.isArray(data.products) ? data.products : [];
    state.webPreviewSelected = new Set(prods.map((_, i) => i));
    renderWebPreview();
    if (!prods.length) {
      toast(t("websiteNoProducts"), "error");
    } else {
      const msg = `${t("websitePreviewTitle")}: ${data.total ?? prods.length} (${data.platform || "generic"})`;
      setStatus(msg);
      toast(msg, "success");
    }
  } catch (err) {
    toast(err.message || t("statusError"), "error");
    setStatus(t("statusError"));
  } finally {
    state.webDiscovering = false;
    if (btn) { btn.disabled = state.webRunning; btn.textContent = t("websiteDiscoverBtn"); }
  }
}

async function startWebsiteJob() {
  if (state.webRunning) return;
  const url = String(($("webUrl") && $("webUrl").value) || "").trim();
  const limit = Math.max(0, Number(($("webLimit") && $("webLimit").value) || 0) || 0);
  const useAi = !!($("webUseAi") && $("webUseAi").checked);
  const useDiscovered = !!($("webUseDiscovered") && $("webUseDiscovered").checked);
  const preview = state.webPreview;
  const samePreview = !!(preview && state.webPreviewInput && state.webPreviewInput === url);
  let selectedProducts = [];
  let previewPlatform = null;
  if (samePreview && Array.isArray(preview.products) && preview.products.length) {
    selectedProducts = preview.products.filter((_, i) => state.webPreviewSelected.has(i));
    previewPlatform = preview.platform || null;
  }
  if (!url && !selectedProducts.length) { toast(t("websiteUrlRequired"), "error"); return; }
  if (samePreview && preview.products && preview.products.length && !selectedProducts.length) {
    toast(t("websiteSelectOne"), "error");
    return;
  }
  if (useAi && !(await aiProviderReady())) toast(t("aiNotConfigured"), "error");
  state.webRunning = true;
  state.webRetryInFlight = false;
  setWebRunning(true, true);
  setWebProcessProgress(0, "Processing: 0%");
  $("webJobMeta").textContent = "";
  $("webJobStatus").textContent = "";
  setWebOutputButtons(false);
  if ($("webRetryBtn")) $("webRetryBtn").classList.add("hidden");
  if ($("webRetryFullBtn")) $("webRetryFullBtn").classList.add("hidden");
  if ($("webDeleteBtn")) $("webDeleteBtn").classList.add("hidden");
  try {
    const payload = {
      url,
      limit,
      use_ai: useAi,
      website_mode: useDiscovered ? "discovered" : "fallback",
      discovered_only: useDiscovered,
    };
    if (selectedProducts.length) {
      payload.products = selectedProducts;
      payload.platform = previewPlatform;
    }
    const res = await fetch("/api/website-import/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("statusError"));
    state.webJobId = data.job_id;
    try { localStorage.setItem("muraqib_web_job_id", String(data.job_id)); } catch {}
    state.webRowsOffset = 0;
    state.webRowsLimit = 20;
    state.webRowsTotal = 0;
    state._webRowsLastFetch = 0;
    const body = $("webRowsBody");
    if (body) body.innerHTML = `<tr><td colspan="14" class="empty">${esc(t("loading") || "Loading...")}</td></tr>`;
    $("webJobStatus").textContent = `Job #${data.job_id} queued`;
    $("webJobMeta").textContent = `${t("websiteDiscoveredTotal")}: ${data.discovered_total ?? data.total_rows ?? "?"} | ${t("websitePlatform")}: ${data.platform || "-"} | ai=${useAi ? "on" : "off"} | ${t(useDiscovered ? "websiteModeDirect" : "websiteModeFallback")}`;
    setStatus(t("websiteStarted"));
    toast(t("websiteStarted"), "info");
    if (state.webJobPoll) { clearInterval(state.webJobPoll); state.webJobPoll = null; }
    await pollWebJob();
    if (state.webRunning && !state.webJobPoll) state.webJobPoll = setInterval(pollWebJob, 1500);
  } catch (err) {
    state.webRunning = false;
    setWebRunning(false);
    toast(err.message || t("statusError"), "error");
    setStatus(t("statusError"));
  }
}

function webRowFailuresCell(r) {
  return renderRowFailures(r, state.webRunning);
}

async function loadWebRows() {
  if (!state.webJobId) return;
  state._webRowsLastFetch = Date.now();
  const offset = state.webRowsOffset || 0;
  const limit = state.webRowsLimit || 20;
  let res, data;
  try {
    res = await fetch(`/api/link-jobs/${state.webJobId}/rows?offset=${offset}&limit=${limit}`);
    data = await res.json().catch(() => ({}));
  } catch (e) {
    const body = $("webRowsBody");
    if (body) body.innerHTML = `<tr><td colspan="14" class="empty">Failed to load rows (is server running?)</td></tr>`;
    return;
  }
  if (!res.ok) {
    const body = $("webRowsBody");
    if (body) body.innerHTML = `<tr><td colspan="14" class="empty">${esc(data.detail || "Failed to load rows")}</td></tr>`;
    return;
  }
  const allRows = data.rows || [];
  const total = Number(data.total != null ? data.total : allRows.length);
  const rows = (data.total != null) ? allRows : allRows.slice(offset, offset + limit);
  state.webRowsTotal = total;
  const body = $("webRowsBody");
  if (!body) return;
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="14" class="empty">${esc(t("noData"))}</td></tr>`;
  } else {
    body.innerHTML = rows.map((r) => {
      let imgUrl = r.image_url || "";
      if (!imgUrl && Array.isArray(r.downloaded_images) && r.downloaded_images.length) {
        const first = r.downloaded_images[0];
        const name = (first && typeof first === "object") ? (first.name || (first.path || "").split(/[\\/]/).pop()) : String(first || "").split(/[\\/]/).pop();
        if (name) imgUrl = `/api/link-jobs/${state.webJobId}/image?name=${encodeURIComponent(name)}`;
      }
      const img = imgUrl
        ? `<img src="${esc(imgUrl)}" alt="" style="width:48px;height:48px;object-fit:cover;border-radius:6px;border:1px solid #ddd;background:#f7f7f7" loading="lazy" onerror="this.style.display='none'" />`
        : `<span class="muted small">-</span>`;
      const url = String(r.source_url || "");
      const urlCell = url
        ? `<a href="${esc(url)}" target="_blank" rel="noopener" title="${esc(url)}" style="display:inline-block;max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:middle">${esc(url.replace(/^https?:\/\/(www\.)?/i, ""))}</a>`
        : `<span class="muted">-</span>`;
      const nameAr = esc(r.name_ar || "");
      const nameEn = esc(r.name_en || "");
      const descAr = esc((r.desc_ar || "").slice(0, 140));
      const descEn = esc((r.desc_en || "").slice(0, 140));
      const status = esc(r.status || "");
      const sku = esc(r.sku || "");
      const failuresCell = webRowFailuresCell(r);
      return `<tr>
        <td>${img}</td>
        <td>${sku}</td>
        <td>${urlCell}</td>
        <td title="${nameAr}">${nameAr || '<span class="muted">-</span>'}</td>
        <td title="${nameEn}">${nameEn || '<span class="muted">-</span>'}</td>
        <td title="${esc(r.desc_ar || "")}" style="max-width:240px;white-space:normal">${descAr || '<span class="muted">-</span>'}</td>
        <td title="${esc(r.desc_en || "")}" style="max-width:240px;white-space:normal">${descEn || '<span class="muted">-</span>'}</td>
        <td>${r.price != null ? esc(r.price) : '<span class="muted">-</span>'}</td>
        <td>${r.sale_price != null ? esc(r.sale_price) : '<span class="muted">-</span>'}</td>
        <td>${r.page_price != null ? esc(r.page_price) : '<span class="muted">-</span>'}</td>
        <td>${r.quantity != null ? esc(r.quantity) : '<span class="muted">-</span>'}</td>
        <td>${stockStatusCell(r.stock_status)}</td>
        <td>${status}</td>
        <td style="min-width:150px">${failuresCell}</td>
      </tr>`;
    }).join("");
  }
  const meta = $("webRowsMeta");
  const pageInfo = $("webPageInfo");
  const from = total ? offset + 1 : 0;
  const to = Math.min(offset + rows.length, total);
  if (meta) meta.textContent = total ? `${from}-${to} / ${total}` : "";
  if (pageInfo) pageInfo.textContent = total ? `${Math.floor(offset / limit) + 1} / ${Math.max(1, Math.ceil(total / limit))}` : "";
  const prev = $("webPrevBtn"); const next = $("webNextBtn");
  if (prev) prev.disabled = offset <= 0;
  if (next) next.disabled = (offset + limit) >= total;
}

async function pollWebJob() {
  if (!state.webJobId) return;
  try {
    const res = await fetch(`/api/link-jobs/${state.webJobId}`);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Failed to load website job");
    const summary = data.summary || {};
    const status = String(data.status || "");
    const isActive = ["running", "pending", "queued"].includes(status);
    const phase = summary.phase;
    const retrying = status === "running" && String(phase || "").startsWith("retry");
    if (isActive) setWebRunning(true, true);
    const total = Number(summary.total_rows || data.row_count || 0);
    const processed = Number(summary.processed || 0);
    const pct = total > 0 ? Math.min(100, Math.round((processed / total) * 100)) : (status === "done" ? 100 : 0);
    const retryTotal = Number(summary.retry_total || 0);
    const retryDone = Number(summary.retry_processed || 0);
    const retryPct = retryTotal > 0 ? Math.min(99, Math.round((retryDone / retryTotal) * 100)) : 0;
    let procLabel;
    if (status === "paused") {
      procLabel = `${t("linkPaused")} (${processed}/${total || "?"})`;
    } else if (phase === "pausing") {
      procLabel = t("linkPausing");
    } else if (phase === "cancelling") {
      procLabel = t("linkCancelling");
    } else if (phase === "resuming") {
      procLabel = t("linkResuming");
    } else if (retrying) {
      procLabel = retryTotal > 0 ? `${t("linkRetrying")} (${retryDone}/${retryTotal})` : t("linkRetrying");
    } else if (total > 0) {
      procLabel = `Processing: ${pct}% (${processed}/${total})`;
    } else {
      procLabel = (phase === "parsing" || phase === "uploaded" || phase === "queued_parse") ? "Processing: preparing file..." : `Processing: ${pct}% (${processed}/${total || "?"})`;
    }
    setWebProcessProgress(retrying ? retryPct : pct, procLabel);
    $("webJobStatus").textContent = `Job #${data.id} - ${status} (${processed}/${total})`;
    syncWebControlButtons(status);

    const parts = [];
    if (summary.site_url) parts.push(summary.site_url);
    if (summary.platform) parts.push(`${t("websitePlatform")}: ${summary.platform}`);
    if (summary.website_mode) {
      parts.push(t(summary.website_mode === "discovered" ? "websiteModeDirect" : "websiteModeFallback"));
    }
    parts.push(`ok: ${summary.ok ?? 0}`, `errors: ${summary.errors ?? 0}`);
    if (summary.avg_ms) parts.push(`avg ${Math.round(summary.avg_ms)}ms/row`);
    if (summary.deduped) parts.push(`dedup: ${summary.deduped}`);
    if (summary.ai_requests) parts.push(`AI req: ${summary.ai_requests}`);
    if (summary.total_tokens) parts.push(`tokens: ${summary.total_tokens}`);
    if (summary.output_xlsx) parts.push("Excel ready");
    if (summary.failed_items_total != null) parts.push(`${t("linkFailedItems")}: ${summary.failed_items_total}`);
    if (summary.retry_count) parts.push(`retries: ${summary.retry_count}`);
    $("webJobMeta").textContent = parts.join(" | ");

    syncWebRetryButtons(status, summary);

    if (!state._webRowsLastFetch || (Date.now() - state._webRowsLastFetch) > 2000 || status === "done" || status === "cancelled" || status === "paused" || status === "error") {
      loadWebRows().catch(() => {});
    }

    const hasOutput = !!state.webJobId && (processed > 0 || status === "done" || status === "cancelled" || status === "paused");
    setWebOutputButtons(hasOutput);
    const wdel = $("webDeleteBtn");
    if (wdel && state.webJobId) wdel.classList.remove("hidden");

    if (isActive && !state.webJobPoll) {
      state.webJobPoll = setInterval(pollWebJob, 1500);
    }

    if (status === "done" || status === "cancelled" || status === "paused") {
      if (state.webJobPoll) { clearInterval(state.webJobPoll); state.webJobPoll = null; }
      setWebRunning(false);
      if (status === "done") {
        setWebProcessProgress(100, `Processing: 100% (${processed}/${total || processed})`);
      }
      loadWebRows().catch(() => {});
      if (status === "paused") {
        setStatus(t("linkPaused"));
        toast(t("linkPaused"), "info");
        if ($("webJobMeta")) $("webJobMeta").textContent = `${t("linkPaused")} (${processed}/${total || "?"})`;
      } else {
        setWebOutputButtons(true);
        if (status === "cancelled") {
          state.webRetryInFlight = false;
          setStatus(t("linkCancelled"));
          toast(t("linkCancelled"), "info");
        } else if (state.webRetryInFlight) {
          state.webRetryInFlight = false;
          setStatus(t("linkRetryDone"));
          toast(t("linkRetryDone"), "success");
        } else {
          setStatus(t("websiteDone"));
          toast(t("websiteDone"), "success");
        }
      }
      syncWebControlButtons(status);
      syncWebRetryButtons(status, summary);
    } else if (status === "error") {
      if (state.webJobPoll) { clearInterval(state.webJobPoll); state.webJobPoll = null; }
      state.webRetryInFlight = false;
      setWebRunning(false);
      $("webJobMeta").textContent = `error: ${summary.error || "unknown"}`;
      setStatus(t("statusError"));
      syncWebControlButtons("error");
      syncWebRetryButtons("error", summary);
    }
  } catch (err) {
    console.warn(err);
  }
}

async function retryWebJob(scope = "job", rowIndex = null) {
  if (!state.webJobId || state.webRunning) return;
  if (scope === "full" && !window.confirm(t("linkRetryFullConfirm"))) return;
  const url = scope === "full"
    ? `/api/link-jobs/${state.webJobId}/retry-full`
    : (scope === "row"
      ? `/api/link-jobs/${state.webJobId}/rows/${encodeURIComponent(rowIndex)}/retry`
      : `/api/link-jobs/${state.webJobId}/retry`);
  try {
    const res = await fetch(url, { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("linkRetryFailed"));
    state.webRetryInFlight = true;
    setWebRunning(true, true);
    const queuedMsg = scope === "full" ? t("linkRetrying") : t("linkRetryQueued");
    setStatus(queuedMsg);
    toast(queuedMsg, "info");
    if (state.webJobPoll) { clearInterval(state.webJobPoll); state.webJobPoll = null; }
    await pollWebJob();
    if (state.webRunning && !state.webJobPoll) state.webJobPoll = setInterval(pollWebJob, 1200);
  } catch (err) {
    state.webRetryInFlight = false;
    toast(err.message || t("linkRetryFailed"), "error");
  }
}

async function pauseWebsiteJob() {
  if (!state.webJobId) return;
  const btn = $("webPauseBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch(`/api/link-jobs/${state.webJobId}/pause`, { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("linkPauseFailed"));
    setStatus(t("linkPausing"));
    const st = $("webJobStatus"); if (st) st.textContent = t("linkPausing");
    if (state.webJobPoll) { clearInterval(state.webJobPoll); state.webJobPoll = null; }
    await pollWebJob();
    if (state.webRunning && !state.webJobPoll) state.webJobPoll = setInterval(pollWebJob, 800);
  } catch (err) {
    toast(err.message || t("linkPauseFailed"), "error");
    if (btn) btn.disabled = false;
  }
}

async function resumeWebsiteJob() {
  if (!state.webJobId) return;
  const btn = $("webResumeBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch(`/api/link-jobs/${state.webJobId}/resume`, { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || t("linkResumeFailed"));
    state.webRetryInFlight = false;
    setWebRunning(true, true);
    setStatus(t("linkResuming"));
    toast(t("linkResuming"), "info");
    if (state.webJobPoll) { clearInterval(state.webJobPoll); state.webJobPoll = null; }
    await pollWebJob();
    if (state.webRunning && !state.webJobPoll) state.webJobPoll = setInterval(pollWebJob, 1500);
  } catch (err) {
    toast(err.message || t("linkResumeFailed"), "error");
  }
}

async function cancelWebsiteJob() {
  if (!state.webJobId) return;
  const btn = $("webCancelBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch(`/api/link-jobs/${state.webJobId}/cancel`, { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Cancel failed");
    $("webJobStatus").textContent = data.status === "cancelled" ? t("linkCancelled") : t("linkCancelling");
    setStatus(data.status === "cancelled" ? t("linkCancelled") : t("linkCancelling"));
    if (data.status === "cancelled") {
      if (state.webJobPoll) { clearInterval(state.webJobPoll); state.webJobPoll = null; }
      await pollWebJob();
    } else if (!state.webJobPoll) {
      state.webJobPoll = setInterval(pollWebJob, 800);
    }
  } catch (err) {
    toast(err.message || "Cancel failed", "error");
    if (btn) btn.disabled = false;
  }
}

/* ---------------- Template Transfer (نقل بيانات لقالب) ---------------- */

function ttNormHeader(value) {
  return String(value ?? "").trim().toLowerCase().replace(/[\s_\-]+/g, "");
}

function ttErrorText(detail) {
  const code = String(detail || "").trim();
  if (!code) return t("templateError");
  const pack = I18N[state.lang] || I18N.ar;
  const key = "ttErr_" + code;
  if (pack[key]) return pack[key];
  if (I18N.ar[key]) return I18N.ar[key];
  return code;
}

function ttHasMapping() {
  return !!state.ttInspect && Object.keys(state.ttMapping || {}).length > 0;
}

function ttMappingPayload() {
  return Object.entries(state.ttMapping || {}).map(([target, source]) => ({
    target: Number(target),
    source: Number(source),
  }));
}

function ttSignature() {
  if (!state.ttInspect) return "";
  const src = state.ttInspect.source || {};
  const tpl = state.ttInspect.template || {};
  const mapping = Object.entries(state.ttMapping || {})
    .sort((a, b) => Number(a[0]) - Number(b[0]))
    .map(([k, v]) => `${k}:${v}`)
    .join(",");
  return `${src.sheet}|${src.header_row}|${tpl.sheet}|${tpl.header_row}|${mapping}`;
}

function ttColumnLabel(col, isSource) {
  const header = String((col && col.header) || "").trim();
  const fallback = t(isSource ? "templateSourceColumnN" : "templateColumnN").replace("{n}", String(col.index));
  return `${col.letter || ""} — ${header || fallback}`;
}

function ttValueText(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "object") { try { return JSON.stringify(value); } catch { return String(value); } }
  return String(value);
}

function ttUpdateButtons() {
  const hasMap = ttHasMapping();
  const previewBtn = $("ttPreviewBtn");
  if (previewBtn) previewBtn.disabled = state.ttBusy || !hasMap;
  const exportBtn = $("ttExportBtn");
  if (exportBtn) {
    const fresh = !!state.ttPreview && state.ttPreviewSig === ttSignature();
    exportBtn.disabled = state.ttBusy || !hasMap || !fresh;
  }
}

function ttRenderMappingMeta() {
  const meta = $("ttMappingMeta");
  if (!meta || !state.ttInspect) return;
  const total = ((state.ttInspect.template && state.ttInspect.template.columns) || []).length;
  const mapped = Object.keys(state.ttMapping || {}).length;
  meta.textContent = t("templateMappedCount").replace("{mapped}", String(mapped)).replace("{total}", String(total));
  ttUpdateButtons();
}

function ttInvalidatePreview() {
  state.ttPreview = null;
  state.ttPreviewSig = null;
  const card = $("ttPreviewCard");
  if (card) card.classList.add("hidden");
  ttUpdateButtons();
}

function ttResetInspection() {
  state.ttReqSeq += 1;
  state.ttInspect = null;
  state.ttMapping = {};
  state.ttPreview = null;
  state.ttPreviewSig = null;
  state.ttBusy = false;
  const config = $("ttConfigCard");
  if (config) config.classList.add("hidden");
  const preview = $("ttPreviewCard");
  if (preview) preview.classList.add("hidden");
  if ($("ttStatus")) $("ttStatus").textContent = "";
  if ($("ttActionStatus")) $("ttActionStatus").textContent = "";
  if ($("ttInspectBtn")) $("ttInspectBtn").disabled = false;
  ttUpdateButtons();
}

function ttOnFileChange(side, input) {
  const file = (input.files && input.files[0]) || null;
  if (side === "source") {
    state.ttSourceFile = file;
    if ($("ttSourceName")) $("ttSourceName").textContent = file ? file.name : ".xlsx / .xlsm";
  } else {
    state.ttTemplateFile = file;
    if ($("ttTemplateName")) $("ttTemplateName").textContent = file ? file.name : ".xlsx / .xlsm";
  }
  ttResetInspection();
  if (state.ttSourceFile && state.ttTemplateFile) inspectTemplateTransfer().catch(() => {});
}

function ttInspectFormData() {
  const fd = new FormData();
  fd.append("source_file", state.ttSourceFile, state.ttSourceFile.name);
  fd.append("template_file", state.ttTemplateFile, state.ttTemplateFile.name);
  if (state.ttInspect) {
    const ss = $("ttSourceSheet"), ts = $("ttTemplateSheet");
    const sr = $("ttSourceHeaderRow"), tr = $("ttTemplateHeaderRow");
    if (ss && ss.value) fd.append("source_sheet", ss.value);
    if (ts && ts.value) fd.append("template_sheet", ts.value);
    if (sr && sr.value) fd.append("source_header_row", sr.value);
    if (tr && tr.value) fd.append("template_header_row", tr.value);
  }
  return fd;
}

function ttRequestFormData(extra) {
  const fd = new FormData();
  fd.append("source_file", state.ttSourceFile, state.ttSourceFile.name);
  fd.append("template_file", state.ttTemplateFile, state.ttTemplateFile.name);
  if (state.ttInspect) {
    fd.append("source_sheet", state.ttInspect.source.sheet || "");
    fd.append("source_header_row", String(state.ttInspect.source.header_row || 1));
    fd.append("template_sheet", state.ttInspect.template.sheet || "");
    fd.append("template_header_row", String(state.ttInspect.template.header_row || 1));
  }
  Object.entries(extra || {}).forEach(([k, v]) => {
    if (v !== undefined && v !== null) fd.append(k, String(v));
  });
  return fd;
}

function renderTTSelectors() {
  if (!state.ttInspect) return;
  const src = state.ttInspect.source || {};
  const tpl = state.ttInspect.template || {};
  const fill = (id, names, selected) => {
    const sel = $(id);
    if (!sel) return;
    sel.innerHTML = (names || []).map((name) => `<option value="${esc(name)}">${esc(name)}</option>`).join("");
    if (selected) sel.value = selected;
  };
  fill("ttSourceSheet", src.sheets || [], src.sheet);
  fill("ttTemplateSheet", tpl.sheets || [], tpl.sheet);
  if ($("ttSourceHeaderRow")) $("ttSourceHeaderRow").value = src.header_row || 1;
  if ($("ttTemplateHeaderRow")) $("ttTemplateHeaderRow").value = tpl.header_row || 1;
}

function renderTTInspectMeta() {
  if (!state.ttInspect) return;
  const src = state.ttInspect.source || {};
  const tpl = state.ttInspect.template || {};
  const meta = $("ttInspectMeta");
  if (!meta) return;
  const srcCols = (src.columns || []).length;
  const tplCols = (tpl.columns || []).length;
  meta.textContent = `${t("templateSourceInfo")
    .replace("{sheet}", src.sheet || "")
    .replace("{cols}", String(srcCols))
    .replace("{rows}", String(src.max_row || 0))} · ${t("templateTargetInfo")
    .replace("{sheet}", tpl.sheet || "")
    .replace("{cols}", String(tplCols))}`;
}

function renderTTMapping() {
  const body = $("ttMappingBody");
  if (!body) return;
  if (!state.ttInspect) {
    body.innerHTML = `<tr><td colspan="2" class="empty">${esc(t("noData"))}</td></tr>`;
    ttRenderMappingMeta();
    return;
  }
  const srcCols = (state.ttInspect.source && state.ttInspect.source.columns) || [];
  const tplCols = (state.ttInspect.template && state.ttInspect.template.columns) || [];
  if (!tplCols.length) {
    body.innerHTML = `<tr><td colspan="2" class="empty">${esc(t("noData"))}</td></tr>`;
    ttRenderMappingMeta();
    return;
  }
  const srcOptions = srcCols.map((c) => `<option value="${c.index}">${esc(ttColumnLabel(c, true))}</option>`).join("");
  body.innerHTML = tplCols.map((col) => {
    const selected = state.ttMapping && state.ttMapping[col.index] ? String(state.ttMapping[col.index]) : "";
    const options = `<option value="">${esc(t("templateLeaveUnmapped"))}</option>` + srcOptions;
    const targetText = String((col && col.header) || "").trim() || t("templateColumnN").replace("{n}", String(col.index));
    return `<tr>
      <td><span class="badge mono">${esc(col.letter || col.index)}</span> ${esc(targetText)}</td>
      <td><select class="pill select tt-map-select" data-tt-target="${col.index}">${options}</select></td>
    </tr>`;
  }).join("");
  body.querySelectorAll("select[data-tt-target]").forEach((sel) => {
    const key = Number(sel.dataset.ttTarget);
    sel.value = state.ttMapping && state.ttMapping[key] ? String(state.ttMapping[key]) : "";
  });
  ttRenderMappingMeta();
}

function autoMapTemplateTransfer(showEmptyToast) {
  if (!state.ttInspect) return;
  const srcCols = (state.ttInspect.source && state.ttInspect.source.columns) || [];
  const tplCols = (state.ttInspect.template && state.ttInspect.template.columns) || [];
  const byName = new Map();
  srcCols.forEach((c) => {
    const key = ttNormHeader(c.header);
    if (key && !byName.has(key)) byName.set(key, c.index);
  });
  const mapping = {};
  tplCols.forEach((c) => {
    const key = ttNormHeader(c.header);
    if (key && byName.has(key)) mapping[c.index] = byName.get(key);
  });
  state.ttMapping = mapping;
  ttInvalidatePreview();
  renderTTMapping();
  if (showEmptyToast && !Object.keys(mapping).length) toast(t("templateAutoMapNone"), "info");
}

function renderTTPresetOptions() {
  const sel = $("ttPresetSelect");
  if (!sel) return;
  const current = sel.value;
  const opts = [`<option value="">${esc(t("templatePresetPlaceholder"))}</option>`]
    .concat((state.ttPresets || []).map((p) => `<option value="${p.id}">${esc(p.name)}</option>`));
  sel.innerHTML = opts.join("");
  if (current && (state.ttPresets || []).some((p) => String(p.id) === String(current))) {
    sel.value = current;
  }
}

function renderTTPreview() {
  const head = $("ttPreviewHead");
  const body = $("ttPreviewBody");
  const meta = $("ttPreviewMeta");
  const warningsEl = $("ttPreviewWarnings");
  if (!head || !body) return;
  const data = state.ttPreview;
  if (!data) {
    head.innerHTML = "";
    body.innerHTML = `<tr><td class="empty">${esc(t("noData"))}</td></tr>`;
    if (meta) meta.textContent = "";
    if (warningsEl) warningsEl.textContent = "";
    return;
  }
  const cols = data.columns || (data.headers || []).map((header, i) => ({ index: i + 1, letter: "", header }));
  head.innerHTML = `<tr>${cols.map((col, i) => {
    const label = String(col.header || "").trim() || t("templateColumnN").replace("{n}", String(col.index || i + 1));
    return `<th title="${esc(col.letter || "")}">${esc(label)}</th>`;
  }).join("")}</tr>`;
  const rows = data.rows || [];
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="${Math.max(1, cols.length)}" class="empty">${esc(t("templatePreviewEmpty"))}</td></tr>`;
  } else {
    body.innerHTML = rows.map((row) => `<tr>${cols.map((_, i) => `<td>${esc(ttValueText(row[i]))}</td>`).join("")}</tr>`).join("");
  }
  if (meta) {
    meta.textContent = t("templatePreviewMeta")
      .replace("{rows}", String(data.source_rows ?? 0))
      .replace("{shown}", String(rows.length));
  }
  if (warningsEl) {
    const codes = data.warnings || [];
    warningsEl.innerHTML = codes.length
      ? `<strong>${esc(t("templateWarnings"))}:</strong> ${codes.map((c) => esc(ttErrorText(c))).join(" · ")}`
      : "";
  }
}

async function inspectTemplateTransfer() {
  if (!state.ttSourceFile || !state.ttTemplateFile) {
    toast(t("templateSelectBothFiles"), "error");
    return;
  }
  const seq = ++state.ttReqSeq;
  state.ttBusy = true;
  if ($("ttInspectBtn")) $("ttInspectBtn").disabled = true;
  if ($("ttStatus")) $("ttStatus").textContent = t("templateInspecting");
  ttUpdateButtons();
  try {
    const res = await fetch("/api/template-transfer/inspect", { method: "POST", body: ttInspectFormData() });
    const data = await res.json().catch(() => ({}));
    if (seq !== state.ttReqSeq) return;
    if (!res.ok) throw new Error(ttErrorText(data.detail));
    state.ttInspect = data;
    state.ttMapping = {};
    state.ttPreview = null;
    state.ttPreviewSig = null;
    renderTTSelectors();
    renderTTInspectMeta();
    autoMapTemplateTransfer(false);
    const config = $("ttConfigCard");
    if (config) config.classList.remove("hidden");
    if ($("ttPreviewCard")) $("ttPreviewCard").classList.add("hidden");
    if ($("ttStatus")) $("ttStatus").textContent = "";
  } catch (err) {
    if (seq !== state.ttReqSeq) return;
    if (state.ttInspect) renderTTSelectors();
    const msg = err.message || t("templateError");
    if ($("ttStatus")) $("ttStatus").textContent = msg;
    toast(msg, "error");
  } finally {
    if (seq === state.ttReqSeq) {
      state.ttBusy = false;
      if ($("ttInspectBtn")) $("ttInspectBtn").disabled = false;
      ttUpdateButtons();
    }
  }
}

function ttSelectionChanged() {
  if (!state.ttInspect || state.ttBusy) {
    if (state.ttInspect) renderTTSelectors();
    return;
  }
  inspectTemplateTransfer().catch(() => {});
}

async function previewTemplateTransfer() {
  if (!state.ttInspect) return;
  if (!ttHasMapping()) {
    toast(t("templateNeedMapping"), "error");
    return;
  }
  const seq = ++state.ttReqSeq;
  state.ttBusy = true;
  if ($("ttActionStatus")) $("ttActionStatus").textContent = t("templatePreviewing");
  ttUpdateButtons();
  try {
    const fd = ttRequestFormData({ mapping: JSON.stringify(ttMappingPayload()), preview_limit: 15 });
    const res = await fetch("/api/template-transfer/preview", { method: "POST", body: fd });
    const data = await res.json().catch(() => ({}));
    if (seq !== state.ttReqSeq) return;
    if (!res.ok) throw new Error(ttErrorText(data.detail));
    state.ttPreview = data;
    state.ttPreviewSig = ttSignature();
    renderTTPreview();
    const card = $("ttPreviewCard");
    if (card) card.classList.remove("hidden");
    if ($("ttActionStatus")) $("ttActionStatus").textContent = "";
  } catch (err) {
    if (seq !== state.ttReqSeq) return;
    const msg = err.message || t("templateError");
    if ($("ttActionStatus")) $("ttActionStatus").textContent = msg;
    toast(msg, "error");
  } finally {
    if (seq === state.ttReqSeq) {
      state.ttBusy = false;
      ttUpdateButtons();
    }
  }
}

async function exportTemplateTransfer() {
  if (!state.ttInspect) return;
  if (!ttHasMapping()) {
    toast(t("templateNeedMapping"), "error");
    return;
  }
  if (!state.ttPreview || state.ttPreviewSig !== ttSignature()) {
    await previewTemplateTransfer();
    if (!state.ttPreview || state.ttPreviewSig !== ttSignature()) return;
  }
  const seq = ++state.ttReqSeq;
  state.ttBusy = true;
  const exportBtn = $("ttExportBtn");
  const originalLabel = exportBtn ? exportBtn.textContent : "";
  if (exportBtn) exportBtn.textContent = t("templateExporting");
  if ($("ttActionStatus")) $("ttActionStatus").textContent = t("templateExporting");
  ttUpdateButtons();
  try {
    const fd = ttRequestFormData({ mapping: JSON.stringify(ttMappingPayload()) });
    const res = await fetch("/api/template-transfer/export", { method: "POST", body: fd });
    if (seq !== state.ttReqSeq) return;
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(ttErrorText(data.detail));
    }
    const blob = await res.blob();
    const ext = /\.xlsm$/i.test((state.ttTemplateFile && state.ttTemplateFile.name) || "") ? ".xlsm" : ".xlsx";
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `template_transfer${ext}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
    if ($("ttActionStatus")) $("ttActionStatus").textContent = "";
    toast(t("templateExported"), "ok");
  } catch (err) {
    if (seq !== state.ttReqSeq) return;
    const msg = err.message || t("templateError");
    if ($("ttActionStatus")) $("ttActionStatus").textContent = msg;
    toast(msg, "error");
  } finally {
    if (seq === state.ttReqSeq) {
      state.ttBusy = false;
      if (exportBtn) exportBtn.textContent = originalLabel || t("templateExportBtn");
      ttUpdateButtons();
    }
  }
}

async function loadTemplatePresets() {
  try {
    const res = await fetch("/api/template-transfer/presets");
    if (!res.ok) return;
    const data = await res.json().catch(() => ({}));
    state.ttPresets = Array.isArray(data.presets) ? data.presets : [];
    renderTTPresetOptions();
  } catch (err) {
    console.error(err);
  }
}

async function saveTemplatePreset() {
  if (!state.ttInspect) return;
  const nameInput = $("ttPresetName");
  const name = String((nameInput && nameInput.value) || "").trim();
  if (!name) {
    toast(t("templatePresetNameRequired"), "error");
    if (nameInput) nameInput.focus();
    return;
  }
  if (!ttHasMapping()) {
    toast(t("templateNeedMapping"), "error");
    return;
  }
  const tplCols = (state.ttInspect.template && state.ttInspect.template.columns) || [];
  const srcCols = (state.ttInspect.source && state.ttInspect.source.columns) || [];
  const srcByIdx = new Map(srcCols.map((c) => [c.index, c]));
  const entries = Object.entries(state.ttMapping || {}).map(([tIdx, sIdx]) => {
    const tCol = tplCols.find((c) => c.index === Number(tIdx)) || {};
    const sCol = srcByIdx.get(Number(sIdx)) || {};
    return {
      target_header: String(tCol.header || ""),
      target_index: Number(tIdx),
      source_header: String(sCol.header || ""),
      source_index: Number(sIdx),
    };
  });
  try {
    const res = await fetch("/api/template-transfer/presets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name,
        template_headers: tplCols.map((c) => String(c.header || "")),
        entries,
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(ttErrorText(data.detail));
    await loadTemplatePresets();
    const sel = $("ttPresetSelect");
    if (sel && data.id) sel.value = String(data.id);
    toast(t("templatePresetSaved"), "ok");
  } catch (err) {
    toast(err.message || t("templateError"), "error");
  }
}

function applyTemplatePreset() {
  if (!state.ttInspect) return;
  const sel = $("ttPresetSelect");
  const id = Number((sel && sel.value) || 0);
  const preset = (state.ttPresets || []).find((p) => p.id === id);
  if (!preset) {
    toast(t("templateSelectPreset"), "error");
    return;
  }
  const tplCols = (state.ttInspect.template && state.ttInspect.template.columns) || [];
  const srcCols = (state.ttInspect.source && state.ttInspect.source.columns) || [];
  const buildLookup = (cols) => {
    const byName = new Map();
    const byIndex = new Map();
    cols.forEach((c) => {
      const key = ttNormHeader(c.header);
      if (key && !byName.has(key)) byName.set(key, c);
      byIndex.set(c.index, c);
    });
    return { byName, byIndex };
  };
  const tplLookup = buildLookup(tplCols);
  const srcLookup = buildLookup(srcCols);
  const mapping = {};
  let applied = 0;
  (preset.entries || []).forEach((entry) => {
    const targetKey = ttNormHeader(entry.target_header);
    let tCol = targetKey ? tplLookup.byName.get(targetKey) : null;
    if (!tCol && !targetKey && entry.target_index != null) {
      tCol = tplLookup.byIndex.get(Number(entry.target_index)) || null;
    }
    const sourceKey = ttNormHeader(entry.source_header);
    let sCol = sourceKey ? srcLookup.byName.get(sourceKey) : null;
    if (!sCol && !sourceKey && entry.source_index != null) {
      sCol = srcLookup.byIndex.get(Number(entry.source_index)) || null;
    }
    if (tCol && sCol) {
      mapping[tCol.index] = sCol.index;
      applied += 1;
    }
  });
  state.ttMapping = mapping;
  ttInvalidatePreview();
  renderTTMapping();
  if (applied > 0) {
    toast(t("templatePresetApplied").replace("{n}", String(applied)), "ok");
  } else {
    toast(t("templatePresetNoMatch"), "error");
  }
}

async function deleteTemplatePreset() {
  const sel = $("ttPresetSelect");
  const id = Number((sel && sel.value) || 0);
  const preset = (state.ttPresets || []).find((p) => p.id === id);
  if (!preset) {
    toast(t("templateSelectPreset"), "error");
    return;
  }
  if (!window.confirm(t("templatePresetDeleteConfirm").replace("{name}", preset.name))) return;
  try {
    const res = await fetch(`/api/template-transfer/presets/${id}`, { method: "DELETE" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(ttErrorText(data.detail));
    await loadTemplatePresets();
    if (sel) sel.value = "";
    toast(t("templatePresetDeleted"), "ok");
  } catch (err) {
    toast(err.message || t("templateError"), "error");
  }
}

function bindTemplateTransferActions() {
  const on = (id, evt, fn) => { const el = $(id); if (el) el.addEventListener(evt, fn); };
  on("ttSourceInput", "change", (e) => ttOnFileChange("source", e.target));
  on("ttTemplateInput", "change", (e) => ttOnFileChange("template", e.target));
  on("ttInspectBtn", "click", () => inspectTemplateTransfer().catch(() => {}));
  on("ttSourceSheet", "change", ttSelectionChanged);
  on("ttTemplateSheet", "change", ttSelectionChanged);
  on("ttSourceHeaderRow", "change", ttSelectionChanged);
  on("ttTemplateHeaderRow", "change", ttSelectionChanged);
  on("ttAutoMapBtn", "click", () => autoMapTemplateTransfer(true));
  on("ttClearMapBtn", "click", () => {
    state.ttMapping = {};
    ttInvalidatePreview();
    renderTTMapping();
  });
  on("ttPreviewBtn", "click", () => previewTemplateTransfer().catch(() => {}));
  on("ttExportBtn", "click", () => exportTemplateTransfer().catch(() => {}));
  on("ttApplyPresetBtn", "click", applyTemplatePreset);
  on("ttSavePresetBtn", "click", () => saveTemplatePreset().catch(() => {}));
  on("ttDeletePresetBtn", "click", () => deleteTemplatePreset().catch(() => {}));
  on("ttMappingBody", "change", (e) => {
    const sel = e.target.closest("select[data-tt-target]");
    if (!sel) return;
    const target = Number(sel.dataset.ttTarget);
    if (!Number.isFinite(target)) return;
    if (sel.value) state.ttMapping[target] = Number(sel.value);
    else delete state.ttMapping[target];
    ttInvalidatePreview();
    ttRenderMappingMeta();
  });
}

function bindWebsiteActions() {
  const on = (id, evt, fn) => { const el = $(id); if (el) el.addEventListener(evt, fn); };
  on("webDiscoverBtn", "click", discoverWebsite);
  on("webExportPreviewBtn", "click", () => exportWebPreview("standard"));
  on("webExportPreviewLyvoBtn", "click", () => exportWebPreview("lyvo"));
  on("webStartBtn", "click", startWebsiteJob);
  on("webCancelBtn", "click", cancelWebsiteJob);
  on("webPauseBtn", "click", pauseWebsiteJob);
  on("webResumeBtn", "click", resumeWebsiteJob);
  on("webExportBtn", "click", () => downloadLinkJobFile("excel", state.webJobId));
  on("webExportLyvoBtn", "click", () => downloadLinkJobFile("lyvo", state.webJobId));
  on("webImagesBtn", "click", () => downloadLinkJobFile("images", state.webJobId));
  on("webLogBtn", "click", () => downloadLinkJobFile("log", state.webJobId));
  on("webRetryBtn", "click", () => retryWebJob("job", null));
  on("webRetryFullBtn", "click", () => retryWebJob("full", null));
  on("webDeleteBtn", "click", () => { if (state.webJobId) deleteLinkJobById(state.webJobId); });
  on("webSelectAll", "change", (e) => {
    const prods = (state.webPreview && state.webPreview.products) || [];
    state.webPreviewSelected = new Set(e.target.checked ? prods.map((_, i) => i) : []);
    renderWebPreview();
  });
  on("webPreviewBody", "change", (e) => {
    const cb = e.target.closest("input[data-web-idx]");
    if (!cb) return;
    const idx = Number(cb.dataset.webIdx);
    if (!Number.isFinite(idx)) return;
    if (cb.checked) state.webPreviewSelected.add(idx);
    else state.webPreviewSelected.delete(idx);
    updateWebSelectAllState();
  });
  on("webRowsBody", "click", (e) => {
    const btn = e.target.closest("button[data-retry-row]");
    if (!btn || btn.disabled) return;
    const ri = Number(btn.dataset.retryRow);
    if (!Number.isFinite(ri)) return;
    retryWebJob("row", ri);
  });
  on("webPrevBtn", "click", () => {
    state.webRowsOffset = Math.max(0, (state.webRowsOffset || 0) - (state.webRowsLimit || 20));
    loadWebRows().catch(() => {});
  });
  on("webNextBtn", "click", () => {
    const total = state.webRowsTotal || 0;
    const lim = state.webRowsLimit || 20;
    const next = (state.webRowsOffset || 0) + lim;
    if (next < total) { state.webRowsOffset = next; loadWebRows().catch(() => {}); }
  });
}

function wire() {
  $("langBtn").addEventListener("click", () => { state.lang = state.lang === "ar" ? "en" : "ar"; applyI18n(); });
  $("themeBtn").addEventListener("click", () => { state.theme = state.theme === "dark" ? "light" : "dark"; applyI18n(); });
  const loginForm = $("loginForm"); if (loginForm) loginForm.addEventListener("submit", loginSubmit);
  const logoutBtn = $("logoutBtn"); if (logoutBtn) logoutBtn.addEventListener("click", logout);
  document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => showPage(b.dataset.page)));

  $("excelInput").addEventListener("change", (e) => addFiles(e.target.files));
  $("imagesInput").addEventListener("change", (e) => addFiles(e.target.files));
  $("folderInput").addEventListener("change", (e) => addFiles(e.target.files));
  $("pickFolderBtn").addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); $("folderInput").click(); });

  setupDropZone($("excelDrop"));
  setupDropZone($("imagesDrop"));
  setupDropZone(document.querySelector(".hero"));
  document.addEventListener("dragover", (e) => { if (e.dataTransfer && e.dataTransfer.types.includes("Files")) e.preventDefault(); });
  document.addEventListener("drop", async (e) => {
    if (e.target.closest(".upload-box") || e.target.closest(".hero")) return;
    if (e.dataTransfer && e.dataTransfer.files.length) { e.preventDefault(); await traverseDrop(e.dataTransfer); }
  });

  $("uploadBtn").addEventListener("click", uploadBatch);
  $("analyzeBtn").addEventListener("click", runAnalyze);

  const linkInput = $("linkExcelInput");
  if (linkInput) linkInput.addEventListener("change", (e) => {
    const f = e.target.files && e.target.files[0];
    $("linkExcelName").textContent = f ? f.name : ".xlsx";
  });
  const linkBtn = $("linkStartBtn");
  if (linkBtn) linkBtn.addEventListener("click", startLinkJob);
  const linkCancelBtn = $("linkCancelBtn");
  if (linkCancelBtn) linkCancelBtn.addEventListener("click", cancelLinkJob);
  const linkPauseBtn = $("linkPauseBtn");
  if (linkPauseBtn) linkPauseBtn.addEventListener("click", pauseLinkJob);
  const linkResumeBtn = $("linkResumeBtn");
  if (linkResumeBtn) linkResumeBtn.addEventListener("click", resumeLinkJob);
  const linkRetryBtn = $("linkRetryBtn");
  if (linkRetryBtn) linkRetryBtn.addEventListener("click", () => retryLinkJob("job", null));
  const linkRetryFullBtn = $("linkRetryFullBtn");
  if (linkRetryFullBtn) linkRetryFullBtn.addEventListener("click", () => retryLinkJob("full", null));
  const linkDeleteBtn = $("linkDeleteBtn");
  if (linkDeleteBtn) linkDeleteBtn.addEventListener("click", () => { if (state.linkJobId) deleteLinkJobById(state.linkJobId); });
  const linkRowsBodyEl = $("linkRowsBody");
  if (linkRowsBodyEl) linkRowsBodyEl.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-retry-row]");
    if (!btn || btn.disabled) return;
    const ri = Number(btn.dataset.retryRow);
    if (!Number.isFinite(ri)) return;
    retryLinkJob("row", ri);
  });
  const lp = $("linkPrevBtn"); if (lp) lp.addEventListener("click", () => { state.linkRowsOffset = Math.max(0, (state.linkRowsOffset||0) - (state.linkRowsLimit||20)); loadLinkRows().catch(()=>{}); });
  const ln = $("linkNextBtn"); if (ln) ln.addEventListener("click", () => { const total=state.linkRowsTotal||0; const lim=state.linkRowsLimit||20; const next=(state.linkRowsOffset||0)+lim; if (next < total) { state.linkRowsOffset = next; loadLinkRows().catch(()=>{}); } });

  const on = (id, evt, fn) => { const el=$(id); if (el) el.addEventListener(evt, fn); };
  on("confirmMappingBtn","click", confirmMapping);
  on("exportBtn","click", () => state.batchId && (window.location.href = `/api/batches/${state.batchId}/export`));
  on("exportAllProductsBtn","click", () => state.batchId && (window.location.href = `/api/batches/${state.batchId}/products/export`));
  on("exportErrorsBtn","click", () => state.batchId && (window.location.href = `/api/batches/${state.batchId}/errors.xlsx`));
  on("csvBtn","click", () => state.batchId && (window.location.href = `/api/batches/${state.batchId}/findings.csv`));
  on("goldenBtn","click", saveGolden);
  on("reviewGoldenBtn","click", saveGolden);
  on("evaluateBtn","click", runEvaluate);
  on("closePreview","click", () => { const p=$("previewPanel"); if (p) p.hidden = true; });

  ["severityFilter", "typeFilter", "statusFilter", "sortSelect"].forEach((id) => on(id,"change", renderResults));
  on("searchInput","input", renderResults);

  on("resultsBody","click", (e) => {
    const btn = e.target.closest("[data-preview]");
    if (btn) preview(btn.dataset.preview, btn.dataset.finding);
  });

  on("reviewList","click", async (e) => {
    const item = e.target.closest(".review-item");
    if (!item) return;
    const id = item.dataset.id;
    const btn = e.target.closest("button[data-act]");
    if (!btn) return;
    const act = btn.dataset.act;
    try {
      if (act === "accept") await patchFinding(id, { status: "accepted" });
      else if (act === "reject") await patchFinding(id, { status: "rejected" });
    } catch (err) { toast(err.message, "error"); }
  });

  $("reviewList").addEventListener("change", async (e) => {
    const sel = e.target.closest("select[data-act='type']");
    if (!sel) return;
    const item = sel.closest(".review-item");
    try { await patchFinding(item.dataset.id, { type: sel.value }); }
    catch (err) { toast(err.message, "error"); }
  });

  $("missedForm").addEventListener("submit", submitMissed);
  $("jobResultsBtn").addEventListener("click", async () => {
    try { await loadBatch(); showPage("results"); }
    catch (err) { toast(err.message, "error"); }
  });

  $("recentList").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-open]");
    if (!btn) return;
    state.batchId = Number(btn.dataset.open);
    state.batchData = null;
    try {
      await loadBatch();
      showPage("results");
    } catch (err) { toast(err.message, "error"); }
  });

  const menu = $("menuBtn");
  if (menu) menu.addEventListener("click", () => setSidebar(!document.body.classList.contains("sidebar-open")));
  const overlay = $("sidebarOverlay");
  if (overlay) overlay.addEventListener("click", () => setSidebar(false));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") setSidebar(false); });
  const pw = $("changePwForm"); if (pw) pw.addEventListener("submit", submitChangePassword);
  const cu = $("createUserForm"); if (cu) cu.addEventListener("submit", submitCreateUser);
  const ru = $("refreshUsersBtn"); if (ru) ru.addEventListener("click", () => loadUsers().catch(()=>{}));
  bindUsageActions();
  bindWebsiteActions();
  bindTemplateTransferActions();
}

async function bootAfterAuth() {
  await typesReady;
  populateMissedTypes();
  applyRoleUi();
  try { const saved = Number(localStorage.getItem('muraqib_link_job_id') || 0); if (saved > 0) state.linkJobId = saved; } catch {}
  try { const savedW = Number(localStorage.getItem('muraqib_web_job_id') || 0); if (savedW > 0) state.webJobId = savedW; } catch {}
  const initialPage = (location.hash || '').replace('#','');
  if (initialPage && document.getElementById('page-' + initialPage)) showPage(initialPage);
  loadRecent().catch(() => {});
  if (state.user && (state.user.is_admin || state.user.is_super)) loadUsers().catch(() => {});
  if (state.linkJobId) {
    fetch(`/api/link-jobs/${state.linkJobId}`).then(r => {
      if (!r.ok) throw new Error('missing');
      pollLinkJob().catch(()=>{}); loadLinkRows().catch(()=>{});
    }).catch(() => { state.linkJobId = null; try { localStorage.removeItem('muraqib_link_job_id'); } catch {} });
  }
  fetch("/api/health").then((r) => r.json()).then(() => { if (state.user) setStatus(t("statusIdle")); }).catch(() => {});
}

const typesReady = loadTypes().catch(() => null);
wire();
applyI18n();
refreshAuth().then((ok) => { if (ok) bootAfterAuth().catch(() => {}); });

