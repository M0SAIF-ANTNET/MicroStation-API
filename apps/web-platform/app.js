// cadai dashboard: everything runs on this machine, against the loopback API.
const $ = (id) => document.getElementById(id);
const state = { job: null, section: null, demos: [], refs: [], learning: new Set(), chosen: new Set(),
                provider: null, online: null, formats: null, timeout: 0, intake: null,
                fetchDigest: "", fetchUrl: "", ticker: null, view: "start" };

// Two views. "start" is the request form and the folder control, with a compact
// strip of recent jobs; "workspace" is the rail, canvas and exports. The
// workspace is only revealed by a submitted run or by opening a job, so the page
// never opens on an empty viewer.
function setView(view) {
  state.view = view === "workspace" ? "workspace" : "start";
  document.body.dataset.view = state.view;
  $("view-toggle").textContent = state.view === "start" ? "Workspace" : "Start";
  if (state.view === "workspace") setTimeout(fitView, 30);
}
$("view-toggle").addEventListener("click", () => {
  // A deliberate choice by the person using the page. The initial render at the
  // end of startup must not undo it.
  state.manualView = true;
  setView(state.view === "start" ? "workspace" : "start");
});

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
  if (method === "POST" || method === "DELETE") {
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
function dur(fromIso, toIso) {
  const from = Date.parse(fromIso || "");
  const to = Date.parse(toIso || "");
  if (!Number.isFinite(from) || !Number.isFinite(to) || to < from) return "";
  const seconds = Math.round((to - from) / 1000);
  if (seconds < 60) return seconds + "s";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return minutes + "m " + (seconds % 60) + "s";
  return Math.floor(minutes / 60) + "h " + (minutes % 60) + "m";
}
function ago(iso) {
  if (!iso) return "";
  const then = Date.parse(iso);
  if (!Number.isFinite(then)) return "";
  const seconds = Math.max(0, Math.round((Date.now() - then) / 1000));
  if (seconds < 60) return seconds + "s";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return minutes + "m " + (seconds % 60) + "s";
  return Math.floor(minutes / 60) + "h " + (minutes % 60) + "m";
}

// -- canvas ------------------------------------------------------------
// The drawing is fitted by the browser: the SVG fills the viewport and its
// viewBox is letterboxed with preserveAspectRatio. Pan and zoom are a transform
// around the centre, so a window resize can never leave the sheet off-screen.
const view = { scale: 1, x: 0, y: 0 };
const FINISHED = new Set(["succeeded", "partial", "failed", "planned", "cancelled"]);
const OPEN_STATES = new Set(["queued", "running"]);

function applyView() {
  // Zoom by resizing the drawing, not by scaling a bitmap. A CSS scale() makes
  // the browser rasterise the sheet once and stretch the pixels, which is why
  // lines and text went soft at 300%: the SVG is vector, so it has to be laid
  // out at the zoomed size to stay sharp.
  const inner = $("canvas-inner");
  inner.style.transform = `translate(${view.x}px, ${view.y}px)`;
  const svg = inner.querySelector("svg");
  if (svg) {
    const baseW = Number(svg.dataset.baseW || svg.getAttribute("width") || 900);
    const baseH = Number(svg.dataset.baseH || svg.getAttribute("height") || 663);
    svg.dataset.baseW = baseW;
    svg.dataset.baseH = baseH;
    svg.style.width = (baseW * view.scale) + "px";
    svg.style.height = (baseH * view.scale) + "px";
  }
  $("zoom").textContent = Math.round(view.scale * 100) + "%";
}
function fitView() {
  view.scale = 1; view.x = 0; view.y = 0;
  applyView();
}
// The viewer script drives the same transform, so the state is shared here
// rather than duplicated there.
window.cadaiView = { view, applyView, fitView };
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
    ["draw", "section", "log", "files"].forEach((name) => { $("pane-" + name).hidden = name !== button.dataset.tab; });
  });
});
function openTab(name) {
  const button = document.querySelector(`.tab[data-tab="${name}"]`);
  if (button) button.click();
}
document.querySelectorAll(".tab[data-pane]").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".tab[data-pane]").forEach((other) => other.classList.toggle("on", other === button));
    ["provider", "storage", "references", "models", "rules"].forEach((name) => { $("pane-" + name).hidden = name !== button.dataset.pane; });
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
    net.textContent = policy === "loopback-only" ? "network: blocked" : "network: allowed " + (health.network.allowed_hosts || []).join(", ");
    net.className = "pill " + (policy === "loopback-only" ? "ok" : "warn");
    const online = health.online || {};
    const provider = $("pill-provider");
    provider.textContent = online.provider ? `${online.provider}${online.key_configured ? " - key in memory" : " - no key"}` : "no provider";
    provider.className = "pill " + (online.key_configured ? "ok" : "");
    const mode = $("pill-mode");
    mode.textContent = online.mode === "public_demo" ? "public demo mode" : "company mode: offline";
    mode.className = "pill " + (online.mode === "public_demo" ? "warn" : "ok");
    const pool = health.pool || {};
    const limits = pool.limits || {};
    $("pill-pool").textContent = pool.tracked === undefined ? "pool: -" :
      `running ${pool.running} - queued ${pool.queued}`;
    $("pill-pool").title = Object.entries(limits).map(([name, size]) => `${name}: ${size}`).join("  ");
    $("st-queue").textContent = pool.tracked === undefined ? "" :
      `pool: ${pool.running} running, ${pool.queued} queued (limits ${Object.entries(limits).map(([n, s]) => n + " " + s).join(", ")})`;
  } catch (error) {
    $("pill-network").textContent = "API unreachable";
    $("pill-network").className = "pill bad";
  }
}

