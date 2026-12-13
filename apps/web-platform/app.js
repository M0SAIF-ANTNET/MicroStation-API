// cadai dashboard: everything runs on this machine, against the loopback API.
const $ = (id) => document.getElementById(id);
const state = { job: null, section: null, demo: [], refs: [], learning: new Set(), chosen: new Set(),
                provider: null, online: null, poll: null, fetchDigest: "", fetchUrl: "" };

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function setStatus(id, text, kind) {
  const node = $(id);
  if (!node) return;
  node.textContent = text || "";
  node.className = "status" + (kind ? " " + kind : "");
}
function rows(target, pairs) {
  const node = $(target);
  if (!node) return;
  node.innerHTML = pairs.filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(([k, v]) => `<div class="row"><span>${esc(k)}</span><strong dir="auto">${esc(v)}</strong></div>`).join("");
}
async function api(path, options) {
  const opts = { ...(options || {}) };
  const method = (opts.method || "GET").toUpperCase();
  if (method === "POST") {
    opts.headers = { "Content-Type": "application/json", "X-Cadai-Csrf": "1", ...(opts.headers || {}) };
  }
  const response = await fetch(path, opts);
  const isJson = (response.headers.get("content-type") || "").includes("application/json");
  const body = isJson ? await response.json() : await response.text();
  if (!response.ok) {
    const message = isJson ? body.error || JSON.stringify(body) : body;
    const error = new Error(message || `HTTP ${response.status}`);
    error.body = body;
    throw error;
  }
  return body;
}

// -- canvas ------------------------------------------------------------
// The drawing is fitted by the browser: the SVG fills the viewport and its
// viewBox is letterboxed with preserveAspectRatio. Pan and zoom are a transform
// around the centre, so a window resize can never leave the sheet off-screen.
const view = { scale: 1, x: 0, y: 0 };
const FINISHED = new Set(["succeeded", "partial", "failed", "planned"]);

