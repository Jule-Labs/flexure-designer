"use strict";

const id = (name) => document.getElementById(name);
const form = id("stage-form");
const geometry = id("stage-geometry");
const opposite = {top: "bottom", bottom: "top", left: "right", right: "left"};
const horizontalFace = (face) => face === "top" || face === "bottom";
const title = (word) => word.charAt(0).toUpperCase() + word.slice(1);
const sameSpec = (first, second) => JSON.stringify(first) === JSON.stringify(second);
const fmt = new Intl.NumberFormat(undefined, {maximumFractionDigits: 3});
const projectFormat = "flexure-designer-stage";
const minRatio = 0.05;
const maxRatio = 100;

const metrics = {
  ratio: {label: "Motion ratio"},
  stack_side: {label: "Transverse seat motion", unit: "µm"},
  seat_skew: {label: "Seat gap variation", unit: "µm"},
  input_mm: {label: "Input displacement", unit: "mm"},
  force: {label: "Drive force", unit: "N"},
  input_side_um: {label: "Drive point lateral motion", unit: "µm"},
  rotation: {label: "Rotational stiffness", unit: "N·m/rad"},
  cross: {label: "Cross-axis stiffness ratio", unit: "×"},
  z: {label: "Out-of-plane stiffness ratio", unit: "×"},
  drift: {label: "Worst lateral drift", unit: "%"},
  tilt: {label: "Face tilt", unit: "µrad"},
  bow: {label: "Face bow", unit: "µm"},
  spread: {label: "Loaded travel spread", unit: "µm/N"},
  stress: {label: "Peak stress", unit: "MPa"},
};

const guidedPairSettings = {family: "inclined", orientation: "explore", pair_seats: "auto", drive: "piezo", height: 60,
  stack_length: 30, stroke: 0.02, ratio: 0.5, max_force: 100, max_spread: 25, max_stack_side: 2, max_seat_skew: 1};

const rotationSettings = {...guidedPairSettings, pair_path: "crank", crank_direction: "auto",
  pair_seats: "guided", min_rotation: 1500};

const automaticRailSettings = {...rotationSettings, family: "auto", pair_path: "auto", pair_seats: "auto"};

const presetSettings = {
  autoRail: automaticRailSettings,
  autoRail3: {...automaticRailSettings, ratio: 1 / 3},
  railStiffness: {...rotationSettings, orientation: "standard", stack_angle: 67},
  railStiffness3: {...rotationSettings, ratio: 1 / 3},
  loadedPair: {...rotationSettings, ratio: 1 / 3, payload_n: 0.1, mismatch_pct: 0.2, max_seat_rotation: 0.1},
  guide: {stroke: 0.1, ratio: 1, max_spread: 10, max_force: 30, min_z: 0.5},
  loaded: {max_spread: 25},
  inputSupport: {height: 80, depth: 12, ratio: 20},
  boundedInput: {family: "single", interfaces: {
    mode: "bounded", dx: 8, dy: 0, angle: 0, contacts: [{x: 69, y: 8, rx: null, ry: null}],
    keepouts: [{x: 69, y: 8, width: 1, height: 1}],
  }},
  angledArms: {family: "mirror", orientation: "explore", max_spread: 25},
  guidedPair: guidedPairSettings,
  crankAmplifier: {...guidedPairSettings, pair_path: "crank", pair_seats: "guided", ratio: 1 / 3},
  pairedCrank: {...guidedPairSettings, pair_path: "auto", pair_seats: "guided", orientation: "standard", stack_angle: 67},
  inclinedPair: {family: "inclined", orientation: "explore", drive: "piezo", height: 60, stack_length: 30,
    stroke: 0.02, ratio: 0.5, max_force: 100, max_spread: 25},
  reducer: {},
  piezo: {drive: "piezo", stroke: 0.02, ratio: 1, max_spread: 10, max_force: 100},
  piezoReducer: {drive: "piezo", stroke: 0.02, ratio: 15, max_force: 100},
  autoAmplifier: {drive: "piezo", height: 72, stroke: 0.02, ratio: 1 / 3, max_force: 100, max_spread: 50, max_seat_skew: 1},
  axialAmplifier: {family: "mirror", drive: "piezo", stroke: 0.02, ratio: 1 / 3, max_force: 100},
  transverseAmplifier: {family: "transverse", drive: "piezo", height: 60, stack_length: 30, stroke: 0.02, ratio: 1 / 2, max_force: 100, max_spread: 40, max_seat_skew: 1},
  cascadedReducer: {family: "double", width: 180, height: 76, depth: 6, stroke: 0.2, ratio: 30},
  nestedGuide: {family: "guide", guidance: "nested", height: 60, stroke: 0.5, ratio: 1, max_force: 30, max_spread: 25},
};

const state = {
  defaults: null, draft: null, evaluated: null, result: null, selected: null,
  searchRequest: null, checkRequest: null, checks: new Map(), stockChecks: new WeakMap(),
  stockSelections: new WeakMap(), stockRestore: null,
  projectArchive: null,
  zoom: 1, panX: 0, panY: 0, deformation: false, drag: null,
};

function element(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  node.append(...children);
  return node;
}

function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  node.append(...children);
  return node;
}

function number(value, unit = "") {
  if (!Number.isFinite(value)) return "—";
  if (value !== 0 && Math.abs(value) < 1e-7) return "≈0" + (unit ? " " + unit : "");
  const formatted = value !== 0 && Math.abs(value) < 0.001 ? value.toExponential(2) : fmt.format(value);
  return unit && ![":1", "×"].includes(unit) ? formatted + " " + unit : formatted + unit;
}

function motionRatio(value) {
  if (!Number.isFinite(value) || value === 0) return "—";
  const magnitude = Math.abs(value);
  const shown = magnitude < 1 ? number(1 / magnitude, "×") : number(magnitude, ":1");
  return value < 0 ? shown + " (reversed)" : shown;
}

function displayedMetric(key, value) {
  return key === "ratio" ? motionRatio(value) : number(value, metrics[key].unit);
}

function setStatus(name, message = "", error = false) {
  const node = id(name);
  node.textContent = message;
  node.classList.toggle("error", error);
}

function toast(message, error = false) {
  setStatus("toast", message, error);
  id("toast").hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { id("toast").hidden = true; }, 5000);
}

function addRow(parent, ...inputs) {
  parent.append(inputs.length === 1 ? inputs[0] : element("div", {class: "field-pair"}, ...inputs));
}

function numericField(name, label, unit, min, max = null) {
  const input = element("input", {type: "number", name, step: "any", min, required: "", class: "has-unit"});
  if (max !== null) input.max = max;
  if (unit.length > 4) input.classList.add("stage-unit-wide");
  const fieldLabel = element("span", {class: "field-label"}, label);
  const suffix = element("span", {class: "field-unit"}, unit);
  return element("label", {class: "field"}, fieldLabel, element("span", {class: "field-box"}, input, suffix));
}

function selectField(name, label, options) {
  const select = element("select", {name}, ...Object.entries(options).map(([value, name]) =>
    element("option", {value}, name)));
  return element("label", {class: "field"}, element("span", {class: "field-label"}, label),
    element("span", {class: "field-box"}, select));
}

function fieldset(legend, attributes = {}) {
  return element("fieldset", {class: "stage-group", ...attributes}, element("legend", {}, legend));
}

