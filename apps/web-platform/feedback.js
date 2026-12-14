// Feedback on a finished drawing becomes a rule the engine enforces later.
// Delegated from the document so re-rendered cards keep working.
(function () {
  const list = document.getElementById("rules-list");
  const status = document.getElementById("rules-status");

  function describe(rule) {
    const parts = [];
    const values = rule.rules || {};
    if (values.min_text_height_mm !== undefined) parts.push(`text at least ${values.min_text_height_mm} mm`);
    if (values.default_layer !== undefined) parts.push(`layer ${values.default_layer}`);
    if (values.min_line_length_mm !== undefined) parts.push(`lines over ${values.min_line_length_mm} mm`);
    if (values.require_sheet) parts.push("sheet required");
    if (values.units_allowed) parts.push(`units ${values.units_allowed.join("/")}`);
    return parts.join(", ") || "no setting";
  }

  async function refresh() {
    if (!list) return;
    try {
      const state = await (await fetch("/api/rules")).json();
      const entries = state.entries || [];
      list.innerHTML = entries.length
        ? entries.map((entry) => `<li><span class="mono" dir="ltr">${entry.id}</span> ` +
            `<span>${describe(entry)}</span> ` +
            `<span class="muted">${entry.job_id ? "from " + entry.job_id : ""}${entry.rating ? " - rated " + entry.rating : ""}` +
            `${entry.note ? " - " + entry.note.replace(/[<>&]/g, "") : ""}</span> ` +
            `<button class="ghost del" type="button" data-rule-del="${entry.id}">Delete</button></li>`).join("")
        : '<li class="muted">No rules yet. Rate a finished drawing to add one.</li>';
      if (status) {
        const active = state.active || {};
        status.textContent = Object.keys(active).length
          ? "In force now: " + Object.entries(active).map(([key, value]) => `${key} = ${value}`).join(", ")
          : "Nothing in force beyond the company defaults.";
      }
    } catch (error) {
      if (status) status.textContent = error.message;
    }
  }

  // The job list is rebuilt on every poll. Remember which panels were opened so
  // the rebuild does not close the one he is typing in.
  document.addEventListener("toggle", (event) => {
    const box = event.target.closest && event.target.closest("details.feedback[data-fb]");
    if (!box) return;
    window.cadaiFeedbackOpen = window.cadaiFeedbackOpen || {};
    window.cadaiFeedbackOpen[box.dataset.fb] = box.open;
  }, true);

  document.addEventListener("click", async (event) => {
    const del = event.target.closest("[data-rule-del]");
    if (del) {
      event.stopPropagation();
      await fetch(`/api/rules?id=${encodeURIComponent(del.dataset.ruleDel)}`, {
        method: "DELETE", headers: { "X-Cadai-Csrf": "1" } });
      refresh();
      return;
    }
    const save = event.target.closest("[data-fb-save]");
    if (!save) return;
    event.stopPropagation();
    const box = save.closest("[data-fb]");
    const out = box.querySelector("[data-fb-status]");
    const rules = {};
    const text = (box.querySelector("[data-fb-text]").value || "").trim();
    const layer = (box.querySelector("[data-fb-layer]").value || "").trim();
    if (text) rules.min_text_height_mm = Number(text);
    if (layer) rules.default_layer = layer;
    if (!Object.keys(rules).length) {
      out.textContent = "Set a text height or a layer to turn this into a rule. A rating on its own is kept with the job.";
      return;
    }
    out.textContent = "Saving...";
    try {
      const response = await fetch("/api/rules", {
        method: "POST", headers: { "Content-Type": "application/json", "X-Cadai-Csrf": "1" },
        body: JSON.stringify({ job_id: box.dataset.fb, rating: Number(box.querySelector("[data-fb-rating]").value),
                               note: box.querySelector("[data-fb-note]").value, rules }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || response.statusText);
      const message = "Saved. Every later drawing in this project now uses " + describe(body.saved) + ".";
      out.textContent = message;
      // The fields are saved now; the kept draft would only put the same values
      // back into the panel after the next rebuild.
      if (window.cadaiFeedbackDraft) delete window.cadaiFeedbackDraft[box.dataset.fb];
      // The job list re-renders on every poll; keep the confirmation in a place
      // the next render reads, so it does not vanish a second after saving.
      window.cadaiFeedbackNote = window.cadaiFeedbackNote || {};
      window.cadaiFeedbackNote[box.dataset.fb] = message;
      refresh();
    } catch (error) {
      out.textContent = error.message;
    }
  });

  refresh();
  const tab = document.querySelector('.tab[data-pane="rules"]');
  if (tab) tab.addEventListener("click", refresh);
})();