function applyView() {
  $("canvas-inner").style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.scale})`;
  $("zoom").textContent = Math.round(view.scale * 100) + "%";
}
function fitView() {
  view.scale = 1; view.x = 0; view.y = 0;
  applyView();
}
function zoomAt(factor, clientX, clientY) {
  const rect = $("canvas-wrap").getBoundingClientRect();
  const px = clientX - rect.left - rect.width / 2;
  const py = clientY - rect.top - rect.height / 2;
  const next = Math.max(0.1, Math.min(20, view.scale * factor));
  const ratio = next / view.scale;
  view.x = px - (px - view.x) * ratio;
  view.y = py - (py - view.y) * ratio;
  view.scale = next;
  applyView();
}
function showSvg(text, title) {
  const inner = $("canvas-inner");
  inner.innerHTML = text || "";
  const svg = inner.querySelector("svg");
  $("canvas-empty").hidden = Boolean(svg);
  if (svg) {
    svg.removeAttribute("width");
    svg.removeAttribute("height");
    svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
    svg.style.width = "100%";
    svg.style.height = "100%";
    svg.style.display = "block";
  }
  $("stage-title").textContent = title || "";
  fitView();
}
$("canvas-wrap").addEventListener("wheel", (event) => {
  if (!$("canvas-inner").querySelector("svg")) return;
  event.preventDefault();
  zoomAt(event.deltaY < 0 ? 1.12 : 1 / 1.12, event.clientX, event.clientY);
}, { passive: false });
let drag = null;
$("canvas-wrap").addEventListener("pointerdown", (event) => {
  if (!$("canvas-inner").querySelector("svg")) return;
  drag = { x: event.clientX - view.x, y: event.clientY - view.y };
  $("canvas-wrap").classList.add("drag");
  $("canvas-wrap").setPointerCapture(event.pointerId);
});
$("canvas-wrap").addEventListener("pointermove", (event) => {
  if (!drag) return;
  view.x = event.clientX - drag.x;
  view.y = event.clientY - drag.y;
  applyView();
});
$("canvas-wrap").addEventListener("pointerup", () => { drag = null; $("canvas-wrap").classList.remove("drag"); });
$("btn-zoom-in").addEventListener("click", () => {
  const rect = $("canvas-wrap").getBoundingClientRect();
  zoomAt(1.25, rect.left + rect.width / 2, rect.top + rect.height / 2);
});
$("btn-zoom-out").addEventListener("click", () => {
  const rect = $("canvas-wrap").getBoundingClientRect();
  zoomAt(1 / 1.25, rect.left + rect.width / 2, rect.top + rect.height / 2);
});
$("btn-fit").addEventListener("click", fitView);
$("btn-sheet").addEventListener("click", async () => {
  if (!state.job || !state.job.preview) return;
  state.section = null;
  renderSections();
  try { showSvg(await api(`/api/jobs/${state.job.job_id}/preview`), state.job.title || state.job.job_id); }
  catch (error) { setStatus("status", error.message, "error"); }
});
window.addEventListener("resize", fitView);

// -- tabs --------------------------------------------------------------
document.querySelectorAll(".tab[data-tab]").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".tab[data-tab]").forEach((other) => other.classList.toggle("on", other === button));
    ["draw", "section", "log"].forEach((name) => { $("pane-" + name).hidden = name !== button.dataset.tab; });
  });
});
function openTab(name) {
  const button = document.querySelector(`.tab[data-tab="${name}"]`);
  if (button) button.click();
}
document.querySelectorAll(".tab[data-pane]").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".tab[data-pane]").forEach((other) => other.classList.toggle("on", other === button));
    ["provider", "storage", "references"].forEach((name) => { $("pane-" + name).hidden = name !== button.dataset.pane; });
  });
});
$("open-settings").addEventListener("click", () => $("settings").showModal());

// -- header ------------------------------------------------------------
async function loadHealth() {
  try {
    const health = await api("/api/health");
    $("version").textContent = "v" + health.version;
    const policy = health.network.policy;
    const net = $("pill-network");
    net.textContent = policy === "loopback-only" ? "الشبكة: مقفولة" : "الشبكة: مسموح " + (health.network.allowed_hosts || []).join(", ");
    net.className = "pill " + (policy === "loopback-only" ? "ok" : "warn");
    const online = health.online || {};
    const provider = $("pill-provider");
    provider.textContent = online.provider ? `${online.provider}${online.key_configured ? " · مفتاح في الذاكرة" : " · بدون مفتاح"}` : "بدون مزوّد";
    provider.className = "pill " + (online.key_configured ? "ok" : "");
    const mode = $("pill-mode");
    mode.textContent = online.mode === "public_demo" ? "وضع العرض العام" : "وضع الشركة: أوفلاين";
    mode.className = "pill " + (online.mode === "public_demo" ? "warn" : "ok");
    $("st-queue").textContent = health.pool ? `تشغيل ${health.pool.running} · انتظار ${health.pool.queued}` : "";
  } catch (error) {
    $("pill-network").textContent = "تعذّر الاتصال بالـAPI";
    $("pill-network").className = "pill bad";
  }
}

// -- job plumbing ------------------------------------------------------
function renderStatusBar() {
  const job = state.job;
  if (!job) { $("st-job").textContent = "—"; return; }
  $("st-job").textContent = job.job_id;
  $("st-state").textContent = "الحالة: " + job.state;
  $("st-stage").textContent = job.stage ? "المرحلة: " + job.stage : "";
  $("st-units").textContent = job.units ? "الوحدات: " + job.units : "";
  const summary = job.spec_summary || {};
  $("st-ops").textContent = summary.op_count ? `عناصر: ${summary.op_count}` : "";
  if (job.queue) $("st-queue").textContent = `طابور: ${job.queue.state || ""} (${job.queue.resource || ""})`;
}
async function loadJob(jobOrId) {
  const job = typeof jobOrId === "string" ? await api(`/api/jobs/${encodeURIComponent(jobOrId)}`) : jobOrId;
  state.job = job;
  state.section = null;
  renderStatusBar();
  renderSections();
  loadLog(job.job_id);
  const sections = job.sections || [];
  const first = sections.find((s) => s.status === "planned") || sections[0];
  if (first) { await selectSection(first.id); }
  else if (job.preview) { showSvg(await api(`/api/jobs/${job.job_id}/preview`), job.title || job.job_id); }
  else { showSvg("", job.title || job.job_id); }
  loadJobs();
}
async function pollJob(jobId) {
  if (state.poll) clearInterval(state.poll);
  const started = Date.now();
  return new Promise((resolve) => {
    const tick = async () => {
      try {
        const job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
        state.job = job;
        renderStatusBar();
        if (FINISHED.has(job.state)) {
          clearInterval(state.poll); state.poll = null;
          await loadJob(job);
          resolve(job);
        } else if (Date.now() - started > 180000) {
          clearInterval(state.poll); state.poll = null;
          setStatus("status", "الوظيفة لسه شغالة؛ تابعها من آخر الوظائف.", "warn");
          resolve(job);
        }
      } catch (error) {
        clearInterval(state.poll); state.poll = null;
        setStatus("status", error.message, "error");
        resolve(null);
      }
    };
    tick();
    state.poll = setInterval(tick, 700);
  });
}

// -- demo projects -----------------------------------------------------
async function loadDemos() {
  try {
    const data = await api("/api/demo/projects");
    state.demo = data.projects || [];
    $("demo-list").innerHTML = state.demo.map((item) => `
      <div class="item" data-demo="${esc(item.name)}">
        <div class="t"><span>${esc(item.title)}</span>
          <button class="go" data-run="${esc(item.name)}" type="button">شغّل</button></div>
        <div class="s">${esc(item.description)}</div>
        <div class="s"><span class="chip ${esc(item.content)}">${esc(item.content)}</span>
          <span class="chip">${esc((item.expectations || []).map((e) => e.state).join(" / "))}</span></div>
      </div>`).join("") || '<div class="muted">لا أمثلة.</div>';
    $("demo-list").querySelectorAll("button[data-run]").forEach((button) => {
      button.addEventListener("click", () => runDemo(button.dataset.run));
    });
  } catch (error) {
    $("demo-list").textContent = error.message;
  }
}
async function runDemo(name) {
  setStatus("status", "جارٍ تشغيل المثال…");
  try {
    const status = await api("/api/demo/run?async=1", { method: "POST", body: JSON.stringify({
      project: name, backend: $("backend").value, planner: $("planner").value, model: $("model").value.trim(),
      dry_run: false }) });
    await pollJob(status.job_id);
    const job = state.job || {};
    setStatus("status", `المثال: ${job.state || ""}`, job.state === "failed" ? "warn" : "ok");
  } catch (error) {
    setStatus("status", error.message, "error");
  }
}

// -- sections ----------------------------------------------------------
const REASON_LABEL = {
  local_ok: "اترسم محليًا", engine_unsupported: "حد في برنامج الرسم نفسه",
  local_planning_failure: "المخطّط المحلي مش قادر يقرأ القسم",
  local_unavailable: "الموديل المحلي مش بيرد", local_refused: "الموديل المحلي رفض",
  missing_input: "ناقص مقاس أو بيانات", not_configured: "مفيش مخطّط",
  content_private: "محتوى شركة",
};
function renderSections() {
  const job = state.job;
  const sections = (job && job.sections) || [];
  if (!sections.length) {
    $("sections").innerHTML = '<div class="muted">شغّل مثالًا أو مشروعًا لعرض الأقسام.</div>';
    return;
  }
  $("sections").innerHTML = sections.map((section) => {
    const routing = section.routing || {};
    const label = REASON_LABEL[routing.reason] || routing.reason || section.status;
    const record = section.online_record;
    const extra = record ? ` · ${record.status}` : "";
    return `<div class="item ${state.section === section.id ? "on" : ""}" data-section="${esc(section.id)}">
      <div class="t"><span><span class="dot ${esc(section.status)}"></span> ${esc(section.title || section.id)}</span></div>
      <div class="s">${esc(section.id)} · ${esc(section.status)}${esc(extra)}<br>${esc(label)}</div></div>`;
  }).join("");
  $("sections").querySelectorAll("[data-section]").forEach((node) => {
    node.addEventListener("click", () => selectSection(node.dataset.section));
  });
}
async function selectSection(sectionId) {
  const job = state.job;
  if (!job) return;
  state.section = sectionId;
  renderSections();
  const section = (job.sections || []).find((item) => item.id === sectionId);
  if (!section) return;
  $("section-empty").hidden = true;
  $("section-detail").hidden = false;
  $("sec-title").textContent = `${section.title || section.id}`;
  rows("sec-meta", [
    ["المعرّف", section.id], ["الحالة", section.status], ["المخطّط", section.planner || "—"],
    ["الموديل", section.model || "—"], ["عناصر", section.op_count || 0],
    ["السبب", REASON_LABEL[(section.routing || {}).reason] || (section.routing || {}).reason_text || "—"],
    ["تفصيل", (section.routing || {}).reason_text || ""], ["خطأ", section.error || ""],
  ]);
  renderOnline(section);
  let svg = "";
  const hasOnline = (section.online_record || {}).status === "sent";
  if (section.status === "planned" || hasOnline) {
    const which = section.status === "planned" ? "preview" : "online-preview";
    try { svg = await api(`/api/jobs/${job.job_id}/sections/${encodeURIComponent(section.id)}/${which}`); }
    catch (error) { svg = ""; }
  }
  if (svg) showSvg(svg, `${job.title || job.job_id} / ${section.title || section.id}`);
  else if (job.preview) showSvg(await api(`/api/jobs/${job.job_id}/preview`), job.title || job.job_id);
  else showSvg("", section.title || section.id);
  openTab("section");
}

// -- inline online action (public demo only) ---------------------------
function blockerList(blockers) {
  return (blockers || []).map((item) => `<li>${esc(item.text)}</li>`).join("");
}
function renderOnline(section) {
  const target = $("sec-online");
  const online = state.online;
  const routing = section.routing || {};
  const record = section.online_record;
  if (!online) { target.innerHTML = '<p class="muted">جارٍ تحميل حالة المزوّد…</p>'; return; }
  if (online.company_mode) {
    target.innerHTML = `<h4>مسار المزوّد</h4>
      <p class="why">وضع الشركة: مفيش أي مسار إرسال. القسم ده مش بيخرج من الجهاز، حتى لو فيه مفتاح محفوظ.</p>
      <p class="why">${esc(routing.why || "")}</p>`;
    return;
  }
  const eligible = routing.action === "offer_online" || Boolean(record);
  if (!eligible) {
    target.innerHTML = `<h4>مسار المزوّد</h4>
      <p class="why">${esc(routing.why || "مش مؤهل للإرسال.")}</p>
      ${routing.blockers && routing.blockers.length ? `<ul class="blockers">${blockerList(routing.blockers)}</ul>` : ""}`;
    return;
  }
  const sendPath = online.send_path || { available: false, blockers: [] };
  const head = `<h4>مراجعة الإرسال</h4>
    <p class="why">${esc(routing.why || "")}</p>
    <div class="meta">
      <div class="row"><span>المزوّد</span><strong>${esc(online.provider.label || online.provider.provider)} · ${esc(online.provider.host)}</strong></div>
      <div class="row"><span>الموديل</span><strong dir="ltr">${esc(online.provider.model)}</strong></div>
      <div class="row"><span>الوجهة</span><strong dir="ltr">${esc(online.provider.chat_url)}</strong></div>
    </div>`;
  if (!record) {
    target.innerHTML = `${head}
      ${sendPath.available ? "" : `<ul class="blockers">${blockerList(sendPath.blockers)}</ul>`}
      <div class="actions"><button id="online-prepare" type="button" ${sendPath.available ? "" : "disabled"}>جهّز الطلب للمراجعة</button></div>
      <p class="why">مفيش إرسال تلقائي: بتجهّز البصمة، تراجع النص بالحرف، توافق على البصمة، وبعدها تبعت مرة واحدة.</p>`;
    const button = $("online-prepare");
    if (button) button.addEventListener("click", () => prepareOnline(section.id));
    return;
  }
  const body = record.body || "";
  target.innerHTML = `${head}
    <div class="meta">
      <div class="row"><span>الحالة</span><strong>${esc(record.status)}</strong></div>
      <div class="row"><span>تصنيف المحتوى</span><strong>${esc(record.content_class)}</strong></div>
      <div class="row"><span>الحجم</span><strong>${esc(record.bytes)} بايت</strong></div>
      <div class="row"><span>البصمة</span><strong class="digest">${esc(record.digest)}</strong></div>
      ${record.sent_at ? `<div class="row"><span>اتبعت</span><strong>${esc(record.sent_at)}</strong></div>` : ""}
    </div>
    <details><summary>النص اللي هيتبعت بالحرف</summary><pre dir="ltr">${esc(body)}</pre></details>
    <div class="actions" id="online-actions"></div>
    <p class="why" id="online-note"></p>`;
  const actions = $("online-actions");
  const note = $("online-note");
  if (record.status === "pending") {
    actions.innerHTML = `<button id="online-approve" type="button">أوافق على البصمة</button>`;
    note.textContent = "الموافقة على البصمة دي بس. أي تغيير في النص يغيّر البصمة ويطلب موافقة جديدة.";
    $("online-approve").addEventListener("click", () => approveOnline(section.id, record));
  } else if (record.status === "approved") {
    actions.innerHTML = `<button id="online-send" type="button" ${sendPath.available ? "" : "disabled"}>أرسل الآن (مرة واحدة)</button>`;
    note.textContent = sendPath.available ? "الإرسال بيفتح مسار واحد للطلب ده، وبعدها الموافقة بتخلص." :
      "مسار الإرسال مقفول: " + (sendPath.blockers || []).map((item) => item.text).join(" · ");
    if (sendPath.available) $("online-send").addEventListener("click", () => sendOnline(section.id, record));
  } else if (record.status === "sent") {
    actions.innerHTML = `<button id="online-apply" type="button">أعد تركيب المشروع بالرد</button>`;
    note.textContent = "الرد اتحقق منه واتعرض. إعادة التركيب بتعمل مشروع جديد باللوحة الكاملة.";
    $("online-apply").addEventListener("click", () => applyOnline(section.id));
  } else if (record.status === "failed") {
    actions.innerHTML = `<button id="online-prepare-again" type="button">جهّز طلب جديد</button>`;
    note.textContent = "المحاولة دي فشلت ومحصلش أي إعادة تلقائية.";
    $("online-prepare-again").addEventListener("click", () => prepareOnline(section.id));
  }
}
async function prepareOnline(sectionId) {
  try {
    await api("/api/online/prepare", { method: "POST", body: JSON.stringify({ job_id: state.job.job_id, section_id: sectionId }) });
    await reloadJob();
  } catch (error) { setStatus("status", error.message, "error"); openTab("draw"); }
}
async function approveOnline(sectionId, record) {
  try {
    await api("/api/online/approve", { method: "POST", body: JSON.stringify({
      job_id: state.job.job_id, section_id: sectionId, request_id: record.request_id, digest: record.digest }) });
    await reloadJob();
  } catch (error) { setStatus("status", error.message, "error"); }
}
async function sendOnline(sectionId, record) {
  try {
    setStatus("status", "جارٍ الإرسال مرة واحدة…");
    const result = await api("/api/online/send", { method: "POST", body: JSON.stringify({
      job_id: state.job.job_id, section_id: sectionId, request_id: record.request_id, digest: record.digest }) });
    setStatus("status", `تم الإرسال: ${result.op_count} عنصر في الرد.`, "ok");
    await reloadJob();
  } catch (error) { setStatus("status", error.message, "error"); await reloadJob(); }
}
async function applyOnline(sectionId) {
  try {
    setStatus("status", "جارٍ إعادة تركيب المشروع…");
    const job = await api("/api/online/apply", { method: "POST", body: JSON.stringify({
      job_id: state.job.job_id, section_id: sectionId }) });
    await loadJob(job.job_id);
    setStatus("status", `تم التركيب: ${job.state}`, "ok");
  } catch (error) { setStatus("status", error.message, "error"); }
}
async function reloadJob() {
  if (!state.job) return;
  const keep = state.section;
  const job = await api(`/api/jobs/${encodeURIComponent(state.job.job_id)}`);
  state.job = job;
  renderSections();
  renderStatusBar();
  const section = (job.sections || []).find((item) => item.id === keep);
  if (section) await selectSection(section.id);
}

// -- provider settings -------------------------------------------------
async function loadProvider() {
  try {
    const data = await api("/api/provider");
    state.online = data;
    state.provider = data.provider;
    const select = $("provider-select");
    select.innerHTML = (data.catalog || []).map((item) =>
      `<option value="${esc(item.id)}">${esc(item.label)} — ${esc(item.host)}</option>`).join("");
    if (data.provider.provider) select.value = data.provider.provider;
    $("provider-model").value = data.provider.model || "";
    $("provider-key").value = "";
    const blockers = (data.send_path && data.send_path.blockers) || [];
    rows("provider-state", [
      ["الوضع", data.company_mode ? "وضع الشركة (أوفلاين)" : "وضع العرض العام"],
      ["المفتاح", data.provider.key_configured ? "محفوظ في ذاكرة هذا التشغيل" : "غير موجود"],
      ["مسار الإرسال", data.send_path.available ? "مفتوح" : "مقفول"],
      ["حد الإرسال", `${data.limits.max_sends_per_run} في التشغيل`],
    ]);
    $("provider-state").innerHTML += blockers.length
      ? `<ul class="blockers">${blockerList(blockers)}</ul>` : "";
    setStatus("provider-status", data.note || "");
    await loadHealth();
  } catch (error) {
    setStatus("provider-status", error.message, "error");
  }
}
$("provider-save").addEventListener("click", async () => {
  const key = $("provider-key").value;
  if (!key) { setStatus("provider-status", "اكتب المفتاح الأول.", "error"); return; }
  try {
    await api("/api/provider", { method: "POST", body: JSON.stringify({
      provider: $("provider-select").value, model: $("provider-model").value.trim(), key }) });
    $("provider-key").value = "";
    setStatus("provider-status", "اتحفظ في الذاكرة. مش بيتكتب على القرص.", "ok");
    await loadProvider();
    await reloadJob();
  } catch (error) { setStatus("provider-status", error.message, "error"); }
});
$("provider-clear").addEventListener("click", async () => {
  try {
    await api("/api/provider/clear", { method: "POST", body: JSON.stringify({}) });
    setStatus("provider-status", "اتمسح من الذاكرة.", "ok");
    await loadProvider();
    await reloadJob();
  } catch (error) { setStatus("provider-status", error.message, "error"); }
});

// -- company history ---------------------------------------------------
async function loadHistory() {
  try {
    const data = await api("/api/history");
    const s = data.status;
    rows("history-state", [
      ["الحالة", s.state], ["المصدر", s.source], ["المكان", s.path || "غير مضبوط"],
      ["آخر فهرسة", s.indexed_at || "ولا مرة"], ["ملفات", s.files_indexed],
      ["صيغ", Object.entries(s.formats || {}).map(([k, v]) => `${k}:${v}`).join(" · ")],
      ["حدود", `ملف ${s.limits.max_files} · ${s.limits.max_file_bytes} بايت/ملف · عمق ${s.limits.max_depth}`],
      ["ملاحظة", s.reason || ""],
    ]);
    setStatus("history-status", s.state === "ready" ? "" : s.reason, s.state === "ready" ? "" : "warn");
  } catch (error) { setStatus("history-status", error.message, "error"); }
}
$("history-refresh").addEventListener("click", async () => {
  try {
    setStatus("history-status", "جارٍ الفهرسة…");
    const result = await api("/api/history/refresh", { method: "POST", body: JSON.stringify({}) });
    setStatus("history-status", `اتفهرس ${result.indexed} ملف.`, "ok");
    await loadHistory();
  } catch (error) { setStatus("history-status", error.message, "error"); }
});
$("history-search").addEventListener("click", async () => {
  const query = $("history-query").value.trim();
  if (!query) return;
  try {
    const data = await api(`/api/history/search?q=${encodeURIComponent(query)}&limit=5`);
    const block = (title, items) => `<div class="rail-head">${title}</div>` + (items.length
      ? items.map((item) => `<div class="row"><span>${esc(item.title)}</span><strong>${esc(item.id)}</strong></div>`).join("")
      : '<div class="muted">لا نتائج</div>');
    $("history-results").innerHTML = block("أرشيف الشركة", data.company || []) + block("فهرس هذا الجهاز", data.local || [])
      + (data.note ? `<div class="muted">${esc(data.note)}</div>` : "");
  } catch (error) { $("history-results").textContent = error.message; }
});

// -- reference library -------------------------------------------------
async function loadLibrary() {
  try {
    const data = await api("/api/library");
    state.refs = data.references || [];
    $("ref-list").innerHTML = state.refs.length ? state.refs.map((ref) => `
      <div class="row"><span><input type="checkbox" data-ref="${esc(ref.id)}" ${state.chosen.has(ref.id) ? "checked" : ""}>
        ${esc(ref.title)} <span class="chip ${esc(ref.content_class)}">${esc(ref.content_class)}</span>
        <span class="chip ${esc(ref.kind)}">${esc(ref.kind)}</span></span>
        <button class="go" data-remove="${esc(ref.id)}" type="button">احذف</button></div>`).join("")
      : '<div class="muted">مكتبتك فاضية.</div>';
    $("ref-list").querySelectorAll("input[data-ref]").forEach((box) => box.addEventListener("change", () => {
      if (box.checked) state.chosen.add(box.dataset.ref); else state.chosen.delete(box.dataset.ref);
      renderChosen();
    }));
    $("ref-list").querySelectorAll("button[data-remove]").forEach((button) => button.addEventListener("click", async () => {
      try {
        const result = await api("/api/library/remove", { method: "POST", body: JSON.stringify({ id: button.dataset.remove }) });
        state.chosen.delete(button.dataset.remove);
        state.refs = result.listing.references || [];
        await loadLibrary();
      } catch (error) { setStatus("ref-status", error.message, "error"); }
    }));
    const limits = data.limits || {};
    $("ref-limits").innerHTML = `<div class="muted">الحدود: ${limits.max_references} مرجع · ${limits.max_file_bytes} بايت للملف ·
      ${limits.max_files_per_import} ملفات في المرة · صيغ: ${(data.formats || []).join(" ")}</div>`;
    $("ref-fetch-row").hidden = !(state.online && state.online.mode === "public_demo");
    renderChosen();
  } catch (error) { setStatus("ref-status", error.message, "error"); }
}
function renderChosen() {
  const ids = [...state.chosen];
  $("ref-chosen").innerHTML = ids.length ? ids.map((id) => `<span class="chip">${esc(id)}</span>`).join(" ")
    : '<span class="muted">مفيش مراجع مختارة. المشروع بيمشي من غيرها.</span>';
}
$("ref-files").addEventListener("change", () => { $("ref-upload").disabled = !$("ref-files").files.length; });
$("ref-upload").addEventListener("click", async () => {
  const files = [...$("ref-files").files];
  if (!files.length) return;
  try {
    const payload = await Promise.all(files.map((file) => new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve({ name: file.name, data: String(reader.result).split(",")[1] || "" });
      reader.onerror = () => reject(new Error("تعذّر قراءة " + file.name));
      reader.readAsDataURL(file);
    })));
    await api("/api/library/upload", { method: "POST", body: JSON.stringify({ files: payload, content_class: "company" }) });
    setStatus("ref-status", `اتضاف ${payload.length} ملف. محتوى الشركة بيتقرأ محليًا بس.`, "ok");
    $("ref-files").value = "";
    $("ref-upload").disabled = true;
    await loadLibrary();
  } catch (error) { setStatus("ref-status", error.message, "error"); }
});
$("ref-add-path").addEventListener("click", async () => {
  const path = $("ref-path").value.trim();
  if (!path) return;
  try {
    await api("/api/library/paths", { method: "POST", body: JSON.stringify({ paths: [path] }) });
    setStatus("ref-status", "اتقرأ من الفولدر المعتمد. الأصل مش اتعدّل.", "ok");
    $("ref-path").value = "";
    await loadLibrary();
  } catch (error) { setStatus("ref-status", error.message, "error"); }
});
$("ref-add-link").addEventListener("click", async () => {
  try {
    await api("/api/library/link", { method: "POST", body: JSON.stringify({
      url: $("ref-url").value.trim(), title: $("ref-title").value.trim() }) });
    setStatus("ref-status", "الرابط اتحفظ كبيانات. مش بيتحمّل.", "ok");
    $("ref-url").value = ""; $("ref-title").value = "";
    await loadLibrary();
  } catch (error) { setStatus("ref-status", error.message, "error"); }
});
$("ref-fetch-prepare").addEventListener("click", async () => {
  try {
    const url = $("ref-fetch-url").value;
    const record = await api("/api/library/fetch/prepare", { method: "POST", body: JSON.stringify({ url }) });
    state.fetchUrl = url; state.fetchDigest = record.digest;
    $("ref-fetch-run").disabled = false;
    setStatus("ref-status", `راجع البصمة ${record.digest.slice(0, 16)}… بعدها وافق للاستيراد مرة واحدة.`, "warn");
  } catch (error) { setStatus("ref-status", error.message, "error"); }
});
$("ref-fetch-run").addEventListener("click", async () => {
  try {
    await api("/api/library/fetch/approve", { method: "POST", body: JSON.stringify({ url: state.fetchUrl, digest: state.fetchDigest }) });
    const result = await api("/api/library/fetch/run", { method: "POST", body: JSON.stringify({ url: state.fetchUrl, digest: state.fetchDigest }) });
    setStatus("ref-status", `اتستورد ${result.chars} حرف من صفحة عامة.`, "ok");
    $("ref-fetch-run").disabled = true;
    await loadLibrary();
  } catch (error) { setStatus("ref-status", error.message, "error"); }
});

// -- single request and folder project ---------------------------------
async function submit(dryRun) {
  const prompt = $("prompt").value.trim();
  if (!prompt) { setStatus("status", "اكتب الطلب الأول.", "error"); return; }
  $("submit").disabled = true; $("dry").disabled = true;
  setStatus("status", "جارٍ التنفيذ…");
  try {
    const status = await api("/api/jobs?async=1", { method: "POST", body: JSON.stringify({
      prompt, units: $("units").value, backend: $("backend").value, planner: $("planner").value,
      model: $("model").value.trim(), dry_run: dryRun }) });
    const job = await pollJob(status.job_id);
    const good = job && (job.state === "succeeded" || job.state === "planned");
    setStatus("status", good ? "تم." : "فشل: " + ((job && job.error) || ""), good ? "ok" : "error");
  } catch (error) { setStatus("status", error.message, "error"); }
  finally { $("submit").disabled = false; $("dry").disabled = false; }
}
$("submit").addEventListener("click", () => submit(false));
$("dry").addEventListener("click", () => submit(true));
$("model-check").addEventListener("click", async () => {
  try {
    setStatus("status", "جارٍ فحص الموديل المحلي…");
    const report = await api(`/api/model/probe?model=${encodeURIComponent($("model").value.trim())}&timeout=45`);
    rows("model-report", [
      ["الموديل", report.model || "—"], ["مثبت", report.model_installed === undefined ? "غير معروف" : (report.model_installed ? "نعم" : "لا")],
      ["صيغة المخطط", report.accepted_profile || "—"], ["جاهز", report.ok ? "نعم" : "لا"],
    ]);
    setStatus("status", report.ok ? "الموديل جاهز." : (report.error || "الموديل مش جاهز."), report.ok ? "ok" : "error");
  } catch (error) { setStatus("status", error.message, "error"); }
});
async function loadRoots() {
  try {
    const data = await api("/api/project/roots");
    $("roots").innerHTML = (data.roots || []).length ? data.roots.map((root) =>
      `<div class="row"><span>${esc(root.label)}</span><strong dir="ltr">${esc(root.path)}</strong></div>`).join("")
      : `<div class="muted">مفيش فولدر معتمد. اعتمده من سطر الأوامر:<br><code dir="ltr">python3 -m cadai.cli approve-root --path &lt;folder&gt; --label demo</code></div>`;
    if (data.roots && data.roots.length && !$("project-path").value) $("project-path").value = data.roots[0].path;
    if (data.model) $("model").value = data.model;
  } catch (error) { $("roots").textContent = error.message; }
}
$("read-folder").addEventListener("click", async () => {
  const path = $("project-path").value.trim();
  if (!path) { setStatus("project-status", "اكتب مسار فولدر معتمد.", "error"); return; }
  $("read-folder").disabled = true; $("run-project").disabled = true;
  try {
    const data = await api("/api/project/intake", { method: "POST", body: JSON.stringify({ path }) });
    state.intake = data.intake;
    rows("intake-meta", [["ملفات", data.files_read], ["متطلبات", data.requirements], ["أقسام", (data.sections || []).length]]);
    $("run-project").disabled = false;
    setStatus("project-status", `اتقرأ ${data.files_read} ملف و${(data.sections || []).length} أقسام.`, "ok");
  } catch (error) { setStatus("project-status", error.message, "error"); }
  finally { $("read-folder").disabled = false; }
});
$("run-project").addEventListener("click", async () => {
  if (!state.intake) { setStatus("project-status", "اقرأ الفولدر الأول.", "error"); return; }
  $("run-project").disabled = true;
  setStatus("project-status", "جارٍ التنفيذ…");
  try {
    const learning = [...state.learning, ...[...state.chosen].map((id) => "ref:" + id)];
    const status = await api("/api/project/run?async=1", { method: "POST", body: JSON.stringify({
      intake: state.intake, planners: [$("planner").value], model: $("model").value.trim(),
      learning, dry_run: $("project-dry").checked, backend: $("backend").value }) });
    const job = await pollJob(status.job_id);
    setStatus("project-status", job ? `تم: ${job.state}` : "فشل", job && job.state !== "failed" ? "ok" : "warn");
  } catch (error) { setStatus("project-status", error.message, "error"); }
  finally { $("run-project").disabled = false; }
});

// -- history list and log ----------------------------------------------
async function loadJobs() {
  try {
    const data = await api("/api/jobs?limit=8");
    $("jobs").innerHTML = (data.jobs || []).length ? data.jobs.map((job) =>
      `<div class="item" data-job="${esc(job.job_id)}"><div class="t"><span><span class="dot ${esc(job.state)}"></span>
        ${esc(job.title || job.job_id)}</span></div><div class="s">${esc(job.state)} · ${esc(job.backend || "")}</div></div>`).join("")
      : '<div class="muted">لا وظائف بعد.</div>';
    $("jobs").querySelectorAll("[data-job]").forEach((node) => node.addEventListener("click", () => loadJob(node.dataset.job)));
  } catch (error) { $("jobs").textContent = error.message; }
}
async function loadLog(jobId) {
  try {
    const data = await api(`/api/jobs/${encodeURIComponent(jobId)}/log?limit=120`);
    $("log").textContent = (data.events || []).map((e) => `${e.ts} ${e.level} ${e.stage}: ${e.message}`).join("\n");
  } catch (error) { $("log").textContent = error.message; }
}

// -- init --------------------------------------------------------------
(async function init() {
  await loadHealth();
  await loadProvider();
  await loadDemos();
  await loadJobs();
  await loadRoots();
  await loadHistory();
  await loadLibrary();
  try {
    const learning = await api("/api/learning?limit=8");
    state.learning = new Set();
  } catch (error) { /* the catalog is optional */ }
  try {
    const catalog = await api("/api/learning?limit=30");
    const select = $("ref-fetch-url");
    select.innerHTML = (catalog.sources || []).map((item) =>
      `<option value="${esc(item.url)}">${esc(item.name)}</option>`).join("");
  } catch (error) { /* public import is optional */ }
})();