function buildFields() {
  const fields = id("stage-fields");
  const preset = selectField("preset", "Start from an example", {custom: "Custom settings"});
  const group = (label, choices) => preset.querySelector("select").append(
    element("optgroup", {label}, ...Object.entries(choices).map(([value, name]) =>
      element("option", {value}, name))));
  group("Automatic search", {
    autoRail: "Stiff output rail · 2×", autoRail3: "Stiff output rail · 3×",
    autoAmplifier: "Automatic piezo search · 3×",
  });
  group("Compare paired piezos", {
    marginRail: "Open slotted plate · 3× with neck allowance",
    loadedPair: "Centre load and unequal strokes · 3×",
    railStiffness: "Resist rail rotation · 2×", railStiffness3: "Resist rail rotation · 3×",
    guidedPair: "Compare piezo seats · 2×", pairedCrank: "Compare piezo transmissions · 2×",
    inclinedPair: "Explore paired piezos · 2×", crankAmplifier: "Guided piezo cranks · 3×",
  });
  group("Guides and reducers", {
    guide: "Direct guide · 1:1", nestedGuide: "Nested direct guide · 1:1", piezo: "Internal piezo · 1:1",
    loaded: "End-guided reducer · 15:1", reducer: "Folded reducer · 15:1", piezoReducer: "Piezo reducer · 15:1",
    inputSupport: "External drive · 20:1", boundedInput: "Move around a keep-out · 15:1",
    angledArms: "Explore arm angles · 15:1", cascadedReducer: "Cascaded reducer · 30:1",
  });
  group("Single piezo amplifiers", {
    axialAmplifier: "Axial piezo amplifier · 3×", transverseAmplifier: "Transverse piezo amplifier · 2×",
  });
  fields.prepend(preset);
  const plate = fieldset("Plate");
  addRow(plate, numericField("width", "Width", "mm", 35, 250), numericField("height", "Height", "mm", 35, 250));
  addRow(plate, numericField("depth", "Thickness", "mm", 1, 12), numericField("min_web", "Min. flexure thickness", "mm", 0.15, 0.6));

  const motion = fieldset("Drive and motion");
  addRow(motion, selectField("drive", "Drive type", {external: "External", piezo: "Piezo stack"}),
    numericField("stroke", "Drive stroke", "mm", 0.001, 2));
  addRow(motion, selectField("motion_mode", "Motion", {reduction: "Reduction", direct: "Direct", amplification: "Amplification"}),
    numericField("ratio", "Target ratio", ":1", 1, maxRatio));
  motion.append(element("p", {class: "stage-target", id: "target-travel"}));

  const stack = fieldset("Piezo stack", {id: "stack-fields", hidden: ""});
  addRow(stack, numericField("stack_length", "Length", "mm", 1, 200), numericField("stack_width", "Width", "mm", 1, 100));
  addRow(stack, numericField("stack_k", "Stiffness", "N/mm", 0, 1e8), numericField("preload", "Preload", "N", 0, 10000));
  addRow(stack, numericField("max_seat_skew", "Max. seat gap variation (0 disables)", "µm", 0, 1e5));
  addRow(stack, numericField("max_seat_rotation", "Max. relative seat tilt (0 disables)", "mrad", 0, 1e4));
  stack.append(element("p", {class: "stage-field-hint"},
    "The ratio uses actual stack travel under load. The models assume balanced preload and estimate incremental motion and force."));

  const architecture = fieldset("Mechanism");
  addRow(architecture, selectField("family", "Transmission", {
    auto: "Automatic", guide: "Direct guide", single: "Single folded branch", mirror: "Mirrored folded branches",
    inclined: "Paired piezos", transverse: "Transverse piezo", cascade: "Cascaded levers", double: "Four serial levers",
  }));
  addRow(architecture, selectField("guidance", "Guidance", {auto: "Automatic", straight: "Straight", nested: "Nested folded"}));

  addRow(architecture, selectField("orientation", "Orientation", {
    standard: "Standard", explore: "Explore angles", fixed: "Set angles",
  }));
  const arms = element("div", {id: "arm-angles"});
  addRow(arms, numericField("input_angle", "Input arm", "°", -12, 12), numericField("return_angle", "Return arm", "°", -12, 12));
  arms.append(element("p", {class: "stage-field-hint"}, "Positive angles raise the outer tips toward the moving face. Both sides and all banks share these angles."));
  const pair = element("div", {id: "pair-settings"});
  addRow(pair, selectField("pair_path", "Rail transmission", {
    straight: "Straight to rail", crank: "Pivoted levers", auto: "Compare straight and pivoted",
  }));
  addRow(pair, selectField("crank_direction", "Pivoted drive direction", {
    auto: "Compare inward and outward", inward: "Inward · toward center", outward: "Outward · toward edges",
  }));
  pair.append(element("p", {id: "pair-path-hint", class: "stage-field-hint", hidden: ""}));
  addRow(pair, selectField("pair_seats", "Paired stack seats", {
    auto: "Compare direct and guided", guided: "Guided seats", direct: "Direct seats",
  }));
  addRow(pair, numericField("stack_angle", "Stack angle", "°", 0, 75), numericField("mismatch_pct", "B stroke loss", "%", 0, 20));
  addRow(pair, numericField("max_stack_side", "Max. transverse seat motion (0 disables)", "µm", 0, 1e5));
  pair.append(element("p", {id: "guide-hint", class: "stage-field-hint"},
    "Each guided seat travels along its stack on two blades. Guided seats need at least 25°."));
  pair.append(element("p", {class: "stage-field-hint"}, "Angles start along output travel. Each stack has the specified stiffness, preload and force limit. B loses the given fraction of free expansion. Gain uses mean axial extension."));
  architecture.append(arms, pair, element("p", {id: "angle-hint", class: "stage-field-hint"}));

  const limits = fieldset("Search limits");
  addRow(limits, numericField("tolerance", "Ratio tolerance", "%", 0.1, 50), numericField("max_force", "Max. drive force", "N", 0, 1e6));
  addRow(limits, numericField("min_cross", "Min. cross stiffness ratio", "×", 0, 1e6),
    numericField("min_z", "Min. Z stiffness ratio", "×", 0, 1e6));
  addRow(limits, numericField("max_drift", "Max. rail drift", "%", 0, 100), numericField("max_stress", "Max. stress", "MPa", 1));
  const driveDrift = numericField("max_input_drift", "Max. drive point lateral motion", "%", 0, 100);
  driveDrift.append(element("small", {class: "stage-field-hint"}, "Percentage of external drive stroke. Set to 0 to skip the motion limit. Input support is always checked."));
  addRow(limits, driveDrift);
  addRow(limits, numericField("max_tilt", "Max. face tilt", "µrad", 0, 1e6), numericField("max_bow", "Max. face bow", "µm", 0, 1e5));
  addRow(limits, numericField("min_rotation", "Min. rotational stiffness (0 disables)", "N·m/rad", 0, 1e9));
  limits.append(element("p", {class: "stage-field-hint"},
    "In-plane rotation under opposing forces at 12.5% and 87.5% of the rail. Piezo commands stay fixed and the stacks can compress. External drives are free."));
  addRow(limits, numericField("max_spread", "Max. loaded spread", "µm/N", 0, 1e6));
  addRow(limits, numericField("payload_n", "Centre load toward fixed face", "N", 0, 1e5));
  limits.append(element("p", {class: "stage-field-hint"},
    "Slotted plates check the centre load and seat tilt at both drive commands. The beam shortlist and open plate omit this case."));
  limits.append(element("p", {class: "stage-field-hint"},
    "Set spread to 0 to turn off this limit. Spread is the worst peak-to-peak travel difference from three separate 1 N loads at 12.5%, 50% and 87.5% of the span with the drive free."));
  limits.append(element("p", {class: "stage-field-hint"}, "Stiffness ratios compare stiffness across and out of the plate to stiffness along travel."));
  const details = element("details", {}, element("summary", {}, "Search limits"), limits);
  fields.append(plate, motion, stack, architecture, details);

  const overlay = element("label", {class: "stage-overlay-toggle", id: "deformation-toggle", hidden: ""},
    element("input", {type: "checkbox", id: "show-deformation"}), element("span", {id: "deformation-label"}, "Beam deformation"));
  id("stage-drawing").append(overlay);
  id("legend-crank").after(element("span", {id: "legend-link", hidden: ""},
    element("i", {class: "swatch rail-link"}), " Rail link"));
  const trace = element("button", {type: "button", class: "button", id: "trace-stage", hidden: "",
    title: "Open Freeform with a locked, full-scale reference. Only the parts you add are analyzed."},
    "Trace in Freeform");
  trace.addEventListener("click", traceStage);
  const edit = element("button", {type: "button", class: "button", id: "edit-stage", hidden: "",
    title: "Copy the bodies and links into a new editable Freeform design."}, "Edit in Freeform");
  edit.addEventListener("click", () => editStage());
  id("stage-copy-actions").append(edit, trace);
  id("alternatives-placeholder").after(element("p", {class: "stage-search-note", id: "search-note", hidden: ""}));
}

function writeInputs() {
  const {draft} = state;
  for (const [key, value] of Object.entries(draft)) {
    if (key !== "ratio" && form.elements.namedItem(key)) form.elements.namedItem(key).value = value;
  }
  const {motion_mode: mode, ratio} = form.elements;
  mode.value = draft.ratio === 1 ? "direct" : draft.ratio < 1 ? "amplification" : "reduction";
  ratio.value = draft.ratio === null ? "" : Number(
    (mode.value === "amplification" ? 1 / draft.ratio : draft.ratio).toPrecision(12));
  form.elements.fixed_face.value = draft.fixed;
  refreshSetup();
}

function applyStageInterfaces(settings, generateNow) {
  state.searchRequest?.abort();
  state.searchRequest = null;
  state.checkRequest?.abort();
  state.checkRequest = null;
  state.draft.interfaces = settings;
  refreshSetup();
  clearDesigns();
  if (generateNow) generate();
}

