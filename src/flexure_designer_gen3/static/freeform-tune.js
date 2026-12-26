"use strict";

const freeformTune = (() => {
  const defaults = {objective: "travel", stroke: 0.1, ratio: 1, min_web: 0.2, range_pct: 25};
  const limits = {stroke: [0.001, 2], ratio: [0.05, 100], min_web: [0.05, 2], range_pct: [1, 60]};
  const objectives = {
    travel: "Match target travel",
    force: "Reduce drive force",
    drift: "Reduce lateral drift",
    stress: "Reduce peak stress",
    rotation: "Increase rotational stiffness",
  };
  const gauges = {
    fixed_guided_blade: {label: "Guided blade", key: "thickness_mm", fallback: 0.5},
    notch_hinge: {label: "Notch hinge", key: "notch_thickness_mm", fallback: 0.4},
  };
  const metrics = {
    travel_mm: ["Output travel", "mm"], ratio: ["Motion ratio", ""], force: ["Drive force", "N"],
    drift: ["Lateral drift", "%"], input_side_um: ["Drive point lateral motion", "µm"],
    tilt: ["Face tilt", "µrad"], stress: ["Peak stress", "MPa"], rotation: ["Rotational stiffness", "N·m/rad"],
    spread: ["Loaded travel spread", "µm/N"], bow: ["Face bow", "µm"],
    cross: ["Cross-axis stiffness ratio", "×"], z: ["Out-of-plane stiffness ratio", "×"],
    stack_side: ["Transverse seat motion", "µm"], seat_skew: ["Seat gap variation", "µm"],
  };
  const stageLimits = {
    tolerance: ["Ratio tolerance", "%"], max_force: ["Max. force", "N"],
    max_drift: ["Max. drift", "%"], max_input_drift: ["Max. drive point drift", "%"],
    max_stress: ["Max. stress", "MPa"], min_rotation: ["Min. rotational stiffness", "N·m/rad"],
    max_tilt: ["Max. face tilt", "µrad"], max_bow: ["Max. face bow", "µm"],
    max_spread: ["Max. loaded spread", "µm/N"], min_cross: ["Min. cross-axis stiffness ratio", "×"],
    min_z: ["Min. out-of-plane stiffness ratio", "×"], max_stack_side: ["Max. transverse seat motion", "µm"],
    max_seat_skew: ["Max. seat gap variation", "µm"],
  };
  const fmt = new Intl.NumberFormat(undefined, {maximumFractionDigits: 5});
  let options = {...defaults};
  let locked = new Set();
  let keepouts = [];
  let simpleModel = false;
  let plateSearch = false;
  let ui;
  let pending;
  let result;
  let verification;

  function node(tag, attributes = {}, ...children) {
    const el = document.createElement(tag);
    for (const [name, value] of Object.entries(attributes)) el.setAttribute(name, value);
    el.append(...children);
    return el;
  }

  function button(label, action, id, className = "") {
    const el = node("button", {type: "button", class: className}, label);
    if (id) el.id = `freeform-tune-${id}`;
    el.addEventListener("click", action);
    return el;
  }

  function number(value, unit = "") {
    if (!Number.isFinite(value)) return "—";
    const shown = value && Math.abs(value) < 1e-5 ? value.toExponential(2) : fmt.format(value);
    return unit ? `${shown} ${unit}` : shown;
  }

  function flexures(composition = state.composition) {
    return composition.modules.filter(module => Object.hasOwn(gauges, module.module_id));
  }

  function stageSource() {
    const source = stageReference.source();
    return source?.tuning && source.project?.spec ? source : null;
  }

  function useStage() {
    return !simpleModel && !!stageSource();
  }

  function linkedSets() {
    const groups = useStage() ? stageSource().coupled : null;
    return Array.isArray(groups) ? groups : [];
  }

  function expandLinks(ids) {
    for (const group of linkedSets()) {
      if (group.some(id => ids.has(id))) {
        for (const id of group) ids.add(id);
      }
    }
    return ids;
  }

  function selection() {
    const ids = new Set(state.selectedInstanceIds);
    if (state.selectedInstanceId) ids.add(state.selectedInstanceId);
    const group = state.composition.groups?.find(group => group.id === state.selectedGroupId);
    for (const id of group?.instance_ids || []) ids.add(id);
    return ids;
  }

  function changeLocks(value, selectedOnly = false) {
    const selected = expandLinks(selection());
    for (const {instance_id: id} of flexures()) {
      if (selectedOnly && !selected.has(id)) continue;
      if (value === "unselected" ? !selected.has(id) : value) locked.add(id);
      else locked.delete(id);
    }
    settingChanged();
    syncScope();
  }

  function numericField(key, label, unit) {
    const [min, max] = limits[key];
    const id = `freeform-tune-${key.replace(/_/g, "-").replace("range-pct", "range")}`;
    const input = node("input", {id, type: "number", min, max, step: "any", required: ""});
    const labelNode = node("span", {}, label);
    const field = node("label", {class: "ft-field"}, labelNode,
      node("span", {class: "ft-value-field"}, input, unit ? node("span", {"aria-hidden": "true"}, unit) : ""));
    input.addEventListener("input", settingChanged);
    return {field, input};
  }

  function build() {
    const dialog = node("dialog", {id: "freeform-tune-dialog", "aria-labelledby": "freeform-tune-title"});
    const close = button("×", closeDialog, "close", "ft-close");
    close.setAttribute("aria-label", "Close tuning dialog");
    close.autofocus = true;
    const header = node("div", {class: "ft-header"}, node("div", {},
      node("h2", {id: "freeform-tune-title"}, "Tune flexures"),
      node("p", {}, "Adjust the in-plane thickness of guided blades and notch hinges.")), close);
    const objective = node("select", {id: "freeform-tune-objective"},
      ...Object.entries(objectives).map(([value, name]) => node("option", {value}, name)));
    objective.addEventListener("change", settingChanged);
    const model = node("select", {id: "freeform-tune-model"},
      node("option", {value: "stage"}, "Linked stage"), node("option", {value: "freeform"}, "Freeform beams"));
    model.addEventListener("change", () => {
      readOptions();
      simpleModel = model.value === "freeform";
      expandLinks(locked);
      clearResult();
      syncModel();
      renderScope();
    });
    const modelField = node("label", {class: "ft-field"}, "Analysis model", model);
    const modelName = node("p", {class: "ft-model-name"});
    const modelHint = node("p", {class: "ft-quiet ft-model-hint"});
    const goalList = node("dl", {class: "ft-goal-list"});
    const goals = node("details", {class: "ft-goals"}, node("summary", {}, "Original stage limits"), goalList);
    const fields = {
      stroke: numericField("stroke", "Input stroke", "mm"),
      ratio: numericField("ratio", "Target ratio (input/output)", ""),
      min_web: numericField("min_web", "Minimum web", "mm"),
      range_pct: numericField("range_pct", "Thickness range ±", "%"),
    };
    const plateGuide = node("input", {id: "freeform-tune-plate-guide", type: "checkbox",
      "aria-describedby": "freeform-tune-plate-hint"});
    const plateHint = node("p", {id: "freeform-tune-plate-hint", class: "ft-quiet"});
    const plateField = node("div", {class: "ft-plate-guide"}, node("label", {}, plateGuide, "Guide search with plate analysis"), plateHint);
    plateGuide.addEventListener("change", () => {
      plateSearch = plateGuide.checked;
      clearResult();
    });
    const settings = node("fieldset", {class: "ft-settings"},
      node("legend", {}, "Tuning goals"), modelField, modelName, modelHint,
      node("label", {class: "ft-field"}, "Objective", objective),
      node("div", {class: "ft-grid"}, ...Object.values(fields).map(({field}) => field)), plateField, goals);

    const count = node("span", {class: "ft-count"});
    const list = node("div", {class: "ft-module-list"}, node("p", {}, "No guided blades or notch hinges to tune."));
    const shortcuts = [
      button("Lock selection", () => changeLocks(true, true), "lock-selection"),
      button("Tune selection only", () => changeLocks("unselected"), "tune-selection"),
      button("Lock all", () => changeLocks(true), "lock-all"),
      button("Unlock all", () => changeLocks(false), "unlock-all"),
    ];
    const map = node("div", {class: "ft-map"});
    const scope = node("fieldset", {class: "ft-scope"}, node("legend", {}, "Flexure locks"),
      node("div", {class: "ft-scope-info"}, node("p", {class: "ft-quiet"}, "Click a blue flexure to lock it. Gold stays fixed."), count),
      node("div", {class: "ft-shortcuts"}, ...shortcuts), map, list);
    const results = node("section", {id: "freeform-tune-results", class: "ft-results", hidden: ""});
    const status = node("p", {id: "freeform-tune-status", class: "ft-status", role: "status", "aria-live": "polite"});
    const body = node("div", {class: "ft-body"}, node("div", {class: "ft-columns"}, settings, scope), results);

    const run = node("button", {type: "submit", class: "ft-primary", id: "freeform-tune-run"}, "Run tuning");
    const cancel = button("Cancel run", cancelRun, "cancel");
    const verify = button("Verify plate", verifyPlate, "verify");
    const dxf = button("Download DXF", downloadDxf, "dxf");
    const apply = button("Apply changes", applyResult, "apply", "ft-primary");
    const form = node("form", {}, header, body, node("footer", {class: "ft-footer"}, status,
      node("div", {class: "ft-actions"}, run, cancel, verify, dxf, apply)));
    form.addEventListener("submit", event => {
      event.preventDefault();
      if (!run.disabled) tune();
    });
    // The builder's document shortcuts should never edit the design from the dialog.
    dialog.addEventListener("keydown", event => event.stopPropagation());
    dialog.addEventListener("cancel", event => {
      event.preventDefault();
      closeDialog();
    });
    dialog.addEventListener("close", () => {
      if (!dialog.open) {
        stopRequest();
        result = null;
        verification = null;
      }
    });
    dialog.append(form);
    document.body.append(dialog);
    return {dialog, body, model, modelField, modelName, modelHint, goals, goalList, objective, fields, plateGuide, plateField, plateHint,
      settings, scope, count, shortcuts, map, list, status, results, run, cancel, verify, dxf, apply};
  }

  function readOptions() {
    options.objective = ui.objective.value || defaults.objective;
    for (const [key, {input}] of Object.entries(ui.fields)) {
      if (!input.readOnly && input.validity.valid) options[key] = input.valueAsNumber;
    }
  }

  function settingChanged() {
    readOptions();
    clearResult();
  }

  function syncModel() {
    const source = stageSource();
    const stage = useStage();
    const brief = !stage && freeformProject.beamBrief();
    const spec = stage ? source.project.spec : brief;
    ui.modelField.hidden = !source;
    ui.model.value = stage ? "stage" : "freeform";
    ui.modelName.textContent = stage ? source.name || "Linked stage" : "Freeform beams";
    ui.modelHint.textContent = stage
      ? "Uses the original rail and actuator model. Paired drives keep mirror symmetry and slotted necks tune together."
      : "Linear beam estimate for a composition with one input and one output.";
    if (brief) ui.modelHint.textContent += " Stroke and ratio follow the project brief.";
    if (!stage && keepouts.length) ui.modelHint.textContent += " Preserves the original interface keep-outs at rest.";
    ui.objective.querySelector('[value="rotation"]').disabled = !stage;
    if (!stage && options.objective === "rotation") options.objective = defaults.objective;
    ui.objective.value = options.objective;
    for (const [key, {input}] of Object.entries(ui.fields)) {
      input.readOnly = stage ? key !== "range_pct" : !!brief && ["stroke", "ratio"].includes(key);
      input.value = input.readOnly ? spec[key] : options[key];
    }
    ui.goals.hidden = !stage;
    ui.goalList.replaceChildren(...(stage ? Object.entries(stageLimits).flatMap(([key, [label, unit]]) =>
      spec[key] > 0 ? [node("dt", {}, label), node("dd", {}, number(spec[key], unit))] : []) : []));
    updateActions();
  }

  // Use the same undeformed primitive outlines as the main canvas. A generous
  // invisible stroke makes even submillimetre necks clickable at fit-to-view.
  async function drawFlexureMap(map, title, bind) {
    const modules = state.composition.modules;
    const geometry = await Promise.all(modules.map(ensureGeometry));
    if (!map.closest("dialog[open]") || modules !== state.composition.modules) return;
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("aria-label", title);
    svg.setAttribute("role", "img");
    const parts = document.createElementNS(ns, "g");
    parts.setAttribute("transform", "scale(1 -1)");
    svg.append(parts);
    const targets = [];
    geometry.forEach((shape, i) => {
      const id = modules[i].instance_id;
      const path = document.createElementNS(ns, "path");
      const rings = [...(shape.outline || []), ...(shape.holes || [])].filter(ring => ring.length);
      if (!rings.length) return;
      path.setAttribute("d", rings.map(ring => "M" + ring.map(pt => pt.join(",")).join("L") + "Z").join(""));
      path.setAttribute("fill-rule", "evenodd");
      if (!Object.hasOwn(gauges, modules[i].module_id)) return parts.append(path);
      path.dataset.web = id;
      targets.push(path);
      const hit = document.createElementNS(ns,"path");
      hit.setAttribute("d",path.getAttribute("d"));
      hit.setAttribute("class","ft-hit");
      const label = document.createElementNS(ns, "title");
      label.textContent = modules[i].label || id;
      hit.append(label);
      bind(id, hit, targets);
      parts.append(hit);
    });
    parts.append(...targets);
    map.replaceChildren(svg);
    const {x,y,width,height} = parts.getBBox();
    if (!(width > 0 && height > 0)) return map.replaceChildren();
    const pad = Math.max(width,height) * 0.035;
    svg.setAttribute("viewBox", [x-pad,-y-height-pad,width+2*pad,height+2*pad].join(" "));
  }

  async function renderMap() {
    const boxes = new Map(Array.from(ui.list.querySelectorAll("input"), el => [el.dataset.instanceId, el]));
    await drawFlexureMap(ui.map, "Flexure lock map", (id, hit, targets) => {
      const checkbox = boxes.get(id);
      hit.onclick = () => {
        if (pending) return;
        checkbox.click();
        const row = checkbox.closest("label");
        ui.list.scrollTop = row.offsetTop - ui.list.offsetTop - ui.list.clientHeight / 2 + row.offsetHeight / 2;
      };
      const highlight = active => {
        const ids = expandLinks(new Set([id]));
        targets.forEach(p => p.classList.toggle("ft-hover", active && ids.has(p.dataset.web)));
      };
      hit.onmouseenter = checkbox.onfocus = checkbox.closest("label").onmouseenter = () => highlight(true);
      hit.onmouseleave = checkbox.onblur = checkbox.closest("label").onmouseleave = () => highlight(false);
    });
    syncScope();
  }

  function renderScope() {
    const selected = selection();
    const rows = flexures().map(module => {
      const {instance_id: id, module_id: type, label} = module;
      const gauge = gauges[type];
      const input = node("input", {type: "checkbox", "data-instance-id": id,
        "aria-label": `Lock ${label || gauge.label} (${id})`});
      input.addEventListener("change", () => {
        for (const linkedId of expandLinks(new Set([id]))) {
          if (input.checked) locked.add(linkedId);
          else locked.delete(linkedId);
        }
        settingChanged();
        syncScope();
      });
      const detail = label && label !== id ? `${gauge.label} · ${id}` : id;
      return node("label", {class: `ft-module${selected.has(id) ? " ft-selected" : ""}`}, input,
        node("span", {class: "ft-part"}, node("span", {}, label || gauge.label),
          node("small", {}, detail, selected.has(id) ? " · Selected" : "")),
        node("span", {class: "ft-gauge"}, number(Number(module.parameters?.[gauge.key] ?? gauge.fallback), "mm")));
    });
    ui.list.replaceChildren(...(rows.length ? rows : [node("p", {class: "ft-quiet ft-empty"}, "Add a guided blade or notch hinge to tune this design.")]));
    syncScope();
  }

  function syncScope() {
    const entries = flexures();
    const selected = selection();
    const count = entries.filter(module => !locked.has(module.instance_id)).length;
    const hasSelection = entries.some(module => selected.has(module.instance_id));
    ui.count.textContent = `${count} of ${entries.length} unlocked`;
    ui.shortcuts[0].disabled = !hasSelection;
    ui.shortcuts[1].disabled = !hasSelection;
    ui.shortcuts[2].disabled = count === 0;
    ui.shortcuts[3].disabled = count === entries.length;
    for (const web of ui.map.querySelectorAll("[data-web]")) web.classList.toggle("ft-locked", locked.has(web.dataset.web));
    for (const checkbox of ui.list.querySelectorAll("input")) checkbox.checked = locked.has(checkbox.dataset.instanceId);
  }

  function status(message, error = false) {
    ui.status.textContent = message;
    ui.status.classList.toggle("ft-error", error);
  }

  function clearResult() {
    result = null;
    verification = null;
    ui.results.replaceChildren();
    ui.results.hidden = true;
    updateActions();
  }

  function plateProblem() {
    if (!verification || !result?.changes.length) return "";
    if (!verification.converged) return "The proposed plate did not converge.";
    if (verification.plate?.failed?.length) return "The proposed plate missed its limits.";
    if (verification.baseline?.converged === false) return "The baseline plate did not converge, so the improvement could not be confirmed.";
    if (result.payload.objective === "stress" && !Number.isFinite(verification.plate?.stress)) {
      return "This plate check could not confirm an improvement in peak stress.";
    }
    if (verification.improved === false) return "The plate check did not confirm an improvement.";
    return "";
  }

  function updateActions() {
    const stage = useStage();
    const entries = flexures();
    const busy = !!pending;
    const anchors = state.composition.anchors || [];
    const freeformSupported = ["input", "output"].every(role => anchors.filter(anchor => anchor.role === role).length === 1);
    const brief = !stage && freeformProject.beamBrief();
    const outsideRange = brief && ["stroke", "ratio"].some(key =>
      brief[key] < limits[key][0] || brief[key] > limits[key][1]);
    ui.settings.disabled = busy;
    ui.scope.disabled = busy;
    ui.plateField.hidden = !stage;
    ui.plateGuide.disabled = stage && ui.objective.value === "stress" && !stageSource().tuning.stock;
    ui.plateGuide.checked = plateSearch && !ui.plateGuide.disabled;
    ui.plateHint.textContent = ui.plateGuide.disabled ? "Stress-guided search requires a slotted plate."
      : "Checks up to three plate geometries and requires a converged improvement.";
    ui.run.disabled = busy || outsideRange || !entries.length || (!stage && !freeformSupported);
    ui.run.textContent = entries.length && entries.every(module => locked.has(module.instance_id)) ? "Measure baseline" : "Run tuning";
    ui.cancel.hidden = !busy;
    ui.cancel.textContent = pending?.label || "Cancel run";
    ui.verify.hidden = !stage || !result || !!verification;
    ui.verify.disabled = busy;
    ui.dxf.hidden = !verification?.converged || verification.provisional || !verification.plate || !!verification.plate.failed?.length ||
      verification.plate.drawing?.eligible === false || !!plateProblem();
    ui.dxf.disabled = busy;
    ui.apply.hidden = !result?.changes.length;
    ui.apply.disabled = busy || !!plateProblem();
    ui.results.setAttribute("aria-busy", String(busy));
    if (!busy) {
      const hint = stage || freeformSupported || !entries.length ? "" : "Freeform tuning requires exactly one input anchor and one output anchor.";
      status(outsideRange ? "Tuning supports 0.001–2 mm stroke and ratios of 0.05–100. Revise the brief in Project to tune." : hint);
    }
  }

  function stamp() {
    return JSON.stringify([state.composition, useStage() ? stageSource().tuning : null]);
  }

  function readPayload() {
    const targets = Object.fromEntries(Object.entries(ui.fields).map(([key, {input}]) => [key, input.valueAsNumber]));
    return {composition: _deepClone(state.composition), source: useStage() ? stageSource().tuning : null,
      ...(!useStage() && freeformProject.beamBrief() ? {brief: freeformProject.beamBrief()} : {}),
      ...(!useStage() && keepouts.length ? {keepouts} : {}),
      locked: flexures().map(module => module.instance_id).filter(id => locked.has(id)),
      objective: ui.objective.value, ...targets};
  }

  function stopRequest() {
    pending?.controller.abort();
    pending = null;
  }

  function cancelRun() {
    stopRequest();
    updateActions();
    status("Request canceled.");
    ui.run.focus();
  }

  async function request(suffix, payload, fingerprint, message, cancelLabel, accept, isDownload = false) {
    const operation = {controller: new AbortController(), label: cancelLabel};
    pending = operation;
    updateActions();
    status(message);
    ui.cancel.focus();
    try {
      const response = await fetch(`/api/builder/tune${suffix}`, {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify(payload), signal: operation.controller.signal,
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        const detail = Array.isArray(body?.detail) ? body.detail.map(item => item.msg).filter(Boolean).join(". ") : body?.detail;
        throw new Error(typeof detail === "string" && detail ? detail : `Server returned HTTP ${response.status}.`);
      }
      const data = isDownload ? await response.blob() : await response.json();
      if (pending !== operation || !ui.dialog.open) return;
      pending = null;
      if (stamp() !== fingerprint) {
        clearResult();
        status("The design changed during this request. Run tuning again.", true);
        return;
      }
      accept(data);
    } catch (error) {
      if ((pending && pending !== operation) || !ui.dialog.open || operation.controller.signal.aborted) return;
      pending = null;
      updateActions();
      status(error.message || String(error), true);
    }
  }

  function proposedChanges(composition, changes, lockIds) {
    const modules = new Map(flexures(composition).map(module => [module.instance_id, module]));
    const seen = new Set(lockIds);
    return changes.map(change => {
      const module = modules.get(change.id);
      const gauge = module && gauges[module.module_id];
      const thickness = gauge && Number(module.parameters?.[gauge.key] ?? gauge.fallback);
      if (!module || seen.has(change.id) || !Number.isFinite(change.after) || change.after <= 0 ||
          !Number.isFinite(thickness) || !Number.isFinite(change.before) || Math.abs(thickness - change.before) > 1e-6) {
        throw new Error("The proposed changes could not be matched to the unlocked flexures. Run tuning again.");
      }
      seen.add(change.id);
      return {module, gauge, ...change};
    });
  }

  function setThickness({module, gauge, after}) {
    module.parameters ??= {};
    module.parameters[gauge.key] = after;
  }

  function tune() {
    readOptions();
    clearResult();
    const payload = readPayload();
    const fingerprint = stamp();
    const guided = useStage() && ui.plateGuide.checked;
    return request(guided ? "/plate-search" : "", payload, fingerprint,
      guided ? "Searching thicknesses and checking plate geometries…" : "Evaluating thicknesses…", "Cancel run", data => {
      const changes = data.after && Array.isArray(data.changes) ? data.changes : [];
      proposedChanges(payload.composition, changes, payload.locked);
      result = {data, changes, payload, fingerprint};
      verification = data.verification || null;
      freeformProject.record("tuning", {...payload, plate_search: guided}, data, payload.composition);
      renderResults();
      updateActions();
      const description = changes.length
        ? `${changes.length} proposed thickness ${changes.length === 1 ? "change" : "changes"}.`
        : guided ? "No improved plate thicknesses found." : "No improved thicknesses found.";
      const problem = plateProblem();
      status(problem || description, !!problem);
      ui.results.querySelector("h3").focus({preventScroll: true});
      ui.results.scrollIntoView({block: "start"});
    });
  }

  function requireCurrentResult() {
    if (result?.fingerprint === stamp()) return true;
    clearResult();
    renderScope();
    status("The design has changed. Run tuning again.", true);
    return false;
  }

  function adjustedPayload() {
    const payload = _deepClone(result.payload);
    proposedChanges(payload.composition, result.changes, payload.locked).forEach(setThickness);
    return payload;
  }

  function verifyPlate() {
    if (!requireCurrentResult()) return;
    const payload = adjustedPayload();
    if (result.changes.length) payload.baseline = result.payload.composition;
    verification = null;
    renderResults();
    const message = payload.baseline ? "Checking both plates can take a minute…" : "Checking the plate with finite elements…";
    return request("/check", payload, result.fingerprint, message, "Cancel check", data => {
      verification = data;
      freeformProject.record("tuningPlate", payload, data, payload.composition);
      renderResults();
      updateActions();
      const failed = verification.plate?.failed?.length;
      const problem = plateProblem();
      status(problem || (verification.converged ? failed ? "Plate check returned limit failures."
        : verification.provisional ? "Provisional plate check converged (browser mesher)." : "Plate check converged."
        : "Plate check did not converge."), !!problem || !verification.converged || !!failed);
      const panel = ui.results.querySelector(".ft-plate");
      panel?.querySelector("h4").focus({preventScroll: true});
      panel?.scrollIntoView({block: "start"});
    });
  }

  function downloadDxf() {
    if (!requireCurrentResult()) return;
    const name = (stageSource()?.name || "stage").replace(/[^a-z0-9_-]+/gi, "-");
    return request("/dxf", adjustedPayload(), result.fingerprint, "Preparing verified DXF…", "Cancel download", file => {
      const url = URL.createObjectURL(file);
      node("a", {href: url, download: `${name}-tuned.dxf`}).click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      updateActions();
      status("DXF downloaded.");
    }, true);
  }

  function applyResult() {
    if (!requireCurrentResult() || plateProblem()) return;
    const changes = proposedChanges(state.composition, result.changes, result.payload.locked);
    if (!changes.length) return;
    pushHistory();
    changes.forEach(setThickness);
    _afterHistoryRestore();
    closeDialog();
    _showGenToast(`Applied ${changes.length} thickness ${changes.length === 1 ? "change" : "changes"}. Use Undo to restore the previous design.`);
  }

  function comparison(columns) {
    const header = node("tr", {}, node("th", {scope: "col"}, "Metric"),
      ...columns.map(([label]) => node("th", {scope: "col"}, label)));
    const rows = Object.entries(metrics).flatMap(([key, [label, unit]]) => columns.some(([, values]) => Number.isFinite(values?.[key]))
      ? [node("tr", {}, node("th", {scope: "row"}, label), ...columns.map(([, values]) => node("td", {},
        number(values?.[key], unit), key === "ratio" && values?.output_sign < 0 ? node("small", {}, "Reversed") : "")))]
      : []);
    return node("div", {class: "ft-table-wrap"}, node("table", {class: "ft-table"},
      node("thead", {}, header), node("tbody", {}, ...rows)));
  }

  function messages(items, label = "", error = false) {
    const lines = Array.isArray(items) ? items.filter(item => typeof item === "string") : [];
    if (!lines.length) return "";
    return node("div", {class: `ft-messages${error ? " ft-failures" : ""}`}, label ? node("p", {}, label) : "",
      node("ul", {}, ...lines.map(item => node("li", {}, item))));
  }

  function changeTable() {
    if (!result.changes.length) return "";
    const rows = proposedChanges(result.payload.composition, result.changes, result.payload.locked).map(({module, gauge, before, after}) =>
      node("tr", {}, node("th", {scope: "row"}, module.label || gauge.label,
        node("small", {}, module.instance_id)), node("td", {}, number(before, "mm")), node("td", {}, number(after, "mm"))));
    return node("section", {class: "ft-subresult"}, node("h4", {}, "Proposed thicknesses"), node("div", {class: "ft-table-wrap"},
      node("table", {class: "ft-table"}, node("thead", {}, node("tr", {},
        ...["Flexure", "Before", "Proposed"].map(label => node("th", {scope: "col"}, label)))), node("tbody", {}, ...rows))));
  }

  function plateOutline(path) {
    const {width, height} = stageSource()?.project.spec || {};
    if (typeof path !== "string" || !path || !(width > 0 && height > 0)) return "";
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", verification.provisional ? "Provisional plate outline" : "Verified plate outline");
    const outline = document.createElementNS(svgNS, "path");
    outline.setAttribute("d", path);
    outline.setAttribute("fill-rule", "evenodd");
    outline.setAttribute("transform", `translate(0 ${height}) scale(1 -1)`);
    svg.append(outline);
    return node("div", {class: "ft-plate-outline"}, svg);
  }

  function renderResults() {
    const {data, changes} = result;
    const columns = [["Before", data.before]];
    if (data.after && changes.length) columns.push(["Proposed", data.after]);
    const evalText = `${data.evaluated} evaluated of ${data.tried} trials`;
    const problem = plateProblem();
    let title = data.before ? "Baseline results" : "No result";
    if (changes.length) {
      if (!useStage()) title = "Improved proposal";
      else if (problem) title = "Plate check rejected the proposal";
      else title = verification?.provisional ? "Provisional plate proposal (browser)"
        : verification ? "Plate-verified proposal" : "Beam proposal";
    }
    const plate = verification?.plate;
    const baseline = verification?.baseline;
    const plateColumns = baseline ? [["Before", baseline], ["Proposed", plate]] : [["Plate", plate]];
    const disagreement = plate && changes.length && !plate.failed?.length && data.after?.failed?.length;
    const verified = verification ? node("section", {class: "ft-subresult ft-plate"},
      node("h4", {tabindex: "-1"}, verification.provisional ? "Provisional plate check" : "Plate verification"),
      problem ? node("p", {class: "ft-plate-warning"}, problem) : "",
      node("p", {class: "ft-quiet"}, verification.converged ? "Finite-element check converged." : "Finite-element check did not converge."),
      baseline?.converged === false ? node("p", {class: "ft-failures"}, "Baseline plate did not converge.") : "",
      node("div", {class: "ft-plate-grid"}, plateOutline(verification.path), plate ? comparison(plateColumns) : ""),
      messages(baseline?.failed, "Baseline plate limits missed", true), messages(plate?.failed, "Plate limits missed", true),
      disagreement ? node("p", {class: "ft-plate-warning"}, "The beam estimate misses " +
        data.after.failed.join(", ") + ". Review both models below.") : "",
      messages(verification.notes)) : "";
    ui.results.replaceChildren(node("div", {class: "ft-result-head"}, node("div", {}, node("h3", {tabindex: "-1"}, title),
      node("p", {class: "ft-quiet"}, data.model || "")), node("span", {class: "ft-count"}, evalText)),
      verified, verification ? node("h4", {}, "Beam estimates") : "",
      comparison(columns), messages(data.before?.failed, "Baseline beam limits missed", true),
      messages(data.after?.failed, "Proposed beam limits missed", true), changeTable(), messages(data.notes));
    ui.results.hidden = false;
  }

  function closeDialog() {
    stopRequest();
    ui.dialog.close();
  }

  function open() {
    ui ??= build();
    if (ui.dialog.open) return;
    expandLinks(locked);
    syncModel();
    clearResult();
    renderScope();
    ui.body.scrollTop = 0;
    ui.map.replaceChildren();
    ui.dialog.showModal();
    renderMap();
  }

  function restore(value) {
    if (ui?.dialog.open) closeDialog();
    options = {...defaults};
    for (const [key, [min, max]] of Object.entries(limits)) {
      if (Number.isFinite(value?.[key]) && value[key] >= min && value[key] <= max) options[key] = value[key];
    }
    if (typeof value?.objective === "string" && Object.hasOwn(objectives, value.objective)) options.objective = value.objective;
    keepouts = Array.isArray(value?.keepouts) ? structuredClone(value.keepouts) : [];
    locked = new Set((Array.isArray(value?.locked) ? value.locked : []).filter(id => typeof id === "string"));
    simpleModel = value?.simpleModel === true;
    plateSearch = value?.plateSearch === true;
  }

  function save() {
    const ids = flexures().map(module => module.instance_id).filter(id => locked.has(id));
    return {...options, locked: ids, simpleModel, plateSearch, ...(keepouts.length ? {keepouts} : {})};
  }

  return {open, reset: () => restore(), save, restore, drawFlexureMap};
})();
