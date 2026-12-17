"use strict";

(() => {
  const bar = document.querySelector(".workspace-bar-inner");
  if (!bar) return;
  const launch = document.createElement("button");
  launch.type = "button";
  launch.className = "workspace-start library-open";
  launch.textContent = "Library";
  launch.setAttribute("aria-haspopup", "dialog");
  bar.append(launch);
  const dialog = document.createElement("dialog");
  dialog.id = "mechanism-library";
  dialog.setAttribute("aria-labelledby", "library-heading");
  dialog.innerHTML = `
    <header><div><h2 id="library-heading">Mechanism library</h2>
      <p>Explore the geometry, then open an editable copy. All results are simulations.</p></div>
      <button aria-label="Close library" class="lib-close">×</button></header>
    <div class="lib-filters">
      <label>Motion<select data-field="family"></select></label>
      <label>Fabrication<select data-field="process"></select></label>
      <label>Evidence<select data-field="evidence"></select></label>
      <button class="lib-reset">Clear filters</button>
    </div>
    <div class="lib-body"><nav aria-label="Mechanisms"></nav>
      <section><p role="status"></p><article hidden>
        <div class="lib-meta"></div><h3></h3><p class="lib-motion"></p>
        <svg role="img" aria-label="Rest and displaced geometry"><g fill-rule="evenodd"></g></svg>
        <label class="lib-travel">Rest<input type="range" min="0" max="100" value="100" aria-label="Preview motion">Driven</label>
        <p class="lib-model"></p><p class="lib-limit"></p>
        <footer><button class="lib-edit">Edit in Freeform</button>
        <button class="lib-point">Open in Point design</button><a target="_blank" rel="noopener">Source PR ↗</a></footer>
      </article></section>
    </div>`;
  document.body.append(dialog);
  const get = selector => dialog.querySelector(selector);
  const filters = [...dialog.querySelectorAll("select")];
  const status = get("[role=status]");
  const panel = get("article");
  const slider = get("input");
  const cache = new Map();
  let entries, selected, current;

  function draw() {
    const {rest, end} = current.preview;
    const t = slider.valueAsNumber / 100;
    const line = rings => rings.map(r => "M" + r.map(([x, y]) => x + "," + (-y)).join("L") + "Z").join("");
    const path = (rings, color) => {
      const node = document.createElementNS("http://www.w3.org/2000/svg", "path");
      node.setAttribute("d", line(rings));
      node.setAttribute("stroke", color);
      node.setAttribute("fill", color);
      node.setAttribute("fill-opacity", ".18");
      node.setAttribute("vector-effect", "non-scaling-stroke");
      return node;
    };
    const moved = rest.map((r, i) => r.map(([x,y], j) => {
      const [u,v] = end[i][j];
      return [x + t * (u-x), y + t * (v-y)];
    }));
    get("g").replaceChildren(path(rest, "#7b899e"), path(moved, "#1165bd"));
  }

  async function select(entry) {
    selected = entry;
    panel.hidden = true;
    for (const button of get("nav").children) button.setAttribute("aria-pressed", String(button.dataset.key === entry?.key));
    if (!entry) {
      status.textContent = "No matching designs. Try clearing a filter.";
      return;
    }
    status.textContent = "Preparing preview…";
    try {
      if (!cache.has(entry.key)) {
        const response = await fetch("/api/library/" + entry.key);
        if (!response.ok) throw new Error("Cannot open this example.");
        cache.set(entry.key, await response.json());
      }
      if (selected !== entry) return;
      current = cache.get(entry.key);
      const {rest, end} = current.preview;
      const points = [...rest, ...end].flat();
      const xs = points.map(p => p[0]), ys = points.map(p => -p[1]);
      const x = Math.min(...xs), y = Math.min(...ys);
      const w = Math.max(...xs) - x, h = Math.max(...ys) - y;
      const pad = Math.max(w, h) * .06;
      get("svg").setAttribute("viewBox", [x-pad, y-pad, w+2*pad, h+2*pad].join(" "));
      get("h3").textContent = entry.title;
      get(".lib-meta").textContent = [entry.family, entry.process, entry.evidence].join("  /  ");
      get(".lib-motion").textContent = entry.motion;
      get(".lib-limit").textContent = entry.limit;
      get(".lib-model").textContent = current.model + " · " + (+current.stroke.toFixed(3)) +
        " mm input · interpolated preview";
      get(".lib-edit").textContent = current.project ? "Open indexer project" : "Edit in Freeform";
      get(".lib-point").hidden = !current.brief;
      get("a").hidden = !entry.pr;
      get("a").href = "https://github.com/Jule-Labs/flexure-designer/pull/" + entry.pr;
      slider.value = 100;
      draw();
      panel.hidden = false;
      status.textContent = "";
    } catch (error) {
      if (selected === entry) status.textContent = error.message;
    }
  }

  function filter() {
    const matches = entries.filter(e => filters.every(f => !f.value || e[f.dataset.field] === f.value));
    get("nav").replaceChildren(...matches.map(entry => {
      const button = document.createElement("button");
      button.dataset.key = entry.key;
      button.textContent = entry.title;
      button.onclick = () => select(entry);
      return button;
    }));
    select(matches.includes(selected) ? selected : matches[0]);
  }

  async function open() {
    if (!dialog.open) dialog.showModal();
    try {
      if (!entries) {
        const response = await fetch("/api/library");
        if (!response.ok) throw new Error("Unable to load the library.");
        entries = await response.json();
        for (const f of filters) {
          f.add(new Option("All", ""));
          for (const value of new Set(entries.map(e => e[f.dataset.field]))) f.add(new Option(value, value));
          f.onchange = filter;
        }
      }
      filter();
    } catch (error) { status.textContent = error.message; }
  }

  get(".lib-edit").onclick = () => {
    const project = flexureWorkspace.project;
    dialog.close();
    if (current.project) project.openFile(structuredClone(current.project));
    else project.openExample(selected.title, current.data);
  };
  get(".lib-point").onclick = () => {
    dialog.close();
    flexureWorkspace.open("/studio#library", current.brief, selected.title);
  };
  slider.oninput = draw;
  get(".lib-reset").onclick = () => { filters.forEach(f => f.value = ""); filter(); };
  get(".lib-close").onclick = () => dialog.close();
  dialog.addEventListener("keydown", event => event.stopPropagation());
  launch.onclick = open;
  if (location.hash === "#library" && !window.frameElement) open();
})();