function refreshSetup() {
  stageInterfaces.refresh();
  const {draft, defaults} = state;
  const moving = opposite[draft.fixed];
  for (const label of id("face-selector").querySelectorAll(".face-choice")) {
    label.toggleAttribute("data-moving", label.firstElementChild.value === moving);
  }
  id("face-summary").replaceChildren(element("strong", {}, title(draft.fixed)), " fixed · ",
    element("strong", {}, title(moving)), " moving");
  const arrowRotation = {bottom: 0, left: 90, top: 180, right: 270};
  id("face-arrow").setAttribute("transform", "rotate(" + arrowRotation[draft.fixed] + " 50 24)");
  const usingStack = draft.drive === "piezo";
  const driveDrift = form.elements.max_input_drift;
  driveDrift.closest("label").hidden = usingStack;
  if (usingStack && (!driveDrift.validity.valid || draft.max_input_drift === null)) {
    driveDrift.value = draft.max_input_drift = defaults.max_input_drift;
  }
  driveDrift.disabled = usingStack;
  const paired = draft.family === "inclined";
  const explore = draft.orientation === "explore";
  const folded = ["auto", "mirror", "single", "double", "cascade"].includes(draft.family) &&
    !(draft.family === "auto" && draft.ratio === 1);
  const autoPair = usingStack && draft.family === "auto" && draft.guidance !== "nested";
  const allowPair = paired || (autoPair && explore);
  form.elements.guidance.querySelector('[value="nested"]').disabled =
    ["inclined", "transverse", "cascade", "double"].includes(draft.family);
  const orientation = form.elements.orientation;
  orientation.closest("label").hidden = !folded && !paired && !autoPair;
  orientation.options[0].textContent = paired ? "Use stack angle" : "Standard";
  orientation.options[2].disabled = !folded;
  for (const [section, visible] of [["arm-angles", folded && draft.orientation === "fixed"], ["pair-settings", allowPair]]) {
    id(section).hidden = !visible;
    for (const input of id(section).querySelectorAll("input, select")) {
      input.disabled = !visible;
      if (!visible && !input.validity.valid) input.value = draft[input.name] = defaults[input.name];
      if (!visible && draft[input.name] === null) input.value = draft[input.name] = defaults[input.name];
    }
  }
  const crankOnly = draft.pair_path === "crank";
  const seats = form.elements.pair_seats;
  if (allowPair && crankOnly) seats.value = draft.pair_seats = "guided";
  for (const option of seats.options) option.disabled = crankOnly && option.value !== "guided";
  const direction = form.elements.crank_direction;
  const showDirection = allowPair && draft.pair_path !== "straight" && draft.pair_seats !== "direct";
  direction.closest("label").hidden = !showDirection;
  direction.disabled = !showDirection;
  const pathHint = id("pair-path-hint");
  pathHint.hidden = draft.pair_path === "straight";
  pathHint.textContent = draft.pair_path === "auto" && draft.pair_seats === "direct"
    ? "Choose guided seats or compare seat types to include pivoted levers in the search."
    : "Pivoted levers use guided seats and stack angles from 45° to 75°.";
  id("guide-hint").hidden = draft.pair_seats === "direct";
  form.elements.stack_angle.closest("label").firstElementChild.textContent = explore ? "Seed angle" : "Stack angle";
  id("angle-hint").textContent = [
    explore && folded ? "Search input and return angles independently, including horizontal arms." : "",
    explore && allowPair ? "Explore feasible stack inclinations around the target gain and seed angle." : "",
  ].filter(Boolean).join(" ");
  id("angle-hint").hidden = !id("angle-hint").textContent;
  const {motion_mode: mode, ratio, stroke} = form.elements;
  const amplifying = mode.value === "amplification";
  ratio.max = amplifying ? 1 / minRatio : maxRatio;
  ratio.disabled = mode.value === "direct";
  ratio.nextElementSibling.textContent = amplifying ? "×" : ":1";
  ratio.closest("label").firstElementChild.textContent = amplifying ? "Target gain" : "Target ratio";
  const target = id("target-travel");
  target.hidden = !draft.ratio || !draft.stroke || !ratio.validity.valid || !stroke.validity.valid;
  target.replaceChildren(
    usingStack ? "Ideal travel at free expansion" : "Target mean travel",
    element("strong", {}, number(1000 * draft.stroke * (paired ? 1 - draft.mismatch_pct / 200 : 1) / draft.ratio, "µm")),
  );
  id("stack-fields").hidden = !usingStack;
  id("stack-fields").disabled = !usingStack;
  form.elements.stroke.closest("label").firstElementChild.textContent = usingStack ? "Free expansion" : "Drive stroke";
  form.elements.max_force.closest("label").firstElementChild.textContent = usingStack ? "Max. incremental force" : "Max. drive force";
  form.elements.preset.value = Object.keys(presetSettings).find((key) =>
    sameSpec({...defaults, ...presetSettings[key]}, draft)) ?? "custom";
}

function readInput(event) {
  const {name, type, value, valueAsNumber} = event.target;
  if (!state.draft || !name) return;
  if (name === "preset") {
    if (value === "custom") return;
    if (value === "marginRail") {
      openMarginExample();
      return;
    }
    state.draft = {...state.defaults, ...presetSettings[value]};
    writeInputs();
  } else if (name === "fixed_face") {
    if (horizontalFace(state.draft.fixed) !== horizontalFace(value)) {
      [state.draft.width, state.draft.height] = [state.draft.height, state.draft.width];
    }
    state.draft.fixed = value;
    refreshSetup();
    form.elements.width.value = state.draft.width;
    form.elements.height.value = state.draft.height;
  } else if (name === "motion_mode" || name === "ratio") {
    const {motion_mode: mode, ratio} = form.elements;
    if (mode.value === "direct") ratio.value = 1;
    else if (name === "motion_mode" && ratio.valueAsNumber === 1) ratio.value = 2;
    const factor = ratio.valueAsNumber;
    state.draft.ratio = Number.isFinite(factor) && factor > 0 ?
      (mode.value === "amplification" ? 1 / factor : factor) : null;
    if (mode.value === "direct" && state.draft.family === "auto" && state.draft.orientation === "fixed") {
      form.elements.orientation.value = state.draft.orientation = "standard";
    }
    refreshSetup();
  } else if (Object.hasOwn(state.draft, name)) {
    if (name === "pair_path" && state.draft.pair_path === "straight" && value !== "straight") {
      form.elements.crank_direction.value = state.draft.crank_direction = "auto";
    }
    state.draft[name] = type === "number" ? (Number.isFinite(valueAsNumber) ? valueAsNumber : null) : value;
    if (name === "drive" && value === "external" && ["transverse", "inclined"].includes(state.draft.family)) {
      form.elements.family.value = state.draft.family = "auto";
    }
    if (name === "family") {
      if (["inclined", "transverse"].includes(value)) form.elements.drive.value = state.draft.drive = "piezo";
      if (["inclined", "transverse", "cascade", "double"].includes(value) && state.draft.guidance === "nested") {
        form.elements.guidance.value = state.draft.guidance = "auto";
      }
      if (["guide", "transverse"].includes(value) || (value === "inclined" && state.draft.orientation === "fixed")) {
        form.elements.orientation.value = state.draft.orientation = "standard";
      }
    }
    refreshSetup();
  }
  state.searchRequest?.abort();
  state.searchRequest = null;
  state.checkRequest?.abort();
  state.checkRequest = null;
  clearDesigns();
}

function clearDesigns() {
  state.projectArchive = null;
  state.result = null;
  state.evaluated = null;
  state.selected = null;
  state.checks.clear();
  resetZoom();
  renderActions();
  renderResults();
}

function candidate() {
  return state.result?.candidates.find((design) => design.id === state.selected);
}

function renderActions() {
  id("stock-stage").disabled = !candidate() || !!state.searchRequest || !!state.checkRequest || !!state.stockRestore;
  id("generate-button").disabled = !!state.searchRequest || !state.defaults;
  id("save-button").disabled = !state.defaults || !!state.stockRestore;
  id("load-button").disabled = !state.defaults;
  id("download-results").disabled = !state.result || !!state.stockRestore;
  id("crosscheck-button").disabled = !candidate() || !!state.searchRequest || !!state.checkRequest;
  id("check-ranked").disabled = !state.checkRequest &&
    (!!state.searchRequest || !state.result?.candidates.some(c => !c.failed.length));
  id("check-ranked").textContent = state.checkRequest ? "Stop checking" : "Find first plate match";
  if (state.searchRequest) setStatus("stage-status", "Evaluating stage layouts…");
  else if (state.result) setStatus("stage-status", state.result.candidates.length ?
    "Compared " + state.result.candidates.length + " designs." : "No stage layout fit these settings.");
  else setStatus("stage-status");
}

async function request(path, body, signal) {
  const options = body === undefined ? {signal} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body), signal,
  };
  const response = await fetch("/api/stage/" + path, options);
  const payload = await response.json();
  if (!response.ok) {
    const message = typeof payload.detail === "string" ? payload.detail : "Request failed (" + response.status + ").";
    throw new Error(message);
  }
  return payload;
}

async function generate(preferredId = null) {
  for (const control of form.querySelectorAll("input, select")) {
    if (!control.validity.valid && !control.disabled) {
      const details = control.closest("details");
      if (details) details.open = true;
      control.reportValidity();
      return;
    }
  }
  state.searchRequest?.abort();
  state.checkRequest?.abort();
  state.checkRequest = null;
  const controller = new AbortController();
  state.searchRequest = controller;
  const spec = structuredClone(state.draft);
  renderActions();
  let error;
  try {
    const result = await request("search", spec, controller.signal);
    if (state.searchRequest !== controller) return;
    state.evaluated = spec;
    state.result = result;
    state.projectArchive = null;
    state.checks.clear();
    const restored = result.candidates.find((item) => item.id === preferredId);
    state.selected = restored?.id ?? result.candidates[0]?.id ?? null;
    if (preferredId && !restored) toast("Saved design is no longer shortlisted. Showing the highest ranked result.");
    resetZoom();
    renderResults();
  } catch (failure) {
    error = failure;
  } finally {
    if (state.searchRequest === controller) {
      state.searchRequest = null;
      renderActions();
      if (error) setStatus("stage-status", "Could not generate designs. " + error.message, true);
    }
  }
}

