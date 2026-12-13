// Dependency-free UI for the local cadai API. Everything runs on this machine.
const $ = (id) => document.getElementById(id);

const state = { jobId: null };

async function api(path, options) {
  const response = await fetch(path, options);
  const isJson = (response.headers.get("content-type") || "").includes("application/json");
  const body = isJson ? await response.json() : await response.text();
  if (!response.ok) {
    const message = isJson ? body.error || JSON.stringify(body) : body;
    throw new Error(message || `HTTP ${response.status}`);
  }
  return body;
}

function setStatus(text, kind) {
  const node = $("status");
  node.textContent = text || "";
  node.className = "status" + (kind ? " " + kind : "");
}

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

function renderMeta(job) {
  const rows = [
    ["رقم الوظيفة", job.job_id],
    ["الحالة", job.state + (job.error ? " - " + job.error : "")],
    ["برنامج الرسم", job.backend],
    ["المخطّط", job.planner + (job.model ? " (" + job.model + ")" : "")],
    ["الوحدات", job.units],
  ];
  if (job.artifact) rows.push(["الملف", job.artifact.name + " - " + job.artifact.bytes + " بايت"]);
  if (job.spec_summary) {
    const ops = Object.entries(job.spec_summary.operations || {}).map(([k, v]) => `${k}×${v}`).join(", ");
    rows.push(["العناصر", ops]);
  }
  if (job.rules && job.rules.warnings && job.rules.warnings.length) rows.push(["تنبيهات", job.rules.warnings.join(" | ")]);
  if (job.notes && job.notes.length) rows.push(["ملاحظات", job.notes.join(" | ")]);
  $("result-meta").innerHTML = rows
    .map(([k, v]) => `<div><strong>${escapeHtml(k)}:</strong> ${escapeHtml(String(v))}</div>`)
    .join("");
}

function escapeHtml(text) {
  return text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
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
    setStatus("اكتب الطلب الأول.", "error");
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
  setStatus("جارٍ التنفيذ...");
  try {
    const job = await api("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    await showJob(job);
    setStatus(job.state === "succeeded" || job.state === "planned" ? "تم." : "فشل: " + job.error,
      job.state === "succeeded" || job.state === "planned" ? "ok" : "error");
  } catch (error) {
    setStatus(error.message, "error");
  } finally {
    $("submit").disabled = false;
    $("dry").disabled = false;
  }
}

async function loadJobs() {
  try {
    const data = await api("/api/jobs?limit=8");
    $("jobs").innerHTML = data.jobs.length
      ? data.jobs.map((job) => `<div><strong>${escapeHtml(job.job_id)}</strong> - ${escapeHtml(job.state)} - ${escapeHtml(job.backend)} - ${escapeHtml(job.stage)}</div>`).join("")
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
      ? data.results.map((item) => `<div><strong>${escapeHtml(item.title)}</strong> - ${escapeHtml(item.id)}<br>${escapeHtml((item.prompt || "").slice(0, 160))}</div>`).join("")
      : "<div>لا نتائج.</div>";
  } catch (error) {
    $("knowledge-results").textContent = error.message;
  }
}

$("submit").addEventListener("click", () => submit(false));
$("dry").addEventListener("click", () => submit(true));
$("knowledge-search").addEventListener("click", searchKnowledge);
loadHealth();
loadJobs();
