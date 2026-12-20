"use strict";

const freeformProject = (() => {
  const analysisFields = [
    "modal-payload-kg", "rb-process", "rq-payload", "rq-min-hz", "rq-min-cyc", "rq-max-stress",
    "rq-min-yield", "rq-R", "dt-actuator", "dt-sensor", "dt-out-res", "dt-min-bw", "dt-sf",
    "dt-act-force", "dt-act-stroke", "dt-act-res", "dt-sen-range", "dt-sen-res", "fab-technique",
  ];
  const sourceKinds = ["freeform", "stage", "studio", "interfaces", "sketch", "import", "example", "generated"];
  const checkNames = ["validation", "preview", "yield", "requirements", "drivetrain", "plateRatio",
    "tuning", "tuningPlate", "interfaces", "forceCurve"];
  let source = null;
  let history = {};
  let archived = {};
  const checked = new Map();
  const copy = value => JSON.parse(JSON.stringify(value));
  const object = value => !!value && typeof value === "object" && !Array.isArray(value);
  // Keep equal to composition.ID_PATTERN.
  const validId = value => typeof value === "string" && /^[\w.:-]{1,128}$/.test(value) &&
    !Object.hasOwn(Object.prototype, value);
  const xy = value => [value.x_mm, value.y_mm].every(Number.isFinite);

  function nextSerial(ids) {
    let serial = 1;
    for (const id of ids) {
      const suffix = Number(/_(\d+)$/.exec(id)?.[1]);
      if (Number.isSafeInteger(suffix) && suffix < Number.MAX_SAFE_INTEGER) serial = Math.max(serial, suffix + 1);
    }
    return serial;
  }

  function checkComposition(value) {
    const optionalList = (name, check) => value[name] == null ||
      (Array.isArray(value[name]) && value[name].every(check));
    const params = value => object(value) && Object.entries(value).every(([key, val]) =>
      validId(key) && (Number.isFinite(val) || typeof val === "boolean" ||
        (typeof val === "string" && /^[\w. -]+$/.test(val))));
    const acceptable = object(value) && object(value.envelope) &&
      [value.envelope.width_mm, value.envelope.height_mm].every(n => Number.isFinite(n) && n > 0) &&
      (value.label == null || typeof value.label === "string") &&
      ["snap_tolerance_mm", "input_stroke_tolerance_frac"].every(key => value[key] == null || Number.isFinite(value[key])) &&
      Array.isArray(value.modules) && value.modules.every(module => object(module) &&
        validId(module.instance_id) && validId(module.module_id) && xy(module) &&
        (module.rotation_deg == null || Number.isFinite(module.rotation_deg)) &&
        (module.label == null || typeof module.label === "string") &&
        params(module.parameters) &&
        (module.extra_snap_points == null || (Array.isArray(module.extra_snap_points) &&
          module.extra_snap_points.every(point => object(point) && validId(point.id) &&
            [point.local_x_mm, point.local_y_mm].every(Number.isFinite))))) &&
      Array.isArray(value.anchors) && value.anchors.every(anchor => object(anchor) && validId(anchor.id) &&
        ["mount", "input", "output"].includes(anchor.role) && xy(anchor) &&
        ["force_axis", "motion_axis"].every(key => anchor[key] == null || ["x", "y"].includes(anchor[key])) &&
        ["max_stroke_mm", "force_n", "parasitic_budget_mm", "bolt_head_diameter_mm", "bolt_edge_mm"]
          .every(key => anchor[key] == null || Number.isFinite(anchor[key])) &&
        (anchor.ground == null || ["frame", "bolted"].includes(anchor.ground)) &&
        (anchor.bolt_holes == null || (Array.isArray(anchor.bolt_holes) && anchor.bolt_holes.every(hole =>
          object(hole) && validId(hole.id) && xy(hole) && (hole.diameter_mm == null || Number.isFinite(hole.diameter_mm)))))) &&
      optionalList("groups", group => object(group) && validId(group.id) &&
        (group.label == null || typeof group.label === "string") &&
        Array.isArray(group.instance_ids) && group.instance_ids.every(validId)) &&
      optionalList("connections", connection => object(connection) && validId(connection.from_endpoint) &&
        validId(connection.to_endpoint) && (connection.via_connector_instance == null || validId(connection.via_connector_instance))) &&
      optionalList("mounting_holes", hole => object(hole) && validId(hole.id) && xy(hole) &&
        (hole.diameter_mm == null || Number.isFinite(hole.diameter_mm))) &&
      optionalList("user_materials", material => object(material) && validId(material.id) &&
        typeof material.name === "string" && object(material.E_mpa));
    if (!acceptable) throw new Error("The project contains an invalid Freeform composition.");
  }

  // A design file or a transfer from another workspace. Its ids go into the page and into
  // requests, so only plain tokens are accepted. Name the first bad one: the user can fix it.
  function checkImport(comp) {
    const list = value => Array.isArray(value) ? value.filter(object) : [];
    const ids = [
      ...list(comp?.modules).flatMap(m => [["module id", m.instance_id], ["module type", m.module_id],
        ...list(m.extra_snap_points).map(point => ["snap point id", point.id])]),
      ...list(comp?.anchors).flatMap(a => [["anchor id", a.id],
        ...list(a.bolt_holes).map(hole => ["bolt hole id", hole.id])]),
      ...list(comp?.groups).map(group => ["group id", group.id]),
      ...list(comp?.mounting_holes).map(hole => ["mounting hole id", hole.id]),
    ];
    const bad = ids.find(([, id]) => !validId(id));
    if (bad) {
      throw new Error(`${bad[0]} ${String(JSON.stringify(bad[1])).slice(0, 60)} is not allowed. ` +
        "Use up to 128 letters, digits and the characters _ . : -");
    }
    checkComposition({...comp, envelope: comp?.envelope ?? state.composition.envelope, anchors: comp?.anchors ?? []});
  }

  function checkReference(reference) {
    if (reference == null) return;
    if (!object(reference) || (reference.path != null && !stageReference.isDrawing(reference)) ||
        (reference.tuning != null && (!object(reference.tuning.spec) || !validId(reference.tuning.id))) ||
        (reference.coupled != null && (!Array.isArray(reference.coupled) ||
          reference.coupled.some(group => !Array.isArray(group) || !group.every(validId))))) {
      throw new Error("The project contains an invalid stage reference.");
    }
  }

  function geometryKey(composition = state.composition) {
    // A user material's id fixes its values, so the module parameters already cover it.
    const {label, groups, modules, schema_version, kind, user_materials, ...geometry} = composition;
    return JSON.stringify({...geometry, modules: modules.map(({label, ...module}) => module)}, (_, value) =>
      object(value) ? Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]])) : value);
  }

  function analysisSettings() {
    const fields = Object.fromEntries(analysisFields.map(id => [id, document.getElementById(id).value]));
    const inputStrokes = Object.fromEntries(state.composition.anchors
      .filter(anchor => anchor.role === "input" && Number.isFinite(state.inputStrokes[anchor.id]))
      .map(anchor => [anchor.id, state.inputStrokes[anchor.id]]));
    return {...piezoSlider.settings(), fields, inputStroke: state.inputStroke, inputStrokes, realizedProcess: state.realizedProcess,
      processLimits: copy(state.processLimits)};
  }

  function settings() {
    return {tuning: freeformTune.save(), analysis: analysisSettings()};
  }

  function restoreAnalysis(value) {
    for (const id of analysisFields) {
      const field = document.getElementById(id);
      const setting = value?.fields?.[id];
      if (typeof setting !== "string") continue;
      if (field.tagName !== "SELECT" || [...field.options].some(option => option.value === setting)) {
        field.value = setting;
      }
    }
    _dtToggleCustom();
    state.inputStrokes = Object.fromEntries(state.composition.anchors
      .filter(anchor => anchor.role === "input" && Number.isFinite(value?.inputStrokes?.[anchor.id]))
      .map(anchor => {
        const limit = anchor.max_stroke_mm > 0 ? anchor.max_stroke_mm : 5;
        return [anchor.id, Math.max(-limit, Math.min(limit, value.inputStrokes[anchor.id]))];
      }));
    piezoSlider.configure(value);
    const slider = document.getElementById("input-slider");
    slider.value = Number.isFinite(value?.inputStroke) ? value.inputStroke : 0;
    state.inputStroke = slider.valueAsNumber;
    document.getElementById("slider-readout").textContent =
      (state.inputStroke >= 0 ? "+" : "") + state.inputStroke.toFixed(piezoSlider.source() ? 5 : 3);
    const technique = document.getElementById("fab-technique");
    if (!value?.fields?.["fab-technique"]) technique.value = "raw";
    state.realizedProcess = technique.value === "raw" && ["wire_edm", "fdm", "laser"].includes(value?.realizedProcess)
      ? value.realizedProcess : techniqueProcess(technique.value);
    state.processLimits = cleanProcessLimits(value?.processLimits);
  }

  function rememberSource(kind, extra = {}) {
    source = copy({
      kind, composition: state.composition, interfaceBrief: interfaceEditor.save(),
      reference: stageReference.capture(), settings: settings(), ...extra,
    });
    updateStatus();
  }

  function reset() {
    forceDesign.reset();
    source = null;
    history = {};
    archived = {};
    checked.clear();
    updateStatus();
  }

  function beamBrief() {
    if (source?.beamBrief) return copy(source.beamBrief);
    const spec = source?.pointSource?.brief ?? (source?.interfaceSearch && source.interfaceBrief);
    if (!spec || !source.composition) return null;
    const anchors = source.composition.anchors;
    const drive = anchors.find(a => a.role === "input");
    const out = anchors.find(a => a.role === "output");
    if (!drive || !out) return null;
    const limits = ["stroke", "ratio", "tolerance", "max_force", "max_stress", "max_drift",
      "min_cross", "min_z", "min_cross_n_mm", "min_z_n_mm", "max_travel_n_mm", "max_rotation_deg"];
    return {version: 1, direction: "same", input_id: drive.id, output_id: out.id,
      input_axis: drive.force_axis, output_axis: out.motion_axis,
      mounts: anchors.filter(a => a.role === "mount").map(a => a.id),
      ...Object.fromEntries(limits.map(key => [key, spec[key]]))};
  }

  function linkState() {
    if (!source?.pointSource) return "";
    const shape = comp => geometryKey({...comp, modules: comp.modules.map(m => {
      const parameters = {...m.parameters};
      if (m.module_id === "fixed_guided_blade") delete parameters.thickness_mm;
      if (m.module_id === "notch_hinge") delete parameters.notch_thickness_mm;
      return {...m, parameters};
    })});
    if (shape(state.composition) !== shape(source.composition)) return "Independent geometry · original brief retained";
    if (source.settings?.analysis?.realizedProcess && source.settings.analysis.realizedProcess !== state.realizedProcess)
      return "Process changed · recheck manufacturing limits";
    if (comparisonNeeded()) return "Linked thickness edit · recheck required";
    if (source.search) return "Guide proposal · " + source.pointSource.name + " · " +
      source.search.objective + " · seed " + source.search.seed + " · budget " + source.search.budget;
    return "Original Point geometry";
  }

  function capture() {
    return copy({
      composition: state.composition, source, beamBrief: beamBrief(), linkState: linkState(), reference: stageReference.capture(), settings: settings(),
      interfaceBrief: interfaceEditor.save(), analysis: {history, archived},
      forceStudy: forceDesign.capture(),
    });
  }

  function record(name, inputs, result, composition = state.composition) {
    history[name] = copy({inputs, result});
    checked.set(name, geometryKey(composition));
    if (name === "validation") {
      if (source && !comparisonNeeded() &&
          (source.analysis?.validation?.inputs?.payload_kg ?? inputs.payload_kg) === inputs.payload_kg) {
        source.analysis ??= {};
        source.analysis.validation = history.validation;
      }
      updateStatus();
    }
  }

  function hasTransferredChecks() {
    return !!(source?.reference || source?.pointSource || source?.interfaceSearch);
  }

  function comparisonNeeded() {
    return !!source && (geometryKey() !== geometryKey(source.composition));
  }

  function validationPayload() {
    const value = document.getElementById("modal-payload-kg").valueAsNumber;
    return Number.isFinite(value) && value >= 0 ? value : 0.5;
  }

  function validationCurrent() {
    return checked.get("validation") === geometryKey() &&
      history.validation?.inputs?.payload_kg === validationPayload() &&
      history.validation?.inputs?.process === state.realizedProcess &&
      JSON.stringify(history.validation?.inputs?.limits) === JSON.stringify(processLimits(state.realizedProcess));
  }

  function updateStatus() {
    syncProcessLimits();
    const label = document.getElementById("stage-project-status");
    if (label && stageReference.active()) {
      label.textContent = comparisonNeeded() ? "Edited · original checks need review" : "Original stage retained";
    }
    const validationStatus = document.getElementById("project-validation-status");
    validationStatus.hidden = !(history.validation || archived.validation) || validationCurrent();
  }

  function describe() {
    const changed = comparisonNeeded();
    const briefEdited = !!source && JSON.stringify(source.interfaceBrief) !== JSON.stringify(interfaceEditor.save());
    const metrics = [{label: "Builder validation", value: validationCurrent() ? "Current geometry" :
      history.validation || archived.validation ? "Historical · rerun validation" : "Awaiting validation"}];
    if (source?.reference?.path) {
      metrics.push({label: "Original plate", value: "Contour and actuator pockets retained"},
        {label: "Stage checks", value: source.reference.tuning
          ? "Plate comparison supports linked thickness changes. Landings, outline and actuator definitions remain source geometry."
          : "Only the reference drawing and its stage settings transfer."});
    }
    if (source?.pointSource || source?.interfaceSearch) {
      metrics.push({label: "Source checks", value: "Point and beam estimates describe the source. Plate fit and stiffness checks require a new model."});
    }
    if (briefEdited) metrics.push({label: "Interfaces", value: "Brief edited"});
    const records = Object.keys({...archived, ...history}).length;
    if (records) metrics.push({label: "Saved analyses", value: `${records} check records`});
    return {
      name: state.composition.label || source?.reference?.name || "Freeform design",
      status: changed ? hasTransferredChecks() ? "Edited · source checks need review" :
        "Edited" : briefEdited ? "Brief edited" : source ? "Source retained" : "Editable composition",
      metrics,
    };
  }

  function forkSource() {
    if (!source) return null;
    return copy({
      composition: source.composition, source, reference: source.reference,
      settings: source.settings, interfaceBrief: source.interfaceBrief, analysis: {archived: source.analysis ?? {}},
    });
  }

  async function restore(data) {
    if (!object(data)) throw new Error("The project is missing Freeform data.");
    checkComposition(data.composition);
    checkReference(data.reference);
    if (data.source != null) {
      if (!object(data.source) || !sourceKinds.includes(data.source.kind)) throw new Error("The Freeform source is invalid.");
      checkComposition(data.source.composition);
      const brief = data.source.beamBrief;
      if (brief != null && (!object(brief) || !Array.isArray(brief.mounts) ||
          !brief.mounts.every(validId) || !validId(brief.input_id) || !validId(brief.output_id))) {
        throw new Error("Invalid Freeform brief. Check the named ports.");
      }
      checkReference(data.source.reference);
    }

    const project = copy(data);
    _loadCompositionIntoState(project.composition, {deferChecks: true});
    source = project.source ?? null;
    stageReference.restore(project.reference);
    interfaceEditor.restore(project.interfaceBrief);
    freeformTune.restore(project.settings?.tuning);
    forceDesign.restore(project.forceStudy);
    restoreAnalysis(project.settings?.analysis);
    const records = {...project.analysis?.archived, ...project.analysis?.history};
    archived = Object.fromEntries(checkNames.filter(key => object(records[key])).map(key => [key, records[key]]));
    state.nextGroupCounter = nextSerial(state.composition.groups.map(group => group.id));
    nextInstanceCounter = nextSerial(state.composition.modules.map(module => module.instance_id));
    updateStatus();
    sizeViewport();
    redraw();
    renderRightPane();
    if (state.composition.modules.length) {
      schedulePrbm();
      if (!stageReference.editable() || state.composition.anchors.some(anchor => anchor.role === "input")) {
        runValidate().catch(error => console.warn("Validation failed:", error));
      }
    }
  }

  function setThickness(instanceId, mm) {
    if (!Number.isFinite(mm) || mm <= 0) throw new Error("Enter a positive thickness in millimetres.");
    const coupled = stageReference.source()?.coupled ?? source?.reference?.coupled ?? [];
    const ids = new Set([instanceId]);
    let size;
    do {
      size = ids.size;
      for (const group of coupled) {
        if (group.some(id => ids.has(id))) group.forEach(id => ids.add(id));
      }
    } while (ids.size > size);
    const modules = state.composition.modules.filter(module => ids.has(module.instance_id));
    const gauge = module => module.module_id === "fixed_guided_blade" ? "thickness_mm" :
      module.module_id === "notch_hinge" ? "notch_thickness_mm" : null;
    if (!modules.length || modules.length !== ids.size || modules.some(module => !gauge(module))) {
      throw new Error("The selected flexure or a linked partner is missing.");
    }
    const locked = new Set(freeformTune.save().locked);
    if (modules.some(module => locked.has(module.instance_id))) throw new Error("Unlock the linked flexures in Tune flexures before editing.");
    if (modules.every(module => module.parameters[gauge(module)] === mm)) return false;
    pushHistory();
    for (const module of modules) module.parameters[gauge(module)] = mm;
    state.editJustHappened = true;
    _afterHistoryRestore();
    return true;
  }

  function drawMap(map, select) {
    return freeformTune.drawFlexureMap(map, "Select a flexure to edit", (id, hit) => {
      hit.onclick = () => select(id);
    });
  }

  function toggleLock(id) {
    const tuning = freeformTune.save();
    const ids = new Set(tuning.locked);
    if (!ids.delete(id)) ids.add(id);
    freeformTune.restore({...tuning, locked: [...ids]});
  }

  function register() {
    document.getElementById("modal-payload-kg").addEventListener("input", updateStatus);
    flexureWorkspace.registerProject({capture, restore, describe, forkSource, setThickness, toggleLock, drawMap});
  }

  return {register, checkImport, rememberSource, reset, beamBrief, record, geometryKey, updateStatus, validationPayload};
})();