function statusBadge(failed) {
  return element("span", {class: "row-status " + (failed.length ? "fails" : "candidate")},
    element("i", {class: "status-dot", "aria-hidden": "true"}), failed.length ? "Outside limits" : "Within beam limits");
}

function failureList(failed) {
  return failed.map((key) => metrics[key]?.label ?? key).join(", ");
}

function designDimensions(design) {
  const length = design.dimensions?.["Guide length"];
  const web = design.dimensions?.["Guide web"];
  return Number.isFinite(length) && Number.isFinite(web) ?
    "Guide " + number(length) + " × " + number(web, "mm") : "";
}

function topology(design) {
  const architecture = design.architecture;
  if (!architecture) return "";
  const {guide, branches, banks} = architecture;
  return [
    guide,
    design.family === "crank" ? title(design.architecture.direction) + " cranks" : "",
    branches ? branches + (branches === 1 ? " branch" : " branches") : "",
    banks ? banks + (banks === 1 ? " lever bank" : " lever banks") : "",
  ].filter(Boolean).join(" · ");
}

function makeNotes(notes) {
  return element("ul", {class: "stage-note-list"}, ...notes.map((note) => element("li", {}, note)));
}

function selectDesign(design, focusTable = true) {
  if (state.selected === design.id) return;
  state.checkRequest?.abort();
  state.checkRequest = null;
  state.selected = design.id;
  resetZoom();
  renderResults();
  if (focusTable) id("alternatives-body").querySelector('[aria-pressed="true"]')?.focus({preventScroll: true});
  renderActions();
}

function plateStatus(design) {
  const checked = state.checks.get(design.id);
  if (!checked) return "";
  if (!checked.converged) return "Mesh disagreement";
  return (checked.failed.length ? "Outside plate limits" : "Within plate limits") +
    (checked.provisional ? " · provisional" : "");
}

function renderTable() {
  const result = state.result;
  const hasRows = !!result?.candidates.length;
  id("alternatives-placeholder").hidden = hasRows;
  id("alternatives-placeholder").textContent = result ?
    "No layout could be evaluated. Try changing the plate, ratio or drive." :
    "Generate designs to compare stage layouts.";
  id("alternatives-table").hidden = !hasRows;
  const counts = result ? [result.evaluated + " evaluated", result.tried + " tried"] : [];
  if (result?.evolution) {
    const {generations, structural_trials: trials, architectures} = result.evolution;
    counts.push(architectures + (architectures === 1 ? " topology" : " topologies"),
      generations + (generations === 1 ? " generation" : " generations"),
      trials + (trials === 1 ? " viable structural edit" : " viable structural edits"));
  }
  id("alternative-count").textContent = counts.join(" · ");
  const searchNote = id("search-note");
  searchNote.hidden = !result?.notes.length;
  searchNote.textContent = result?.notes.join(" ") ?? "";
  id("switch-design").hidden = !hasRows;
  if (!hasRows) {
    id("alternatives-body").replaceChildren();
    id("quick-design").replaceChildren();
    return;
  }
  id("quick-design").replaceChildren(...result.candidates.map((item, index) =>
    element("option", {value: item.id},
      (index + 1) + ". " + item.name + " · " + motionRatio(item.beam.ratio) +
      (item.failed.length ? " · Outside beam limits" : "") +
      (plateStatus(item) ? " · " + plateStatus(item) : ""))));
  id("quick-design").value = state.selected;
  const showSeats = result.candidates.some(item => item.beam.stacks);
  const columns = ["Design", "Beam estimate", "Plate check", "Beam ratio", "Mean travel (µm)", "Rotational stiffness (N·m/rad)", "Lateral drift (%)",
    ...(showSeats ? ["Seat motion (µm)", "Seat gap variation (µm)"] : []),
    "Tilt (µrad)", "Bow (µm)", "Loaded spread (µm/N)", "Drive force (N)"];
  id("alternatives-head").replaceChildren(element("tr", {},
    ...columns.map((label) => element("th", {scope: "col"}, label))));
  id("alternatives-body").replaceChildren(...result.candidates.map((design) => {
    const selected = design.id === state.selected;
    const beam = design.beam;
    const button = element("button", {type: "button", class: "row-button", "aria-pressed": selected}, design.name);
    const dimensions = designDimensions(design);
    if (dimensions) button.append(element("span", {class: "stage-design-dimensions"}, dimensions));
    const status = statusBadge(design.failed);
    if (design.failed.length) status.title = failureList(design.failed);
    const measurements = [motionRatio(beam.ratio), number(beam.travel_mm * 1000), number(beam.rotation), number(beam.drift),
      ...(showSeats ? [number(maxSide(beam)), number(beam.seat_skew)] : []),
      number(beam.tilt), number(beam.bow), number(beam.spread), number(beam.force)];
    const row = element("tr", {"data-index": design.id, class: selected ? "selected" : ""},
      element("th", {scope: "row"}, button), element("td", {}, status), element("td", {}, plateStatus(design) || "—"),
      ...measurements.map((value) => element("td", {class: "numeric"}, value)));
    row.addEventListener("click", () => selectDesign(design));
    return row;
  }));
}

function travelSamples(estimate) {
  if (!estimate.samples?.length) return [null, null, null];
  const sorted = [...estimate.samples].sort((a, b) => a.x - b.x);
  return [sorted[0], sorted[Math.floor(sorted.length / 2)], sorted[sorted.length - 1]];
}

function travelLocations(spec) {
  return horizontalFace(spec.fixed) ? ["Left", "Middle", "Right"] : ["Bottom", "Middle", "Top"];
}

function worstLateral(estimate) {
  return estimate.samples?.length ? Math.max(...estimate.samples.map((point) => Math.abs(point.dx))) : null;
}

function renderMeasurements() {
  const design = candidate();
  const panel = id("stage-measurements");
  panel.hidden = !design;
  id("measurements-placeholder").hidden = !!design;
  if (!design) return;

  const beam = design.beam;
  const status = statusBadge(design.failed);
  const travel = travelSamples(beam);
  const locations = travelLocations(state.evaluated);
  const rows = [
    ["Mean travel", number(beam.travel_mm * 1000, "µm")],
    [metrics.ratio.label, motionRatio(beam.ratio)],
    ["Target motion ratio", motionRatio(state.evaluated.ratio)],
    ["Worst rail lateral displacement", number(worstLateral(beam) * 1000, "µm")],
    ...["drift", "tilt", "bow", "force"].map((key) =>
      [metrics[key].label, displayedMetric(key, beam[key])]),
  ];
  if (beam.stacks) rows[rows.length - 1][0] = "Peak force change per stack";
  if (Number.isFinite(beam.input_side_um)) rows.push(
    [metrics.input_side_um.label, displayedMetric("input_side_um", beam.input_side_um)]);
  rows.push([metrics.rotation.label, number(beam.rotation, metrics.rotation.unit)]);
  if (state.evaluated.min_rotation) rows.push(["Required minimum", number(state.evaluated.min_rotation, metrics.rotation.unit)]);
  if (design.stack || beam.stacks) rows.push([metrics.seat_skew.label, number(beam.seat_skew, "µm")]);
  const details = element("details", {class: "results-details"},
    element("summary", {}, "Model details"), metricList(["input_mm", "cross", "z", "stress", "spread"].map((key) =>
      [metrics[key].label, number(beam[key], metrics[key].unit)])));
  if (design.architecture?.origin) details.append(
    element("p", {class: "stage-result-note"}, design.architecture.origin + "."));
  const angles = Object.entries(design.angles ?? {});
  if (angles.length) details.append(metricList(angles.map(([label, value]) => [label, number(value) + "°"])));
  const dimensions = Object.entries(design.dimensions ?? {});
  if (dimensions.length) details.append(metricList(dimensions.map(([label, value]) => [label, number(value, "mm")])));
  if (design.notes?.length) details.append(makeNotes(design.notes));
  panel.replaceChildren(
    status,
    element("p", {class: "stage-result-note"},
      design.failed.length ? "Limits exceeded for " + failureList(design.failed).toLowerCase() + "." :
        "Beam estimate from nine locations along the rail centerline."),
    element("h3", {}, "Travel along the face (µm)"),
    element("dl", {class: "stage-travel-grid"}, ...locations.map((label, index) => element("div", {},
      element("dt", {}, label), element("dd", {}, number(travel[index]?.dy * 1000))))),
    metricList(rows), ...compareLayouts(design), ...stackReadings(beam), details,
    ...(design.architecture?.axis === "x" ? [element("p", {class: "stage-warning"},
      "Gap variation estimates how much the seats tilt relative to one another across the stack width. Flat contact and side loads remain unverified.")] : []),
  );
}

function maxSide(result) {
  return result.stacks ? Math.max(...result.stacks.map(stack => Math.abs(stack.face_side_um))) : null;
}

