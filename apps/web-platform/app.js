// Dependency-free UI for the local cadai API. Everything runs on this machine.
const $ = (id) => document.getElementById(id);

const state = { jobId: null, intake: null, learning: new Set(), roots: [] };

function esc(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function api(path, options) {
  const response = await fetch(path, options);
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

function setStatus(id, text, kind) {
  const node = $(id);
  node.textContent = text || "";
  node.className = "status" + (kind ? " " + kind : "");
}

function showRaw(id, value) {
  const node = $(id);
  if (!node) return;
  if (!value) {
    node.hidden = true;
    node.textContent = "";
    return;
  }
  node.hidden = false;
  node.textContent = typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

function rows(target, pairs) {
  $(target).innerHTML = pairs
    .filter(([, value]) => value !== undefined && value !== null && value !== "")
    .map(([key, value]) => `<div><strong>${esc(key)}:</strong> <span dir="auto">${esc(value)}</span></div>`)
    .join("");
}

// -- header ------------------------------------------------------------
async function loadHealth() {
  try {
    const health = await api("/api/health");
    const badge = $("offline-badge");
    const policy = health.network.policy;
    const storage = health.storage && health.storage.adapter ? health.storage.adapter : "none";
    badge.textContent = `الشبكة: ${policy === "loopback-only" ? "مقفولة، سماح للجهاز نفسه فقط" : policy} · البحث: ${storage} · الإصدار ${health.version}`;
    badge.className = "badge" + (policy === "loopback-only" ? "" : " warn");
  } catch (error) {
    const badge = $("offline-badge");
    badge.textContent = "تعذّر الاتصال بالـAPI المحلي: " + error.message;
    badge.className = "badge warn";
  }
}

// -- single request ----------------------------------------------------
function renderMeta(job) {
  const pairs = [
    ["رقم الوظيفة", job.job_id],
    ["الحالة", job.state + (job.error ? " - " + job.error : "")],
    ["برنامج الرسم", job.backend],
    ["المخطّط", job.planner + (job.model ? " (" + job.model + ")" : "")],
    ["الوحدات", job.units],
  ];
  if (job.artifact) pairs.push(["الملف", job.artifact.name + " - " + job.artifact.bytes + " بايت"]);
  if (job.spec_summary) {
    const ops = Object.entries(job.spec_summary.operations || {}).map(([k, v]) => `${k}×${v}`).join(", ");
    pairs.push(["العناصر", ops]);
  }
  if (job.rules && job.rules.warnings && job.rules.warnings.length) pairs.push(["تنبيهات", job.rules.warnings.join(" | ")]);
  if (job.notes && job.notes.length) pairs.push(["ملاحظات", job.notes.join(" | ")]);
  rows("result-meta", pairs);
}

async function showJob(job) {
  state.jobId = job.job_id;
  $("result-panel").hidden = false;
  renderMeta(job);
  const link = $("artifact-link");
  if (job.artifact) {
    link.href = `/api/jobs/${job.job_id}/artifact`;
    link.textContent = "تنزيل " + job.artifact.name;
    link.hidden = false;
  } else {
    link.hidden = true;
  }
  try {
    const svg = await api(`/api/jobs/${job.job_id}/preview`);
    $("preview").innerHTML = svg;
  } catch (error) {
    $("preview").textContent = "لا توجد معاينة: " + error.message;
  }
  try {
    const spec = await api(`/api/jobs/${job.job_id}`);
    $("spec").textContent = JSON.stringify(spec, null, 2);
    const log = await api(`/api/jobs/${job.job_id}/log?limit=60`);
    $("log").textContent = log.events.map((e) => `${e.ts} ${e.level} ${e.stage}: ${e.message}`).join("\n");
  } catch (error) {
    $("log").textContent = error.message;
  }
  loadJobs();
}

async function submit(dryRun) {
  const prompt = $("prompt").value.trim();
  if (!prompt) {
    setStatus("status", "اكتب الطلب الأول.", "error");
    return;
  }
  const payload = {
    prompt,
    units: $("units").value,
    backend: $("backend").value,
    planner: $("planner").value,
    model: $("model").value.trim(),
    dry_run: dryRun,
  };
  $("submit").disabled = true;
  $("dry").disabled = true;
  showRaw("status-detail", "");
  setStatus("status", "جارٍ التنفيذ...");
  try {
    const job = await api("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    await showJob(job);
    const good = job.state === "succeeded" || job.state === "planned";
    setStatus("status", good ? "تم." : "فشل: " + job.error, good ? "ok" : "error");
    if (!good) showRaw("status-detail", job.error || "");
  } catch (error) {
    setStatus("status", error.message, "error");
    showRaw("status-detail", error.body && error.body !== error.message ? error.body : "");
  } finally {
    $("submit").disabled = false;
    $("dry").disabled = false;
  }
}

// -- local model check -------------------------------------------------
async function probeModel() {
  const model = $("model-probe").value.trim() || $("model").value.trim();
  $("model-check").disabled = true;
  showRaw("model-raw", "");
  rows("model-report", []);
  setStatus("model-status", "جارٍ فحص الموديل المحلي...");
  try {
    const report = await api(`/api/model/probe?model=${encodeURIComponent(model)}&timeout=60`);
    const pairs = [
      ["الموديل المطلوب", report.model || "(لم يُحدَّد)"],
      ["الموديلات المثبتة", (report.available_models || []).join(", ") || "لم يصل رد"],
      ["الموديل موجود", report.model_installed === undefined ? "غير معروف" : (report.model_installed ? "نعم" : "لا")],
    ];
    (report.profiles || []).forEach((item) => {
      pairs.push([`صيغة المخطط ${item.profile}`, item.accepted ? "مقبولة" : "مرفوضة: " + (item.detail || "")]);
    });
    rows("model-report", pairs);
    if (report.ok) {
      setStatus("model-status", "الموديل جاهز. الصيغة المقبولة: " + (report.accepted_profile || "full"), "ok");
    } else {
      setStatus("model-status", report.error || "الموديل غير جاهز. الرد الأصلي تحت.", "error");
      showRaw("model-raw", report);
    }
  } catch (error) {
    setStatus("model-status", error.message, "error");
  } finally {
    $("model-check").disabled = false;
  }
}

// -- project folder ----------------------------------------------------
async function loadRoots() {
  try {
    const data = await api("/api/project/roots");
    state.roots = data.roots || [];
    $("roots").innerHTML = state.roots.length
      ? state.roots.map((root) => `<div><strong>${esc(root.label)}</strong> - <code dir="ltr">${esc(root.path)}</code>${root.exists ? "" : ' <span class="warn-text">(غير موجود)</span>'}</div>`).join("")
      : `<div>لا يوجد فولدر معتمد بعد. اعتمد فولدرًا بأمر واحد من سطر الأوامر:<br><code dir="ltr">python3 -m cadai.cli approve-root --path &lt;folder&gt; --label demo</code><br>وبعدها أعد تشغيل السيرفر. الفولدر لا يُقرأ قبل اعتماده، والقراءة فقط.</div>`;
    if (state.roots.length && !$("project-path").value) $("project-path").value = state.roots[0].path;
    if (data.model) $("project-model").value = data.model;
  } catch (error) {
    $("roots").textContent = error.message;
  }
}

async function readFolder() {
  const path = $("project-path").value.trim();
  if (!path) {
    setStatus("project-status", "اكتب مسار فولدر معتمد.", "error");
    return;
  }
  $("read-folder").disabled = true;
  $("run-project").disabled = true;
  state.intake = null;
  showRaw("intake-raw", "");
  setStatus("project-status", "جارٍ قراءة الفولدر...");
  try {
    const data = await api("/api/project/intake", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    state.intake = data.intake;
    rows("intake-meta", [
      ["الفولدر", data.folder],
      ["ملفات ظاهرة", String(data.files_listed)],
      ["ملفات مقروءة", String(data.files_read)],
      ["متطلبات", String(data.requirements)],
      ["أقسام", String((data.sections || []).length)],
      ["الوحدات", data.units],
    ]);
    $("intake-sections").innerHTML = (data.sections || [])
      .map((s) => `<div><strong>${esc(s.id)}</strong> - ${esc(s.title)} (${s.requirements} متطلب)</div>`)
      .join("");
    const notes = [...(data.notes || [])];
    (data.errors || []).forEach((item) => notes.push(`${item.path || ""}: ${item.reason || item.message || JSON.stringify(item)}`));
    showRaw("intake-raw", notes.join("\n"));
    $("run-project").disabled = false;
    setStatus("project-status", `تمت قراءة ${data.files_read} ملف و${data.requirements} متطلب في ${(data.sections || []).length} أقسام.`, "ok");
  } catch (error) {
    setStatus("project-status", error.message, "error");
  } finally {
    $("read-folder").disabled = false;
  }
}

async function loadSectionPreviews(jobId, sections) {
  const target = $("project-parts");
  target.innerHTML = "";
  const planned = sections.filter((s) => s.status === "planned");
  for (const section of planned) {
    const box = document.createElement("div");
    box.className = "part";
    box.innerHTML = `<div class="part-title">${esc(section.id)} - ${esc(section.title)}</div><div class="part-body">…</div>`;
    target.appendChild(box);
    try {
      const svg = await api(`/api/jobs/${jobId}/sections/${encodeURIComponent(section.id)}/preview`);
      box.querySelector(".part-body").innerHTML = svg;
    } catch (error) {
      box.querySelector(".part-body").textContent = error.message;
    }
  }
}

async function runProject() {
  if (!state.intake) {
    setStatus("project-run-status", "اقرأ الفولدر الأول.", "error");
    return;
  }
  const planner = $("project-planner").value;
  const payload = {
    intake: state.intake,
    planners: [planner],
    model: planner === "ollama" ? $("project-model").value.trim() : "",
    learning: [...state.learning],
    dry_run: $("project-dry").checked,
    backend: "svg",
  };
  $("run-project").disabled = true;
  showRaw("project-run-raw", "");
  rows("project-meta", []);
  rows("project-sections", []);
  $("project-preview").innerHTML = "";
  $("project-parts").innerHTML = "";
  setStatus("project-run-status", "جارٍ التنفيذ...");
  try {
    const job = await api("/api/project/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const sections = job.sections || [];
    const drawn = sections.filter((s) => s.status === "planned").length;
    rows("project-meta", [
      ["رقم الوظيفة", job.job_id],
      ["الحالة", job.state],
      ["الأقسام المرسومة", `${drawn} من ${sections.length}`],
      ["الملف", job.artifact ? job.artifact.name + " - " + job.artifact.bytes + " بايت" : "معاينة فقط"],
      ["التحقق", job.validation && job.validation.ok === false ? job.validation.errors.join(" | ") : "سليم"],
      ["خطأ", job.error],
    ]);
    $("project-sections").innerHTML = sections
      .map((s) => `<div><strong>${esc(s.id)}</strong> ${esc(s.title)} - <span class="${s.status === "planned" ? "ok-text" : "warn-text"}">${esc(s.status)}</span>${s.error ? " - " + esc(s.error) : ""}</div>`)
      .join("");
    if (job.preview) {
      try {
        $("project-preview").innerHTML = await api(`/api/jobs/${job.job_id}/preview`);
      } catch (error) {
        $("project-preview").textContent = error.message;
      }
      await loadSectionPreviews(job.job_id, sections);
    }
    const good = job.state === "succeeded" || job.state === "partial" || job.state === "planned";
    setStatus("project-run-status", good ? `تم: ${job.state}` : "فشل: " + job.error, good ? "ok" : "error");
    showRaw("project-run-raw", good ? (job.notes || []).join("\n") : (job.error || ""));
    loadJobs();
  } catch (error) {
    setStatus("project-run-status", error.message, "error");
  } finally {
    $("run-project").disabled = false;
  }
}

// -- online review files (read only) -----------------------------------
async function loadDrafts() {
  try {
    const data = await api("/api/online/drafts");
    const drafts = data.drafts || [];
    $("drafts").innerHTML = drafts.length
      ? drafts.map((item) => `<div><strong>${esc(item.job)}</strong> - ${esc(item.section)} - ${esc(item.status)} - ${item.bytes} بايت - <span dir="ltr">${esc(item.host)}</span> - <code dir="ltr">${esc((item.digest || "").slice(0, 12))}</code> <button class="chip" data-job="${esc(item.job)}" data-section="${esc(item.section)}">اعرض الطلب</button></div>`).join("")
      : "<div>مفيش طلبات أونلاين مكتوبة. الملفات بتتكتب بس لما تشغّل <code dir=\"ltr\">cadai project --online-sections</code> من سطر الأوامر.</div>";
    $("drafts").querySelectorAll("button[data-job]").forEach((button) => {
      button.addEventListener("click", () => showDraft(button.dataset.job, button.dataset.section));
    });
  } catch (error) {
    $("drafts").textContent = error.message;
  }
}

async function showDraft(job, section) {
  try {
    const data = await api(`/api/online/drafts/${encodeURIComponent(job)}/${encodeURIComponent(section)}`);
    const record = data.record || {};
    rows("draft-meta", [
      ["الحالة", record.status],
      ["المضيف", record.host],
      ["العنوان", record.url],
      ["تصنيف المحتوى", record.content_class],
      ["الحجم", String(record.bytes || 0) + " بايت"],
      ["البصمة", record.digest],
      ["أمر الموافقة (سطر الأوامر فقط)", data.approve_command],
      ["ملاحظة", data.note],
    ]);
    showRaw("draft-body", record.body || "(مفيش نص)");
  } catch (error) {
    rows("draft-meta", [["خطأ", error.message]]);
    showRaw("draft-body", "");
  }
}

// -- learning sources --------------------------------------------------
function renderChosen() {
  const ids = [...state.learning];
  $("learning-chosen").innerHTML = ids.length
    ? `<div><strong>مراجع مختارة للمشروع:</strong> ${ids.map(esc).join(", ")}</div>`
    : "<div>لم تختر مراجع. المشروع يمشي بدونها.</div>";
}

async function searchLearning(tag) {
  const query = $("learning-query").value.trim();
  const chosenTag = tag !== undefined ? tag : "";
  try {
    const data = await api(`/api/learning?q=${encodeURIComponent(query)}&tag=${encodeURIComponent(chosenTag)}&limit=8`);
    $("learning-tags").innerHTML = (data.tags || [])
      .map((item) => `<button class="chip" data-tag="${esc(item)}">${esc(item)}</button>`)
      .join("");
    $("learning-results").innerHTML = (data.sources || []).map((item) => `
      <label class="source">
        <input type="checkbox" data-id="${esc(item.id)}" ${state.learning.has(item.id) ? "checked" : ""}>
        <span><strong>${esc(item.name)}</strong> - ${esc(item.license)} - <span dir="ltr">${esc(item.url)}</span></span>
      </label>`).join("") || "<div>لا نتائج.</div>";
    $("learning-results").querySelectorAll("input[data-id]").forEach((box) => {
      box.addEventListener("change", () => {
        if (box.checked) state.learning.add(box.dataset.id);
        else state.learning.delete(box.dataset.id);
        renderChosen();
      });
    });
  } catch (error) {
    $("learning-results").textContent = error.message;
  }
}

// -- history -----------------------------------------------------------
async function loadJobs() {
  try {
    const data = await api("/api/jobs?limit=8");
    $("jobs").innerHTML = data.jobs.length
      ? data.jobs.map((job) => `<div><strong>${esc(job.job_id)}</strong> - ${esc(job.state)} - ${esc(job.backend)} - ${esc(job.stage)}${job.kind ? " - " + esc(job.kind) : ""}</div>`).join("")
      : "<div>لا توجد وظائف بعد.</div>";
  } catch (error) {
    $("jobs").textContent = error.message;
  }
}

async function searchKnowledge() {
  const query = $("knowledge-query").value.trim();
  if (!query) return;
  try {
    const data = await api(`/api/knowledge/search?q=${encodeURIComponent(query)}&limit=5`);
    $("knowledge-results").innerHTML = data.results.length
      ? data.results.map((item) => `<div><strong>${esc(item.title)}</strong> - ${esc(item.id)}<br>${esc((item.prompt || "").slice(0, 160))}</div>`).join("")
      : "<div>لا نتائج.</div>";
  } catch (error) {
    $("knowledge-results").textContent = error.message;
  }
}

$("submit").addEventListener("click", () => submit(false));
$("dry").addEventListener("click", () => submit(true));
$("knowledge-search").addEventListener("click", searchKnowledge);
$("model-check").addEventListener("click", probeModel);
$("read-folder").addEventListener("click", readFolder);
$("run-project").addEventListener("click", runProject);
$("learning-search").addEventListener("click", () => searchLearning());
$("drafts-refresh").addEventListener("click", loadDrafts);
$("learning-tags").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-tag]");
  if (button) searchLearning(button.dataset.tag);
});
loadHealth();
loadJobs();
loadRoots();
loadDrafts();
renderChosen();