// -- job plumbing ------------------------------------------------------
function renderStatusBar() {
  const job = state.job;
  if (!job) { $("st-job").textContent = "-"; return; }
  $("st-job").textContent = job.job_id;
  $("st-state").textContent = "state: " + (job.state || "-");
  const stageEntry = (job.stages || []).at(-1);
  const active = OPEN_STATES.has(job.state);
  const since = stageEntry?.at || job.queue?.started_at || job.created_at;
  const stageText = stageEntry?.detail || (job.state === "queued" ? "Waiting in queue" : job.stage || "");
  const stillWaiting = active && job.stage === "plan" && Date.now() - Date.parse(since) >= 60000;
  $("st-stage").textContent = active ? `${stageText} (${ago(since)} in stage)` +
    (stillWaiting ? " - no stage change yet; you can cancel" : "")
    : [job.stage || "", job.route_note || ""].filter(Boolean).join(" - ");
  $("st-units").textContent = job.units ? "units: " + job.units : "";
  const summary = job.spec_summary || {};
  $("st-ops").textContent = summary.op_count ? `items: ${summary.op_count}` : "";
  const coverage = job.coverage && job.coverage.applicable ? job.coverage : null;
  const counts = (coverage && coverage.counts) || {};
  const itemCounts = job.items || null;
  $("st-coverage").textContent = coverage
    ? `requested: ${counts.verified || 0}/${counts.requested || 0} drawn` +
      (coverage.not_drawn ? ` - ${coverage.not_drawn} not drawn` : "")
    : itemCounts ? `items: ${itemCounts.drawn}/${itemCounts.total} drawn` +
      (itemCounts.failed ? ` - ${itemCounts.failed} failed` : "") : "";
  $("st-coverage").className = (coverage && coverage.not_drawn) || (itemCounts && itemCounts.failed)
    ? "warn-text" : "";
  const page = state.formats && state.formats.page;
  $("st-sheet").textContent = page && page.width_mm
    ? `sheet: ${page.width_mm} x ${page.height_mm} mm${page.exact ? "" : " (unitless, 1 unit = 1 mm)"}` : "";
  const queue = job.queue || {};
  const progress = job.progress || {};
  const bits = [];
  if (queue.state) bits.push(`queue: ${queue.state} on ${queue.resource || "local"}`);
  if (job.state === "queued") bits.push("waiting; no percentage until it starts");
  else if (progress.percent !== undefined) {
    bits.push(`${progress.percent}%${progress.total ? ` (${progress.done}/${progress.total} sections)` : ""}` +
      `${progress.verified ? " - artifact written" : ""}`);
  }
  if (queue.queue_reason && job.state === "queued") bits.push(queue.queue_reason);
  $("st-queue").textContent = bits.join(" - ");
  const cancel = $("cancel-job");
  cancel.hidden = !(job.state === "queued" || job.state === "running");
  cancel.onclick = async () => {
    cancel.disabled = true;
    try {
      const result = await api(`/api/jobs/${encodeURIComponent(job.job_id)}/cancel`, { method: "POST" });
      setStatus("status", result.reason || "Cancel requested.", "warn");
      await loadJob(job.job_id);
    } catch (error) { setStatus("status", error.message, "error"); }
    finally { cancel.disabled = false; }
  };
}
// -- feedback on a finished drawing -----------------------------------
// What he typed into a feedback panel, kept by job so a rebuild of the job list
// cannot lose it. The panel is open for a finished job, which is exactly when
// other jobs are still polling, so a rebuild is the normal case, not a corner.
function feedbackDraft(jobId) {
  window.cadaiFeedbackDraft = window.cadaiFeedbackDraft || {};
  return window.cadaiFeedbackDraft[jobId] || {};
}
function rememberFeedback(event) {
  const box = event.target.closest && event.target.closest("details.feedback[data-fb]");
  if (!box) return;
  const read = (selector) => {
    const node = box.querySelector(selector);
    return node ? node.value : undefined;
  };
  window.cadaiFeedbackDraft = window.cadaiFeedbackDraft || {};
  window.cadaiFeedbackDraft[box.dataset.fb] = {
    rating: read("[data-fb-rating]"), text: read("[data-fb-text]"),
    layer: read("[data-fb-layer]"), note: read("[data-fb-note]"),
  };
}
document.addEventListener("input", rememberFeedback, true);
document.addEventListener("change", rememberFeedback, true);

function feedbackPanel(job) {
  const id = job.job_id;
  const draft = feedbackDraft(id);
  const note = (window.cadaiFeedbackNote || {})[id] || "";
  const wasOpen = note || (window.cadaiFeedbackOpen || {})[id];
  const ratings = [["5", "5 - right"], ["4", "4"], ["3", "3"], ["2", "2"], ["1", "1 - wrong"]];
  const rating = ratings.map(([value, text]) =>
    `<option value="${value}"${(draft.rating || "5") === value ? " selected" : ""}>${text}</option>`).join("");
  return `<details class="feedback" data-fb="${esc(id)}"${wasOpen ? " open" : ""}>
        <summary>Rate this drawing</summary>
        <div class="fb-grid">
          <label>Rating
            <select data-fb-rating>${rating}</select></label>
          <label>Text at least (mm)<input type="number" step="0.1" min="0.5" max="100" data-fb-text
            placeholder="keep" value="${esc(draft.text || "")}"></label>
          <label>Layer<input data-fb-layer dir="ltr" placeholder="keep" value="${esc(draft.layer || "")}"></label>
        </div>
        <label class="fb-note">What was wrong<input data-fb-note placeholder="optional"
          value="${esc(draft.note || "")}"></label>
        <button class="secondary" type="button" data-fb-save>Save as a rule for every later drawing</button>
        <p class="status" data-fb-status>${esc(note)}</p>
      </details>`;
}
function jobBadge(job) {
  const queue = job.queue || {};
  if (job.state === "queued") return "queued";
  if (job.state === "running") return "running";
  return job.state || "?";
}
function renderStartJobs(jobs) {
  const active = jobs.filter((job) => OPEN_STATES.has(job.state)).length;
  $("start-note").textContent = active ? `${active} active` : "";
  $("start-jobs").innerHTML = jobs.length ? jobs.slice(0, 4).map((job) => {
    const queue = job.queue || {};
    const why = job.state === "queued" && queue.queue_reason ? queue.queue_reason
      : job.state === "failed" ? String(job.error || "").slice(0, 90) : "";
    return `<button class="start-job" type="button" data-job="${esc(job.job_id)}">
      <span class="badge ${esc(jobBadge(job))}">${esc(jobBadge(job))}</span>
      <span class="name">${esc(job.title || job.job_id)}</span>
      <span class="why">${esc(why)}</span></button>`;
  }).join("") : '<span class="muted">No jobs yet. The first run opens the workspace.</span>';
  $("start-jobs").querySelectorAll("[data-job]").forEach((node) => {
    node.addEventListener("click", async () => {
      setView("workspace");
      await loadJob(node.dataset.job);
    });
  });
}
// The tag the screen shows is the tag the job gets. If the field was cleared by
// a form reset, the model list in Settings still holds the tags.
function modelTag() {
  const typed = ($("model").value || "").trim();
  if (typed) return typed;
  try {
    const saved = JSON.parse(localStorage.getItem("cadai.models") || "[]");
    if (Array.isArray(saved) && saved.length) return String(saved[0]).trim();
  } catch (error) { /* ignore a broken list */ }
  return "";
}

