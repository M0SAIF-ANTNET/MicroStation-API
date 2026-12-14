// Model manager: the tags this machine can draw with, added and removed here,
// kept in one place and mirrored into the request field.
(function () {
  const field = document.getElementById("model");
  const list = document.getElementById("models-list");
  const input = document.getElementById("models-add-input");
  const status = document.getElementById("models-status");
  if (!field || !list) return;

  const KEY = "cadai.models";

  function read() {
    const saved = localStorage.getItem(KEY);
    if (saved) {
      try {
        const parsed = JSON.parse(saved);
        if (Array.isArray(parsed)) return parsed.filter((tag) => typeof tag === "string" && tag.trim());
      } catch (error) { /* fall through to the field */ }
    }
    return field.value.split(",").map((tag) => tag.trim()).filter(Boolean);
  }

  function write(tags) {
    localStorage.setItem(KEY, JSON.stringify(tags));
    field.value = tags.join(", ");
    render();
  }

  function render() {
    const tags = read();
    list.innerHTML = tags.length ? "" : '<li class="muted">No model added. Auto has nothing to send model items to.</li>';
    tags.forEach((tag, index) => {
      const li = document.createElement("li");
      li.innerHTML = `<span class="mono" dir="ltr">${tag}</span> ` +
        `<span class="muted">${index === 0 ? "first in line for Auto" : "Auto splits items across these in order"}</span> `;
      const check = document.createElement("button");
      check.type = "button";
      check.className = "ghost";
      check.textContent = "Check";
      check.addEventListener("click", async () => {
        check.disabled = true;
        try {
          const report = await (await fetch(`/api/model/probe?model=${encodeURIComponent(tag)}&timeout=20`)).json();
          status.textContent = report.ok
            ? `${tag}: reachable on ${report.host}:${report.port}, model ${report.model_installed ? "installed" : "not listed"}` +
              (report.available_models ? ` (${report.available_models.slice(0, 6).join(", ")})` : "")
            : `${tag}: ${report.error || "no answer"}`;
        } catch (error) {
          status.textContent = `${tag}: ${error.message}`;
        } finally { check.disabled = false; }
      });
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "ghost del";
      remove.textContent = "Remove";
      remove.addEventListener("click", () => write(read().filter((_, position) => position !== index)));
      li.append(check, remove);
      list.appendChild(li);
    });
  }

  document.getElementById("models-add").addEventListener("click", () => {
    const tag = (input.value || "").trim();
    if (!tag) return;
    const tags = read();
    if (!tags.includes(tag)) tags.push(tag);
    input.value = "";
    write(tags);
    status.textContent = `${tag} added. Auto will use it for the items that need a model.`;
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); document.getElementById("models-add").click(); }
  });
  document.getElementById("models-discover").addEventListener("click", async () => {
    status.textContent = "Asking the local server what it has...";
    try {
      const report = await (await fetch("/api/model/probe?timeout=20")).json();
      const found = report.available_models || [];
      status.textContent = found.length ? `Installed: ${found.join(", ")}` : (report.error || "the local server listed no models");
      const tags = read();
      const fresh = found.filter((tag) => !tags.includes(tag));
      if (fresh.length && !tags.length) write([found[0]]);
    } catch (error) {
      status.textContent = error.message;
    }
  });
  const opener = document.getElementById("add-local-ai");
  if (opener) opener.addEventListener("click", () => {
    document.getElementById("open-settings").click();
    const tab = [...document.querySelectorAll(".tab[data-pane]")].find((node) => node.dataset.pane === "models");
    if (tab) tab.click();
    setTimeout(() => input.focus(), 80);
  });

  render();
})();
