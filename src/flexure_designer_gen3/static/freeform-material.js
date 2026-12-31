"use strict";

// Material choice and user-supplied materials in Freeform (issue #45), and the
// experimental plywood stocks.
// The server checks a definition and gives it an id. The definition is then stored in
// state.composition.user_materials, so it is saved with the design.
const freeformMaterial = (() => {
  const fields = [
    ["E_mpa", "Young's modulus E", "MPa", "Required"],
    ["nu", "Poisson's ratio ν", "", "Needed for the 3D out-of-plane, plate modal and coupling checks"],
    ["strength", "", "", "Needed for a verified design"],
    ["density_kg_m3", "Density", "kg/m³", "Needed for natural frequencies"],
    ["fatigue_mpa", "Fatigue stress amplitude", "MPa", "For reference only. Conditions are required"],
    ["panel_shear_mpa", "Panel shear modulus", "MPa", "Plywood only, for reference"],
  ];
  const plywoodFields = ["plies", "sheet_plies", "face_grain_angle_deg"];
  let registry = [];
  let stocks = [];  // built-in plywood definitions (stage 2)
  let compliant = new Set();

  const usesMaterial = module => compliant.has(module.module_id) ||
    Object.hasOwn(module.parameters || {}, "material");
  const materialOf = module => module.parameters?.material ?? "spring_steel";

  // The material ids of the flexures, sorted. More than one means a mixed design.
  function used(modules) {
    return [...new Set(modules.filter(usesMaterial).map(materialOf))].sort();
  }

  // Write one material to every flexure. Returns false when nothing changes.
  function assign(modules, id) {
    const targets = modules.filter(module => usesMaterial(module) && materialOf(module) !== id);
    for (const module of targets) module.parameters = {...module.parameters, material: id};
    return targets.length > 0;
  }

  // Parameters for a new module: a flexure takes the material the design already uses.
  function inherit(moduleId, parameters, modules) {
    const ids = used(modules);
    if (compliant.has(moduleId) && ids.length === 1 && ids[0] !== "spring_steel") {
      parameters.material = ids[0];
    }
    return parameters;
  }

  // Copy the definitions of a loaded design. Designs without any keep their earlier form.
  function adopt(target, source) {
    if (source?.user_materials?.length) {
      target.user_materials = JSON.parse(JSON.stringify(source.user_materials));
    } else {
      delete target.user_materials;
    }
  }

  // The request body from the form values. Empty properties are left out, so they stay unknown.
  function definition(values) {
    const body = {name: values.name.trim()};
    for (const key of ["stock", "note"]) if (values[key]?.trim()) body[key] = values[key].trim();
    const low = values.thickness_low, high = values.thickness_high;
    if (low !== "" || high !== "") body.thickness_mm = [Number(low || high), Number(high || low)];
    for (const key of plywoodFields) if (values[key] != null && values[key] !== "") body[key] = Number(values[key]);
    for (const [key] of fields) {
      const p = values[key];
      if (!p || p.value === "") continue;
      body[key === "strength" ? p.kind : key] = {
        value: Number(p.value), status: p.status,
        source: p.source.trim(), conditions: p.conditions.trim(),
      };
    }
    return body;
  }

  const escape = text => String(text).replace(/[&<>"']/g, c =>
    ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const labels = {E_mpa: "E (MPa)", nu: "ν", yield_mpa: "Yield (MPa)",
    strain_limit_percent: "Strain limit (%)", density_kg_m3: "Density (kg/m³)",
    fatigue_mpa: "Fatigue (MPa), reference only",
    panel_shear_mpa: "Panel shear modulus (MPa), reference only"};

  const title = m => (m.experimental ? "Experimental plywood approximation: " : "User-supplied material: ") + m.name;
  const suffix = m => m.plies
    ? " (experimental)" + (m.face_grain_angle_deg == null ? "" : " · grain " + m.face_grain_angle_deg + "°")
    : " (user-supplied)";

  // The part of a plywood result that must stay visible: status, mismatches and limits.
  function plywoodHtml(materials) {
    return (materials || []).filter(m => m.experimental).map(m =>
      `<div class="plywood-limits" style="padding:8px 10px;font-size:11px;line-height:1.45"><strong>EXPERIMENTAL plywood approximation: ${escape(m.name)}</strong>` +
      m.stock_problems.map(text => `<div class="vj-err">✕ ${escape(text)}</div>`).join("") +
      (m.stock_problems.length ? `<div class="vj-err">Strength is not checked. Motion, force and frequency are extrapolated.</div>` : "") +
      [...m.limitations, m.grain_direction].filter(Boolean).map(text => `<div>${escape(text)}</div>`).join("") +
      "</div>").join("");
  }

  // The solver checks every blade and reports the maximum per owning module.
  // Keep the same precision as its mismatch warning near the 1° boundary.
  function grainTable(material) {
    if (!material.experimental || !material.grain_offsets_deg) return "";
    const rows = Object.entries(material.grain_offsets_deg)
      .filter(([, angle]) => Number.isFinite(angle))
      .map(([id, angle]) => `<tr><td>${escape(id)}</td><td>${Number(angle.toPrecision(12))}°</td></tr>`);
    if (!rows.length) return "";
    return '<table class="grain-offsets" style="width:100%;overflow-wrap:anywhere;margin:6px 0">' +
      "<caption>Maximum offset from face grain</caption>" +
      '<thead><tr><th style="text-align:left">Module ID</th><th style="text-align:left">Offset</th></tr></thead>'  +
      "<tbody>" + rows.join("") + "</tbody></table>";
  }

  // Sources and gaps of the user-supplied materials in a result, for the card and the report.
  function resultHtml(materials) {
    return (materials || []).map(m => {
      let h = `<div class="user-material"><strong>${escape(title(m))}</strong>`;
      const stock = [m.stock, m.thickness_mm && `${[...new Set(m.thickness_mm)].join("–")} mm sheet`,
        m.plies && `values for ${m.plies} plies, sheet to be cut has ${m.sheet_plies}`]
        .filter(Boolean).join(" · ");
      if (stock) h += `<div>${escape(stock)}</div>`;
      h += grainTable(m);
      h += "<table><tr><th>Property</th><th>Value</th><th>Status</th><th>Source and conditions</th></tr>";
      for (const [key, label] of Object.entries(labels)) {
        const p = m.properties[key];
        if (!p || p.value == null) continue;
        h += `<tr><td>${m.experimental && key === "yield_mpa" ? "Stress limit (MPa)" : label}</td><td>${escape(p.value)}</td><td>${escape(p.status)}</td>` +
          `<td>${escape([p.source, p.conditions].filter(Boolean).join(". "))}</td></tr>`;
      }
      h += "</table>";
      h += `<div>Stress limit: ${m.stress_limit_mpa == null ? "" :
        `${escape(Number(m.stress_limit_mpa.toPrecision(4)))} MPa, `}${escape(m.stress_limit_basis)}</div>`;
      for (const text of [...m.unavailable, m.model_note]) h += `<div>${escape(text)}</div>`;
      return h + (m.note ? `<div>${escape(m.note)}</div>` : "") + "</div>";
    }).join("");
  }

  const el = id => document.getElementById(id);
  const project = () => state.composition.user_materials || [];

  function refresh() {
    const select = el("material-select");
    if (!select) return;
    const ids = used(state.composition.modules);
    const options = [];
    if (ids.length > 1) options.push(new Option("Mixed: " + ids.length + " materials", "", true, true));
    for (const m of registry) options.push(new Option(m.id, m.id));
    for (const m of project()) options.push(new Option(m.name + suffix(m), m.id));
    for (const m of stocks) {
      if (!project().some(p => p.id === m.id)) options.push(new Option(m.name + suffix(m), m.id));
    }
    select.replaceChildren(...options);
    if (ids.length <= 1) select.value = ids[0] ?? "spring_steel";
    select.disabled = !ids.length;
    select.title = ids.length ? "Material of every flexure in this design" : "Add a flexure first";
    const user = project().find(m => m.id === select.value);
    const known = registry.find(m => m.id === select.value);
    el("material-summary").textContent = ids.length > 1 ? "Flexures use different materials. Choose one for all." :
      user?.plies ? `Experimental. E ${user.E_mpa.value} MPa along the face grain, for ${user.plies}-ply sheet ` +
        `of ${[...new Set(user.thickness_mm)].join("–")} mm. Set the sheet thickness of each flexure to match.` :
      user ? `User-supplied. E ${user.E_mpa.value} MPa, ${user.E_mpa.status}. Not checked by the designer.` :
      known ? `E ${known.E_mpa} MPa · yield ${known.yield_mpa} MPa` : "";
    el("material-edit").hidden = !user;
  }

  function choose(id) {
    if (!id || used(state.composition.modules).join() === id) return;
    pushHistory();
    const stock = stocks.find(m => m.id === id);
    if (stock && !project().some(m => m.id === id)) {
      state.composition.user_materials = [...project(), JSON.parse(JSON.stringify(stock))];
    }
    assign(state.composition.modules, id);
    state.editJustHappened = true;
    _afterHistoryRestore();
  }

  function row([key, label, unit, hint]) {
    const name = key === "strength"
      ? `<select data-part="kind" aria-label="Strength type"><option value="yield_mpa">Yield stress (MPa)</option>` +
        `<option value="strain_limit_percent">Strain limit (%)</option></select>`
      : escape(label) + (unit ? ` (${unit})` : "");
    const title = key === "strength" ? "Strength" : label;
    return `<fieldset data-key="${key}"><legend>${name}</legend><div class="project-row">` +
      `<input data-part="value" type="number" step="any" min="0" placeholder="Not given" aria-label="${escape(title)} value">` +
      `<select data-part="status" aria-label="${escape(title)} status"><option>published</option>` +
      `<option>measured</option><option>estimated</option></select>` +
      `<input data-part="source" maxlength="500" placeholder="Source and page, or derivation" aria-label="${escape(title)} source">` +
      `<input data-part="conditions" maxlength="500" placeholder="Conditions" aria-label="${escape(title)} conditions">` +
      `</div><small>${escape(hint)}</small></fieldset>`;
  }

  function open(existing) {
    const form = el("user-material-form");
    form.reset();
    el("user-material-error").textContent = "";
    if (existing) {
      for (const key of ["name", "stock", "note", ...plywoodFields]) form.elements[key].value = existing[key] ?? "";
      const [low, high] = existing.thickness_mm ?? ["", ""];
      form.elements.thickness_low.value = low;
      form.elements.thickness_high.value = high;
      for (const box of form.querySelectorAll("[data-key]")) {
        const key = box.dataset.key !== "strength" ? box.dataset.key :
          existing.strain_limit_percent ? "strain_limit_percent" : "yield_mpa";
        if (box.dataset.key === "strength") box.querySelector("[data-part=kind]").value = key;
        for (const [part, value] of Object.entries(existing[key] ?? {})) {
          box.querySelector(`[data-part=${part}]`).value = value;
        }
      }
    }
    el("user-material-dialog").showModal();
  }

  function formValues(form) {
    const values = Object.fromEntries(["name", "stock", "note", "thickness_low", "thickness_high", ...plywoodFields]
      .map(key => [key, form.elements[key].value]));
    for (const box of form.querySelectorAll("[data-key]")) {
      values[box.dataset.key] = Object.fromEntries([...box.querySelectorAll("[data-part]")]
        .map(input => [input.dataset.part, input.value]));
    }
    return values;
  }

  async function submit(event) {
    event.preventDefault();
    const error = el("user-material-error");
    error.textContent = "";
    try {
      const response = await fetch("/api/builder/materials", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify(definition(formValues(event.target))),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Check the values.");
      const saved = result.definition;
      if (!project().some(m => m.id === saved.id)) {
        state.composition.user_materials = [...project(), saved];
      }
      el("user-material-dialog").close();
      choose(saved.id);
      refresh();
    } catch (e) {
      error.textContent = e.message || String(e);
    }
  }

  async function init() {
    el("user-material-rows").innerHTML = fields.map(row).join("");
    el("user-material-form").addEventListener("submit", submit);
    el("user-material-cancel").onclick = () => el("user-material-dialog").close();
    el("material-select").onchange = event => choose(event.target.value);
    el("material-new").onclick = () => open();
    el("material-edit").onclick = () => open(project().find(m => m.id === el("material-select").value));
    try {
      const response = await fetch("/api/builder/materials");
      if (!response.ok) throw new Error("HTTP " + response.status);
      const data = await response.json();
      registry = data.materials;
      stocks = data.plywood_stocks || [];
      compliant = new Set(data.compliant_module_ids);
    } catch (e) {
      console.warn("Failed to load materials:", e);
    }
    refresh();
  }

  return {init, refresh, adopt, inherit, used, assign, definition, resultHtml, plywoodHtml,
    setCompliant: ids => { compliant = new Set(ids); }};
})();
