const forcePivot = (() => {
  const svgNS = "http://www.w3.org/2000/svg";
  let settings;
  let ui;
  let request;
  let result;
  let savedSettings = false;
  let selected = 0;
  let variant = "nominal";
  let quantity = "target";

  function node(tag, label, className) {
    const element = document.createElement(tag);
    if (label) element.textContent = label;
    if (className) element.className = className;
    return element;
  }

  function svg(parent, tag, attributes, label) {
    const element = document.createElementNS(svgNS, tag);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    if (label) element.textContent = label;
    parent.append(element);
    return element;
  }

  function mount(container) {
    container.innerHTML = `
      <aside class="fd-scope">
        <strong>Experimental, uncalibrated model</strong>
        <p>Two converging leaves guide a rigid output body through a prescribed angle. Check the travel of the output point at the requested centre, and inspect how the instantaneous centre of rotation migrates.</p>
      </aside>
      <div class="fp-layout">
        <form class="fd-card fp-form">
          <h3>Pivot specification</h3>
          <div class="fp-fields"></div>
          <div class="fd-actions">
            <button type="submit" class="fd-primary" id="fp-run">Check pivot</button>
            <button type="button" id="fp-reset">Reset example</button>
          </div>
          <p id="fp-status" class="fp-status" role="status" hidden></p>
        </form>
        <section class="fd-card fp-results" aria-labelledby="fp-results-title">
          <h3 id="fp-results-title">Centre over angle</h3>
          <div id="fp-result"></div>
        </section>
      </div>`;
    const get = selector => container.querySelector(selector);
    ui = {form: get("form"), run: get("#fp-run"), status: get("#fp-status"), result: get("#fp-result"), fields: {}};
    for (const [key, {label, min, max}] of Object.entries(fields)) {
      const field = node("label", label, "fp-field");
      const input = node("input");
      Object.assign(input, {id: "fp-" + key, name: key, type: "number", min, step: "any", required: true});
      if (Number.isFinite(max)) input.max = max;
      input.oninput = () => {
        settings[key] = Number.isFinite(input.valueAsNumber) ? input.valueAsNumber : null;
        savedSettings = true;
        invalidate("Inputs changed. Check the pivot to update the results.");
      };
      field.append(input);
      get(".fp-fields").append(field);
      ui.fields[key] = input;
    }
    get("#fp-reset").onclick = () => restore(null);
    ui.form.onsubmit = event => {
      event.preventDefault();
      check();
    };
    if (savedSettings) status("Saved inputs restored. Check the pivot to regenerate results.");
    show();
  }

  function status(message, state = "") {
    if (!ui) return;
    ui.status.textContent = message;
    ui.status.dataset.state = state;
    ui.status.hidden = !message;
  }

  function show() {
    if (!ui) return;
    for (const [key, input] of Object.entries(ui.fields)) input.value = settings[key] ?? "";
    render();
  }

  function stop() {
    if (!request) return;
    request.abort();
    request = null;
    ui.run.disabled = false;
    status("Check the pivot to resume the study.");
  }

  function invalidate(message = "") {
    stop();
    result = null;
    status(message);
    render();
  }

  async function check() {
    invalidate();
    savedSettings = true;
    const controller = new AbortController();
    request = controller;
    ui.run.disabled = true;
    status("Solving the angle sweep and checking the compensation…", "busy");
    try {
      const response = await fetch("/api/builder/pivot-study", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(settings),
        signal: controller.signal,
      });
      const data = await response.json();
      if (request !== controller) return;
      if (!response.ok) {
        const message = data.detail ?? data.error;
        throw new Error(typeof message === "string" ? message : "The pivot request failed.");
      }
      result = data;
      const initial = data.variants.find(study => study.id === data.recommended_variant)
        || data.variants.find(study => study.samples.length) || data.variants[0];
      variant = initial.id;
      selected = Math.floor(initial.samples.length / 2);
      quantity = "target";
      status("");
      render();
    } catch (error) {
      if (request !== controller) return;
      status(error.message || "The pivot request failed.", "error");
    } finally {
      if (request === controller) {
        request = null;
        ui.run.disabled = false;
      }
    }
  }

  function format(value, unit = "") {
    if (!Number.isFinite(value)) return "Unavailable";
    const number = Number(value.toPrecision(5)).toString().replace(/^-/, "−");
    return unit ? number + " " + unit : number;
  }

  function figure(title, viewBox) {
    const frame = node("figure", "", "fd-figure fp-figure");
    frame.append(node("figcaption", title));
    const graph = svg(frame, "svg", {viewBox, role: "img", "aria-label": title});
    return {frame, graph};
  }

  function legend(parent, entries) {
    const list = node("ul", "", "fd-legend");
    for (const [label, className] of entries) {
      const item = node("li");
      item.append(node("span", "", "fd-key " + className), document.createTextNode(label));
      list.append(item);
    }
    parent.append(list);
  }

  function capture() {
    return savedSettings ? {settings: {...settings}} : null;
  }

  function restore(saved) {
    settings = {...defaults};
    for (const [key, {min, max}] of Object.entries(fields)) {
      const value = saved?.settings?.[key];
      if (value === null || (Number.isFinite(value) && value >= min && value <= max)) settings[key] = value;
    }
    savedSettings = Boolean(saved?.settings);
    invalidate(savedSettings ? "Saved inputs restored. Check the pivot to regenerate results." : "");
    show();
  }

  const defaults = {
    angle_deg: 1, allowable_drift_mm: 0.02, remote_center_offset_mm: 30,
    convergence_half_angle_deg: 16.69924423399362, blade_len_mm: 20,
    blade_t_mm: 0.5, out_of_plane_thickness_mm: 3, youngs_modulus_mpa: 210000,
  };
  const fields = {
    angle_deg: {label: "Angle in each direction (°)", min: Number.MIN_VALUE, max: 25},
    allowable_drift_mm: {label: "Allowable centre drift (mm)", min: Number.MIN_VALUE, max: Infinity},
    remote_center_offset_mm: {label: "Remote centre offset (mm)", min: 5, max: 100},
    convergence_half_angle_deg: {label: "Leaf convergence half-angle (°)", min: 5, max: 45},
    blade_len_mm: {label: "Leaf length (mm)", min: 8, max: 80},
    blade_t_mm: {label: "Leaf thickness (mm)", min: 0.1, max: 3},
    out_of_plane_thickness_mm: {label: "Out-of-plane depth (mm)", min: 0.2, max: 30},
    youngs_modulus_mpa: {label: "Young’s modulus (MPa)", min: 1000, max: 1000000},
  };
  settings = {...defaults};

  function select(id, label, options, value, change) {
    const field = node("label", label, "fp-field");
    const input = node("select");
    input.id = id;
    for (const [key, name] of options) input.append(new Option(name, key));
    input.value = value;
    input.onchange = () => change(input.value);
    field.append(input);
    return field;
  }

  function drawGeometry(parent, study, sample) {
    const {geometry} = study;
    if (!geometry) {
      parent.replaceChildren(node("p", study.reason || "Geometry unavailable.", "fd-quiet"));
      return;
    }
    const {target_mm: target, leaves} = geometry;
    const {frame, graph} = figure("Flexure geometry", "0 0 360 236");
    const allPoints = [
      target, geometry.aim_mm, geometry.platform_origin_mm,
      ...leaves.flatMap(({ground_mm, attach_mm}) => [ground_mm, attach_mm]),
      ...study.samples.flatMap(row => [
        ...(row.leaves_mm || []).flat(), row.instantaneous_center_mm,
      ]).filter(Boolean),
    ];
    const xs = allPoints.map(point => point[0]);
    const ys = allPoints.map(point => point[1]);
    const lowX = Math.min(...xs);
    const highX = Math.max(...xs);
    const lowY = Math.min(...ys);
    const highY = Math.max(...ys);
    const scale = Math.min(290 / Math.max(highX - lowX, 1), 172 / Math.max(highY - lowY, 1));
    const x = value => 180 + (value - (lowX + highX) / 2) * scale;
    const y = value => 108 - (value - (lowY + highY) / 2) * scale;
    const path = (points, className) => svg(graph, "polyline", {
      points: points.map(point => x(point[0]) + "," + y(point[1])).join(" "), class: className,
    });
    function line(a, b, className) {
      svg(graph, "line", {x1: x(a[0]), y1: y(a[1]), x2: x(b[0]), y2: y(b[1]), class: className});
    }
    const currentLeaves = sample?.leaves_mm;
    const moving = currentLeaves?.map(points => points.at(-1)) ?? leaves.map(leaf => leaf.attach_mm);
    path(moving, "fp-platform");
    for (const [i, leaf] of leaves.entries()) {
      line(leaf.attach_mm, geometry.aim_mm, "fp-construction");
      path([leaf.ground_mm, leaf.attach_mm], "fp-at-rest");
      if (currentLeaves?.[i]) path(currentLeaves[i], "fp-geometry-leaf");
      svg(graph, "rect", {
        x: x(leaf.ground_mm[0]) - 5, y: y(leaf.ground_mm[1]) - 5,
        width: 10, height: 10, rx: 2, class: "fp-ground",
      });
    }
    const targetX = x(target[0]);
    const targetY = y(target[1]);
    svg(graph, "line", {x1: targetX - 6, x2: targetX + 6, y1: targetY, y2: targetY, class: "fp-target"});
    svg(graph, "line", {x1: targetX, x2: targetX, y1: targetY - 6, y2: targetY + 6, class: "fp-target"});
    const hasCentre = sample?.instantaneous_center_mm;
    if (hasCentre) {
      const [cx, cy] = hasCentre;
      svg(graph, "circle", {cx: x(cx), cy: y(cy), r: 4, class: "fp-centre"});
    }
    svg(graph, "text", {x: targetX, y: targetY + 21, "text-anchor": "middle"}, "Requested centre");
    const keys = [["Rest leaves", "fp-at-rest"], ["Output", "fp-platform"]];
    if (currentLeaves) keys.unshift(["Deformed leaves", "fp-geometry-leaf"]);
    if (hasCentre) keys.push(["Instantaneous centre", "fp-centre"]);
    legend(frame, keys);
    parent.replaceChildren(frame);
  }

  function drawPlot(parent, studies, angle) {
    const activeStudies = studies.filter(study => study.samples.length);
    if (!activeStudies.length) {
      parent.replaceChildren(node("p", "A resolved sweep is required for the angle plot.", "fd-quiet"));
      return;
    }
    const centre = quantity === "centre";
    const title = centre ? "Instantaneous centre migration" : "Target-point displacement";
    const value = (row, study) => {
      if (!centre) return row.drift_mm;
      const [targetX, targetY] = study.samples.find(sample => sample.angle_deg === 0)?.instantaneous_center_mm || [];
      const [cx, cy] = row.instantaneous_center_mm || [];
      return Math.hypot(cx - targetX, cy - targetY);
    };
    const limit = centre ? null : result.request.allowable_drift_mm;
    const halfAngle = result.request.angle_deg;
    const peak = Math.max(limit ?? 0, 0.000001, ...activeStudies.flatMap(study => study.samples
      .map(row => value(row, study)).filter(Number.isFinite))) * 1.08;
    const {frame, graph} = figure(title + " (mm)", "0 0 360 236");
    const bounds = {left: 65, right: 341, top: 16, bottom: 188};
    const x = deg => bounds.left + (deg + halfAngle) / (halfAngle * 2) * (bounds.right - bounds.left);
    const y = mm => bounds.bottom - mm / peak * (bounds.bottom - bounds.top);
    for (let tick = 0; tick <= 4; tick++) {
      const horizontal = -halfAngle + tick / 2 * halfAngle;
      const vertical = peak * tick / 4;
      svg(graph, "line", {x1: x(horizontal), x2: x(horizontal), y1: bounds.top, y2: bounds.bottom, class: "fd-grid"});
      svg(graph, "line", {x1: bounds.left, x2: bounds.right, y1: y(vertical), y2: y(vertical), class: "fd-grid"});
      svg(graph, "text", {x: x(horizontal), y: bounds.bottom + 16, "text-anchor": "middle"}, format(horizontal));
      svg(graph, "text", {x: bounds.left - 7, y: y(vertical), "text-anchor": "end", "dominant-baseline": "central"},
        format(Number(vertical.toPrecision(3))));
    }
    svg(graph, "text", {x: (bounds.left + bounds.right) / 2, y: 223, "text-anchor": "middle"}, "Angle (°)");
    const keys = [];
    if (Number.isFinite(limit)) {
      svg(graph, "line", {x1: bounds.left, x2: bounds.right, y1: y(limit), y2: y(limit), class: "fp-limit"});
      keys.push(["Allowable drift " + format(limit, "mm"), "fp-limit"]);
    }
    for (const study of activeStudies) {
      const className = "fp-" + study.id;
      const points = study.samples.filter(row => Number.isFinite(value(row, study)));
      svg(graph, "polyline", {class: className, points: points.map(row =>
        x(row.angle_deg) + "," + y(value(row, study))).join(" ")});
      keys.push([study.label, className]);
    }
    if (Number.isFinite(angle)) {
      svg(graph, "line", {x1: x(angle), x2: x(angle), y1: bounds.top, y2: bounds.bottom, class: "fp-scrub-line"});
    }
    legend(frame, keys);
    frame.append(node("p", centre
      ? "Travel of the instantaneous centre of rotation from its computed position at zero angle."
      : "Travel of the output’s reference point placed at the requested centre at rest.", "fd-quiet fp-caption"));
    parent.replaceChildren(frame);
  }

  function comparison(studies) {
    const table = node("table", "", "fd-comparison fp-comparison");
    const head = table.createTHead().insertRow();
    for (const label of ["Sweep checks", ...studies.map(study => study.label)]) {
      const th = node("th", label);
      th.scope = "col";
      head.append(th);
    }
    const body = table.createTBody();
    const rows = [
      ["Result", study => (study.passed ? "Pass. " : study.resolved ? "Miss. " : "Unresolved. ") + study.reason],
      ["Screened drift", study => format(study.screened_drift_mm, "mm")],
      ["Peak target-point drift", study => format(study.max_drift_mm, "mm")],
      ["Angle at peak", study => format(study.max_drift_angle_deg, "°")],
      ["Rest centre offset from target", study => format(study.rest_center_offset_mm, "mm")],
      ["Peak centre migration from rest", study => format(study.max_instantaneous_center_migration_mm, "mm")],
      ["Mesh agreement", study => format(study.mesh_agreement_mm, "mm")],
      ["Angular resolution difference", study => format(study.angular_resolution_mm, "mm")],
      ["Fine angle spacing", study => format(study.sample_spacing_deg, "°")],
      ["Beam elements per leaf", study => study.mesh_segments_per_leaf.join(" and ")],
      ["Minimum relative stiffness", study => format(study.min_relative_stiffness)],
      ["Peak equilibrium residual", study => format(study.max_equilibrium_residual_n, "N")],
      ["Leaf aim offset", study => format(study.aim_offset_mm, "mm")],
    ];
    for (const [label, read] of rows) {
      const row = body.insertRow();
      const th = node("th", label);
      th.scope = "row";
      row.append(th);
      for (const study of studies) row.insertCell().textContent = read(study);
    }
    return table;
  }

  function render() {
    if (!ui) return;
    if (!result) {
      ui.result.replaceChildren(node("p", "Check the pivot to compare nominal and compensated geometry over the specified angle range.", "fd-quiet"));
      return;
    }
    const {variants: studies, recommended_variant: recommended} = result;
    const best = studies.find(study => study.id === recommended);
    const outcome = node("p", best
      ? best.label + (best.passed ? " meets the specified drift limit." : " has the lowest resolved drift and misses the limit.")
      : "The sweep did not resolve a verified pivot.", "fp-outcome");
    outcome.dataset.state = best?.passed ? "pass" : "miss";
    const controls = node("div", "", "fp-controls");
    const views = node("div", "", "fp-views");
    const geometry = node("div");
    const plot = node("div");
    const scrubber = node("label", "Inspect angle", "fp-scrubber");
    const angleReadout = node("output");
    angleReadout.setAttribute("for", "fp-angle");
    const range = node("input");
    Object.assign(range, {id: "fp-angle", type: "range", min: 0, step: 1});
    scrubber.append(angleReadout, range);
    const readout = node("p", "", "fp-angle-readout");
    function refresh() {
      const study = studies.find(item => item.id === variant) || studies[0];
      range.max = Math.max(0, study.samples.length - 1);
      range.value = Math.min(selected, Number(range.max));
      scrubber.hidden = !study.samples.length;
      const sample = study.samples[Number(range.value)];
      angleReadout.value = format(sample?.angle_deg, "°");
      range.setAttribute("aria-valuetext", angleReadout.value);
      drawGeometry(geometry, study, sample);
      drawPlot(plot, studies, sample?.angle_deg);
      readout.hidden = !sample;
      if (sample) {
        const rest = study.samples.find(row => row.angle_deg === 0)?.instantaneous_center_mm;
        const migration = sample.instantaneous_center_mm && rest
          ? Math.hypot(...sample.instantaneous_center_mm.map((v, i) => v - rest[i])) : NaN;
        readout.textContent = "Instantaneous centre migration " + format(migration, "mm")
          + " · Target-point travel " + format(sample.drift_mm, "mm")
          + " · Drive torque " + format(sample.actuation_torque_n_mm, "N·mm");
      }
    }
    range.oninput = () => {
      selected = Number(range.value);
      refresh();
    };
    controls.append(
      select("fp-variant", "Geometry", studies.map(study => [study.id, study.label]), variant, value => {
        variant = value;
        refresh();
      }),
      select("fp-quantity", "Plot", [["target", "Target-point travel"], ["centre", "Instantaneous centre migration"]], quantity, value => {
        quantity = value;
        refresh();
      }),
    );
    views.append(geometry, plot);
    const notes = node("details", "", "fp-notes");
    const list = node("ul", "", "fd-notes");
    for (const assumption of result.assumptions) list.append(node("li", assumption));
    notes.append(node("summary", "Model assumptions and omitted checks"), list);
    ui.result.replaceChildren(outcome, controls, scrubber, readout, views, comparison(studies), notes);
    refresh();
  }

  return {mount, show, stop, capture, restore};
})();
