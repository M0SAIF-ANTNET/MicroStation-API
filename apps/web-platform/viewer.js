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

  function snapPoint(point) {
    return { x: snap(point.x), y: snap(point.y) };
  }

  function mm(value) {
    return (Math.round(value * 10) / 10).toFixed(1);
  }

  // -- point and dimension feedback while selecting --------------------
  // The drawing is dimensioned in millimetres, so the pointer has to say what
  // it is on: the snapped point under it, and the distance and the two offsets
  // from the last click. Without this he is selecting blind and cannot tell
  // whether Snap landed on the grid or on the element.
  const readout = document.getElementById("viewer-snap");
  const aim = { anchor: null };

  function overlayGroup(cls) {
    const layer = ensureOverlay();
    if (!layer) return null;
    let group = layer.querySelector("g." + cls);
    if (!group) {
      group = document.createElementNS(NS, "g");
      group.setAttribute("class", cls);
      layer.appendChild(group);
    }
    return group;
  }

  function line(x1, y1, x2, y2, cls) {
    const node = document.createElementNS(NS, "line");
    node.setAttribute("x1", x1); node.setAttribute("y1", -y1);
    node.setAttribute("x2", x2); node.setAttribute("y2", -y2);
    node.setAttribute("class", cls);
    return node;
  }

  function label(x, y, text, cls) {
    const node = document.createElementNS(NS, "text");
    node.setAttribute("x", x);
    node.setAttribute("y", -y);
    node.setAttribute("class", cls);
    node.textContent = text;
    return node;
  }

  function drawCursor(point) {
    const group = overlayGroup("viewer-snap-marker");
    if (!group) return;
    group.innerHTML = "";
    const dot = document.createElementNS(NS, "circle");
    dot.setAttribute("cx", point.x);
    dot.setAttribute("cy", -point.y);
    dot.setAttribute("r", 2.5);
    dot.setAttribute("class", "viewer-snap-point");
    group.appendChild(dot);
    group.appendChild(line(point.x - 7, point.y, point.x + 7, point.y, "viewer-snap-cross"));
    group.appendChild(line(point.x, point.y - 7, point.x, point.y + 7, "viewer-snap-cross"));
  }

  function drawBand(cursor) {
    const group = overlayGroup("viewer-snap-band");
    if (!group) return;
    group.innerHTML = "";
    if (!aim.anchor) return;
    const a = aim.anchor;
    group.appendChild(line(a.x, a.y, cursor.x, cursor.y, "viewer-snap-line"));
    const distance = Math.hypot(cursor.x - a.x, cursor.y - a.y);
    group.appendChild(label((a.x + cursor.x) / 2 + 2, (a.y + cursor.y) / 2 + 3, `${mm(distance)} mm`, "viewer-snap-text"));
  }

  function say(cursor) {
    if (!readout) return;
    const bits = [`snap (${mm(cursor.x)}, ${mm(cursor.y)}) mm`];
    if (aim.anchor) {
      const a = aim.anchor;
      const dx = cursor.x - a.x, dy = cursor.y - a.y;
      bits.push(`from (${mm(a.x)}, ${mm(a.y)})`);
      bits.push(`dx ${mm(dx)} dy ${mm(dy)}`);
      bits.push(`${mm(Math.hypot(dx, dy))} mm`);
    } else {
      bits.push("click a point to start measuring");
    }
    readout.textContent = bits.join("  ");
    readout.hidden = false;
  }

  function keepPoint(point) {
    // Two clicks leave a dimension on the sheet, and the second point becomes
    // the anchor for the next one, so a run of clicks reads as a chain.
    if (aim.anchor) {
      const a = aim.anchor;
      const group = overlayGroup("viewer-snap-kept");
      if (group) {
        group.appendChild(line(a.x, a.y, point.x, point.y, "viewer-dim-line"));
        const distance = Math.hypot(point.x - a.x, point.y - a.y);
        group.appendChild(label((a.x + point.x) / 2 + 2, (a.y + point.y) / 2 + 3,
                                `${mm(distance)} mm`, "viewer-dim-text"));
      }
    }
    aim.anchor = point;
    drawCursor(point);
    drawBand(point);
    say(point);
  }

  function clearAim() {
    aim.anchor = null;
    ["viewer-snap-marker", "viewer-snap-band", "viewer-snap-kept"].forEach((cls) => {
      const group = overlayGroup(cls);
      if (group) group.innerHTML = "";
    });
    if (readout) { readout.textContent = ""; readout.hidden = true; }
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
    if (layer) layer.querySelectorAll(".viewer-measure-line, .viewer-measure-text")
      .forEach((node) => node.remove());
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

  function shapeAt(event) {
    // The pan handler captures the pointer on press, so the click that follows
    // arrives with the wrapper as its target, not the element under the cursor.
    // Ask the document what is actually at that point instead of trusting the
    // event target, or a click on a line selects nothing.
    const shapes = "line,circle,path,text,polyline,polygon";
    const direct = event.target.closest && event.target.closest(shapes);
    if (direct && inner.contains(direct) && !direct.closest(".viewer-overlay")) return direct;
    // Everything at that point, nearest first, so a thin stroke with the snap
    // marker over it is still the thing that gets selected.
    const stack = document.elementsFromPoint(event.clientX, event.clientY) || [];
    for (const node of stack) {
      if (!node.matches || !node.matches(shapes)) continue;
      if (!inner.contains(node) || node.closest(".viewer-overlay")) continue;
      return node;
    }
    return null;
  }

  wrap.addEventListener("click", (event) => {
    // Measuring works anywhere on the sheet, including the blank page between
    // elements; selecting needs an element under the pointer.
    const point = toSheet(event);
    if (document.getElementById("viewer-measure-mode").classList.contains("on")) {
      if (point) measureTo(point);
      return;
    }
    // Every click on the sheet is a point he aimed at: keep it as the anchor so
    // the next move reads as a distance from it, and leave the dimension on the
    // sheet so two clicks say how far apart they were.
    if (point) keepPoint(snapPoint(point));
    const shape = shapeAt(event);
    if (!shape) return;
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
    clearAim();
    select(null);
  });
  document.getElementById("viewer-elements").addEventListener("click", () => {});

  // The point under the pointer, all the time, not only while measuring: the
  // same 10 mm grid the Snap button controls, so he can see what a click will
  // land on before he makes it.
  wrap.addEventListener("pointermove", (event) => {
    if (!svgEl()) return;
    if (wrap.classList.contains("drag")) return;
    const point = toSheet(event);
    if (!point) return;
    const snapped = snapPoint(point);
    drawCursor(snapped);
    drawBand(snapped);
    say(snapped);
  });
  wrap.addEventListener("pointerleave", () => {
    ["viewer-snap-marker", "viewer-snap-band"].forEach((cls) => {
      const group = overlayGroup(cls);
      if (group) group.innerHTML = "";
    });
    if (readout) readout.hidden = true;
  });
  // A new drawing starts a new set of points.
  const redraw = new MutationObserver(() => { aim.anchor = null; });
  redraw.observe(inner, { childList: true });
})();