function compareLayouts(design) {
  if (!design.compare_id) return [];
  const other = state.result.candidates.find(item => item.id === design.compare_id);
  if (!other) return [];
  if (design.family === "crank") {
    const [inward, outward] = design.architecture.direction === "inward" ? [design, other] : [other, design];
    const button = element("button", {type: "button", class: "button stage-seat-compare"},
      "View " + other.architecture.direction + " drive");
    button.addEventListener("click", () => selectDesign(other, false));
    const pair = [inward, outward];
    const row = (label, read) => [label, ...pair.map(item => number(read(item)))];
    const rows = [
      row("Link spacing (mm)", item => item.dimensions["Rail link spacing"]),
      row("Stiffness (N·m/rad)", item => item.beam.rotation),
      row("Travel (µm)", item => item.beam.travel_mm * 1000),
      row("Bow (µm)", item => item.beam.bow),
    ];
    return [comparisonTable("Same lever lengths · beam", "Inward", "Outward", rows), button];
  }
  const [direct, guided] = design.architecture.guided_seats ? [other, design] : [design, other];
  const button = element("button", {type: "button", class: "button stage-seat-compare"},
    "View " + (other.architecture.guided_seats ? "guided" : "direct") + " seats");
  button.addEventListener("click", () => selectDesign(other, false));
  return [
    comparisonTable("Same angle and rail guides · beam", "Direct", "Guided", [
      ["Seat motion (µm)", number(maxSide(direct.beam)), number(maxSide(guided.beam))],
      ["Rail travel (µm)", number(1000 * direct.beam.travel_mm), number(1000 * guided.beam.travel_mm)],
      ["Peak |ΔF| (N)", number(Math.abs(direct.beam.force)), number(Math.abs(guided.beam.force))],
    ]), button,
  ];
}

function stackReadings(result) {
  if (!result.stacks) return [];
  const [a, b] = result.stacks;
  return [
    comparisonTable("Paired drive", "Stack A", "Stack B", [
      ["Axial travel (µm)", number(a.input_mm * 1000), number(b.input_mm * 1000)],
      ["Force change (N)", number(a.force), number(b.force)],
      ["Transverse motion (µm)", number(a.face_side_um), number(b.face_side_um)],
      ["Gap variation (µm)", number(a.seat_skew), number(b.seat_skew)],
    ]),
    element("p", {class: "stage-warning"}, "Transverse motion is measured between face centers. The model applies axial forces only. Side loads and contact remain unverified."),
  ];
}

function metricList(rows) {
  return element("dl", {class: "checks-list"}, ...rows.map(([label, value]) => element("div", {class: "check-row"},
    element("dt", {class: "check-label"}, label), element("dd", {class: "check-value"}, value))));
}

function comparisonTable(caption, leftLabel, rightLabel, rows) {
  const cells = rows.map(([label, before, after]) => element("tr", {},
    element("th", {scope: "row"}, label), element("td", {}, before), element("td", {}, after)));
  return element("table", {class: "stage-check-comparison"},
    element("caption", {}, caption),
    element("thead", {}, element("tr", {}, ...["Measurement", leftLabel, rightLabel].map((label) =>
      element("th", {scope: "col"}, label)))), element("tbody", {}, ...cells));
}

function comparisonRows(before, after, spec) {
  const beamPoints = travelSamples(before);
  const platePoints = travelSamples(after);
  const keys = ["rotation", "drift", "tilt", "bow", "spread", "ratio", "force"];
  if (Number.isFinite(before.input_side_um) || Number.isFinite(after.input_side_um)) keys.push("input_side_um");
  keys.push("cross", "z", "stress");
  return [
    ...travelLocations(spec).map((label, index) => [label + " travel (µm)",
      number(beamPoints[index]?.dy * 1000), number(platePoints[index]?.dy * 1000)]),
    ["Max. rail lateral displacement (µm)", number(worstLateral(before) * 1000), number(worstLateral(after) * 1000)],
    ...(before.stacks ? [["Max. transverse seat motion", number(maxSide(before), "µm"), number(maxSide(after), "µm")]] : []),
    ...(Number.isFinite(before.seat_skew) ? [[metrics.seat_skew.label,
      number(before.seat_skew, "µm"), number(after.seat_skew, "µm")]] : []),
    ...keys.map((key) => [metrics[key].label,
      displayedMetric(key, before[key]), displayedMetric(key, after[key])]),
  ];
}

function loadTable(loads) {
  const headers = ["Span (mm)", "Mean (µm/N)", "Tilt (µrad/N)", "Bow (µm/N)", "Spread (µm/N)"];
  return element("table", {class: "stage-check-comparison stage-load-table"},
    element("thead", {}, element("tr", {}, ...headers.map((header) => element("th", {scope: "col"}, header)))),
    element("tbody", {}, ...loads.map((load) => element("tr", {},
      element("th", {scope: "row"}, number(load.x)),
      ...[load.mean_um, load.tilt, load.bow, load.spread_um].map((value) => element("td", {}, number(value)))))));
}

function loadProfileChart(loads, spec) {
  const series = loads.map((load, index) => ({...load, index})).filter(({profile_um}) =>
    Array.isArray(profile_um) && profile_um.length === 9 && profile_um.every(Number.isFinite));
  if (!series.length) return null;

  const values = series.flatMap(({profile_um}) => profile_um);
  const lower = Math.min(...values);
  const upper = Math.max(...values);
  const padding = (upper - lower || Math.abs(upper) || 1) * 0.1;
  const min = lower - padding;
  const max = upper + padding;
  const plot = {left: 52, right: 225, top: 10, bottom: 86};
  const x = (fraction) => plot.left + fraction * (plot.right - plot.left);
  const y = (value) => plot.bottom - (value - min) / (max - min) * (plot.bottom - plot.top);
  const chart = svg("svg", {
    viewBox: "0 0 240 107", role: "img", "aria-label": "Signed face travel along the rail under each one-newton point load",
  });
  for (const value of [min, (min + max) / 2, max]) {
    chart.append(
      svg("line", {x1: plot.left, x2: plot.right, y1: y(value), y2: y(value), class: "stage-load-grid"}),
      svg("text", {x: plot.left - 5, y: y(value), "text-anchor": "end", "dominant-baseline": "middle"}, number(value)),
    );
  }
  if (min < 0 && max > 0) {
    chart.append(svg("line", {x1: plot.left, x2: plot.right, y1: y(0), y2: y(0), class: "stage-load-zero"}));
  }
  travelLocations(spec).forEach((label, index) => {
    chart.append(svg("text", {x: x(index / 2), y: 102, "text-anchor": "middle"}, label));
  });
  const span = horizontalFace(spec.fixed) ? spec.width : spec.height;
  const legend = element("div", {class: "stage-load-legend", "aria-label": "Load positions along the face"}, "Load at");
  for (const {index, profile_um, x: position} of series) {
    const style = "stage-load-series-" + index;
    const label = number(position / span * 100, "%");
    const points = profile_um.map((value, sample) => [x(sample / 8), y(value)]);
    chart.append(svg("polyline", {class: style, points: points.map((point) => point.join(",")).join(" ")},
      svg("title", {}, "Load at " + label + " of span")));
    legend.append(element("span", {class: style}, element("i", {"aria-hidden": "true"}), label));
  }

  return element("figure", {class: "stage-load-profile"},
    element("figcaption", {}, "Signed face travel (µm)"), chart, legend);
}

