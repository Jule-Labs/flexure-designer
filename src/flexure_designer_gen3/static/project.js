"use strict";

// Each editor renders its own dialog. The enclosing workspace owns all designs.
(() => {
  const {project} = window.flexureWorkspace;
  const make = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const button = (text, action) => {
    const node = make("button", text);
    node.type = "button";
    node.addEventListener("click", () => {
      try { action(); } catch (error) { notify(error.message); }
    });
    return node;
  };
  const dialog = make("dialog", null, "project-dialog");
  dialog.id = "project-dialog";
  dialog.setAttribute("aria-labelledby", "project-heading");
  dialog.innerHTML = `
    <div class="project-row">
      <h2 id="project-heading">Project</h2>
      <select aria-label="Switch project" id="project-switch"></select>
      <button id="project-close" aria-label="Close project panel">×</button>
    </div>
    <div class="project-row">
      <input id="project-name" aria-label="Project name" maxlength="160" placeholder="Untitled project">
      <button id="project-save" class="primary">Save project</button>
      <button id="project-load">Open project</button>
      <input type="file" id="project-file" accept=".json,application/json" hidden>
      <button id="project-new">New project</button>
    </div>
    <p>Save all designs together in millimetres. Opening a file keeps this project in the tab.
      Save before refreshing or closing the tab.</p>
    <p id="project-message" role="status"></p>
    <div id="project-designs"></div>
    <section id="project-review" hidden>
      <h3>Freeform comparison</h3>
      <div id="project-brief">
        <p id="project-lineage"></p>
        <p id="project-targets"></p>
        <details id="project-revise"><summary>Attach or revise a brief</summary>
          <p>Choose two distinct anchors. Remaining anchors become fixed mounts in the new revision. The current design stays open.</p>
          <form id="project-spec">
            <div class="project-row">
              <label>Input<select name="drive" required></select></label>
              <label>Axis<select name="input_axis"><option>x</option><option>y</option></select></label>
              <label>Output<select name="out" required></select></label>
              <label>Axis<select name="output_axis"><option>x</option><option>y</option></select></label>
              <label>Direction<select name="direction"><option value="unchecked">Unspecified</option>
                <option value="same">Same</option><option value="opposite">Opposite</option></select></label>
            </div>
            <div class="project-row">
              <label>Stroke (mm)<input type="number" step="any" min="0.001" max="100" name="stroke" required></label>
              <label>Input / output<input type="number" step="any" min="0.001" max="10000" name="ratio" required></label>
              <label>Tolerance (%)<input type="number" step="any" min="0.001" max="99.999" name="tolerance" required></label>
              <label>Max force (N)<input type="number" step="any" min="1e-12" name="max_force"></label>
              <label>Max stress (MPa)<input type="number" step="any" min="1e-12" name="max_stress"></label>
              <label>Max drift (%)<input type="number" step="any" min="1e-12" name="max_drift"></label>
            </div>
            <details><summary>Stiffness and rotation limits</summary>
              <div class="project-row">
                <label>Min cross / travel<input type="number" step="any" min="1e-12" name="min_cross"></label>
                <label>Min Z / travel<input type="number" step="any" min="1e-12" name="min_z"></label>
                <label>Min cross (N/mm)<input type="number" step="any" min="1e-12" name="min_cross_n_mm"></label>
                <label>Min Z (N/mm)<input type="number" step="any" min="1e-12" name="min_z_n_mm"></label>
                <label>Max travel stiffness (N/mm)<input type="number" step="any" min="1e-12" name="max_travel_n_mm"></label>
                <label>Max tilt (°)<input type="number" step="any" min="1e-12" name="max_rotation_deg"></label>
              </div>
            </details>
            <button type="submit" class="primary">Create revision</button>
          </form>
        </details>
      </div>
      <div class="ft-map" id="project-map"></div>
      <div class="project-row" id="project-edit">
        <label>Flexure<select id="project-gauge"></select></label>
        <label>Thickness (mm)<input type="number" step="any" min="0" id="project-width"></label>
        <button id="project-apply-width">Apply thickness</button>
        <button id="project-lock">Lock</button>
      </div>
      <p id="project-linked"></p>
      <details id="project-guides">
        <summary>Compare guide families</summary>
        <p>Keep all four points and sheet stock fixed. Search blade widths up to 2 mm. Locks keep the selected widths.</p>
        <fieldset>
          <legend>Branch with additional locks</legend>
          <p>Choose widths to keep in a new copy. Existing locks carry over. The parent stays unchanged.</p>
          <div class="project-row" id="project-branch-blades"></div>
          <button type="button" id="project-create-branch" disabled>Create branch</button>
        </fieldset>
        <form id="project-search" class="project-row">
          <label>Minimize<select name="objective">
            <option value="force">Drive force</option><option value="stress">Peak stress</option>
            <option value="drift">Drift</option><option value="travel">Travel error</option>
          </select></label>
          <label>Seed<input name="seed" type="number" min="0" max="2147483647" value="17" required></label>
          <label>Trials per family<input name="budget" type="number" min="2" max="24" value="8" required></label>
          <label><input type="checkbox" name="paired"> Match blade pairs</label>
          <button type="submit" class="primary">Compare guides</button>
        </form>
        <div id="project-options" aria-live="polite"></div>
      </details>
      <div class="project-row">
        <label>Input stroke (mm)<input type="number" step="any" min="0.001" max="2" id="project-stroke"></label>
        <button id="project-check" class="primary">Recheck against source</button>
        <button id="project-source">Open source copy</button>
      </div>
      <p id="project-scope"></p>
      <p id="project-error" role="alert"></p>
      <div id="project-report" aria-live="polite"></div>
    </section>`;
  const el = key => dialog.querySelector("#project-" + key);
  const notify = message => { el("message").textContent = message; };
  const go = id => { dialog.close(); project.show(id); };
  dialog.addEventListener("keydown", event => event.stopPropagation());
  el("close").onclick = () => dialog.close();
  el("name").oninput = () => project.rename(el("name").value);
  el("name").onchange = () => {
    const option = el("switch").selectedOptions[0];
    if (option) option.textContent = project.inspect().name + " · " + project.inspect().group;
  };
  el("switch").onchange = event => go(Number(event.target.value));
  el("new").onclick = () => go(project.start());
  el("save").onclick = () => {
    try {
      const file = project.save();
      const link = make("a");
      link.download = file.name.replace(/[^\p{L}\p{N}._ -]/gu, "-").slice(0, 100) + ".flexure.json";
      link.href = URL.createObjectURL(new Blob([JSON.stringify(file)], {type: "application/json"}));
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
      notify("Downloaded " + link.download + " · " + file.designs.length +
        (file.designs.length === 1 ? " design." : " designs."));
    } catch (error) { notify(error.message); }
  };
  el("load").onclick = () => el("file").click();
  el("file").onchange = async event => {
    const [file] = event.target.files;
    event.target.value = "";
    if (!file) return;
    try {
      go(project.importProject(JSON.parse(await file.text())));
    } catch (error) { notify(error.message); }
  };

  function designRow(item, state) {
    const selected = item.id === state.active;
    const card = make("div", null, "project-design" + (selected ? " selected" : ""));
    const row = make("div", null, "project-row");
    const parent = state.designs.find(d => d.id === item.parentId);
    row.append(make("strong", item.editor), make("span", item.label));
    if (selected) {
      row.append(button("Rename", () => {
        const name = prompt("Name this design", item.label);
        if (name?.trim()) { project.renameView(item.id, name); render(); }
      }));
      if (item.ready) row.append(button("Duplicate", () => go(project.duplicate(false))));
    } else row.append(button("Open", () => go(item.id)));
    card.append(row);
    if (parent) card.append(make("small", "From " + parent.editor + " · " + parent.label));
    card.append(make("p", [item.name, item.status].filter(Boolean).join(" · ")));
    if (selected && item.problem) card.append(make("strong",
      "Restore failed. The saved data is retained. Changes in this editor cannot be saved to this copy."));
    if (selected && item.metrics?.length) {
      const metrics = make("dl");
      for (const {label, value} of item.metrics) metrics.append(make("dt", label), make("dd", value));
      card.append(metrics);
    }
    return card;
  }

  const rows = [
    ["cross", "Cross / travel stiffness"], ["z", "Z / travel stiffness"],
    ["k_cross", "Cross stiffness (N/mm)"], ["k_z", "Z stiffness (N/mm)"], ["k_travel", "Travel stiffness (N/mm)"],
    ["travel_mm", "Travel (mm)"], ["ratio", "Ratio (×)"], ["force", "Drive force (N)"],
    ["stress", "Stress (MPa)"], ["drift", "Drift (%)"], ["rotation", "Rotational stiffness (N·m/rad)"],
    ["tilt", "Face tilt (µrad)"], ["spread", "Loaded spread (µm/N)"], ["bow", "Face bow (µm)"],
    ["input_side_um", "Input side motion (µm)"], ["seat_skew", "Seat gap variation (µm)"],
    ["stack_side", "Seat side motion (µm)"], ["compression_n", "Min. compression (N)"],
    ["gap_mm", "Sampled gap (mm)"], ["loaded_forward_mm", "Loaded extension (mm)"],
    ["loaded_reverse_mm", "Loaded contraction (mm)"], ["output_sign", "Output sign"],
  ];
  const format = n => Number.isFinite(n) ? String(+n.toPrecision(5)) : "—";
  function verdict(sample) {
    if (!sample) return "—";
    const flags = Array.isArray(sample.failed) ? [...sample.failed] : [];
    if (sample.direction) return ["Beam estimate", "direction " + sample.direction,
      flags.length ? "missed " + flags.join(", ") : "checked limits met"].join(" · ");
    if (!sample.drawing) return ["Beam estimate", ...flags].join(" · ");
    if (!sample.converged) flags.push("mesh unresolved");
    if (!sample.drawing.eligible) flags.push("drawing blocked");
    if (sample.drawing.warnings?.length) flags.push("drawing warnings");
    return flags.join(" · ") || "Checked limits met";
  }

  // Hiding or removing the drawing overlay leaves the original link intact.
  const referenceOf = data => data.reference ?? data.source?.reference;
  function inputs(data) {
    const reference = referenceOf(data);
    const source = reference?.tuning;
    const {composition} = data;
    if (source) {
      const {stroke, ratio, min_web} = source.spec;
      return {composition, source, contour_mm: reference.contour_mm,
        stacks_mm: source.stock ? reference.stacks : undefined, stroke, ratio, min_web};
    }
    if (data.beamBrief) return {composition, baseline: data.source?.composition,
      stroke: data.beamBrief.stroke, brief: data.beamBrief, process: data.settings.analysis.realizedProcess};
    return {composition, baseline: data.source?.composition,
      stroke: el("stroke").valueAsNumber, ratio: 1, min_web: 0.05};
  }

  function report(view, data) {
    const box = el("report");
    box.replaceChildren();
    const saved = view.comparison?.report || view.history;
    if (!saved) return;
    const fresh = view.comparison?.stamp === JSON.stringify(inputs(data));
    const {before, after, notes, model, stroke} = saved;
    const summary = (fresh ? "Current" : "Historical · recheck required") +
      " · " + model + " · " + format(stroke) + " mm stroke";
    if (!fresh) {
      box.append(make("strong", summary));
      if (saved.checkedAt && Number.isFinite(Date.parse(saved.checkedAt))) {
        box.append(make("p", "Last checked " + new Date(saved.checkedAt).toLocaleString()));
      }
      return;
    }
    box.append(make("strong", summary));
    const table = make("table");
    function row(tag, ...cells) {
      const tr = table.insertRow();
      for (const text of cells) tr.append(make(tag, text));
    }
    row("th", "Measure", "Source", "Current", "Change");
    for (const [key, title] of rows) {
      const a = before?.[key], b = after[key];
      if (a == null && b == null) continue;
      row("td", title, format(a), format(b), a == null || b == null ? "—" : format(b - a));
    }
    box.append(table, make("p", "Source · " + verdict(before)), make("strong", "Current · " + verdict(after)));
    for (const note of notes || []) box.append(make("p", note));
  }

  const fields = el("spec").elements;
  const limitFields = ["max_force", "max_stress", "max_drift", "min_cross", "min_z",
    "min_cross_n_mm", "min_z_n_mm", "max_travel_n_mm", "max_rotation_deg"];
  function showBrief(data) {
    const {anchors, modules} = data.composition;
    const brief = data.beamBrief;
    const named = Object.fromEntries((data.composition.user_materials || [])
      .map(m => [m.id, m.name + (m.plies ? " (experimental)" : " (user-supplied)")]));
    const parts = [...new Set(modules.map(m => m.parameters?.material).filter(Boolean))].map(m => named[m] ?? m);
    const locks = data.settings.tuning.locked || [];
    el("lineage").textContent = [data.linkState, ...parts, data.settings.analysis.realizedProcess,
      locks.length ? "Locked: " + locks.join(", ") : ""].filter(Boolean).join(" · ");
    el("targets").textContent = brief ? [
      brief.input_id + " (" + brief.input_axis + ") → " + brief.output_id + " (" + brief.output_axis + ")",
      "Mounts " + brief.mounts.join(", "), brief.direction + " direction",
      format(brief.ratio) + ":1 ± " + brief.tolerance + "%",
      ...[["max_force"," N"], ["max_stress"," MPa"], ["max_drift","% drift"],
        ["max_rotation_deg","° tilt"], ["max_travel_n_mm"," N/mm travel"]]
        .filter(([key]) => brief[key] != null).map(([key, unit]) => "≤ " + brief[key] + unit),
      ...[["min_cross","× cross"],["min_z","× Z"],["min_cross_n_mm"," N/mm cross"],["min_z_n_mm"," N/mm Z"]]
        .filter(([key]) => brief[key] != null).map(([key, unit]) => "≥ " + brief[key] + unit),
    ].join(" · ") : "No direction or ratio requirement attached.";
    for (const [field, role] of [["drive","input"], ["out","output"]]) {
      const port = anchors.find(a => a.role === role);
      fields[field].replaceChildren(...anchors.map(a => new Option(a.id + " · " + a.role, a.id)));
      fields[field].value = port?.id ?? "";
      const axis = role + "_axis";
      fields[axis].value = port?.[role === "input" ? "force_axis" : "motion_axis"] ?? "y";
    }
    const drive = anchors.find(a => a.role === "input");
    fields.direction.value = brief?.direction ?? "unchecked";
    fields.stroke.value = brief?.stroke ?? (drive?.max_stroke_mm || data.settings.tuning.stroke);
    fields.ratio.value = brief?.ratio ?? data.settings.tuning.ratio;
    fields.tolerance.value = brief?.tolerance ?? 5;
    for (const key of limitFields) fields[key].value = brief?.[key] ?? "";
  }

  el("spec").onsubmit = event => {
    event.preventDefault();
    const data = project.current().adapter.capture();
    const {composition, settings} = data;
    const {anchors} = composition;
    const input = fields.drive.value, output = fields.out.value;
    if (input === output || anchors.length < 3) {
      el("error").textContent = "Choose separate input and output anchors and at least one mount.";
      return;
    }
    const brief = {...data.beamBrief, version: 1, input_id: input, output_id: output,
      input_axis: fields.input_axis.value, output_axis: fields.output_axis.value,
      direction: fields.direction.value, mounts: []};
    for (const key of ["stroke", "ratio", "tolerance", ...limitFields]) {
      brief[key] = fields[key].value ? fields[key].valueAsNumber : null;
    }
    for (const a of anchors) {
      if (a.role === "input" && a.id !== input) Object.assign(a, {force_n: 0, max_stroke_mm: 0});
      if (a.role === "output" && a.id !== output) a.parasitic_budget_mm = 0;
      if (a.id === input && a.role !== "input") a.force_n = 1;
      if (a.id === input) Object.assign(a, {role: "input", force_axis: brief.input_axis, max_stroke_mm: brief.stroke});
      else if (a.id === output) Object.assign(a, {role: "output", motion_axis: brief.output_axis});
      else {
        a.role = "mount";
        a.pin_dofs = ["x","y","rz"];
        brief.mounts.push(a.id);
      }
    }
    Object.assign(settings.tuning, {stroke: brief.stroke, ratio: brief.ratio});
    const source = {kind: "freeform", composition, settings, beamBrief: brief};
    const point = data.source?.pointSource;
    if (point?.brief?.points && !data.linkState?.startsWith("Independent") &&
        brief.ratio === 1 && brief.stroke === point.brief.stroke &&
        JSON.stringify(anchors) === JSON.stringify(data.source.composition.anchors)) {
      source.pointSource = {name: point.name, selection: point.selection, brief: point.brief};
      source.guideFamily = data.source.guideFamily || "compound";
    }
    dialog.close();
    project.revise("Revised brief · " + input + " → " + output, {composition, settings, source});
  };

  const searchForm = el("search");
  const results = el("options");
  let searchToken = 0;
  function clearSearch() {
    searchToken++;
    results.replaceChildren();
    searchForm.querySelector("button").disabled = false;
  }
  searchForm.oninput = clearSearch;
  searchForm.onsubmit = async event => {
    event.preventDefault();
    const view = project.current();
    const data = view.adapter.capture();
    const point = data.source.pointSource;
    const tuning = data.settings.tuning;
    const fields = searchForm.elements;
    const request = {selection: {spec: point.brief, ...point.selection},
      family: data.source.guideFamily || "compound", composition: data.composition,
      brief: data.beamBrief, locked: tuning.locked, min_web: tuning.min_web,
      process: data.settings.analysis.realizedProcess, objective: fields.objective.value,
      paired: fields.paired.checked, seed: fields.seed.valueAsNumber, budget: fields.budget.valueAsNumber};
    const token = ++searchToken;
    const run = searchForm.querySelector("button");
    run.disabled = true;
    results.textContent = "Checking guide widths and clearances…";
    try {
      const response = await fetch("/api/builder/guide-search", {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(request),
      });
      const report = await response.json();
      if (token !== searchToken || view !== project.current()) return;
      if (!response.ok) throw new Error(report.detail || "Guide comparison unresolved.");
      const info = report.settings;
      results.replaceChildren(make("strong", report.matched ?
        report.matched + (report.matched === 1 ? " family met" : " families met") + " the screened limits" :
        "No match in this search. Other dimensions may still work."));
      results.append(make("p", "Linear beam estimates · " + info.depth + " mm sheet · " +
        info.min_web + " mm minimum blade · seed " + info.seed + ". Plate verification required."));
      const table = make("table");
      function row(tag, title, values) {
        const tr = table.insertRow();
        tr.append(make(tag, title), ...values.map(value => make(tag, value)));
      }
      const choices = report.results;
      row("th", "Measure", ["Current", ...choices.map(r => r.name)]);
      const metrics = [report.baseline, ...choices.map(r => r.metrics)];
      for (const [key,label] of [["travel_mm","Travel (mm)"],["error","Error (µm)"],
        ["force","Force (N)"],["stress","Stress (MPa)"],["drift","Drift (%)"],
        ["minimum","Min blade (mm)"],["cross","Cross / travel"],["z","Z / travel"]]) {
        if (metrics.some(m => m[key] != null))
          row("td",label,metrics.map(m => format(key === "error" ? 1000*m[key] : m[key])));
      }
      row("td","Limits missed",metrics.map(m => m.failed.join(", ") || "None"));
      results.append(table);
      for (const choice of choices) {
        const widths = Object.entries(choice.widths).map(([id,v]) => id+" "+v).join(" · ");
        const line = make("div", null, "project-row");
        const ns = "http://www.w3.org/2000/svg";
        const preview = document.createElementNS(ns, "svg");
        preview.setAttribute("viewBox", [0, -point.brief.height, point.brief.width, point.brief.height].join(" "));
        preview.setAttribute("aria-label",choice.name);
        preview.setAttribute("role","img");
        for (const d of choice.paths) {
          const path = document.createElementNS(ns,"path");
          path.setAttribute("d",d);
          path.setAttribute("transform","scale(1 -1)");
          preview.append(path);
        }
        line.append(preview);
        const accept = button("Open copy", () => {
          if (token !== searchToken || view !== project.current()) return;
          const {composition, family, name} = choice;
          const settings = data.settings;
          settings.tuning = {...tuning, min_web: info.min_web, objective: info.objective};
          const source = {kind: "studio", composition, settings, beamBrief: data.beamBrief,
            pointSource: {name, brief: point.brief, selection: point.selection},
            guideFamily: family, search: info};
          dialog.close();
          project.revise(name, {composition, settings, source});
        });
        accept.setAttribute("aria-label", "Open copy of " + choice.name);
        line.append(make("span",choice.name + " · " + choice.evaluated + " checked · " +
          choice.unresolved + " unresolved · widths (mm) " + widths),accept);
        results.append(line);
      }
      for (const exclusion of report.excluded)
        results.append(make("p",exclusion.name + " excluded. " + exclusion.reason));
      results.scrollIntoView({block:"nearest"});
    } catch (error) {
      if (token === searchToken) results.textContent = error.message;
    } finally {
      if (token === searchToken) run.disabled = false;
    }
  };

  function showBranch(view, data) {
    const blades = el("branch-blades");
    const create = el("create-branch");
    const inherited = new Set(data.settings.tuning.locked);
    blades.replaceChildren();
    create.disabled = true;
    for (const part of data.composition.modules) {
      if (part.module_id !== "fixed_guided_blade") continue;
      const input = make("input");
      input.type = "checkbox";
      input.value = part.instance_id;
      input.checked = input.disabled = inherited.has(input.value);
      const label = make("label", input.value + " · " + part.parameters.thickness_mm + " mm");
      label.prepend(input);
      blades.append(label);
    }
    const selected = () => Array.from(blades.querySelectorAll("input:checked:enabled"), i => i.value);
    blades.onchange = () => { create.disabled = !selected().length; };
    create.onclick = () => {
      const extra = selected();
      if (!extra.length || view !== project.current()) return;
      const copy = view.adapter.capture();
      copy.settings.tuning.locked = [...new Set([...(copy.settings.tuning.locked || []), ...extra])];
      dialog.close();
      project.revise("Branch · locked " + extra.join(", "), copy);
    };
  }

  function review(view) {
    const data = view.adapter.capture();
    const reference = referenceOf(data);
    const source = reference?.tuning;
    el("brief").hidden = !!source || !data.composition.modules.length;
    if (!el("brief").hidden) showBrief(data);
    clearSearch();
    el("guides").hidden = !data.source?.pointSource?.brief?.points ||
      data.beamBrief?.ratio !== 1 || data.linkState?.startsWith("Independent");
    if (!el("guides").hidden) showBranch(view, data);
    if (data.source?.search && !el("guides").open) {
      const fields = searchForm.elements;
      const saved = data.source.search;
      fields.objective.value = saved.objective;
      fields.seed.value = saved.seed;
      fields.budget.value = saved.budget;
      fields.paired.checked = saved.paired;
    }
    const gauges = el("gauge");
    const previous = gauges.value;
    const modules = data.composition.modules.filter(m =>
      ["fixed_guided_blade", "notch_hinge"].includes(m.module_id));
    gauges.replaceChildren(...modules.map(m => new Option(m.label ? m.label + " · " + m.instance_id : m.instance_id, m.instance_id)));
    el("edit").hidden = !modules.length;
    if (modules.some(m => m.instance_id === previous)) gauges.value = previous;
    const map = el("map");
    function highlight() {
      const ids = reference?.coupled?.find(group => group.includes(gauges.value)) ?? [gauges.value];
      for (const path of map.querySelectorAll("[data-web]")) {
        path.classList.toggle("project-highlight", ids.includes(path.dataset.web));
      }
    }
    gauges.onchange = () => {
      highlight();
      const part = modules.find(m => m.instance_id === gauges.value);
      const group = reference?.coupled?.find(ids => ids.includes(gauges.value));
      el("width").value = part?.parameters.thickness_mm ?? part?.parameters.notch_thickness_mm ??
        (part?.module_id === "notch_hinge" ? 0.4 : 0.5);
      const locked = data.settings.tuning.locked?.includes(gauges.value);
      el("lock").hidden = !!source;
      el("lock").textContent = locked ? "Unlock" : "Lock";
      el("lock").onclick = () => {
        view.adapter.toggleLock(gauges.value);
        review(view);
      };
      el("linked").textContent = group?.length > 1 ? "Edited together · " + group.join(", ") :
        part ? "Undo this edit in Freeform." : "";
    };
    gauges.onchange();
    map.hidden = !modules.length;
    if (modules.length) {
      view.adapter.drawMap(map, id => {
        gauges.value = id;
        gauges.onchange();
      }).then(highlight).catch(() => map.replaceChildren());
    }
    el("source").hidden = !view.adapter.forkSource();
    el("stroke").disabled = !!source || !!data.beamBrief;
    el("stroke").value = source?.spec.stroke ?? data.beamBrief?.stroke ?? view.checkStroke ?? view.history?.stroke ??
      data.source?.pointSource?.brief?.stroke ?? data.source?.interfaceBrief?.stroke ?? data.settings.tuning.stroke;
    el("stroke").oninput = () => { view.checkStroke = el("stroke").valueAsNumber; report(view, data); };
    el("scope").textContent = source ?
      "Rebuilds both plates from the original brief. Only linked thickness changes can use the stage checks. Larger edits need a new stage model." :
      "One input and one output. Linear beam estimates only. Plate, load-case and clearance checks do not transfer.";
    el("check").disabled = !!view.checking;
    el("check").textContent = view.checking ? "Checking both designs…" :
      source || data.source ? "Recheck against source" : "Check Freeform";
    el("error").textContent = view.checkError || "";
    report(view, data);
  }

  el("apply-width").onclick = () => {
    const view = project.current();
    try {
      const changed = view.adapter.setThickness(el("gauge").value, el("width").valueAsNumber);
      view.checkError = changed ? "Thickness changed. Recheck this geometry." : "Thickness unchanged.";
      render();
    } catch (error) { el("error").textContent = error.message; }
  };
  el("source").onclick = () => go(project.duplicate(true));
  el("check").onclick = async () => {
    const view = project.current();
    if (!el("stroke").disabled && (!el("stroke").value || !el("stroke").reportValidity())) return;
    const request = inputs(view.adapter.capture());
    const stamp = JSON.stringify(request);
    view.checking = true;
    view.checkError = "";
    view.history = view.comparison?.report || view.history;
    view.comparison = null;
    review(view);
    try {
      const response = await fetch("/api/builder/project-check", {
        method: "POST", headers: {"Content-Type": "application/json"}, body: stamp,
      });
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail :
        "Check the geometry, stroke and original stage settings.");
      // Retain which geometry was checked even when the file is saved after another edit.
      view.comparison = {stamp, report: {...result, stroke: request.stroke,
        composition: request.composition, inputs: request, checkedAt: new Date().toISOString()}};
    } catch (error) { view.checkError = error.message; }
    finally {
      view.checking = false;
      if (dialog.open && view === project.current()) {
        review(view);
        el(view.checkError ? "error" : "report").scrollIntoView({block: "nearest"});
      }
    }
  };

  function render() {
    const state = project.inspect();
    const item = state.designs.find(d => d.id === state.active);
    el("name").value = state.name;
    el("switch").hidden = state.projects.length === 1;
    el("switch").replaceChildren(...state.projects.map(p => new Option(p.name + " · " + p.key, p.id, false, p.key === state.group)));
    el("designs").replaceChildren(...state.designs.map(d => designRow(d, state)));
    el("review").hidden = item.route !== "/builder" || !item.ready;
    if (!el("review").hidden) review(project.current());
  }
  function open() {
    notify("");
    if (!dialog.open) dialog.showModal();
    render();
  }
  function init() {
    const trigger = button("Project", open);
    trigger.id = "project-open";
    trigger.className = "project-open";
    trigger.setAttribute("aria-haspopup", "dialog");
    document.querySelector(".workspace-bar-inner").append(trigger);
    document.body.append(dialog);
    document.addEventListener("flexure-open-project", open);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
