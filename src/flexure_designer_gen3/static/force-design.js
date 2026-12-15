const forceDesign = (() => {
  const panels = {cycles: forceCycles, detent: forceDetent, pivot: forcePivot, indexer: forceIndexer};
  const tabs = {latch: "Latch", clamp: "Force band", ...panels};
  const defaults = {
    latch: {kind: "latch", spacing_mm: 6, spacing_tol_mm: 0.3, force_n: 100, tolerance_n: 5},
    clamp: {kind: "clamp", start_mm: 1, end_mm: 2, force_n: 100, tolerance_n: 5},
    preload: {kind: "clamp", force_n: 100, installed_mm: 1, stroke_mm: 1, tolerance_n: 5},
    gravity: {kind: "clamp", mass_kg: 10.2, installed_mm: 1.5, lift_mm: 0.5, lower_mm: 0.5, tolerance_n: 5},
  };
  const applications = {clamp: "Constant-force clamp", preload: "Preload spring", gravity: "Gravity compensation"};
  const gravity = 9.80665;
  const labels = {
    spacing_mm: "Resting position spacing · mm", spacing_tol_mm: "Spacing tolerance · ± mm",
    start_mm: "Start travel · mm", end_mm: "End travel · mm",
    force_n: "Target force · N", tolerance_n: "Force tolerance · ± N",
    installed_mm: "Installed downward travel · mm", stroke_mm: "Further compression · mm",
    mass_kg: "Moving mass · kg", lift_mm: "Lift stroke · mm", lower_mm: "Lower stroke · mm",
  };
  const descriptions = {
    latch: "Set the spacing between unloaded positions and the first force-driven peak. The intervening equilibrium curve may contain unstable states.",
    clamp: "Set a working interval and force band for the drive reaction at the apex. An ideal external spring acts in parallel.",
    preload: "The guided apex pushes back against further compression. The force band covers the installed compression through the end of the stroke. An ideal external spring acts in parallel from zero travel.",
    gravity: "The mass moves vertically with the guided apex at a 1:1 ratio. Travel increases downward and positive support force acts upward. An ideal external spring acts in parallel from zero travel. The position-driven check leaves free-load stability unverified.",
  };
  const limits = {
    spacing_mm: [0.1, 30], spacing_tol_mm: [0, 30], start_mm: [0, 20], end_mm: [0, 20],
    force_n: [0.01, 5000], tolerance_n: [0, 5000], installed_mm: [0, 20], stroke_mm: [0, 20],
    mass_kg: [0.01 / gravity, 5000 / gravity], lift_mm: [0, 20], lower_mm: [0, 20],
  };
  let active = "latch";
  let clampApplication = "clamp";
  let studies = {};
  let ui;
  let pending;

  function element(tag, value, className) {
    const node = document.createElement(tag);
    if (value) node.textContent = value;
    if (className) node.className = className;
    return node;
  }

  function build() {
    const dialog = element("dialog");
    dialog.id = "force-design-dialog";
    dialog.setAttribute("aria-labelledby", "fd-title");
    // All markup here is static. Solver and project data are rendered as text or numeric attributes.
    dialog.innerHTML = `
      <div class="fd-header">
        <h2 id="fd-title">Force &amp; travel</h2>
        <button type="button" class="fd-close" aria-label="Close Force &amp; travel" autofocus>×</button>
      </div>
      <div class="fd-body">
        <div class="fd-tabs" role="tablist" aria-label="Design goal">
          <button type="button" role="tab" id="fd-tab-latch" aria-controls="fd-panel">Latch</button>
          <button type="button" role="tab" id="fd-tab-clamp" aria-controls="fd-panel">Clamp, preload &amp; gravity</button>
          <button type="button" role="tab" id="fd-tab-cycles" aria-controls="fd-cycles">Switching &amp; hysteresis</button>
          <button type="button" role="tab" id="fd-tab-detent" aria-controls="fd-detent">Three-position detent</button>
          <button type="button" role="tab" id="fd-tab-pivot" aria-controls="fd-pivot">Remote-centre pivot</button>
          <button type="button" role="tab" id="fd-tab-indexer" aria-controls="fd-indexer">One-piece indexer</button>
        </div>
        <div id="fd-cycles" role="tabpanel" aria-labelledby="fd-tab-cycles" hidden></div>
        <div id="fd-detent" role="tabpanel" aria-labelledby="fd-tab-detent" hidden></div>
        <div id="fd-indexer" role="tabpanel" aria-labelledby="fd-tab-indexer" hidden></div>
        <div id="fd-pivot" role="tabpanel" aria-labelledby="fd-tab-pivot" hidden></div>
        <div id="fd-panel" role="tabpanel">
          <aside class="fd-scope">
            <strong>Experimental nonlinear beam model</strong>
            <p>3 mm sheet with a 200 GPa elastic modulus. An ideal guide fixes apex rotation and sideways motion. Plate response, motion clearance and physical drive behavior remain unverified.</p>
          </aside>
          <div class="fd-layout">
            <div class="fd-settings">
              <form class="fd-card fd-target">
                <h3>Target</h3>
                <p id="fd-description" class="fd-quiet"></p>
                <div id="fd-fields"></div>
                <div class="fd-actions">
                  <button type="submit" class="fd-primary" id="fd-search">Search dimensions</button>
                  <button type="button" id="fd-recheck" disabled>Recheck saved dimensions</button>
                </div>
                <details id="fd-controls">
                  <summary>Reference toggles</summary>
                  <div class="fd-actions">
                    <button type="button" data-rise="4">Check 4 mm rise</button>
                    <button type="button" data-rise="7">Check 7 mm rise</button>
                  </div>
                </details>
              </form>
              <section class="fd-card" id="fd-geometry" hidden>
                <h3>Selected dimensions</h3>
                <dl class="fd-dimensions"></dl>
                <p class="fd-quiet">Freeform opens a copy of the toggle. This study keeps its own dimensions. The guide and any parallel spring are external to the copy.</p>
                <button type="button" id="fd-open-toggle" disabled>Open toggle in Freeform</button>
              </section>
            </div>
            <section class="fd-card fd-evidence" aria-labelledby="fd-evidence-title">
              <h3 id="fd-evidence-title">Forward response</h3>
              <p id="fd-status" role="status" aria-live="polite"></p>
              <div id="fd-result"></div>
            </section>
          </div>
        </div>
      </div>`;
    document.body.append(dialog);
    const get = selector => dialog.querySelector(selector);
    ui = {
      dialog, panel: get("#fd-panel"), fields: get("#fd-fields"), form: get("form"),
      description: get("#fd-description"), recheck: get("#fd-recheck"), search: get("#fd-search"),
      geometry: get("#fd-geometry"), dimensions: get(".fd-dimensions"), transfer: get("#fd-open-toggle"),
      controls: get("#fd-controls"), status: get("#fd-status"), result: get("#fd-result"),
      tabs: Object.keys(tabs).map(kind => get("#fd-tab-" + kind)),
    };
    for (const [name, panel] of Object.entries(panels)) panel.mount(get("#fd-" + name));
    get(".fd-close").onclick = close;
    dialog.addEventListener("keydown", event => event.stopPropagation());
    dialog.addEventListener("cancel", event => { event.preventDefault(); close(); });
    ui.tabs.forEach((button, index) => {
      button.onclick = () => select(Object.keys(tabs)[index]);
      button.addEventListener("keydown", event => {
        if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
        event.preventDefault();
        const n = ui.tabs.length;
        const next = event.key === "Home" ? 0 : event.key === "End" ? n - 1
          : (index + (event.key === "ArrowRight" ? 1 : -1) + n) % n;
        ui.tabs[next].click();
        ui.tabs[next].focus();
      });
    });
    ui.form.onsubmit = event => { event.preventDefault(); solve(); };
    ui.recheck.onclick = () => solve(studies[studyKey()].geometry);
    ui.controls.querySelectorAll("button").forEach(button => {
      button.onclick = () => solve({span_mm: 60, rise_mm: Number(button.dataset.rise), blade_t_mm: 0.5, spring_n_mm: 0});
    });
    ui.transfer.onclick = async () => {
      const current = studies[studyKey()];
      ui.transfer.disabled = true;
      try {
        if (await openForceToggle(current.result) !== false) close();
      } catch (error) {
        setStatus(error?.message || "Could not open the toggle.", "error");
      } finally {
        if (ui.dialog.open && studies[studyKey()] === current) ui.transfer.disabled = !canTransfer(current);
      }
    };
  }

  function study(kind) {
    return studies[kind] ??= {goal: {...defaults[kind]}, geometry: null, result: null, verified: false};
  }

  function studyKey() {
    return active === "clamp" ? clampApplication : active;
  }

  function select(kind) {
    stop();
    active = kind;
    ui.tabs.forEach((button, index) => {
      const selected = Object.keys(tabs)[index] === kind;
      button.setAttribute("aria-selected", String(selected));
      button.tabIndex = selected ? 0 : -1;
    });
    ui.panel.hidden = Boolean(panels[kind]);
    for (const name of Object.keys(panels)) document.getElementById("fd-" + name).hidden = name !== kind;
    ui.dialog.querySelector(".fd-body").scrollTop = 0;
    if (panels[kind]) {
      panels[kind].show(studies);
      return;
    }
    ui.panel.setAttribute("aria-labelledby", "fd-tab-" + kind);
    showTarget();
  }

  function showTarget() {
    const kind = studyKey();
    const current = study(kind);
    ui.description.textContent = descriptions[kind];
    ui.controls.hidden = kind !== "latch";
    ui.fields.replaceChildren(...Object.keys(defaults[kind]).filter(key => key !== "kind").map(key => {
      const title = kind === "preload" && key === "force_n" ? "Preload force · N"
        : kind === "preload" && key === "installed_mm" ? "Installed compression · mm" : labels[key];
      const label = element("label", title);
      const input = element("input");
      input.id = "fd-" + key;
      input.name = key;
      input.type = "number";
      input.step = "any";
      const [min, max] = limits[key] || [0];
      input.min = min;
      if (max !== undefined) input.max = max;
      input.required = true;
      input.value = current.goal[key] ?? "";
      input.oninput = () => {
        stop();
        current.goal[key] = Number.isFinite(input.valueAsNumber) ? input.valueAsNumber : null;
        current.verified = false;
        current.result = null;
        render();
      };
      label.append(input);
      return label;
    }));
    if (active === "clamp") {
      const application = element("select");
      application.id = "fd-clamp-application";
      for (const [value, name] of Object.entries(applications)) {
        const option = element("option", name);
        option.value = value;
        application.append(option);
      }
      application.value = clampApplication;
      application.onchange = () => {
        stop();
        clampApplication = application.value;
        showTarget();
        ui.fields.querySelector("select").focus();
      };
      const label = element("label", "Application", "fd-application");
      label.append(application);
      ui.fields.prepend(label);
    }
    render();
  }

  function stop() {
    panels[active]?.stop();
    pending?.abort();
    pending = null;
  }

  function close() {
    stop();
    ui.dialog.close();
  }

  function open(kind = active) {
    if (kind === "preload" || kind === "gravity") {
      clampApplication = kind;
      kind = "clamp";
    }
    if (!ui) build();
    if (ui.dialog.open) return;
    select(kind);
    ui.dialog.showModal();
  }

  function capture() {
    const extra = Object.fromEntries(Object.entries(panels).map(([name, panel]) => [name, panel.capture()]));
    if (!Object.keys(studies).length && !Object.values(extra).some(Boolean)) return null;
    const saved = {};
    for (const [kind, {goal, geometry, result}] of Object.entries(studies)) {
      // The forward solve recreates the composition when a saved project is opened.
      const evidence = result && Object.fromEntries(Object.entries(result).filter(([key]) => key !== "composition"));
      saved[kind] = {goal, geometry, result: evidence};
    }
    return structuredClone({active, clampApplication, studies: saved, ...extra});
  }

  function restore(saved) {
    if (ui?.dialog.open) close();
    active = Object.hasOwn(tabs, saved?.active) ? saved.active : "latch";
    clampApplication = Object.hasOwn(applications, saved?.clampApplication) ? saved.clampApplication : "clamp";
    for (const [name, panel] of Object.entries(panels)) panel.restore(saved?.[name]);
    studies = {};
    for (const kind of Object.keys(defaults)) {
      const previous = saved?.studies?.[kind];
      if (!previous || typeof previous !== "object") continue;
      const current = study(kind);
      for (const key of Object.keys(labels)) {
        const value = previous.goal?.[key];
        if (Object.hasOwn(current.goal, key) && (Number.isFinite(value) || value === null)) current.goal[key] = value;
      }
      const geometry = previous.geometry;
      if (geometry && ["span_mm", "rise_mm", "blade_t_mm", "spring_n_mm"].every(key => Number.isFinite(geometry[key]))) {
        current.geometry = structuredClone(geometry);
        const goal = solverGoal(kind, current.goal);
        if (Object.entries(goal).every(([key, value]) => previous.result?.goal?.[key] === value)) {
          current.result = structuredClone(previous.result);
        }
      }
    }
  }

  function setStatus(message, state) {
    ui.status.textContent = message;
    ui.status.dataset.state = state;
  }

  function canTransfer(current) {
    return !pending && current.verified && Boolean(current.result?.composition);
  }

  function solverGoal(kind, goal) {
    const {installed_mm, force_n, tolerance_n, stroke_mm, lift_mm, lower_mm, mass_kg} = goal;
    if (kind === "preload") {
      return {kind: "clamp", start_mm: installed_mm, end_mm: installed_mm + stroke_mm, force_n, tolerance_n};
    }
    if (kind === "gravity") {
      return {
        kind: "clamp", start_mm: installed_mm - lift_mm, end_mm: installed_mm + lower_mm,
        force_n: mass_kg * gravity, tolerance_n,
      };
    }
    return goal;
  }

  async function solve(geometry) {
    if (!ui.form.reportValidity()) return;
    const kind = studyKey();
    const current = study(kind);
    const goal = solverGoal(kind, current.goal);
    if (!(goal.tolerance_n > 0) || (kind === "latch" && !(goal.spacing_tol_mm > 0))) {
      setStatus("Enter positive tolerances.", "error");
      return;
    }
    if (goal.kind === "clamp") {
      let problem;
      if (goal.start_mm < 0 || goal.end_mm > 20) problem = "Keep the full working interval within 0–20 mm of downward travel.";
      else if (goal.end_mm <= goal.start_mm) {
        problem = kind === "preload" ? "Enter a positive further compression stroke."
          : kind === "gravity" ? "Enter a positive lift stroke, lower stroke, or both."
          : "End travel must be greater than start travel.";
      }
      if (problem) {
        setStatus(problem, "error");
        return;
      }
    }
    stop();
    const controller = new AbortController();
    pending = controller;
    current.verified = false;
    render();
    let failure;
    try {
      const response = await fetch("/api/builder/force-design", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(geometry ? {goal, geometry} : {goal}),
        signal: controller.signal,
      });
      const result = await response.json();
      if (!response.ok) {
        const detail = result.detail;
        throw new Error(typeof detail === "string" ? detail : detail?.[0]?.msg || `Forward response failed (HTTP ${response.status}).`);
      }
      if (pending !== controller || !ui.dialog.open) return;
      current.result = result;
      current.geometry = result.geometry;
      current.verified = true;
    } catch (error) {
      failure = error?.message || "The solver could not return a response.";
    } finally {
      if (pending === controller) {
        pending = null;
        render();
        if (failure) setStatus(failure, "error");
      }
    }
  }

  const fmt = (value, units = "") => Number.isFinite(value) ? `${Number(value.toFixed(3))}${units ? " " + units : ""}` : "—";

  function render() {
    const kind = studyKey();
    const current = study(kind);
    const {geometry, result, verified} = current;
    const goal = solverGoal(kind, current.goal);
    ui.geometry.hidden = !geometry;
    if (geometry) {
      const dimensions = [["Mount span", geometry.span_mm, "mm"], ["Rise", geometry.rise_mm, "mm"],
        ["Blade width in plane", geometry.blade_t_mm, "mm"]];
      if (active === "clamp") dimensions.push(["Parallel spring", geometry.spring_n_mm, "N/mm"]);
      ui.dimensions.replaceChildren(...dimensions.flatMap(([label, value, units]) => [
        element("dt", label), element("dd", fmt(value, units)),
      ]));
    }
    ui.search.disabled = Boolean(pending);
    ui.recheck.disabled = Boolean(pending) || !geometry;
    ui.controls.querySelectorAll("button").forEach(button => { button.disabled = Boolean(pending); });
    ui.transfer.disabled = !canTransfer(current);
    ui.result.replaceChildren();
    if (pending) setStatus("Solving the nonlinear response…", "busy");
    else if (!result) setStatus(geometry ? "Recheck saved dimensions to calculate the forward response."
      : "Search dimensions to compare a predicted response with your target.", "idle");
    else if (!verified) setStatus("Earlier response · Recheck saved dimensions for a current verdict.", "history");
    else {
      const headline = result.passed ? "Meets the experimental target" : "Target unconfirmed";
      const tested = result.evaluated > 1 ? ` (${result.evaluated} geometries checked)` : "";
      setStatus(`${headline}${tested}. ${result.passed ? "" : result.reason}`.trim(), result.passed ? "pass" : "miss");
    }
    const plotGoal = result?.goal || Object.fromEntries(Object.entries(goal).map(([key, value]) => [
      key, key === "kind" ? value : Math.min(Math.max(0, value), limits[key]?.[1] ?? 5000),
    ]));
    if (kind === "gravity" && current.goal.mass_kg > 0) {
      ui.result.append(element("p", `Weight is ${fmt(goal.force_n, "N")} downward at 9.80665 m/s². Net force is support minus weight.`, "fd-quiet"));
    }
    ui.result.append(forcePlot(plotGoal, result, kind));
    if (!result) return;
    const metrics = result.metrics || {};
    ui.result.append(comparison(plotGoal, metrics, kind));
    if (kind === "gravity" && Number.isFinite(metrics.min_n) && Number.isFinite(metrics.max_n)) {
      ui.result.append(element("p", gravityDirection(plotGoal, metrics), "fd-quiet"));
    }
    const refined = result.refinement?.metrics;
    if (refined) {
      const prediction = plotGoal.kind === "latch"
        ? `${fmt(refined.peak_n, "N")} path peak and ${fmt(refined.spacing_mm, "mm")} spacing`
        : `${fmt(refined.min_n, "N")} to ${fmt(refined.max_n, "N")}, worst error ${fmt(refined.worst_n, "N")} at ${fmt(refined.worst_mm, "mm")}`;
      ui.result.append(element("p", `Plot and table use 16 elements per blade. With 32 elements and twice the travel steps, the same dimensions give ${prediction}.`, "fd-quiet"));
    }
    if (Array.isArray(result.shapes) && result.shapes.length) ui.result.append(shapePlot(result.shapes));
    if (Array.isArray(result.notes) && result.notes.length) {
      const notes = element("ul", "", "fd-notes");
      notes.append(...result.notes.filter(note => typeof note === "string").map(note => element("li", note)));
      ui.result.append(notes);
    }
  }

  function gravityDirection(goal, metrics) {
    let residual;
    if (metrics.min_n === goal.force_n && metrics.max_n === goal.force_n) {
      residual = "Support balances weight across the interval.";
    } else if (metrics.min_n >= goal.force_n) {
      residual = "The residual acts upward where support exceeds weight.";
    } else if (metrics.max_n <= goal.force_n) {
      residual = "The residual acts downward where weight exceeds support.";
    } else {
      residual = "The residual changes direction across the interval.";
    }
    const reversal = metrics.min_n < 0
      ? " Negative support acts downward and requires a connection that can pull the mass down." : "";
    return residual + reversal;
  }

  function comparison(goal, metrics, kind) {
    const latch = goal.kind === "latch";
    const band = `${fmt(goal.force_n)} ± ${fmt(goal.tolerance_n, "N")}`;
    const range = (offset = 0) => Number.isFinite(metrics.min_n) && Number.isFinite(metrics.max_n)
      ? `${fmt(metrics.min_n - offset)} to ${fmt(metrics.max_n - offset, "N")}` : "—";
    const error = Number.isFinite(metrics.worst_n) ? `${fmt(metrics.worst_n, "N")} at ${fmt(metrics.worst_mm, "mm")}` : "—";
    const rows = latch ? [
      [metrics.reachable === false ? "Path peak" : "Switching peak", band, fmt(metrics.peak_n, "N"), fmt(metrics.force_error_n, "N")],
      ["Resting spacing", `${fmt(goal.spacing_mm)} ± ${fmt(goal.spacing_tol_mm, "mm")}`, fmt(metrics.spacing_mm, "mm"), fmt(metrics.spacing_error_mm, "mm")],
      ["Rest stability", "Locally stable", stability(metrics.stable_rest), "—"],
      ["Second position stability", "Locally stable", stability(metrics.stable_second), "—"],
    ] : [
      ["Working interval", `${fmt(goal.start_mm)}–${fmt(goal.end_mm, "mm")}`, metrics.reachable ? "Reachable" : "Unresolved", "—"],
      kind === "gravity" ? ["Upward support", band, range(), "—"]
        : [kind === "preload" ? "Preload force" : "Force over interval", band, range(), error],
    ];
    if (kind === "gravity") rows.push(["Net force (upward +)", `0 ± ${fmt(goal.tolerance_n, "N")}`, range(goal.force_n), error]);
    if (!latch) rows.push(["Toggle alone", band, "Same toggle dimensions", fmt(metrics.baseline_worst_n, "N")]);
    const table = element("table", "", "fd-comparison");
    const headers = ["Check", "Target", "Predicted", latch ? "Error" : kind === "gravity" ? "Worst residual" : "Worst error"];
    table.createTHead().insertRow().append(...headers.map(label => {
      const cell = element("th", label);
      cell.scope = "col";
      return cell;
    }));
    const body = table.createTBody();
    for (const [label, ...values] of rows) {
      const header = element("th", label);
      header.scope = "row";
      body.insertRow().append(header, ...values.map(value => element("td", value)));
    }
    return table;
  }

  function stability(value) { return value === true ? "Locally stable" : value === false ? "Failed" : "Unresolved"; }

  function svgElement(tag, attributes = {}, value = "") {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, attribute] of Object.entries(attributes)) node.setAttribute(key, attribute);
    if (value) node.textContent = value;
    return node;
  }

  function points(data) {
    return Array.isArray(data) ? data.filter(pair => Array.isArray(pair) && Number.isFinite(pair[0]) && Number.isFinite(pair[1])) : [];
  }

  function line(x1, y1, x2, y2, className) {
    return svgElement("line", {x1, y1, x2, y2, class: className});
  }

  function trace(data, x, y, className) {
    return svgElement("polyline", {points: data.map(([a, b]) => `${x(a)},${y(b)}`).join(" "), class: className});
  }

  function legend(entries) {
    const entry = ([label, color]) => {
      const item = element("li", label);
      item.prepend(element("span", "", "fd-key " + color));
      return item;
    };
    const list = element("ul", "", "fd-legend");
    list.append(...entries.map(entry));
    return list;
  }

  function forcePlot(goal, result, kind) {
    const latch = goal.kind === "latch";
    const curve = points(result?.curve);
    const baseline = points(result?.baseline);
    const figures = [...curve, ...baseline];
    const force = goal.force_n || 0;
    const tolerance = goal.tolerance_n || 0;
    const near = latch ? Math.max(0, goal.spacing_mm - goal.spacing_tol_mm) : Math.max(0, goal.start_mm);
    const far = latch ? goal.spacing_mm + goal.spacing_tol_mm : Math.max(near, goal.end_mm);
    const xmin = Math.min(0, ...figures.map(pair => pair[0]));
    const xmax = Math.max(1, far, ...figures.map(pair => pair[0])) * 1.04;
    const ymin = Math.min(0, force - tolerance, ...figures.map(pair => pair[1]));
    const ymax = Math.max(1, force + tolerance, ...figures.map(pair => pair[1]));
    const frame = {left: 52, right: 467, top: 28, bottom: 177};
    const x = value => frame.left + (value - xmin) * (frame.right - frame.left) / (xmax - xmin);
    const y = value => frame.bottom - (value - ymin) * (frame.bottom - frame.top) / (ymax - ymin);
    const fig = element("figure", "", "fd-figure");
    const svg = svgElement("svg", {viewBox: "0 0 480 222", role: "img", "aria-label": "Force versus downward travel with target bands"});
    const legendEntries = [[latch ? "Switching force band"
      : kind === "gravity" ? "Weight ± tolerance" : "Working force band", "fd-band"]];
    const bandX = latch ? frame.left : x(near);
    const bandWidth = latch ? frame.right - frame.left : x(far) - bandX;
    svg.append(svgElement("rect", {x: bandX, y: y(force + tolerance), width: bandWidth,
      height: y(force - tolerance) - y(force + tolerance), class: "fd-band"}));
    if (latch) {
      svg.append(svgElement("rect", {x: x(near), y: frame.top, width: Math.max(0, x(far) - x(near)),
        height: frame.bottom - frame.top, class: "fd-spacing"}));
      legendEntries.push(["Resting spacing band", "fd-spacing"]);
    }
    for (let index = 0; index <= 4; index++) {
      const dy = ymin + (ymax - ymin) * index / 4;
      const dx = xmin + (xmax - xmin) * index / 4;
      svg.append(line(frame.left, y(dy), frame.right, y(dy), "fd-grid"),
        svgElement("text", {x: frame.left - 7, y: y(dy) + 4, "text-anchor": "end"}, fmt(dy)),
        svgElement("text", {x: x(dx), y: frame.bottom + 16, "text-anchor": "middle"}, fmt(dx)));
    }
    svg.append(line(frame.left, y(0), frame.right, y(0), "fd-axis"),
      line(frame.left, frame.top, frame.left, frame.bottom, "fd-axis"),
      svgElement("text", {x: frame.left, y: 17}, kind === "gravity" ? "Upward support (N)" : "Force (N)"),
      svgElement("text", {x: frame.right, y: 214, "text-anchor": "end"}, "Downward travel (mm)"));
    if (baseline.length) {
      svg.append(trace(baseline, x, y, "fd-baseline"));
      legendEntries.push(["Toggle alone", "fd-baseline"]);
    }
    if (curve.length) {
      svg.append(trace(curve, x, y, "fd-trace"));
      legendEntries.push([latch ? "Predicted toggle" : "Toggle + spring", "fd-trace"]);
      const {peak_mm, peak_n, spacing_mm, worst_mm} = result.metrics || {};
      const markers = latch ? [[0, 0], [peak_mm, peak_n], [spacing_mm, 0]] : [
        [worst_mm, curve.find(([travel]) => travel === worst_mm)?.[1]],
      ];
      for (const [travel, force] of points(markers)) {
        svg.append(svgElement("circle", {cx: x(travel), cy: y(force), r: 4, class: "fd-marker"}));
      }
    }
    fig.append(svg, legend(legendEntries));
    return fig;
  }

  function shapePlot(shapes) {
    const fig = element("figure", "", "fd-figure fd-shape");
    const svg = svgElement("svg", {viewBox: "0 0 480 115", role: "img", "aria-label": "Toggle centerlines overlaid at the resolved positions"});
    const linesFor = shape => Array.isArray(shape?.lines) ? shape.lines.map(points) : [];
    const all = shapes.flatMap(linesFor).flat();
    if (!all.length) return fig;
    const xs = all.map(pair => pair[0]);
    const ys = all.map(pair => pair[1]);
    const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
    const centerX = (minX + maxX) / 2, centerY = (minY + maxY) / 2;
    const scale = Math.min(414 / (maxX - minX || 1), 84 / (maxY - minY || 1));
    const x = value => 240 + (value - centerX) * scale;
    const y = value => 57.5 - (value - centerY) * scale;
    const entries = [];
    shapes.forEach((shape, index) => {
      const color = index === 0 ? "fd-trace" : "fd-baseline";
      const lines = linesFor(shape);
      if (!lines.length) return;
      svg.append(...lines.map(data => trace(data, x, y, color)));
      entries.push([shape.name || `Position ${index + 1}`, color]);
    });
    fig.append(element("figcaption", "Toggle positions"), svg, legend(entries));
    return fig;
  }
  return {open, capture, restore, reset: () => restore()};
})();