function renderCrosscheck() {
  const panel = id("crosscheck-result");
  panel.hidden = true;
  if (state.checkRequest) {
    setStatus("crosscheck-status", "Running plate model…");
    return;
  }
  setStatus("crosscheck-status");
  const design = candidate();
  const checked = state.checks.get(state.selected);
  if (!checked || !design) return;
  panel.hidden = false;
  const status = !checked.converged ? "Plate cross-check incomplete" :
    checked.failed.length ? "Plate estimate outside limits" : "Within available plate limits";
  const statusClass = !checked.converged ? "incomplete" : checked.failed.length ? "fails" :
    checked.provisional ? "provisional" : "";
  panel.replaceChildren(element("div", {class: "verification-summary " + statusClass},
    element("strong", {}, status + (checked.provisional ? " · provisional (browser)" : ""))));
  if (checked.provisional) panel.append(element("p", {class: "stage-warning"}, checked.notes[0]));
  if (checked.failed.length) {
    panel.append(element("p", {class: "stage-result-note"}, "Limits exceeded for " +
      failureList(checked.failed).toLowerCase() + "."));
  }
  if (checked.plate) {
    panel.append(element("p", {class: "stage-result-note"},
      "Mean travel at the outer face is " + number(checked.plate.travel_mm * 1000, "µm") + "."));
    if (state.evaluated.min_rotation) {
      panel.append(element("p", {class: "stage-result-note"},
        "Rotational stiffness is " + number(checked.plate.rotation, "N·m/rad") +
        " against a minimum of " + number(state.evaluated.min_rotation, "N·m/rad") + "."));
    }
    if (checked.plate.convergence?.initial_comparison) panel.append(element("p", {class: "stage-result-note"},
      "The first two meshes disagreed. This result compares the two finest of three meshes."));
    if (!checked.converged) panel.append(element("p", {class: "stage-warning"},
      "The two meshes disagree beyond the refinement limits. Treat these values as provisional."));
    panel.append(...stackReadings(checked.plate));
    if (design.stack || design.stacks?.length) {
      panel.append(element("p", {class: "stage-result-note"},
        "Seat gap variation compares opposite edges of the stack. The beam uses pad rotations. The plate measures both faces on the mesh."));
    }
    const forceDifference = Math.abs(design.beam.force / checked.plate.force - 1);
    if (forceDifference > 0.25) {
      panel.append(element("p", {class: "stage-warning"},
        "Drive force differs by " + Math.round(100 * forceDifference) +
        "% of the plate estimate. Check actuator and preload assumptions."));
    }
    panel.append(comparisonTable("Face motion and limits", "Beam", "Plate",
      comparisonRows(design.beam, checked.plate, state.evaluated)));
    if (checked.plate.loads?.length) {
      const profile = loadProfileChart(checked.plate.loads, state.evaluated);
      panel.append(element("details", {}, element("summary", {}, "Moving-face load tests"),
        element("p", {class: "stage-result-note"},
          "Three separate 1 N loads over 1.6 mm patches at 12.5%, 50% and 87.5% of the span, directed away from the base with the drive free. Spread is the difference between the largest and smallest travel."),
        ...(profile ? [profile] : []),
        loadTable(checked.plate.loads)));
    }
  }
  if (checked.stroke_comparison) {
    const other = checked.stroke_comparison;
    panel.append(element("details", {},
      element("summary", {}, "Unequal stroke sensitivity"),
      element("p", {class: "stage-result-note"}, "Beam estimates on this geometry with different free stroke losses at B. Only the requested case affects ranking."),
      comparisonTable("Stack B stroke loss", number(state.evaluated.mismatch_pct) + "%", number(other.mismatch_pct) + "%",
        comparisonRows(design.beam, other, state.evaluated)),
      ...(other.failed.length ? [element("p", {class: "stage-warning"}, "Alternate extension exceeds limits for " + failureList(other.failed) + ".")] : [])));
  }
  if (checked.sensitivity) {
    panel.append(element("details", {},
      element("summary", {}, "Web thickness sensitivity"),
      element("p", {class: "stage-result-note"}, "Beam estimate with one flexible web thickened by 0.01 mm."),
      comparisonTable("Beam sensitivity", "Nominal", "+0.01 mm",
        comparisonRows(design.beam, checked.sensitivity, state.evaluated))));
  }
  if (checked.contraction) {
    const contraction = checked.contraction;
    panel.append(element("details", {},
      element("summary", {}, "Piezo contraction estimate"),
      element("p", {class: "stage-result-note"}, "The beam model assumes balanced preload and continuous contact."),
      metricList([
        ["Free stroke", number(-state.evaluated.stroke, "mm")],
        ["Mean face travel", number(contraction.travel_mm, "mm")],
        ["Residual force · beam", number(contraction.compression, "N")],
        ["Residual force · linear plate", number(checked.plate?.reverse_compression, "N")],
      ])));
  }
  if (checked.notes?.length) {
    panel.append(element("details", {}, element("summary", {}, "Model notes"), makeNotes(checked.notes)));
  }
}

async function runCrosscheck(ranked = false) {
  if (state.checkRequest) {
    state.checkRequest.abort();
    state.checkRequest = null;
    renderActions();
    renderCrosscheck();
    setStatus("crosscheck-status", "Stopped. The current solver job may finish in the background.");
    return;
  }
  if (!candidate() || !sameSpec(state.draft, state.evaluated)) return;

  const controller = new AbortController();
  state.checkRequest = controller;
  const selection = ranked ? state.result.candidates.filter(c => !c.failed.length) : [candidate()];
  renderActions();
  renderCrosscheck();
  let message = "", errors = [];
  try {
    for (const [index, design] of selection.entries()) {
      if (ranked) setStatus("crosscheck-status", "Checking beam match " + (index + 1) + " of " + selection.length + "…");
      let checked = ranked && state.checks.get(design.id);
      if (!checked) {
        try {
          checked = await request("check", {spec: state.evaluated, id: design.id}, controller.signal);
        } catch (error) {
          if (state.checkRequest !== controller) return;
          errors.push(error.message);
          continue;
        }
        if (state.checkRequest !== controller) return;
        state.checks.set(design.id, checked);
        renderTable();
      }
      if (ranked && checked.converged && !checked.failed.length) {
        state.selected = design.id;
        resetZoom();
        message = "Selected the first ranked design within both sets of limits.";
        break;
      }
    }
    if (ranked && !message) message = "No beam match passed the available plate checks.";
  } finally {
    if (state.checkRequest === controller) {
      state.checkRequest = null;
      renderActions();
      renderResults();
      if (errors.length) message += " " + errors.length + " checks unavailable. " + errors[0];
      if (message) setStatus("crosscheck-status", message.trim(), !!errors.length);
    }
  }
}

function toWorld(spec, x, y) {
  switch (spec.fixed) {
    case "top": return [x, spec.height - y];
    case "left": return [y, x];
    case "right": return [spec.width - y, x];
    default: return [x, y];
  }
}

function edge(spec, side, className) {
  const {width, height} = spec;
  const points = {
    bottom: [0, 0, width, 0], top: [0, height, width, height],
    left: [0, 0, 0, height], right: [width, 0, width, height],
  };
  const [x1, y1, x2, y2] = points[side];
  return svg("line", {x1, y1, x2, y2, class: className});
}

function dimensionCaption(spec, pad) {
  const {width, height} = spec;
  const labelSize = Math.min(width, height) * 0.077;
  const caption = svg("g", {"font-size": labelSize});
  caption.append(
    svg("text", {x: width / 2, y: height + pad * 0.62, "text-anchor": "middle"}, number(width, "mm")),
    svg("text", {
      x: -pad * 0.63, y: height / 2, "text-anchor": "middle",
      transform: "rotate(-90 " + -pad * 0.63 + " " + height / 2 + ")",
    }, number(height, "mm")),
  );
  return caption;
}

function renderBlank() {
  const spec = state.draft;
  const {width, height, fixed} = spec;
  if (!(width >= 35 && height >= 35 && width <= 250 && height <= 250)) return;
  id("drawing-placeholder").hidden = true;
  geometry.removeAttribute("hidden");
  geometry.setAttribute("aria-label", "Plate envelope and direction of face travel");
  const size = Math.min(width, height);
  const pad = 0.2 * size;
  const group = svg("g", {transform: "translate(0 " + height + ") scale(1 -1)"});
  group.append(svg("rect", {width, height, class: "stage-envelope"}),
    edge(spec, fixed, "stage-fixed-line"), edge(spec, opposite[fixed], "stage-moving-line"));
  const span = horizontalFace(fixed) ? width : height;
  const gap = horizontalFace(fixed) ? height : width;
  for (const fraction of [0.2, 0.5, 0.8]) {
    const path = [[0, -0.22], [0, 0.22], [-0.06, 0.15], [0, 0.22], [0.06, 0.15]]
      .map(([dx, dy]) => toWorld(spec, span * fraction + dx * size, gap / 2 + dy * size).join(","));
    group.append(svg("polyline", {points: path.join(" "), stroke: "var(--output)", fill: "none",
      "stroke-width": size * 0.012, "stroke-linecap": "round", "stroke-linejoin": "round"}));
  }
  stageInterfaces.draw(group, spec);
  geometry.replaceChildren(group, dimensionCaption(spec, pad));
  geometry.setAttribute("viewBox", [-pad, -pad, width + 2 * pad, height + 2 * pad].join(" "));
  geometry.removeAttribute("data-zoomed");
  id("preview-name").textContent = title(fixed) + " fixed · " + title(opposite[fixed]) + " moving";
}