function renderJobs(list) {
  const jobs = list || [];
  renderStartJobs(jobs);
  const open = jobs.filter((job) => OPEN_STATES.has(job.state)).length;
  const running = jobs.filter((job) => job.state === "running").length;
  const queued = jobs.filter((job) => job.state === "queued").length;
  $("pill-pool").textContent = `running ${running} - queued ${queued}`;
  $("pill-pool").className = "pill " + (running + queued ? "warn" : "ok");
  $("jobs-note").textContent = open ? `${open} active` : "";
  // The list is rebuilt on every poll, and a rebuild replaces every input in
  // it. While the cursor is in one of its fields, leave the list alone: a poll
  // that lands mid-sentence used to wipe the note he was typing, which is why
  // the feedback panel opened but could not be typed into. What he typed is
  // also kept in cadaiFeedbackDraft, so a rebuild after a blur restores it.
  const active = document.activeElement;
  if (active && $("jobs").contains(active) && /^(INPUT|SELECT|TEXTAREA)$/.test(active.tagName)) {
    return;
  }
  const expanded = new Map([...$("jobs").querySelectorAll("details.subtasks[open]")]
    .map(node => [node.closest("[data-job]").dataset.job, node.scrollTop]));
  $("jobs").innerHTML = jobs.length ? jobs.map((job) => {
    const queue = job.queue || {};
    const took = dur(queue.started_at || job.created_at, queue.finished_at || job.finished_at);
    const elapsed = job.state === "queued" ? `waiting ${ago(queue.queued_at || job.created_at)}`
      : job.state === "running" ? `running ${ago(queue.started_at || job.created_at)}`
        : `finished in ${took || "under a second"}`;
    const reason = job.state === "queued" && queue.queue_reason ? queue.queue_reason : "";
    const progress = job.progress || {};
    const bar = job.state === "queued"
      ? '<div class="bar-track queued"><span>waiting</span></div>'
      : (progress.percent === undefined ? ""
        : `<div class="bar-track"><i style="width:${Math.max(0, Math.min(100, progress.percent))}%"></i>
           <span>${progress.percent}%${progress.total ? ` - ${progress.done}/${progress.total} sections` : ""}
           ${progress.verified ? " - artifact written" : ""}</span></div>`);
    const skipped = job.sections_skipped ? ` - ${job.sections_skipped} section(s) not run` : "";
    const cov = job.coverage && job.coverage.applicable ? job.coverage : null;
    const counts = job.items || null;
    const itemLine = counts ? `<br><span class="why${counts.failed ? " bad-text" : ""}">items ${counts.drawn}/${counts.total} drawn` +
      (counts.failed ? `, ${counts.failed} failed` : "") + `</span>` : "";
    const covLine = cov ? `<br><span class="why${cov.not_drawn ? " bad-text" : ""}">items ${(cov.counts || {}).verified || 0}/${(cov.counts || {}).requested || 0} drawn` +
      (cov.not_drawn ? `: ${(cov.items || []).map((row) => `#${row.index}`).join(", ")} not drawn` : "") +
      `</span>` : "";
    const subs = (job.subtasks || []).length
      ? `<details class="subtasks"${expanded.has(job.job_id) ? " open" : ""}><summary>${job.subtasks.length} sub-tasks</summary>` +
        job.subtasks.map((row) => `<div class="subtask" title="${esc(row.reason || "")}">` +
          `<span class="mono">${row.item ? `#${esc(row.item)} ` : ""}${esc(row.id)}</span> ${esc(row.title || "")} ` +
          `<span class="badge ${row.route === "deterministic" ? "succeeded" : row.route === "online" ? "running" : "planned"}">${esc(({local_model: "Local model", deterministic: "No model", online: "Online AI"})[row.route] || row.route)}</span> ` +
          `<span class="muted">${esc(row.state || "")}</span></div>`).join("") +
        `</details>`
      : "";
    return `<div class="item ${state.job && state.job.job_id === job.job_id ? "on" : ""}" data-job="${esc(job.job_id)}">
      <div class="t"><span><span class="dot ${esc(jobBadge(job))}"></span> ${esc(job.title || job.job_id)}</span>
        <span class="badge ${esc(jobBadge(job))}">${esc(jobBadge(job))}</span></div>
      ${bar}
      <div class="s">${esc(job.backend || "")} - ${esc(job.kind || "job")} - ${esc(elapsed)}${esc(skipped)}
        ${reason ? `<br><span class="why">${esc(reason)}</span>` : ""}
        ${job.state === "running" ? `<br>${esc(job.stage_detail || job.stage)} (${esc(ago(job.stage_at || queue.started_at || job.created_at))} in stage)` : ""}
        ${job.route_note ? `<br><span class="why">${esc(job.route_note)}</span>` : ""}
        ${itemLine}
        ${covLine}
        ${job.edits ? `<br>Revision of ${esc(job.edits)}` : ""}
        ${job.error ? `<br><span class="why bad-text">${esc(String(job.error).slice(0, 180))}</span>` : ""}</div>
      ${subs}
      ${OPEN_STATES.has(job.state) ? "" : feedbackPanel(job)}
      <div class="card-actions">
        <button class="ghost" type="button" data-edit="${esc(job.job_id)}" ${OPEN_STATES.has(job.state) ? "disabled" : ""}>Edit</button>
        <button class="ghost del" type="button" data-del="${esc(job.job_id)}">Delete</button>
      </div>
    </div>`;
  }).join("") : '<div class="muted">No jobs yet.</div>';
  $("jobs").querySelectorAll("[data-job]").forEach((node) => {
    node.addEventListener("click", () => loadJob(node.dataset.job));
  });
  $("jobs").querySelectorAll("[data-edit]").forEach((node) => {
    node.addEventListener("click", async (event) => {
      event.stopPropagation();
      await startEditing(node.dataset.edit);
    });
  });
  $("jobs").querySelectorAll("details.subtasks").forEach((node) => {
    node.scrollTop = expanded.get(node.closest("[data-job]").dataset.job) || 0;
    node.addEventListener("click", (event) => event.stopPropagation());
  });
  $("jobs").querySelectorAll("[data-del]").forEach((node) => {
    node.addEventListener("click", async (event) => {
      event.stopPropagation();
      if (!window.confirm("Delete this task and its files?")) return;
      try {
        const result = await api(`/api/jobs/${encodeURIComponent(node.dataset.del)}`, { method: "DELETE" });
        setStatus("status", result.reason || "Deleted.", "ok");
        if (state.job && state.job.job_id === node.dataset.del) { state.job = null; renderStatusBar(); }
        await loadJobs();
      } catch (error) { setStatus("status", error.message, "error"); }
    });
  });
}
async function loadJobs() {
  try {
    const data = await api("/api/jobs?limit=12");
    renderJobs(data.jobs || []);
  } catch (error) { $("jobs").textContent = error.message; }
}
// A failed job says what happened and what to do about it, in the same panel
// that started it. A timeout is a slow run; a refused connection is a missing
// service. The words differ because the remedies differ.
function renderJobHelp(job) {
  const node = $("job-help");
  const error = (job && job.error) || "";
  if (!error || job.state === "cancelled") {
    node.hidden = true;
    node.textContent = "";
    return;
  }
  let text = "";
  if (/did not finish within/.test(error)) {
    text = "Slow run, not a missing service: the local model took the request and did not answer before the " +
      "deadline. Raise the model deadline (Draw panel, or planner.timeout in the config), use a smaller model, " +
      "or run the text as a folder project so each section gets its own call. Nothing was sent anywhere.";
  } else if (/No model was called/.test(error)) {
    text = "Fix or split the numbered items above and run again.";
  } else if (/did not answer/.test(error)) {
    text = "The local model server did not answer at all. Start it (ollama serve), use Check model, then run the " +
      "job again.";
  } else if (/no section could be drawn/.test(error)) {
    text = "No section could be drawn, so there is no sheet to show. Each section in the list says why; nothing " +
      "was invented to fill the gap.";
  } else {
    text = "The job failed. The message above is the exact reason from this run.";
  }
  node.textContent = text;
  node.hidden = false;
}
async function loadJob(jobOrId) {
  const job = typeof jobOrId === "string" ? await api(`/api/jobs/${encodeURIComponent(jobOrId)}`) : jobOrId;
  state.job = job;
  state.section = null;
  renderStatusBar();
  renderJobHelp(job);
  renderSections();
  loadLog(job.job_id);
  loadExports(job.job_id);
  const sections = job.sections || [];
  const first = sections.find((s) => s.status === "planned") || sections[0];
  if (first) { await selectSection(first.id); }
  else if (job.preview) { showSvg(await api(`/api/jobs/${job.job_id}/preview`), job.title || job.job_id); }
  else { showSvg("", job.title || job.job_id); }
  loadJobs();
}
// One ticker keeps every job row live, so several jobs can be watched at once.
function startTicker() {
  if (state.ticker) return;
  state.ticker = setInterval(async () => {
    await loadJobs();
    const job = state.job;
    if (!job || !OPEN_STATES.has(job.state)) return;
    try {
      const fresh = await api(`/api/jobs/${encodeURIComponent(job.job_id)}`);
      state.job = fresh;
      renderStatusBar();
      if (!OPEN_STATES.has(fresh.state)) {
        await loadJob(fresh);
      } else {
        if (fresh.sections && fresh.sections.length) renderSections();
        renderJobHelp(fresh);
      }
    } catch (error) { /* the next tick retries */ }
  }, 1200);
}
async function pollJob(jobId) {
  while (true) {
    const job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
    state.job = job;
    renderStatusBar();
    renderJobHelp(job);
    if (FINISHED.has(job.state)) {
      await loadJob(job);
      return job;
    }
    await new Promise((resolve) => setTimeout(resolve, 700));
  }
}

// -- exports -----------------------------------------------------------
async function loadExports(jobId) {
  state.formats = null;
  ["exp-svg", "exp-dxf", "exp-pdf", "exp-png"].forEach((id) => { $(id).disabled = true; });
  $("export-note").textContent = "";
  if (!jobId) return;
  try {
    const data = await api(`/api/jobs/${encodeURIComponent(jobId)}/export/formats`);
    state.formats = data;
    const byId = Object.fromEntries((data.formats || []).map((row) => [row.id, row]));
    $("exp-svg").disabled = !(byId.svg && byId.svg.available);
    $("exp-dxf").disabled = !(byId.dxf && byId.dxf.available);
    $("exp-pdf").disabled = !(byId.pdf && byId.pdf.available);
    $("exp-png").disabled = !(byId.png && byId.png.available);
    const page = data.page || {};
    $("export-note").textContent = page.width_mm
      ? `Exports: SVG and DXF are files of this drawing; PDF opens a drawing-only print page at ` +
        `${page.width_mm} x ${page.height_mm} mm (choose Save as PDF, no scaling); PNG is a browser render. ` +
        (byId.dxf && byId.dxf.available ? "" : "No DXF: this job has no drawing spec. ")
        + "No DGN is written by this build."
      : "Exports: nothing to export yet.";
    $("st-sheet").textContent = page.width_mm ? `sheet: ${page.width_mm} x ${page.height_mm} mm${page.exact ? "" : " (unitless, 1 unit = 1 mm)"}` : "";
  } catch (error) {
    $("export-note").textContent = "Exports unavailable: " + error.message;
  }
}
function download(path) {
  const link = document.createElement("a");
  link.href = path;
  link.rel = "noopener";
  document.body.appendChild(link);
  link.click();
  link.remove();
}
$("exp-svg").addEventListener("click", () => {
  if (!state.job) return;
  download(`/api/jobs/${encodeURIComponent(state.job.job_id)}/export/svg`);
  setStatus("status", "SVG download started.", "ok");
});
$("exp-dxf").addEventListener("click", () => {
  if (!state.job) return;
  download(`/api/jobs/${encodeURIComponent(state.job.job_id)}/export/dxf`);
  setStatus("status", "DXF download started (built from this drawing's spec).", "ok");
});
$("exp-pdf").addEventListener("click", () => {
  if (!state.job) return;
  const url = `/api/jobs/${encodeURIComponent(state.job.job_id)}/export/print?auto=1`;
  const opened = window.open(url, "_blank");
  if (!opened) {
    setStatus("status", "The print page was blocked. Allow pop-ups for 127.0.0.1, then try PDF again.", "warn");
    return;
  }
  setStatus("status", "Print page opened: drawing only, at the sheet's size. Choose Save as PDF.", "ok");
});
$("exp-png").addEventListener("click", async () => {
  if (!state.job) return;
  try {
    const svgText = await api(`/api/jobs/${encodeURIComponent(state.job.job_id)}/preview`);
    const image = new Image();
    const blob = new Blob([svgText], { type: "image/svg+xml;charset=utf-8" });
    const objectUrl = URL.createObjectURL(blob);
    await new Promise((resolve, reject) => {
      image.onload = resolve;
      image.onerror = () => reject(new Error("the browser could not render this drawing"));
      image.src = objectUrl;
    });
    const width = image.naturalWidth || 1800;
    const height = image.naturalHeight || 1200;
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(width * 2);
    canvas.height = Math.round(height * 2);
    const context = canvas.getContext("2d");
    context.fillStyle = "#ffffff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    URL.revokeObjectURL(objectUrl);
    const link = document.createElement("a");
    link.href = canvas.toDataURL("image/png");
    link.download = `${state.job.job_id}.png`;
    link.click();
    setStatus("status", "PNG download started (browser render at 2x).", "ok");
  } catch (error) { setStatus("status", error.message, "error"); }
});

// -- sections ----------------------------------------------------------
const REASON_LABEL = {
  local_ok: "drawn locally", engine_unsupported: "the drawing program cannot draw this",
  local_planning_failure: "the local planner could not read this section",
  local_unavailable: "the local model did not answer",
  local_timeout: "the local model ran past its deadline",
  local_refused: "the local model refused the request",
  missing_input: "a dimension or value is missing", not_configured: "no planner is configured",
  content_private: "company content",
};
function renderSections() {
  const job = state.job;
  const sections = (job && job.sections) || [];
  if (!sections.length) {
    $("sections").innerHTML = '<div class="muted">Run a job to see its sections.</div>';
    return;
  }
  $("sections").innerHTML = sections.map((section) => {
    const routing = section.routing || {};
    const label = REASON_LABEL[routing.reason] || routing.reason || section.status;
    const record = section.online_record;
    const extra = record ? ` - ${record.status}` : "";
    return `<div class="item ${state.section === section.id ? "on" : ""}" data-section="${esc(section.id)}">
      <div class="t"><span><span class="dot ${esc(section.status)}"></span> ${esc(section.title || section.id)}</span></div>
      <div class="s">${esc(section.id)} - ${esc(section.status)}${esc(extra)}<br>${esc(label)}</div></div>`;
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
    ["Id", section.id], ["Status", section.status], ["Planner", section.planner || "-"],
    ["Model", section.model || "-"], ["Items", section.op_count || 0],
    ["Reason", REASON_LABEL[(section.routing || {}).reason] || (section.routing || {}).reason_text || "-"],
    ["Detail", (section.routing || {}).reason_text || ""], ["Error", section.error || ""],
    ["Prompt shortened", section.truncated ? "yes: the approved text was longer than the model's share" : ""],
  ]);
  const help = $("sec-help");
  const failure = section.failure || (section.routing || {}).reason;
  const hints = {
    local_timeout: "This is a slow run, not a missing service: the model server took the request and did not finish " +
      "before the deadline. Raise the model deadline in the Draw panel (or planner.timeout in the config), use a " +
      "smaller model, or split the text into more sections so each call is smaller. Nothing was sent anywhere.",
    local_unavailable: "The local model server did not answer at all. Start it (ollama serve) and use Check model, " +
      "then run the job again.",
    missing_input: "The approved text has no dimension for this shape. Add the value to the source file; neither the " +
      "local model nor a provider is allowed to invent one.",
    engine_unsupported: "The chosen drawing program cannot draw this. Choose a backend that supports it; a provider " +
      "cannot change an engine limit.",
    content_private: "This section comes from company or unlabelled content, so it never leaves this machine.",
  };
  if (hints[failure]) {
    help.textContent = hints[failure];
    help.hidden = false;
  } else {
    help.textContent = "";
    help.hidden = true;
  }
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
  if (!online) { target.innerHTML = '<p class="muted">Loading provider state...</p>'; return; }
  if (online.company_mode) {
    target.innerHTML = `<h4>Provider path</h4>
      <p class="why">Company mode: there is no send path at all. This section does not leave the machine, even if a
      key is stored.</p>
      <p class="why">${esc(routing.why || "")}</p>`;
    return;
  }
  const eligible = routing.action === "offer_online" || Boolean(record);
  if (!eligible) {
    target.innerHTML = `<h4>Provider path</h4>
      <p class="why">${esc(routing.why || "Not eligible to be sent.")}</p>
      ${routing.blockers && routing.blockers.length ? `<ul class="blockers">${blockerList(routing.blockers)}</ul>` : ""}`;
    return;
  }
  const sendPath = online.send_path || { available: false, blockers: [] };
  const head = `<h4>Review before sending</h4>
    <p class="why">${esc(routing.why || "")}</p>
    <div class="meta">
      <div class="row"><span>Provider</span><strong>${esc(online.provider.label || online.provider.provider)} - ${esc(online.provider.host)}</strong></div>
      <div class="row"><span>Model</span><strong dir="ltr">${esc(online.provider.model)}</strong></div>
      <div class="row"><span>Destination</span><strong dir="ltr">${esc(online.provider.chat_url)}</strong></div>
      <div class="row"><span>Output mode</span><strong>${esc(online.provider.response_format || "json_schema")}</strong></div>
    </div>`;
  if (!record) {
    target.innerHTML = `${head}
      ${sendPath.available ? "" : `<ul class="blockers">${blockerList(sendPath.blockers)}</ul>`}
      <div class="actions"><button id="online-prepare" type="button" ${sendPath.available ? "" : "disabled"}>Prepare the request</button></div>
      <p class="why">Nothing is sent automatically: you prepare the digest, read the exact text, approve that digest,
      and then send once.</p>`;
    const button = $("online-prepare");
    if (button) button.addEventListener("click", () => prepareOnline(section.id));
    return;
  }
  const body = record.body || "";
  target.innerHTML = `${head}
    <div class="meta">
      <div class="row"><span>Status</span><strong>${esc(record.status)}</strong></div>
      <div class="row"><span>Content class</span><strong>${esc(record.content_class)}</strong></div>
      <div class="row"><span>Size</span><strong>${esc(record.bytes)} bytes</strong></div>
      <div class="row"><span>Digest</span><strong class="digest">${esc(record.digest)}</strong></div>
      ${record.sent_at ? `<div class="row"><span>Sent</span><strong>${esc(record.sent_at)}</strong></div>` : ""}
    </div>
    <details><summary>The exact text that would be sent</summary><pre dir="ltr">${esc(body)}</pre></details>
    <div class="actions" id="online-actions"></div>
    <p class="why" id="online-note"></p>`;
  const actions = $("online-actions");
  const note = $("online-note");
  if (record.status === "pending") {
    actions.innerHTML = `<button id="online-approve" type="button">Approve this digest</button>`;
    note.textContent = "This approves this digest only. Any change to the text changes the digest and needs a new approval.";
    $("online-approve").addEventListener("click", () => approveOnline(section.id, record));
  } else if (record.status === "approved") {
    actions.innerHTML = `<button id="online-send" type="button" ${sendPath.available ? "" : "disabled"}>Send now (once)</button>`;
    note.textContent = sendPath.available ? "Sending uses this one approval, and then the approval is spent." :
      "Send path closed: " + (sendPath.blockers || []).map((item) => item.text).join(" - ");
    if (sendPath.available) $("online-send").addEventListener("click", () => sendOnline(section.id, record));
  } else if (record.status === "sent") {
    actions.innerHTML = `<button id="online-apply" type="button">Rebuild the project with the reply</button>`;
    note.textContent = "The reply was validated and shown. Rebuilding makes a new project with the full sheet.";
    $("online-apply").addEventListener("click", () => applyOnline(section.id));
  } else if (record.status === "failed") {
    actions.innerHTML = `<button id="online-prepare-again" type="button">Prepare a new request</button>`;
    note.textContent = "This attempt failed and nothing was retried automatically.";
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
    setStatus("status", "Sending once...");
    const result = await api("/api/online/send", { method: "POST", body: JSON.stringify({
      job_id: state.job.job_id, section_id: sectionId, request_id: record.request_id, digest: record.digest }) });
    setStatus("status", `Sent: ${result.op_count} items in the reply.`, "ok");
    await reloadJob();
  } catch (error) { setStatus("status", error.message, "error"); await reloadJob(); }
}
async function applyOnline(sectionId) {
  try {
    setStatus("status", "Rebuilding the project...");
    const job = await api("/api/online/apply", { method: "POST", body: JSON.stringify({
      job_id: state.job.job_id, section_id: sectionId }) });
    await loadJob(job.job_id);
    setStatus("status", `Rebuilt: ${job.state}`, "ok");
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
    const catalog = data.catalog || [];
    const select = $("provider-select");
    select.innerHTML = catalog.map((item) =>
      `<option value="${esc(item.id)}">${esc(item.label)} - ${esc(item.host)}</option>`).join("");
    if (data.provider.provider) select.value = data.provider.provider;
    $("provider-model").value = data.provider.model || "";
    $("provider-key").value = "";
    const examples = [...new Set(catalog.flatMap((item) => item.example_models || []))];
    $("provider-models").innerHTML = examples.map((model) => `<option value="${esc(model)}"></option>`).join("");
    $("provider-catalog").innerHTML = catalog.map((item) => {
      const models = (item.example_models || []).length
        ? `<span dir="ltr">${esc(item.example_models.join(", "))}</span>`
        : "no model id listed here";
      return `<div class="row"><span>${esc(item.label)}</span><strong>
        <span dir="ltr">${esc(item.chat_url)}</span><br>
        output: ${esc(item.response_format)} - ${esc(item.compat)}<br>
        models: ${models}${item.models_doc ? ` - <a href="${esc(item.models_doc)}" target="_blank" rel="noreferrer noopener">provider model list</a>` : ""}
        ${item.docs ? ` - <a href="${esc(item.docs)}" target="_blank" rel="noreferrer noopener">docs</a>` : ""}
        </strong></div>`;
    }).join("") + `<p class="hint">Fixed destinations only: there is no URL field anywhere. No provider here has been
      called from this build, so the endpoint and model id are what the provider documents, not a tested result.</p>`;
    const blockers = (data.send_path && data.send_path.blockers) || [];
    rows("provider-state", [
      ["Mode", data.company_mode ? "company mode (offline)" : "public demo mode"],
      ["Key", data.provider.key_configured ? "held in this run's memory" : "not set"],
      ["Send path", data.send_path.available ? "open" : "closed"],
      ["Send limit", `${data.limits.max_sends_per_run} per run`],
      ["Output mode", data.provider.response_format || "-"],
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
  if (!key) { setStatus("provider-status", "Enter the key first.", "error"); return; }
  try {
    await api("/api/provider", { method: "POST", body: JSON.stringify({
      provider: $("provider-select").value, model: $("provider-model").value.trim(), key }) });
    $("provider-key").value = "";
    setStatus("provider-status", "Saved in memory. Nothing was written to disk.", "ok");
    await loadProvider();
    await reloadJob();
  } catch (error) { setStatus("provider-status", error.message, "error"); }
});
$("provider-clear").addEventListener("click", async () => {
  try {
    await api("/api/provider/clear", { method: "POST", body: JSON.stringify({}) });
    setStatus("provider-status", "Cleared from memory.", "ok");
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
      ["State", s.state], ["Source", s.source], ["Location", s.path || "not set"],
      ["Last index", s.indexed_at || "never"], ["Files", s.files_indexed],
      ["Formats", Object.entries(s.formats || {}).map(([k, v]) => `${k}:${v}`).join(" - ")],
      ["Limits", `${s.limits.max_files} files - ${s.limits.max_file_bytes} bytes/file - depth ${s.limits.max_depth}`],
      ["Note", s.reason || ""],
    ]);
    setStatus("history-status", s.state === "ready" ? "" : s.reason, s.state === "ready" ? "" : "warn");
  } catch (error) { setStatus("history-status", error.message, "error"); }
}
$("history-refresh").addEventListener("click", async () => {
  try {
    setStatus("history-status", "Indexing...");
    const result = await api("/api/history/refresh", { method: "POST", body: JSON.stringify({}) });
    setStatus("history-status", `Indexed ${result.indexed} files.`, "ok");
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
      : '<div class="muted">No results</div>');
    $("history-results").innerHTML = block("Company archive", data.company || []) + block("This machine's index", data.local || [])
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
        <button class="go" data-remove="${esc(ref.id)}" type="button">Remove</button></div>`).join("")
      : '<div class="muted">Your library is empty.</div>';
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
    $("ref-limits").innerHTML = `<div class="muted">Limits: ${limits.max_references} references - ${limits.max_file_bytes} bytes per file -
      ${limits.max_files_per_import} files per import - formats: ${(data.formats || []).join(" ")}</div>`;
    $("ref-fetch-row").hidden = !(state.online && state.online.mode === "public_demo");
    renderChosen();
  } catch (error) { setStatus("ref-status", error.message, "error"); }
}
function renderChosen() {
  const ids = [...state.chosen];
  $("ref-chosen").innerHTML = ids.length ? ids.map((id) => `<span class="chip">${esc(id)}</span>`).join(" ")
    : '<span class="muted">No references chosen. The project runs without them.</span>';
}
$("ref-files").addEventListener("change", () => { $("ref-upload").disabled = !$("ref-files").files.length; });
$("ref-upload").addEventListener("click", async () => {
  const files = [...$("ref-files").files];
  if (!files.length) return;
  try {
    const payload = await Promise.all(files.map((file) => new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve({ name: file.name, data: String(reader.result).split(",")[1] || "" });
      reader.onerror = () => reject(new Error("could not read " + file.name));
      reader.readAsDataURL(file);
    })));
    await api("/api/library/upload", { method: "POST", body: JSON.stringify({ files: payload, content_class: "company" }) });
    setStatus("ref-status", `Added ${payload.length} files. Company content is read locally only.`, "ok");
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
    setStatus("ref-status", "Read from the approved folder. The original was not modified.", "ok");
    $("ref-path").value = "";
    await loadLibrary();
  } catch (error) { setStatus("ref-status", error.message, "error"); }
});
$("ref-add-link").addEventListener("click", async () => {
  try {
    await api("/api/library/link", { method: "POST", body: JSON.stringify({
      url: $("ref-url").value.trim(), title: $("ref-title").value.trim() }) });
    setStatus("ref-status", "The link is stored as data. It is not fetched.", "ok");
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
    setStatus("ref-status", `Review digest ${record.digest.slice(0, 16)}... then approve to import once.`, "warn");
  } catch (error) { setStatus("ref-status", error.message, "error"); }
});
$("ref-fetch-run").addEventListener("click", async () => {
  try {
    await api("/api/library/fetch/approve", { method: "POST", body: JSON.stringify({ url: state.fetchUrl, digest: state.fetchDigest }) });
    const result = await api("/api/library/fetch/run", { method: "POST", body: JSON.stringify({ url: state.fetchUrl, digest: state.fetchDigest }) });
    setStatus("ref-status", `Imported ${result.chars} characters from a public page.`, "ok");
    $("ref-fetch-run").disabled = true;
    await loadLibrary();
  } catch (error) { setStatus("ref-status", error.message, "error"); }
});

// -- single request, demo folders and folder projects ------------------
function jobPayload(extra) {
  const timeout = Number($("model-timeout").value || state.timeout || 0);
  const edit = state.editJob || "";
  const original = state.editRequest || {};
  return {
    units: $("units").value, backend: $("backend").value, planner: $("planner").value,
    model: modelTag(), timeout: Number.isFinite(timeout) ? Math.max(0, timeout) : 0,
    base_job_id: edit, title: original.title || "", sheet: original.sheet || null, ...extra,
  };
}
function describeQueued(status) {
  const queue = (status && status.queue) || {};
  return `Queued as ${status.job_id} on the ${queue.resource || "local"} queue. It runs as soon as that slot is free.`;
}
function chosenFolders() {
  const select = $("folder-select");
  const picked = [...select.selectedOptions].map((option) => option.value).filter(Boolean);
  const sub = $("project-path").value.trim();
  if (picked.length && sub) picked[0] = sub;
  return picked;
}
async function runComposer(dryRun, folders, prompt) {
  setStatus("status", "Reading the chosen folders...");
  const intake = await api("/api/project/intake", { method: "POST", body: JSON.stringify({ paths: folders }) });
  state.intake = intake.intake;
  const dropped = intake.sections_dropped || [];
  rows("intake-meta", [["Folders", (intake.folders || []).length], ["Files", intake.files_read],
    ["Requirements", intake.requirements], ["Sections", (intake.sections || []).length],
    ["Not in brief", dropped.length ? `${dropped.length}: ${dropped.map((item) => item.title).join(", ")}` : ""]]);
  const conflicts = intake.conflicts || [];
  if (conflicts.length) {
    setStatus("project-status", `${conflicts.length} file(s) differ between folders; both were read and nothing was ` +
      "chosen for you: " + conflicts.map((item) => item.path).join(", "), "warn");
  } else {
    setStatus("project-status", `Read ${intake.files_read} files from ${(intake.folders || []).length} folder(s).`, "ok");
  }
  const learning = [...state.learning, ...[...state.chosen].map((id) => "ref:" + id)];
  const status = await api("/api/project/run?async=1", { method: "POST", body: JSON.stringify(jobPayload({
    intake: state.intake, prompt, planners: [$("planner").value], learning,
    dry_run: dryRun || $("project-dry").checked })) });
  setView("workspace");
  setStatus("status", describeQueued(status));
  await loadJobs();
  const job = await pollJob(status.job_id);
  const skipped = (job && job.sections_skipped) ? ` - ${job.sections_skipped.length} section(s) were not run` : "";
  setStatus("status", job ? `Finished: ${job.state}${skipped}` : "Failed",
    job && job.state !== "failed" ? "ok" : "warn");
  return job;
}
async function submit(dryRun) {
  const prompt = $("prompt").value.trim();
  const folders = chosenFolders();
  if (state.editRequest?.intake) {
    try {
      const original = state.editRequest;
      const status = await api("/api/project/run?async=1", {method: "POST", body: JSON.stringify(jobPayload({
        intake: original.intake, learning: original.learning || [], planners: original.planners || [$("planner").value],
        prompt, dry_run: dryRun || $("project-dry").checked,
      }))});
      setStatus("status", describeQueued(status));
      await loadJobs();
      await pollJob(status.job_id);
    } catch (error) { setStatus("status", error.message, "error"); }
    return;
  }
  if (state.editJob && folders.length) {
    setStatus("status", "Use New task to start a folder project. This revision is for the original request only.", "warn");
    return;
  }
  if (!prompt && !folders.length) {
    setStatus("status", "Write a request, choose a folder, or both.", "error");
    return;
  }
  if (folders.length) {
    try { await runComposer(dryRun, folders, prompt); }
    catch (error) { setStatus("status", error.message, "error"); }
    return;
  }
  setStatus("status", "Submitting...");
  try {
    const status = await api("/api/jobs?async=1", { method: "POST", body: JSON.stringify(jobPayload({ prompt, dry_run: dryRun })) });
    setView("workspace");
    setStatus("status", describeQueued(status));
    await loadJobs();
    const job = await pollJob(status.job_id);
    const good = job && (job.state === "succeeded" || job.state === "planned");
    const bad = job && job.state === "failed";
    setStatus("status", good ? "Done." : bad ? "Failed: " + ((job && job.error) || "") : "Finished: " + (job ? job.state : ""),
      good ? "ok" : bad ? "error" : "warn");
  } catch (error) { setStatus("status", error.message, "error"); }
}
$("submit").addEventListener("click", () => submit(false));
$("dry").addEventListener("click", () => submit(true));
$("model-check").addEventListener("click", async () => {
  try {
    setStatus("status", "Checking the local model...");
    const report = await api(`/api/model/probe?model=${encodeURIComponent($("model").value.trim())}&timeout=45`);
    rows("model-report", [
      ["Model", report.model || "-"],
      ["Installed", report.model_installed === undefined ? "unknown" : (report.model_installed ? "yes" : "no")],
      ["Schema profile", report.accepted_profile || "-"],
      ["Deadline", report.timeout_s ? report.timeout_s + "s" : "-"],
      ["Ready", report.ok ? "yes" : "no"],
    ]);
    const detail = report.ok ? "The model is ready." : (report.advice || report.error || "The model is not ready.");
    setStatus("status", detail, report.ok ? "ok" : "error");
  } catch (error) { setStatus("status", error.message, "error"); }
});
$("timeout-apply").addEventListener("click", () => {
  const value = Number($("model-timeout").value || 0);
  state.timeout = Number.isFinite(value) ? Math.max(0, value) : 0;
  setStatus("status", state.timeout ? `The next job uses a ${state.timeout}s model deadline.` :
    "The next job uses the configured deadline (planner.timeout).", "ok");
});
async function loadRoots() {
  try {
    const data = await api("/api/project/roots");
    const roots = data.roots || [];
    $("folder-select").innerHTML = roots.map((root) =>
      `<option value="${esc(root.path)}"${root.exists ? "" : " disabled"}>${esc(root.label)} - ${esc(root.path)}` +
      `${root.exists ? "" : " (missing)"}</option>`).join("");
    const limits = data.limits || {};
    $("roots").innerHTML = roots.length
      ? `<div class="muted">Read-only, inside the approved roots. Shared budget: ${limits.max_files} files, ` +
        `${limits.max_total_bytes} bytes total, depth ${limits.max_depth}.</div>`
      : `<div class="muted">No approved folder yet. Approve one from the command line:<br>
        <code dir="ltr">python3 -m cadai.cli approve-root --path &lt;folder&gt; --label demo</code></div>`;
    if (data.model) $("model").value = data.model;
  } catch (error) { $("roots").textContent = error.message; }
}
// -- log ---------------------------------------------------------------
async function loadLog(jobId) {
  try {
    const data = await api(`/api/jobs/${encodeURIComponent(jobId)}/log?limit=120`);
    $("log").textContent = (data.events || []).map((e) => `${e.ts} ${e.level} ${e.stage}: ${e.message}`).join("\n");
  } catch (error) { $("log").textContent = error.message; }
}


// -- editing an existing task, and one way to start a new one ----------
function clearFolderSelection() {
  for (const option of $("folder-select").options) option.selected = false;
  $("project-path").value = "";
}
async function startEditing(jobId) {
  try {
    const request = await api(`/api/jobs/${encodeURIComponent(jobId)}/request`);
    await loadJob(jobId);
    state.editJob = jobId;
    state.editRequest = request;
    state.manualView = true;
    clearFolderSelection();
    $("prompt").value = request.prompt || "";
    $("units").value = request.units || "mm";
    $("backend").value = request.backend || "svg";
    $("planner").value = request.planner || (request.planners || [])[0] || "rule_based";
    $("model").value = request.model || "";
    $("model-timeout").value = request.timeout || 0;
    state.timeout = request.timeout || 0;
    $("project-dry").checked = Boolean(request.dry_run);
    renderTaskMode();
    setView("workspace");
    openTab("draw");
    setStatus("status", "");
    $("prompt").focus();
  } catch (error) { setStatus("status", error.message, "error"); }
}
function renderTaskMode() {
  $("task-mode").textContent = state.editJob ? `Editing ${state.editJob}. Run saves a revision; the original stays intact.` +
    (state.editRequest?.intake ? " Uses the original folder snapshot." : "") : "";
  $("submit").textContent = state.editJob ? "Run revision" : "Run";
  $("submit").title = state.editJob
    ? `Runs as a revision of ${state.editJob}: the new request is drawn from the previous one.`
    : "Runs this request from scratch. Nothing from an earlier job is reused.";
  $("folder-select").disabled = Boolean(state.editRequest?.intake);
  $("project-path").disabled = Boolean(state.editRequest?.intake);
}
$("new-task").addEventListener("click", () => {
  state.editJob = "";
  state.editRequest = null;
  state.manualView = true;
  $("prompt").value = "";
  clearFolderSelection();
  $("project-dry").checked = true;
  renderTaskMode();
  setView("start");
  openTab("draw");
  setStatus("status", "");
  $("prompt").focus();
});

// -- folder explorer, routing preview and the archive path -------------
async function loadTreeRoots() {
  try {
    const data = await api("/api/tree/roots");
    const select = $("tree-root");
    select.innerHTML = (data.roots || []).map((row) =>
      `<option value="${esc(row.label)}">${esc(row.label)} - ${esc(row.path)}</option>`).join("")
      || '<option value="">No approved folder yet</option>';
    if ((data.roots || []).length) await loadTree("");
    else $("tree").innerHTML = '<p class="muted">Approve a folder first: python3 -m cadai.cli approve-root --path <folder> --label <name></p>';
  } catch (error) { $("tree-status").textContent = error.message; }
}
async function loadTree(path) {
  const root = $("tree-root").value;
  if (!root) return;
  try {
    const data = await api("/api/tree", { method: "POST", body: JSON.stringify({ root, path }) });
    $("tree").innerHTML = "";
    $("tree").appendChild(renderTreeLevel(data, path));
    $("tree-status").textContent = `${(data.entries || []).length} entr${(data.entries || []).length === 1 ? "y" : "ies"} in ${path || root}`;
  } catch (error) { $("tree-status").textContent = error.message; }
}
function renderTreeLevel(data, path) {
  const list = document.createElement("ul");
  list.className = "tree-level";
  list.dataset.path = path || "";
  if (path) {
    const up = document.createElement("li");
    up.className = "tree-up";
    up.textContent = "..";
    up.addEventListener("click", () => loadTree(path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : ""));
    list.appendChild(up);
  }
  (data.entries || []).forEach((entry) => {
    const item = document.createElement("li");
    item.className = "tree-item " + entry.type;
    item.draggable = true;
    item.dataset.path = entry.path;
    // Plain markers: an emoji renders as an empty box in a headless font.
    item.textContent = (entry.type === "folder" ? "\u25B8 " : "\u00B7 ") + entry.name;
    item.addEventListener("dragstart", (event) => event.dataTransfer.setData("text/plain", entry.path));
    if (entry.type === "folder") {
      item.addEventListener("click", async () => {
        const next = await api("/api/tree", { method: "POST", body: JSON.stringify({ root: $("tree-root").value, path: entry.path }) });
        const child = renderTreeLevel(next, entry.path);
        child.classList.add("tree-child");
        if (item.nextSibling && item.nextSibling.classList && item.nextSibling.classList.contains("tree-child")) item.nextSibling.remove();
        else item.after(child);
      });
      item.addEventListener("dragover", (event) => { event.preventDefault(); item.classList.add("drop"); });
      item.addEventListener("dragleave", () => item.classList.remove("drop"));
      item.addEventListener("drop", async (event) => {
        event.preventDefault();
        item.classList.remove("drop");
        const from = event.dataTransfer.getData("text/plain");
        if (!from) return;
        try {
          const result = await api("/api/tree/move", { method: "POST", body: JSON.stringify({ root: $("tree-root").value, from, to: entry.path }) });
          $("tree-status").textContent = `moved ${result.from} to ${result.to}`;
          await loadTree("");
        } catch (error) { $("tree-status").textContent = error.message; }
      });
    }
    list.appendChild(item);
  });
  return list;
}
$("tree-reload").addEventListener("click", () => loadTree(""));
$("tree-root").addEventListener("change", () => loadTree(""));

$("route-plan").addEventListener("click", async () => {
  const prompt = $("prompt").value.trim();
  if (!prompt) { $("route-report").textContent = "Write the request first."; return; }
  try {
    const data = await api("/api/plan", { method: "POST", body: JSON.stringify({ prompt, content: "company" }) });
    if (!data.applicable) { $("route-report").innerHTML = '<div class="muted">This request has no numbered items to split; it goes to one engine.</div>'; return; }
    $("route-report").innerHTML = `<div class="row"><span>Sub-tasks</span><strong>${data.subtasks}</strong></div>
      <div class="row"><span>Routes</span><strong>${Object.entries(data.routes || {}).map(([k, v]) => `${k}: ${v}`).join(" - ")}</strong></div>` +
      (data.items || []).map((row) => `<div class="muted">#${row.item} ${esc(row.id)} - ${esc(row.route)}: ${esc(row.reason)}</div>`).join("");
  } catch (error) { $("route-report").textContent = error.message; }
});

async function loadArchive() {
  try {
    const data = await api("/api/company/archive");
    $("archive-path").value = data.path || "";
    $("history-state").textContent = data.configured
      ? `${data.label}: ${data.path} - ${data.files_indexed || 0} file(s) indexed`
      : "No archive folder set yet.";
  } catch (error) { $("archive-status").textContent = error.message; }
}
$("archive-save").addEventListener("click", async () => {
  try {
    const data = await api("/api/company/archive", { method: "POST", body: JSON.stringify({ path: $("archive-path").value.trim() }) });
    $("archive-status").textContent = data.configured ? `saved: ${data.path}` : "not set";
    await loadHistory();
  } catch (error) { $("archive-status").textContent = error.message; }
});

// -- init --------------------------------------------------------------
(async function init() {
  await loadHealth();
  await loadProvider();
  await loadJobs();
  await loadRoots();
  await loadTreeRoots();
  await loadArchive();
  renderTaskMode();
  await loadHistory();
  await loadLibrary();
  renderSections();
  setView(state.manualView ? state.view : "start");
  startTicker();
  try {
    const catalog = await api("/api/learning?limit=30");
    const select = $("ref-fetch-url");
    select.innerHTML = (catalog.sources || []).map((item) =>
      `<option value="${esc(item.url)}">${esc(item.name)}</option>`).join("");
  } catch (error) { /* public import is optional */ }
})();
