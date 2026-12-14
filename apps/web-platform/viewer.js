// Drawing viewer: selection with properties, layers, measurement, grid, element list.
// Kept out of app.js so the drawing code stays untouched: this file watches the
// canvas, and every control it adds works on whatever SVG is in it.
(function () {
  const wrap = document.getElementById("canvas-wrap");
  const inner = document.getElementById("canvas-inner");
  if (!wrap || !inner) return;

  const state = { selected: null, measure: [], grid: true, snap: true, layers: { geometry: true, text: true } };
  const NS = "http://www.w3.org/2000/svg";

  function svgEl() {
    return inner.querySelector("svg");
  }

  function toSheet(event) {
    const svg = svgEl();
    if (!svg) return null;
    // The content group carries the sheet's own coordinates (with y negated),
    // so measuring from it lands on the same numbers the request used.
    const group = svg.querySelector("g:not(.viewer-overlay)") || svg;
    const matrix = group.getScreenCTM();
    if (!matrix) return null;
    const point = svg.createSVGPoint();
    point.x = event.clientX;
    point.y = event.clientY;
    const local = point.matrixTransform(matrix.inverse());
    return { x: local.x, y: -local.y };
  }

  function snap(value) {
    return state.snap ? Math.round(value / 10) * 10 : Math.round(value * 10) / 10;
  }

  function ensureOverlay() {
    const svg = svgEl();
    if (!svg) return null;
    let layer = svg.querySelector("g.viewer-overlay");
    if (!layer) {
      layer = document.createElementNS(NS, "g");
      layer.setAttribute("class", "viewer-overlay");
      svg.appendChild(layer);
    }
    return layer;
  }

  function ensureGrid() {
    const svg = svgEl();
    if (!svg) return;
    let defs = svg.querySelector("defs.viewer-defs");
    if (!defs) {
      defs = document.createElementNS(NS, "defs");
      defs.setAttribute("class", "viewer-defs");
      const pattern = document.createElementNS(NS, "pattern");
      pattern.setAttribute("id", "viewer-grid");
      pattern.setAttribute("width", "10");
      pattern.setAttribute("height", "10");
      pattern.setAttribute("patternUnits", "userSpaceOnUse");
      const path = document.createElementNS(NS, "path");
      path.setAttribute("d", "M 10 0 L 0 0 0 10");
      path.setAttribute("fill", "none");
      path.setAttribute("stroke", "#1d2a3a");
      path.setAttribute("stroke-width", "0.2");
      pattern.appendChild(path);
      defs.appendChild(pattern);
      svg.insertBefore(defs, svg.firstChild);
    }
    let grid = svg.querySelector("rect.viewer-grid");
    if (!grid) {
      grid = document.createElementNS(NS, "rect");
      grid.setAttribute("class", "viewer-grid");
      const box = svg.viewBox.baseVal;
      grid.setAttribute("x", box.x);
      grid.setAttribute("y", box.y);
      grid.setAttribute("width", box.width);
      grid.setAttribute("height", box.height);
      grid.setAttribute("fill", "url(#viewer-grid)");
      grid.setAttribute("pointer-events", "none");
      svg.insertBefore(grid, svg.firstChild.nextSibling);
    }
    grid.style.display = state.grid ? "" : "none";
  }

  function layerOf(el) {
    return el.dataset.layer || "";
  }

  function kindOf(el) {
    const tag = el.tagName.toLowerCase();
    if (tag === "text") return "text";
    if (tag === "line") return "line";
    if (tag === "circle") return "circle";
    if (tag === "path") return "path";
    if (tag === "polyline" || tag === "polygon") return "polyline";
    return tag;
  }

  function describe(el) {
    const kind = kindOf(el);
    const bits = [`kind ${kind}`];
    if (kind === "line") {
      bits.push(`from (${(+el.getAttribute("x1")).toFixed(1)}, ${(-el.getAttribute("y1")).toFixed(1)})`,
                `to (${(+el.getAttribute("x2")).toFixed(1)}, ${(-el.getAttribute("y2")).toFixed(1)})`);
      const length = Math.hypot(el.getAttribute("x2") - el.getAttribute("x1"),
                                el.getAttribute("y2") - el.getAttribute("y1"));
      bits.push(`${length.toFixed(1)} mm`);
    } else if (kind === "circle") {
      bits.push(`centre (${(+el.getAttribute("cx")).toFixed(1)}, ${(-el.getAttribute("cy")).toFixed(1)})`,
                `r ${(+el.getAttribute("r")).toFixed(1)} mm`);
    } else if (kind === "text") {
      bits.push(`"${el.textContent}"`, `at (${(+el.getAttribute("x")).toFixed(1)}, ${(-el.getAttribute("y")).toFixed(1)})`,
                `height ${(+el.getAttribute("font-size")).toFixed(1)} mm`);
    }
    bits.push(`layer ${layerOf(el) || "0"}`);
    return bits.join(", ");
  }

  function stepOf(el) {
    const id = el.dataset.req || "";
    const job = (window.state && window.state.job) || null;
    const rows = (job && job.subtasks) || [];
    const row = rows.find((entry) => entry.id === id);
    if (!id) return "no request item: this element came from the plan itself";
    if (!row) return `request item ${id}`;
    const route = { deterministic: "No model", local_model: "Local model", online: "Online AI" }[row.route] || row.route;
    return `item #${row.item} (${id}) - ${route} - ${row.state}` +
      (row.title ? ` - ${String(row.title).slice(0, 80)}` : "");
  }

  function select(el) {
    if (state.selected) state.selected.classList.remove("viewer-selected");
    state.selected = el;
    if (!el) {
      document.getElementById("viewer-props").textContent = "Nothing selected.";
      return;
    }
    el.classList.add("viewer-selected");
    document.getElementById("viewer-props").innerHTML =
      `<b>${describe(el)}</b><br><span>${stepOf(el)}</span>`;
    const list = document.getElementById("viewer-elements");
    [...list.querySelectorAll("li")].forEach((li) => li.classList.toggle("on", li.dataset.index === el.dataset.viewerIndex));
  }

  function indexElements() {
    const svg = svgEl();
    if (!svg) return;
    const shapes = [...svg.querySelectorAll("line,circle,path,text,polyline,polygon")]
      .filter((el) => !el.closest(".viewer-overlay") && !el.classList.contains("viewer-grid"));
    const list = document.getElementById("viewer-elements");
    list.innerHTML = "";
    shapes.forEach((el, index) => {
      el.dataset.viewerIndex = String(index);
      const kind = kindOf(el);
      const label = kind === "text" ? `"${el.textContent.slice(0, 28)}"` : describe(el).split(",")[0];
      const li = document.createElement("li");
      li.dataset.index = String(index);
      li.textContent = `${index + 1}. ${kind} ${label}`;
      li.addEventListener("click", () => select(el));
      list.appendChild(li);
    });
    document.getElementById("viewer-count").textContent = `${shapes.length} elements`;
    applyLayers();
  }

  function applyLayers() {
    const svg = svgEl();
    if (!svg) return;
    svg.querySelectorAll("[data-kind]").forEach((el) => {
      const kind = el.dataset.kind;
      const visible = kind === "text" ? state.layers.text : state.layers.geometry;
      el.style.display = visible ? "" : "none";
    });
  }

  function clearMeasure() {
    state.measure = [];
    const layer = ensureOverlay();
    if (layer) layer.innerHTML = "";
    document.getElementById("viewer-measure").textContent = "";
  }

  function measureTo(point) {
    const layer = ensureOverlay();
    if (!layer) return;
    const p = { x: snap(point.x), y: snap(point.y) };
    state.measure.push(p);
    if (state.measure.length === 1) {
      document.getElementById("viewer-measure").textContent =
        `from (${p.x}, ${p.y}) - click the second point`;
      return;
    }
    const [a, b] = state.measure;
    const distance = Math.hypot(b.x - a.x, b.y - a.y);
    const line = document.createElementNS(NS, "line");
    line.setAttribute("x1", a.x); line.setAttribute("y1", -a.y);
    line.setAttribute("x2", b.x); line.setAttribute("y2", -b.y);
    line.setAttribute("class", "viewer-measure-line");
    layer.appendChild(line);
    const text = document.createElementNS(NS, "text");
    text.setAttribute("x", (a.x + b.x) / 2);
    text.setAttribute("y", -(a.y + b.y) / 2 - 3);
    text.setAttribute("class", "viewer-measure-text");
    text.textContent = `${distance.toFixed(1)} mm`;
    layer.appendChild(text);
    document.getElementById("viewer-measure").textContent =
      `${distance.toFixed(1)} mm from (${a.x}, ${a.y}) to (${b.x}, ${b.y})`;
    state.measure = [];
  }

  wrap.addEventListener("click", (event) => {
    // Measuring works anywhere on the sheet, including the blank page between
    // elements; selecting needs an element under the pointer.
    if (document.getElementById("viewer-measure-mode").classList.contains("on")) {
      const point = toSheet(event);
      if (point) measureTo(point);
      return;
    }
    if (event.target.closest(".viewer-overlay")) return;
    const shape = event.target.closest("line,circle,path,text,polyline,polygon");
    if (!shape || !inner.contains(shape)) return;
    select(shape);
  });

  const observer = new MutationObserver(() => {
    if (!svgEl()) return;
    ensureGrid();
    indexElements();
    select(null);
  });
  observer.observe(inner, { childList: true });

  document.getElementById("viewer-1to1").addEventListener("click", () => {
    const svg = svgEl();
    if (!svg) return;
    const box = svg.viewBox.baseVal;
    const rect = wrap.getBoundingClientRect();
    if (!box.width || !rect.width) return;
    // Actual size: one millimetre of the sheet is one CSS millimetre on screen
    // (96 dpi), measured against how wide the fitted sheet is right now.
    const mmPx = 96 / 25.4;
    window.cadaiView.view.scale = Math.min(20, Math.max(0.1, (mmPx * box.width) / rect.width));
    window.cadaiView.view.x = 0;
    window.cadaiView.view.y = 0;
    window.cadaiView.applyView();
  });
  document.getElementById("viewer-fit").addEventListener("click", () => window.cadaiView.fitView());
  document.getElementById("viewer-grid-toggle").addEventListener("click", (event) => {
    state.grid = !state.grid;
    event.currentTarget.classList.toggle("on", state.grid);
    ensureGrid();
  });
  document.getElementById("viewer-snap-toggle").addEventListener("click", (event) => {
    state.snap = !state.snap;
    event.currentTarget.classList.toggle("on", state.snap);
  });
  document.getElementById("viewer-measure-mode").addEventListener("click", (event) => {
    event.currentTarget.classList.toggle("on");
    clearMeasure();
  });
  document.getElementById("viewer-geometry").addEventListener("change", (event) => {
    state.layers.geometry = event.target.checked;
    applyLayers();
  });
  document.getElementById("viewer-text").addEventListener("change", (event) => {
    state.layers.text = event.target.checked;
    applyLayers();
  });
  document.getElementById("viewer-clear").addEventListener("click", () => {
    clearMeasure();
    select(null);
  });
  document.getElementById("viewer-elements").addEventListener("click", () => {});
})();