function drawInput(group, design, spec, radius) {
  const [dx, dy] = design.drive;
  const alongFace = design.architecture?.axis === "x";
  const origin = toWorld(spec, 0, 0);
  const ahead = toWorld(spec, alongFace ? 1 : 0, alongFace ? 0 : 1);
  const [ux, uy] = ahead.map((value, index) => value - origin[index]);
  const arrow = (x, y, start, end, head, ax = ux, ay = uy) => {
    const side = Math.sign(end - start);
    const back = end - side * head;
    const points = [[start, 0], [end, 0], [back, head * 0.65], [end, 0], [back, -head * 0.65]]
      .map(([along, across]) => [x + along * ax - across * ay, y + along * ay + across * ax].join(","));
    return svg("polyline", {points: points.join(" "), class: "stage-input-arrow"});
  };
  if (design.stacks?.length) {
    design.stacks.forEach(({corners}, index) => {
      const [a, b, c, d] = corners;
      const letter = index ? "B" : "A";
      const label = "Stack " + letter;
      const length = Math.hypot(b[0] - a[0], b[1] - a[1]);
      const seat = (p, q, type) => svg("line", {x1: p[0], y1: p[1], x2: q[0], y2: q[1], class: "stage-" + type + "-seat"},
        svg("title", {}, label + " " + type + " seat"));
      group.append(
        svg("polygon", {points: corners.map(point => point.join(",")).join(" "), class: "stage-stack"}, svg("title", {}, label)),
        arrow((a[0] + d[0]) / 2, (a[1] + d[1]) / 2, length * 0.23, length * 0.8,
          Math.min(radius * 1.5, length / 5, spec.stack_width / 3), (b[0] - a[0]) / length, (b[1] - a[1]) / length),
        seat(b, c, "drive"), seat(a, d, "reaction"),
        svg("text", {
          x: (a[0] + d[0]) / 2 + (b[0] - a[0]) * 0.13,
          y: -(a[1] + d[1]) / 2 - (b[1] - a[1]) * 0.13,
          transform: "scale(1 -1)", "text-anchor": "middle", "dominant-baseline": "central",
          "font-size": Math.min(spec.stack_width * 0.6, length * 0.13, radius * 2),
          "font-weight": 700, fill: "var(--blue-deep)",
        }, letter),
      );
    });
    return;
  }
  if (!design.stack || !design.reaction) {
    group.append(
      svg("circle", {cx: dx, cy: dy, r: radius, class: "stage-drive"}, svg("title", {}, "Drive point")),
      arrow(dx, dy, radius * 1.65, radius * 5.2, radius * 1.1),
    );
    return;
  }
  const [left, bottom, right, top] = design.stack;
  const [rx, ry] = design.reaction;
  const cx = (left + right) / 2;
  const cy = (bottom + top) / 2;
  const width = right - left;
  const height = top - bottom;
  const halfLength = (Math.abs(ux) * width + Math.abs(uy) * height) / 2;
  const halfSeat = (Math.abs(uy) * width + Math.abs(ux) * height) / 2;
  const driveSide = Math.sign((dx - rx) * ux + (dy - ry) * uy);
  const seat = (side, className, label) => {
    const x = cx + side * halfLength * ux;
    const y = cy + side * halfLength * uy;
    return svg("line", {
      x1: x - halfSeat * uy, y1: y + halfSeat * ux, x2: x + halfSeat * uy, y2: y - halfSeat * ux,
      class: className,
    }, svg("title", {}, label));
  };
  const head = Math.min(halfSeat * 0.65, halfLength * 0.35, radius);
  group.append(
    svg("rect", {x: left, y: bottom, width, height, class: "stage-stack"}, svg("title", {}, "Piezo stack")),
    arrow(cx, cy, halfLength * 0.1, halfLength * 0.72, head),
    arrow(cx, cy, -halfLength * 0.1, -halfLength * 0.72, head),
    seat(driveSide, "stage-drive-seat", "Drive seat"),
    seat(-driveSide, "stage-reaction-seat", "Reaction seat"),
  );
}

function renderGeometry() {
  stageInterfaces.refresh();
  const design = candidate();
  id("drawing-placeholder").hidden = !!design;
  geometry.toggleAttribute("hidden", !design);
  id("view-tools").hidden = !design;
  const hasStack = !!(design?.stack || design?.stacks?.length);
  const hasCranks = !!design?.crank_paths?.length;
  const driveLabel = design?.stacks?.length ? "Paired input · " + number(design.angles["Stack angle"]) + "°" : design?.architecture?.axis === "x" ? "Input along face" : "Input normal to face";
  id("preview-name").textContent = design ? [topology(design) || design.name, driveLabel].join(" · ") : "";
  id("legend-drive").hidden = hasStack;
  id("legend-stack").hidden = !hasStack;
  id("legend-slider").hidden = !design?.seat_paths?.length;
  id("legend-crank").hidden = !hasCranks;
  id("legend-link").hidden = !hasCranks;
  id("stage-copy-actions").hidden = id("trace-stage").hidden = id("edit-stage").hidden = !design;
  id("legend-drive-seat").hidden = !hasStack;
  id("legend-reaction-seat").hidden = !hasStack;
  id("deformation-toggle").hidden = !design?.lines?.length;
  if (!design) {
    geometry.replaceChildren();
    renderBlank();
    return;
  }

  const spec = state.evaluated;
  const {width, height} = spec;
  geometry.setAttribute("aria-label", [design.name, driveLabel,
    hasStack ? "Piezo stack, drive seat and reaction seat" : "Drive point",
    hasCranks ? "Pivoted levers" : ""].filter(Boolean).join(". "));
  const group = svg("g", {transform: "translate(0 " + height + ") scale(1 -1)"});
  group.append(svg("rect", {width, height, class: "stage-envelope"}),
    svg("path", {d: design.path, class: "stage-solid", "fill-rule": "evenodd"}));
  for (const path of design.seat_paths ?? []) group.append(svg("path", {d: path, class: "stage-slider"},
    svg("title", {}, "Flexure-guided moving seat")));
  for (const path of design.crank_paths ?? []) group.append(svg("path", {d: path, class: "stage-crank", "fill-rule": "evenodd"},
    svg("title", {}, "Pivoted lever")));
  const displacement = design.lines?.flatMap((line) => [Math.hypot(line[4], line[5]), Math.hypot(line[6], line[7])]) ?? [];
  const maxDisplacement = Math.max(0, ...displacement);
  const maxScale = maxDisplacement ? Math.max(1, Math.min(250, Math.floor(0.08 * Math.min(width, height) / maxDisplacement))) : 1;
  const centerlines = svg("g");
  const motion = svg("g");
  for (const [x1, y1, x2, y2, dx1, dy1, dx2, dy2] of design.lines ?? []) {
    centerlines.append(svg("line", {x1, y1, x2, y2, class: "stage-centerlines"}));
    if (state.deformation && [dx1, dy1, dx2, dy2].every(Number.isFinite)) {
      motion.append(svg("line", {x1: x1 + maxScale * dx1, y1: y1 + maxScale * dy1,
        x2: x2 + maxScale * dx2, y2: y2 + maxScale * dy2, class: "stage-motion-line"}));
    }
  }
  group.append(centerlines, edge(spec, spec.fixed, "stage-fixed-line"), edge(spec, opposite[spec.fixed], "stage-moving-line"));
  const radius = Math.min(width, height) * 0.023;
  stageInterfaces.draw(group, spec);
  drawInput(group, design, spec, radius);
  for (const [cx, cy] of design.rail_links ?? []) {
    group.append(svg("circle", {cx, cy, r: radius * 0.77, class: "stage-rail-link"},
      svg("title", {}, "Lever connection · " + number(design.dimensions["Rail link spacing"], "mm") + " apart")));
  }
  const railHeight = horizontalFace(spec.fixed) ? height : width;
  for (const [index, sample] of travelSamples(design.beam).entries()) {
    if (!sample) continue;
    const [x, y] = toWorld(spec, sample.x, railHeight - 3);
    group.append(svg("circle", {cx: x, cy: y, r: radius * 0.7, class: "stage-sample"},
      svg("title", {}, travelLocations(spec)[index] + " rail sample · " + number(sample.dy, "mm"))));
  }
  group.append(motion);
  id("deformation-label").textContent = state.deformation ? "Beam deformation ×" + maxScale : "Beam deformation";
  const pad = 0.2 * Math.min(width, height);
  geometry.replaceChildren(group, dimensionCaption(spec, pad));
  updateView();
}

function resetZoom() {
  state.zoom = 1;
  state.panX = 0;
  state.panY = 0;
}

function updateView() {
  const {width, height} = state.evaluated;
  const pad = 0.2 * Math.min(width, height);
  const viewWidth = (width + 2 * pad) / state.zoom;
  const viewHeight = (height + 2 * pad) / state.zoom;
  const minX = (width - viewWidth) / 2 + state.panX;
  const minY = (height - viewHeight) / 2 + state.panY;
  geometry.setAttribute("viewBox", [minX, minY, viewWidth, viewHeight].join(" "));
  geometry.toggleAttribute("data-zoomed", state.zoom > 1);
  id("zoom-in").disabled = state.zoom >= 6;
  id("zoom-out").disabled = state.zoom <= 1;
}

function zoomBy(multiplier) {
  state.zoom = Math.max(1, Math.min(6, state.zoom * multiplier));
  if (state.zoom < 1.0001) resetZoom();
  updateView();
}

function startPan(event) {
  if (state.zoom <= 1 || event.button !== 0) return;
  const scale = geometry.getScreenCTM()?.a;
  if (!scale) return;
  geometry.setPointerCapture(event.pointerId);
  state.drag = {
    pointer: event.pointerId, x: event.clientX, y: event.clientY,
    panX: state.panX, panY: state.panY, scale,
  };
  geometry.setAttribute("data-dragging", "");
}

function movePan(event) {
  const drag = state.drag;
  if (drag?.pointer !== event.pointerId) return;
  const {width, height} = state.evaluated;
  const x = drag.panX - (event.clientX - drag.x) / drag.scale;
  const y = drag.panY - (event.clientY - drag.y) / drag.scale;
  state.panX = Math.min(width / 2, Math.max(-width / 2, x));
  state.panY = Math.min(height / 2, Math.max(-height / 2, y));
  updateView();
}

function stopPan() {
  state.drag = null;
  geometry.removeAttribute("data-dragging");
}

function renderResults() {
  renderTable();
  renderMeasurements();
  renderCrosscheck();
  renderGeometry();
  renderStageProjectHistory();
}

