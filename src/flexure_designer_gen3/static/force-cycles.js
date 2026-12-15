const forceCycles = (() => {
  const example = {span_mm: 60.4247951, rise_mm: 2.1126761, blade_t_mm: 0.7545272, spring_n_mm: 0};
  const geometryKeys = Object.keys(example);
  const fields = {
    drive_n_mm: ["Drive stiffness (N/mm)", 0.1, 5000],
    maximum_mm: ["Maximum command (mm)", 0.01, 60],
    load_n: ["Resisting load (N)", 0, 500],
  };
  const presets = {
    switching: {label: "Switching example", drive: 20, maximum: 4.5},
    stiff: {label: "Stiff drive", drive: 80, maximum: 4.5},
    latch: {label: "Saved latch", drive: 8, maximum: 16},
    clamp: {label: "Saved constant-force clamp", drive: 80, maximum: 4.5},
  };
  const demos = {
    mechanical: {
      name: "Synthetic mechanical example",
      csv: "direction,displacement_mm,force_n,event\nloading,0,0,\nloading,1,3,\nloading,2,4,switch\nloading,3,3,\nunloading,3,3,\nunloading,2,1,\nunloading,1,0,release\nunloading,0,0,\n",
    },
    piezo: {
      name: "Synthetic piezo example",
      csv: "direction,voltage_v,displacement_um\nloading,0,0\nloading,20,2\nloading,40,5\nloading,60,8\nunloading,60,8\nunloading,40,6\nunloading,20,3\nunloading,0,0\n",
    },
  };
  const maxCsvBytes = 256 * 1024;
  const svgNS = "http://www.w3.org/2000/svg";
  const defaultSettings = () => ({
    source: "switching", drive_n_mm: 20, maximum_mm: 4.5, load_n: 0, axis: "force",
  });
  const cleanMessage = error => error?.message || "The cycle request failed.";
  let settings = defaultSettings();
  let ui;
  let geometries = {switching: example, stiff: example};
  let result;
  let imported;
  let csvSource;
  let solveRequest;
  let importRequest;
  let touched = false;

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
        <p>A guided toggle loads through a linear drive spring. Command starts at zero, rises to the maximum, and returns to zero. The model follows local stability and assumes ideal overdamped jumps at fixed command.</p>
      </aside>
      <div class="fc-layout">
        <form class="fd-card fc-drive">
          <h3>Simulate a cycle</h3>
          <label class="fc-input">Toggle geometry<select id="fc-geometry"></select></label>
          <p class="fd-quiet" id="fc-dimensions"></p>
          <div class="fc-fields"></div>
          <div class="fd-actions">
            <button type="submit" class="fd-primary" id="fc-run">Run cycle</button>
          </div>
          <p class="fc-status" id="fc-model-status" role="status"></p>
        </form>
        <section class="fd-card fc-model" aria-labelledby="fc-model-title">
          <div class="fc-result-header">
            <h3 id="fc-model-title">Simulated response</h3>
            <label class="fc-input fc-axis" hidden>Plot<select id="fc-axis">
              <option value="force">Drive force</option>
              <option value="apex">Apex travel</option>
            </select></label>
          </div>
          <div id="fc-model-result" class="fc-result"></div>
        </section>
        <section class="fd-card fc-import">
          <h3>Import a recorded cycle</h3>
          <p class="fd-quiet">For mechanical comparison, record drive displacement and drive force. Piezo data show positioning error at equal voltage.</p>
          <input id="fc-file" type="file" accept=".csv,text/csv" hidden>
          <div class="fd-actions">
            <button type="button" id="fc-import">Choose CSV</button>
            <button type="button" id="fc-example-mechanical">Synthetic mechanical</button>
            <button type="button" id="fc-example-piezo">Synthetic piezo</button>
          </div>
          <details class="fc-format">
            <summary>CSV format and project storage</summary>
            <p>Use one header and two ordered blocks, <code>loading</code> then <code>unloading</code>. Include at least three samples per direction. Repeat the turnaround in both blocks and return to the start.</p>
            <code>direction,displacement_mm,force_n,event</code>
            <p>For mechanical data, <code>event</code> is optional. Label a loading sample <code>switch</code> or an unloading sample <code>release</code>.</p>
            <code>direction,voltage_v,displacement_um</code>
            <p>Use mm or um for displacement and N or mN for force. Limit 2,000 rows and 256 KiB. The CSV text and file name are stored in the project.</p>
            <label class="fc-input">Response tolerance for next file (N or µm)
              <input id="fc-tolerance" type="number" min="0" step="any" value="0" required>
            </label>
            <p>Default 0 requires an exact match. For noisy sensors use the known uncertainty in N for force or µm for piezo motion. Command values must match exactly at reversal and closure.</p>
          </details>
          <p class="fc-status" id="fc-import-status" role="status"></p>
          <button type="button" id="fc-clear-import" hidden>Remove CSV</button>
        </section>
        <section class="fd-card fc-recorded" aria-labelledby="fc-recorded-title">
          <h3 id="fc-recorded-title">Recorded response</h3>
          <div id="fc-import-result" class="fc-result"></div>
        </section>
      </div>`;
    const get = selector => container.querySelector(selector);
    ui = {
      geometry: get("#fc-geometry"), dimensions: get("#fc-dimensions"), axis: get("#fc-axis"),
      tolerance: get("#fc-tolerance"),
      form: get("form"), run: get("#fc-run"), fields: {}, file: get("#fc-file"),
      clear: get("#fc-clear-import"), modelStatus: get("#fc-model-status"),
      importStatus: get("#fc-import-status"), modelResult: get("#fc-model-result"),
      importResult: get("#fc-import-result"),
    };
    for (const [key, [label, min, max]] of Object.entries(fields)) {
      const field = node("label", label, "fc-input");
      const input = node("input");
      Object.assign(input, {id: "fc-" + key, name: key, type: "number", min, max, step: "any", required: true});
      input.oninput = () => {
        settings[key] = Number.isFinite(input.valueAsNumber) ? input.valueAsNumber : null;
        invalidate();
      };
      field.append(input);
      get(".fc-fields").append(field);
      ui.fields[key] = input;
    }
    ui.geometry.onchange = () => {
      settings.source = ui.geometry.value;
      const preset = presets[settings.source];
      Object.assign(settings, {drive_n_mm: preset.drive, maximum_mm: preset.maximum, load_n: 0});
      syncForm();
      invalidate();
    };
    ui.axis.onchange = () => {
      settings.axis = ui.axis.value;
      touched = true;
      renderModel();
    };
    ui.form.onsubmit = event => {
      event.preventDefault();
      simulate();
    };
    get("#fc-import").onclick = () => {
      if (!ui.tolerance.checkValidity()) {
        ui.tolerance.closest("details").open = true;
        ui.tolerance.reportValidity();
      } else ui.file.click();
    };
    ui.file.onchange = () => {
      const file = ui.file.files[0];
      ui.file.value = "";
      if (file) {
        readImport(file.name, () => file.text(), file.size, ui.tolerance.valueAsNumber);
        ui.tolerance.value = 0;
      }
    };
    for (const [kind, demo] of Object.entries(demos)) {
      get("#fc-example-" + kind).onclick = () => readImport(demo.name, () => demo.csv);
    }
    ui.clear.onclick = () => {
      importRequest?.abort();
      importRequest = null;
      csvSource = null;
      imported = null;
      status(ui.importStatus, "");
      renderImport();
    };
  }

  function status(element, text, state = "") {
    element.textContent = text;
    element.dataset.state = state;
    element.hidden = !text;
  }

  function geometrySignature(geometry) {
    return geometry && geometryKeys.map(key => geometry[key]).join("/");
  }

  function show(studies = {}) {
    const previous = geometrySignature(geometries[settings.source]);
    for (const kind of ["latch", "clamp"]) {
      const geometry = studies[kind]?.geometry;
      geometries[kind] = geometry && geometryKeys.every(key => Number.isFinite(geometry[key]))
        ? Object.fromEntries(geometryKeys.map(key => [key, geometry[key]])) : null;
    }
    if (!geometries[settings.source]) settings = {...defaultSettings(), axis: settings.axis};
    if (result && previous !== geometrySignature(geometries[settings.source])) invalidate();
    ui.geometry.replaceChildren(...Object.entries(presets).filter(([kind]) => geometries[kind])
      .map(([kind, preset]) => new Option(preset.label, kind)));
    syncForm();
    if (!result && !solveRequest) status(ui.modelStatus, "");
    if (csvSource && !imported && !importRequest) readImport(csvSource.name, () => csvSource.csv, 0, csvSource.tolerance);
    renderModel();
    renderImport();
  }

  function syncForm() {
    ui.geometry.value = settings.source;
    ui.axis.value = settings.axis;
    for (const [key, input] of Object.entries(ui.fields)) input.value = settings[key] ?? "";
    const {span_mm, rise_mm, blade_t_mm, spring_n_mm} = geometries[settings.source];
    const spring = spring_n_mm ? " · parallel spring " + format(spring_n_mm, "N/mm") : "";
    ui.dimensions.textContent = "Span " + format(span_mm, "mm") + " · rise " + format(rise_mm, "mm")
      + " · blade " + format(blade_t_mm, "mm") + spring;
  }

  function invalidate() {
    solveRequest?.abort();
    solveRequest = null;
    result = null;
    touched = true;
    ui.run.disabled = false;
    status(ui.modelStatus, "");
    renderModel();
  }

  function stop() {
    if (solveRequest) {
      solveRequest.abort();
      solveRequest = null;
      ui.run.disabled = false;
      status(ui.modelStatus, "");
    }
    if (importRequest) {
      importRequest.abort();
      importRequest = null;
      status(ui.importStatus, "");
    }
  }

  async function post(url, payload, signal) {
    const response = await fetch(url, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
      signal,
    });
    const data = await response.json();
    if (!response.ok) {
      const message = data.detail ?? data.error;
      throw new Error(typeof message === "string" ? message : "The cycle request failed.");
    }
    return data;
  }

  async function simulate() {
    invalidate();
    const controller = new AbortController();
    solveRequest = controller;
    ui.run.disabled = true;
    status(ui.modelStatus, "Tracing loading and unloading…", "busy");
    try {
      const payload = Object.fromEntries(Object.keys(fields).map(key => [key, settings[key]]));
      payload.geometry = geometries[settings.source];
      const data = await post("/api/builder/force-cycle", payload, controller.signal);
      if (solveRequest !== controller) return;
      result = data;
      status(ui.modelStatus, "");
      renderModel();
    } catch (error) {
      if (solveRequest === controller) status(ui.modelStatus, cleanMessage(error), "error");
    } finally {
      if (solveRequest === controller) {
        solveRequest = null;
        ui.run.disabled = false;
      }
    }
  }

  async function readImport(name, read, size = 0, tolerance = 0) {
    importRequest?.abort();
    const controller = new AbortController();
    importRequest = controller;
    status(ui.importStatus, "Checking the CSV cycle…", "busy");
    try {
      if (size > maxCsvBytes) throw new Error("Choose a CSV of 256 KiB or smaller.");
      const csv = await read();
      if (importRequest !== controller) return;
      const data = await post("/api/builder/cycle-import", {csv, response_tolerance: tolerance}, controller.signal);
      if (importRequest !== controller) return;
      csvSource = {name, csv, tolerance};
      imported = data;
      touched = true;
      status(ui.importStatus, "");
      renderImport();
    } catch (error) {
      if (importRequest === controller) {
        const previous = imported ? " The previous cycle is still shown." : "";
        status(ui.importStatus, cleanMessage(error) + previous, "error");
      }
    } finally {
      if (importRequest === controller) importRequest = null;
    }
  }

  function format(value, unit = "") {
    if (!Number.isFinite(value)) return "—";
    const text = Number(value.toPrecision(4)).toString().replace("-", "−");
    return unit ? text + " " + unit : text;
  }

  function metrics(rows) {
    const list = node("dl", "", "fc-metrics");
    for (const [label, value, unit, missing] of rows) {
      const group = node("div");
      group.append(node("dt", label), node("dd", Number.isFinite(value) ? format(value, unit) : missing));
      list.append(group);
    }
    return list;
  }

  function notes(messages) {
    const list = node("ul", "", "fd-notes");
    for (const message of new Set(messages.filter(Boolean))) list.append(node("li", message));
    return list;
  }

  function exportDriveCycle() {
    const rows = ["direction,displacement_mm,force_n,event"];
    for (const [direction, event] of [["loading", "switch"], ["unloading", "release"]]) {
      let marked = false;
      for (const [command, force] of result[direction]) {
        const mark = !marked && command === result.metrics[event + "_mm"];
        rows.push([direction, command, force, mark ? event : ""].join(","));
        marked ||= mark;
      }
    }
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([rows.join("\n") + "\n"], {type: "text/csv"}));
    link.download = "simulated-drive-cycle.csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  function renderModel() {
    ui.axis.closest("label").hidden = !result?.resolved;
    if (!result) {
      ui.modelResult.replaceChildren(node("p", "Run a cycle to trace the response under the specified drive and load.", "fd-quiet"));
      return;
    }
    const {resolved, reason, loading, unloading, metrics: values} = result;
    const switching = Number.isFinite(values.switch_mm) || Number.isFinite(values.release_mm);
    const heading = resolved ? (switching ? "Predicted switching with assumed capture" : "No switch in this cycle") : "Cycle unresolved";
    const state = node("p", heading, "fc-outcome");
    state.dataset.state = resolved && !result.internal_gap ? "resolved" : "unresolved";
    ui.modelResult.replaceChildren(state);
    if (result.internal_gap) state.textContent = "Predicted jumps cross an internal instability. Capture is assumed.";
    const yIndex = settings.axis === "force" ? 1 : 2;
    const trace = plot([loading, unloading], {
      yIndex, xLabel: "Drive command (mm)", yLabel: yIndex === 1 ? "Drive force (N)" : "Apex travel (mm)",
      markers: resolved ? cycleEvents(values) : [], title: "Simulated loading and unloading",
    });
    if (trace) ui.modelResult.append(trace);
    const missing = resolved ? "None observed" : "Unresolved";
    ui.modelResult.append(metrics([
      ["Switch command", resolved ? values.switch_mm : null, "mm", missing],
      ["Release command", resolved ? values.release_mm : null, "mm", missing],
      ["Work at drive", resolved ? values.work_mj : null, "mJ", "Unavailable"],
    ]));
    if (resolved) {
      const actions = node("div", "", "fd-actions");
      const download = node("button", "Download simulated drive CSV");
      download.id = "fc-download";
      download.type = "button";
      download.onclick = exportDriveCycle;
      actions.append(download);
      ui.modelResult.append(actions);
    }
    ui.modelResult.append(notes([reason, ...result.notes]));
  }

  function renderImport() {
    ui.clear.hidden = !csvSource;
    if (!imported) {
      ui.importResult.replaceChildren(node("p", "Choose a CSV or load a synthetic example to check the import format.", "fd-quiet"));
      return;
    }
    const synthetic = Object.values(demos).find(demo => demo.csv === csvSource.csv);
    const mechanical = imported.kind === "mechanical";
    const {metrics: values, loading, unloading} = imported;
    const heading = node("p", synthetic?.name || csvSource.name, "fc-outcome");
    ui.importResult.replaceChildren(heading);
    const markers = mechanical ? cycleEvents(values) : [["Peak gap", values.gap_at_v, "gap"]];
    const trace = plot([loading, unloading], {
      yIndex: 1, xLabel: mechanical ? "Displacement (mm)" : "Voltage (V)",
      yLabel: mechanical ? "Force (N)" : "Displacement (µm)", markers,
      title: mechanical ? "Mechanical loading and unloading" : "Piezo loading and unloading",
    });
    if (trace) ui.importResult.append(trace);
    ui.importResult.append(mechanical ? metrics([
      ["Switch event", values.switch_mm, "mm", "Unlabeled"],
      ["Release event", values.release_mm, "mm", "Unlabeled"],
      ["Closed-loop work", values.work_mj, "mJ", "Unavailable"],
    ]) : metrics([
      ["Maximum gap", values.gap_um, "µm", "Unavailable"],
      ["Voltage at maximum", values.gap_at_v, "V", "Unavailable"],
    ]));
    const caveat = mechanical
      ? "Compare the curves only when recorded displacement and force refer to the drive. The loop gives system work and combines actuator and mechanism contributions."
      : "The gap compares displacement at equal voltage. The recorded gap includes actuator and mechanism contributions.";
    ui.importResult.append(notes([...imported.notes, caveat]));
  }

  function cycleEvents(values) {
    return [["Switch", values.switch_mm, "switch"], ["Release", values.release_mm, "release"]];
  }

  function plot(traces, {xLabel, yLabel, yIndex, markers, title}) {
    const points = traces.flat();
    if (!points.length) return null;
    const bounds = index => {
      const values = points.map(row => row[index]);
      const minimum = values.reduce((low, value) => Math.min(low, value), Infinity);
      const maximum = values.reduce((high, value) => Math.max(high, value), -Infinity);
      const padding = maximum === minimum ? Math.max(Math.abs(minimum) * 0.05, 0.1) : 0;
      return [minimum - padding, maximum + padding];
    };
    const [minX, maxX] = bounds(0);
    const [minY, maxY] = bounds(yIndex);
    const frame = {left: 65, right: 434, top: 18, bottom: 177};
    const x = value => frame.left + (value - minX) / (maxX - minX) * (frame.right - frame.left);
    const y = value => frame.bottom - (value - minY) / (maxY - minY) * (frame.bottom - frame.top);
    const figure = node("figure", "", "fd-figure fc-figure");
    const graph = svg(figure, "svg", {viewBox: "0 0 450 224", role: "img", "aria-label": title + " · " + yLabel + " against " + xLabel});
    for (let tick = 0; tick <= 4; tick++) {
      const horizontal = minX + (maxX - minX) * tick / 4;
      const vertical = minY + (maxY - minY) * tick / 4;
      svg(graph, "line", {x1: x(horizontal), x2: x(horizontal), y1: frame.top, y2: frame.bottom, class: "fd-grid"});
      svg(graph, "line", {x1: frame.left, x2: frame.right, y1: y(vertical), y2: y(vertical), class: "fd-grid"});
      svg(graph, "text", {x: x(horizontal), y: frame.bottom + 16, "text-anchor": "middle"}, format(horizontal));
      svg(graph, "text", {x: frame.left - 7, y: y(vertical), "text-anchor": "end", "dominant-baseline": "central"}, format(vertical));
    }
    svg(graph, "text", {x: (frame.left + frame.right) / 2, y: 212, "text-anchor": "middle"}, xLabel);
    svg(graph, "text", {transform: "translate(14 98) rotate(-90)", "text-anchor": "middle"}, yLabel);
    const legend = node("ul", "", "fd-legend");
    const key = (label, style) => {
      const item = node("li", "");
      item.append(node("span", "", "fd-key " + style), document.createTextNode(label));
      legend.append(item);
    };
    for (const [label, value, style] of markers) {
      if (!Number.isFinite(value) || value < minX || value > maxX) continue;
      svg(graph, "line", {x1: x(value), x2: x(value), y1: frame.top, y2: frame.bottom, class: "fc-marker fc-" + style});
    }
    for (const [index, label] of ["Loading", "Unloading"].entries()) {
      if (!traces[index].length) continue;
      const style = index === 0 ? "fc-loading" : "fc-unloading";
      svg(graph, "polyline", {class: style, points: traces[index].map(row => x(row[0]) + "," + y(row[yIndex])).join(" ")});
      key(label, style);
    }
    for (const [label, value, style] of markers) {
      if (Number.isFinite(value) && value >= minX && value <= maxX) key(label, "fc-marker fc-" + style);
    }
    figure.append(legend);
    return figure;
  }

  function capture() {
    return touched ? structuredClone({settings, csv: csvSource}) : null;
  }

  function restore(saved) {
    stop();
    result = null;
    imported = null;
    settings = defaultSettings();
    const source = saved?.settings?.source;
    if (Object.hasOwn(presets, source)) settings.source = source;
    if (saved?.settings?.axis === "apex") settings.axis = "apex";
    for (const [key, [, min, max]] of Object.entries(fields)) {
      const value = saved?.settings?.[key];
      if (value === null || (Number.isFinite(value) && value >= min && value <= max)) settings[key] = value;
    }
    const csv = saved?.csv;
    csvSource = typeof csv?.name === "string" && typeof csv.csv === "string" && new TextEncoder().encode(csv.csv).length <= maxCsvBytes
      ? {name: csv.name, csv: csv.csv, tolerance: csv.tolerance ?? 0} : null;
    touched = Boolean(saved);
    if (ui) {
      ui.tolerance.value = 0;
      status(ui.modelStatus, "");
      status(ui.importStatus, "");
    }
  }

  return {mount, show, stop, capture, restore};
})();