function downloadJson(name, content) {
  const blob = new Blob([JSON.stringify(content, null, 2) + "\n"], {type: "application/json"});
  const url = URL.createObjectURL(blob);
  const link = element("a", {href: url, download: name});
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function stageReference(design) {
  const {width, height} = state.evaluated;
  const stacks = design.stacks.map(stack => stack.corners);
  if (design.stack) {
    const [x, y, right, top] = design.stack;
    stacks.push([[x, y], [right, y], [right, top], [x, top]]);
  }
  return {
    path: design.path, stacks, width, height, name: design.name,
    project: {format: projectFormat, version: 1, spec: state.evaluated, selected: design.id},
  };
}

function stockProjectSettings(design) {
  const selection = state.stockSelections.get(design);
  if (!selection?.variant) return {};
  const {kerf, objective, scope, variant} = selection;
  return {slottedPlate: {id: design.id, kerf, objective, scope, variant}};
}

async function editStage(stock = null, design = candidate(), onError = message => toast(message, true)) {
  if (!design) return;
  const reference = stageReference(design);
  const source = state.evaluated;
  try {
    toast("Preparing Freeform…");
    const body = {spec: state.evaluated, id: design.id, stock: !!stock};
    if (stock?.variant) body.variant = stock.variant;
    const parts = await request("primitives", body);
    reference.tuning = {...body, kerf: stock?.kerf ?? 0.25};
    if (source !== state.evaluated) return;
    if (stock) {
      reference.path = stock.path;
      if (stock.stacks) reference.stacks = stock.stacks;
      if (stock.contour_mm) reference.contour_mm = stock.contour_mm;
      reference.name = stock.layoutLabel ? stock.layoutLabel + " · Slotted plate" : reference.name + " · Slotted plate";
      if (stock.variant) {
        reference.project.slottedPlate = {id: design.id, kerf: stock.kerf,
          objective: stock.objective, scope: stock.scope, variant: stock.variant};
      }
    }
    flexureWorkspace.open("/builder#stage", {...reference, ...parts}, reference.name);
  } catch (error) {
    onError(error.message);
  }
}

function traceStage() {
  const design = candidate();
  if (!design) return;
  flexureWorkspace.open("/builder#stage", stageReference(design), "Trace · " + design.name);
}

function saveProject() {
  if (!form.checkValidity()) {
    toast("Enter valid settings before saving the project.", true);
    return;
  }
  const design = sameSpec(state.draft, state.evaluated) ? candidate() : null;
  downloadJson("flexure-stage.project.json", {
    format: projectFormat, version: 1, spec: state.draft,
    selected: design?.id ?? null,
    ...stockProjectSettings(design),
  });
}

function downloadResults() {
  const {result, evaluated, selected} = state;
  if (!result) return;
  const candidates = result.candidates.map((design) => ({
    id: design.id, name: design.name, family: design.family, dimensions: design.dimensions,
    architecture: design.architecture, angles: design.angles, rail_links: design.rail_links, stacks: design.stacks, compare_id: design.compare_id,
    beam: design.beam, contraction: design.contraction, failed: design.failed, notes: design.notes, plateCheck: state.checks.get(design.id) ?? null,
    slottedPlateCheck: state.stockChecks.get(design) ?? null,
    slottedPlate: stockResultSettings(design),
  }));
  downloadJson("flexure-stage.results.json", {
    format: "flexure-designer-stage-results", version: 1, spec: evaluated,
    selected, tried: result.tried, evaluated: result.evaluated, evolution: result.evolution, notes: result.notes, candidates,
  });
}

async function restoreProject(payload) {
  if (payload?.format !== projectFormat || payload.version !== 1 || !payload.spec) {
    throw new Error("Choose a stage project JSON saved from this workspace.");
  }
  const spec = {...state.defaults};
  for (const key of Object.keys(spec)) {
    if (!Object.hasOwn(payload.spec, key)) continue;
    const value = payload.spec[key];
    const input = form.elements.namedItem(key);
    let isValid;
    if (key === "interfaces") {
      isValid = value === null || (typeof value === "object" && !Array.isArray(value));
    } else if (key === "ratio") {
      isValid = Number.isFinite(value) && value >= minRatio && value <= maxRatio;
    } else if (typeof spec[key] === "number") {
      isValid = Number.isFinite(value) && (!input?.min || value >= Number(input.min)) && (!input?.max || value <= Number(input.max));
    } else {
      isValid = key === "fixed" ? Object.hasOwn(opposite, value) : [...input.options].some((option) => option.value === value);
    }
    if (!isValid) throw new Error("The project contains an invalid " + key.replaceAll("_", " ") + " setting.");
    spec[key] = value;
  }
  if (spec.interfaces) spec.interfaces = (await request("plan", spec)).interfaces;
  state.draft = spec;
  writeInputs();
  clearDesigns();
  await generate(payload.selected);
  const design = candidate();
  const stock = payload.slottedPlate;
  if (stock?.variant && design && stock.id === payload.selected && stock.id === design.id) {
    const {kerf, objective, variant} = stock;
    const scope = stock.scope ?? (variant.layout ? "layouts" : "profile");
    if (!Number.isFinite(kerf) || kerf < 0.001 || kerf > 5 ||
        !["profile", "layouts", "explore"].includes(scope) || !["rotation", "force", "spread"].includes(objective)) {
      throw new Error("The project contains invalid slotted plate settings.");
    }
    state.stockRestore?.abort();
    const restore = new AbortController();
    state.stockRestore = restore;
    renderActions();
    try {
      const data = await request("stock", {spec: state.evaluated, id: design.id, kerf, variant}, restore.signal);
      if (state.result?.candidates.includes(design)) {
        state.stockSelections.set(design, {kerf, objective, scope, variant: data.variant, geometry: stageStockGeometry(data)});
      }
    } catch (error) {
      if (!restore.signal.aborted) throw new Error("Could not restore the slotted plate. " + error.message);
    } finally {
      if (state.stockRestore === restore) {
        state.stockRestore = null;
        renderActions();
      }
    }
  }
}

async function openProject(event) {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  try {
    const payload = JSON.parse(await file.text());
    if (flexureWorkspace.project.openFile(payload)) return;
    await restoreProject(payload);
  } catch (error) {
    toast(error.message, true);
  }
}

async function openMarginExample() {
  const draft = state.draft;
  const snapshot = JSON.stringify(draft);
  try {
    const response = await fetch("/static/stage-margin.project.json");
    if (!response.ok) throw new Error("The slotted example could not be loaded.");
    const project = await response.json();
    if (state.draft !== draft || snapshot !== JSON.stringify(draft)) return;
    await restoreProject(project);
    if (state.stockSelections.get(candidate())?.variant?.layout === project.slottedPlate.variant.layout) {
      id("stock-stage").click();
    } else if (candidate()) {
      toast("The saved layout was unavailable. The generated beam shortlist is shown.", true);
    }
  } catch (error) {
    toast(error.message, true);
  }
}

async function initialize() {
  renderActions();
  setStatus("stage-status", "Loading stage defaults…");
  try {
    const defaults = await request("defaults");
    state.defaults = defaults;
    const example = new URLSearchParams(location.search).get("example");
    const preset = Object.hasOwn(presetSettings, example) ? example : "loaded";
    state.draft = {...defaults, ...presetSettings[preset]};
    renderGeometry();
    writeInputs();
    // Avoid accepting and then overwriting edits while defaults are in flight.
    id("stage-fields").inert = false;
    renderActions();
    document.dispatchEvent(new Event("stage-ready"));
    if (example === "marginRail" && location.hash !== "#reference") {
      await openMarginExample();
    } else if (location.hash === "#reference") {
      history.replaceState(null, "", location.pathname + location.search);
      try {
        const payload = flexureWorkspace.take();
        await restoreProject(payload);
      } catch {
        toast("Could not restore the stage. Reopen it from its Freeform reference.", true);
      }
    }
    flexureWorkspace.registerProject?.({capture: captureStageProject, restore: restoreStageProject, describe: describeStageProject});
  } catch (error) {
    setStatus("stage-status", "Could not load stage defaults. Reload to try again.", true);
  }
}

id("quick-design").addEventListener("change", (event) => {
  selectDesign(state.result.candidates.find((item) => item.id === event.target.value), false);
});
form.addEventListener("input", readInput);
form.addEventListener("submit", (event) => {
  event.preventDefault();
  generate();
});
id("load-button").addEventListener("click", () => id("load-file").click());
id("load-file").addEventListener("change", openProject);
id("save-button").addEventListener("click", saveProject);
id("download-results").addEventListener("click", downloadResults);
id("crosscheck-button").addEventListener("click", () => runCrosscheck());
id("check-ranked").addEventListener("click", () => runCrosscheck(true));
id("zoom-in").addEventListener("click", () => zoomBy(1.25));
id("zoom-out").addEventListener("click", () => zoomBy(0.8));
id("fit-view").addEventListener("click", () => {
  resetZoom();
  updateView();
});
id("stage-drawing").addEventListener("change", (event) => {
  if (event.target.id !== "show-deformation") return;
  state.deformation = event.target.checked;
  renderGeometry();
});
geometry.addEventListener("pointerdown", startPan);
geometry.addEventListener("pointermove", movePan);
geometry.addEventListener("lostpointercapture", stopPan);
id("stage-interfaces").addEventListener("click", () => stageInterfaces.open());
buildFields();
document.addEventListener("DOMContentLoaded", initialize, {once: true});
