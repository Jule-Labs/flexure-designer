"use strict";

const optional = ["max_travel_n_mm", "min_cross_n_mm", "min_z_n_mm", "max_rotation_deg"];
const materials = {
  spring_steel: {label: "Spring steel", yieldMPa: 1500},
  pla: {label: "PLA", yieldMPa: 50},
  petg: {label: "PETG", yieldMPa: 47},
  Al6061T6: {label: "6061-T6 aluminum", yieldMPa: 276},
  ss304_annealed: {label: "304 stainless, annealed", yieldMPa: 205},
  sae1008_hr: {label: "SAE 1008 hot-rolled sheet", yieldMPa: 250},
};
const processes = {wire_edm: "Wire EDM", laser: "Laser cutting", fdm: "FDM"};
const stockDefaults = {material_id: "spring_steel", process: "wire_edm", stock_depth_mm: null, coupler_mm: null};
// The parts of a candidate that size it. A missing coupler restores the earlier fixed width.
const sizeOf = (size) => ({thickness: size.thickness, depth: size.depth, arm: size.arm ?? null,
  coupler: size.coupler ?? null});
const stockLabel = spec => materials[spec.material_id].label + " · " + processes[spec.process];
const guide = {
  ...stockDefaults,
  max_travel_n_mm: null, min_cross_n_mm: null, min_z_n_mm: null, max_rotation_deg: null,
  kind: "guide", axis: "y", width: 100, height: 100, x: 45, y: 50, span: 30,
  reach: 26, length: 14, stroke: 1, ratio: 1, tolerance: 5, max_force: 30,
  min_cross: 200, min_z: 3, max_drift: 0.1, max_stress: 750, holes: [],
};
const reducer = {
  ...guide, kind: "reducer", width: 250, height: 70, x: 60, y: 24, span: 98,
  reach: 60, length: 41.3, ratio: 10, tolerance: 10, max_force: 5, min_cross: 5,
  min_z: 0.5, max_drift: 5,
};
const pointLabels = {a: "Ground A", b: "Ground B", input: "Input", output: "Output"};

function pointSpec({x, y, span, reach, length, ...base}, coordinates, overrides = {}) {
  const points = Object.fromEntries(Object.keys(pointLabels).map((key, index) => {
    const [x, y] = coordinates[index];
    return [key, {x, y}];
  }));
  return {...base, ...overrides, kind: "auto", points};
}

const pointPresets = {
  aluminum: pointSpec(guide, [[100, 65], [100, 25], [70, 45], [125, 45]], {
    width: 150, height: 90, min_cross: 50, min_z: 1, max_drift: 2, max_stress: 138,
    material_id: "Al6061T6", process: "laser", stock_depth_mm: 3,
  }),
  folded15: pointSpec(reducer, [[109, 13], [69, 38], [39, 19], [13, 34]],
    {width: 130, height: 52, ratio: 15}),
  folded10: pointSpec(reducer, [[109, 13], [69, 38], [39, 19], [13, 34]],
    {width: 130, height: 52, ratio: 10}),
  straight: pointSpec(reducer, [[60, 24], [158, 41], [18.7, 30], [218, 45]]),
  guide: pointSpec(guide, [[45, 65], [45, 35], [45, 50], [71, 50]]),
};

const id = (name) => document.getElementById(name);
const icons = (name) => '<svg class="icon" aria-hidden="true"><use href="#icon-' + name + '"></use></svg>';
const presets = {auto: pointPresets.folded15, guide, reducer};
const initial = new URLSearchParams(location.search).get("example");
const pointExample = Object.hasOwn(pointPresets, initial) ? pointPresets[initial] : null;
const sessions = {
  auto: newSession(pointExample ?? presets.auto),
  guide: newSession(guide),
  reducer: newSession(reducer),
};
const libraryBrief = location.hash === "#library" && window.frameElement ? flexureWorkspace.take() : null;
if (libraryBrief) {
  sessions.auto = newSession(readSpec(libraryBrief));
  sessions.auto.restoreSize = libraryBrief.size;
  history.replaceState(history.state, "", location.pathname + location.search);
} else if (!pointExample) startSketch(sessions.auto);

let kind = initial === "15to1" || initial === "10to1" ? "reducer" : "auto";
if (initial === "15to1") sessions.reducer.draft.ratio = 15;
let zoom = 1;
let showMotion = false;
let motionPercent = 100;
let groundDrag = null;
let pointDrag = null;
let placement = null;
const placementCache = new Map();
let toastTimer;
let exportPending = false;
const form = id("constraints");
const geometry = id("geometry");
const numberFormat = new Intl.NumberFormat("en-US", {maximumFractionDigits: 3});
const statusLabels = {
  candidate: "Beam estimate", fails: "Outside limits", incomplete: "Incomplete", pass: "Pass",
  provisional: "Provisional (browser)",
};

function newSession(spec) {
  return {
    draft: structuredClone(spec), evaluatedSpec: null, candidates: [], selected: 0,
    searchRequest: null, verifyRequest: null, message: "", error: false, tried: null,
    supportMode: "fixed", tool: "move", placingBoth: false, selectedHole: null,
  };
}

function startSketch(state) {
  state.searchRequest?.abort();
  state.verifyRequest?.abort();
  state.searchRequest = state.verifyRequest = null;
  for (const key of ["input", "output"]) state.draft.points[key] = {x: null, y: null};
  Object.assign(state, {evaluatedSpec: null, candidates: [], tried: null, layoutsTried: null, selected: 0,
    supportMode: "automatic", tool: "input", placingBoth: true, selectedHole: null, previousSupports: null, restoreSize: null});
}

function portPlaced(points, key) {
  const {x, y} = points[key];
  return Number.isFinite(x) && Number.isFinite(y);
}

function portsPlaced(state = session()) {
  return ["input", "output"].every(key => portPlaced(state.draft.points, key));
}

function session() {
  return sessions[kind];
}

function currentCandidate() {
  return session().candidates[session().selected];
}

function isDirty(state = session()) {
  return JSON.stringify(state.evaluatedSpec) !== JSON.stringify(state.draft);
}

function formatNumber(value) {
  if (!Number.isFinite(value)) return "—";
  if (value !== 0 && Math.abs(value) < 0.001) return value.toExponential(2);
  return numberFormat.format(value);
}

function make(tag, attributes = {}, ...children) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  element.append(...children);
  return element;
}

function svg(tag, attributes = {}, ...children) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  element.append(...children);
  return element;
}

function icon(name) {
  const element = make("span", {class: "inline-icon", "aria-hidden": "true"});
  element.innerHTML = icons(name);
  return element;
}

function numberField(key, label, unit, value, bounds = {}, title = "") {
  const input = make("input", {type: "number", name: key, step: "any", required: "", ...bounds});
  input.value = value ?? "";
  const box = make("span", {class: "field-box"}, input);
  if (unit) {
    input.classList.add("has-unit");
    box.append(make("span", {class: "field-unit", "aria-hidden": "true"}, unit));
    input.setAttribute("aria-label", label + " (" + unit + ")");
  }
  const field = make("label", {class: "field"}, make("span", {class: "field-label"}, label), box);
  if (title) field.title = title;
  return field;
}

function stockFields(spec) {
  function choice(key, label, options) {
    const select = make("select", {name: key}, ...Object.entries(options).map(([value, name]) =>
      make("option", {value}, name.label ?? name)));
    select.value = spec[key];
    return make("label", {class: "field"}, make("span", {class: "field-label"}, label),
      make("span", {class: "field-box"}, select));
  }
  const depth = numberField("stock_depth_mm", "Sheet thickness", "mm", spec.stock_depth_mm,
    {min: 1, max: 15, placeholder: "Auto"});
  depth.querySelector("input").required = false;
  const printing = spec.process === "fdm";
  const polymer = ["pla", "petg"].includes(spec.material_id);
  const rows = [];
  if (spec.kind !== "guide") {
    // Issue #6: the search sizes the reducer's coupler. A value locks it.
    const coupler = numberField("coupler_mm", "Coupler width", "mm", spec.coupler_mm,
      {min: 0.2, max: 2, placeholder: "Auto"},
      "Leave on Auto to let the search choose the coupler width. Enter a width to lock it.");
    const input = coupler.querySelector("input");
    input.required = false;
    input.disabled = spec.ratio === 1;
    rows.push(pair(coupler));
  }
  return group("Stock & process",
    choice("material_id", "Material", materials),
    pair(choice("process", "Process", processes), depth),
    ...rows,
    make("small", {class: "stock-note"}, [
      printing ? "Assumed 0.8 mm minimum web and slot. Check your slicer." :
        spec.process === "laser" ? "Assumed 0.6 mm minimum web and slot. Review with your cutter. No kerf compensation." :
        "0.35 mm minimum web and slot. Nominal outline.",
      polymer ? "Isotropic 100% infill. Orientation, creep and fatigue life are unchecked." : "",
      polymer !== printing ? "Check stock and process compatibility." : "",
    ].filter(Boolean).join(" ")));
}

function axisField(axis) {
  const select = make("select", {name: "axis"},
    make("option", {value: "y"}, "Y axis"), make("option", {value: "x"}, "X axis"));
  select.value = axis;
  return make("label", {class: "field"}, make("span", {class: "field-label"}, "Travel axis"),
    make("span", {class: "field-box"}, select));
}

function pair(...fields) {
  return make("div", {class: "field-pair"}, ...fields);
}

function group(heading, ...rows) {
  return make("section", {class: "field-group"},
    make("h3", {class: "group-title"}, heading), ...rows);
}

function selectedPointPreset(spec) {
  return Object.keys(pointPresets).find((key) =>
    JSON.stringify(pointPresets[key]) === JSON.stringify(spec)) ?? "";
}

function pointFields(spec) {
  const automatic = session().supportMode === "automatic";
  const examples = make("select", {name: "preset"},
    make("option", {value: "", disabled: ""}, "Custom coordinates"),
    make("option", {value: "folded15"}, "Folded reducer · 15:1"),
    make("option", {value: "folded10"}, "Folded reducer · 10:1"),
    make("option", {value: "straight"}, "Straight reducer · 10:1"),
    make("option", {value: "aluminum"}, "6061 guide · 3 mm sheet"),
    make("option", {value: "guide"}, "Translation guide · 1:1"));
  examples.value = selectedPointPreset(spec);
  const presetField = make("label", {class: "field point-preset"},
    make("span", {class: "field-label"}, "Load an example"),
    make("span", {class: "field-box"}, examples));
  const supportMode = make("select", {name: "supportMode"},
    make("option", {value: "automatic"}, "Automatic supports"),
    make("option", {value: "fixed"}, "Fixed A/B"));
  supportMode.value = session().supportMode;
  const supports = make("label", {class: "field"},
    make("span", {class: "field-label"}, "Support placement"),
    make("span", {class: "field-box"}, supportMode));
  const coordinates = make("div", {class: "point-coordinates"},
    make("span", {"aria-hidden": "true"}, ""),
    make("span", {class: "field-label", "aria-hidden": "true"}, "X (mm)"),
    make("span", {class: "field-label", "aria-hidden": "true"}, "Y (mm)"));
  for (const [key, label] of Object.entries(pointLabels)) {
    if (automatic && (key === "a" || key === "b")) continue;
    coordinates.append(make("span", {class: "point-label point-" + key},
      make("i", {class: "swatch", "aria-hidden": "true"}), label));
    for (const [axis, limit] of [["x", spec.width], ["y", spec.height]]) {
      const field = numberField("points." + key + "." + axis, label + " " + axis.toUpperCase(), "",
        spec.points[key][axis], {min: 0, max: limit ?? 500});
      const input = field.querySelector("input");
      input.setAttribute("aria-label", label + " " + axis.toUpperCase() + " (mm)");
      field.querySelector(".field-label").remove();
      coordinates.append(field);
    }
  }
  const help = make("details", {class: "point-help", id: "point-help"},
    make("summary", {}, "Point arrangement"),
    make("p", {}, "For Y travel, place a folded reducer’s input above and left of A and its output below and left of B. Keep the output higher than the input."),
    make("p", {}, "For a straight reducer, place B to the right of A and the output above and to the right of B."),
    make("p", {}, "For a 1:1 guide, align A and B vertically. Place the input and output on the horizontal line halfway between them."),
    make("p", {}, "Mirrored layouts work too. Switching to X travel rotates the plate 90° clockwise. Hold Shift while dragging to move along one axis."));
  help.open = id("point-help")?.open ?? false;
  const suggest = make("button", {type: "button", class: "button", id: "suggest-supports",
    title: "Replaces A and B only. Keeps the plate, holes, input and output fixed."}, "Suggest supports");
  suggest.addEventListener("click", () => search("suggest"));
  const undo = make("button", {type: "button", class: "button", id: "undo-supports",
    title: "Restore the previous positions of A and B"}, "Undo");
  undo.addEventListener("click", () => {
    const state = session();
    Object.assign(spec.points, state.previousSupports);
    state.previousSupports = null;
    renderForm();
    id("suggest-supports").focus();
    onDraftChange();
  });
  const coordinateDetails = make("details", {class: "constraint-details", id: "coordinate-details"},
    make("summary", {}, "Point coordinates"),
    make("div", {class: "constraint-details-content"},
      make("p", {class: "point-hint"}, "Coordinates start at the lower-left corner of the plate."), coordinates,
      make("div", {class: "point-actions", ...(automatic ? {hidden: ""} : {})}, suggest, undo),
      ...(automatic ? [] : [help])));
  coordinateDetails.open = id("coordinate-details")?.open ?? false;
  const interfaces = make("button", {type: "button", class: "button", id: "point-interfaces",
    title: "Open this sketch in Freeform to set individual placement limits and keep-outs"}, "Set interface limits…");
  interfaces.addEventListener("click", openPointInterfaces);
  return group("Sketch settings", supports, presetField, interfaces, coordinateDetails);
}

function openPointInterfaces() {
  const {draft, supportMode} = session();
  const brief = structuredClone(draft);
  // Hints only. Empty ports and automatic supports stay free to move.
  const defaults = {a: [0.8, 0.25], b: [0.5, 0.75], input: [0.3, 0.35], output: [0.1, 0.65]};
  for (const [key, point] of Object.entries(brief.points)) {
    const placed = portPlaced(brief.points, key);
    const free = !placed || (supportMode === "automatic" && ["a", "b"].includes(key));
    if (!placed || (free && (point.x > brief.width || point.y > brief.height))) {
      point.x = defaults[key][0] * brief.width;
      point.y = defaults[key][1] * brief.height;
    }
    point.mode = free ? "free" : "fixed";
  }
  if (!brief.holes.length) brief.holes = defaultHoles(brief.width, brief.height);
  flexureWorkspace.open("/builder#sketch", brief, "Point sketch");
}

function renderForm(expanded = id("layout-details")?.open ?? false) {
  const spec = session().draft;
  const pointMode = kind === "auto";
  const n = (key, label, unit, bounds, title) =>
    numberField(key, label, unit, spec[key], bounds, title);
  const positionName = kind === "guide" ? "Mount midpoint" : "First pivot";
  const lengthName = kind === "guide" ? "Blade length" : "Input arm";
  const reachName = kind === "guide" ? "Platform width" : "Output arm";
  const spanName = kind === "guide" ? "Mount spacing" : "Pivot spacing";
  const layout = make("details", {class: "constraint-details", id: "layout-details"},
    make("summary", {}, pointMode ? "Mounting holes" : "Layout and mounting holes"),
    make("div", {class: "constraint-details-content"},
      ...(pointMode ? [] : [pair(n("x", positionName + " X", "mm", {min: 0, max: 500}, "Ground reference from the left plate edge."),
        n("y", positionName + " Y", "mm", {min: 0, max: 500}, "Ground reference from the bottom plate edge.")),
        pair(n("span", spanName, "mm", {min: 8, max: 350}), n("reach", reachName, "mm", {min: 3, max: 250})),
        pair(n("length", lengthName, "mm", {min: 4, max: 250})),
        make("p", {class: "hole-empty"}, "Ground markers show the fixed supports. Mounting holes shape the plate.")]),
      make("div", {class: "hole-editor", id: "hole-editor"})));
  const absolute = make("details", {class: "constraint-details", id: "absolute-details"},
    make("summary", {}, "Stiffness and rotation limits"),
    make("div", {class:"constraint-details-content"},
      make("p", {class:"hole-empty"}, "Optional · Output stiffness with the input free. Leave blank for no limit."),
      pair(n("max_travel_n_mm", "Max. travel", "N/mm", {min:0,max:1e9}),
           n("min_cross_n_mm", "Min. transverse", "N/mm", {min:0,max:1e9})),
      pair(n("min_z_n_mm", "Min. Z", "N/mm", {min:0,max:1e9}),
           n("max_rotation_deg", "Max. rotation", "°", {min:1e-8,max:180}))));
  for (const field of absolute.querySelectorAll("input")) field.required = false;
  absolute.open = id("absolute-details")?.open || optional.some(key => spec[key] !== null);
  layout.open = expanded;
  const ratio = pair(n("ratio", kind === "reducer" ? "Reduction" : "Travel ratio", "×",
    kind === "guide" ? {readonly: ""} : {min: 1, max: 200},
    "Input travel divided by output travel."),
  n("tolerance", "Ratio tolerance", "%", {min: 0, max: 100}));
  const performance = [
    pair(n("max_force", "Max. input force", "N", {min: 0, max: 1000000}),
      n("max_stress", "Max. stress", "MPa", {min: 1, max: materials[spec.material_id].yieldMPa})),
    pair(n("min_cross", "Min. cross-axis", "×", {min: 0, max: 100000000},
      "Cross-axis stiffness divided by stiffness along travel."),
    n("min_z", "Min. out-of-plane", "×", {min: 0, max: 100000000},
      "Out-of-plane stiffness divided by stiffness along travel.")),
    pair(n("max_drift", "Max. lateral drift", "%", {min: 0, max: 100},
      "Cross-axis travel as a percentage of output travel.")),
  ];
  const envelope = group("Plate envelope",
    pair(n("width", "Width", "mm", {min: 25, max: 500}), n("height", "Height", "mm", {min: 25, max: 500})),
    pair(axisField(spec.axis), n("stroke", "Input stroke", "mm", {min: 0.01, max: 3})));
  if (pointMode) {
    const limits = make("details", {class: "constraint-details", id: "performance-details"},
      make("summary", {}, "Performance limits"),
      make("div", {class: "constraint-details-content"}, ...performance));
    limits.open = spec.max_stress > materials[spec.material_id].yieldMPa || (id("performance-details")?.open ?? false);
    id("form-fields").replaceChildren(envelope, group("Motion target", ratio), pointFields(spec), stockFields(spec), layout, limits, absolute);
  } else {
    id("form-fields").replaceChildren(envelope, stockFields(spec), group("Performance targets", ratio, ...performance), absolute, layout);
  }
  renderHoles();
}

function defaultHoles(width, height) {
  const w = width - 4, h = height - 4;
  return [[4, 4], [w, 4], [w, h], [4, h]].map(([x, y]) => ({x, y, diameter: 3.2}));
}

function renderHoles() {
  const spec = session().draft;
  const editor = id("hole-editor");
  editor.replaceChildren();
  editor.append(make("p", {class: "hole-empty"},
    spec.holes.length ? "Custom hole coordinates in mm" : "Four default corner holes"));
  const bounds = {x: {min: 0, max: spec.width}, y: {min: 0, max: spec.height}, diameter: {min: 0.35, max: 100}};
  spec.holes.forEach((hole, index) => {
    const row = make("div", {class: "hole-row"});
    for (const [key, label] of [["x", "X"], ["y", "Y"], ["diameter", "Ø"]]) {
      const field = numberField("holes." + index + "." + key, label, "", hole[key], bounds[key]);
      field.querySelector("input").setAttribute("aria-label", "Hole " + (index + 1) + " " + key + " (mm)");
      row.append(field);
    }
    const remove = make("button", {type: "button", class: "button", "aria-label": "Remove hole " + (index + 1)}, icon("minus"));
    remove.addEventListener("click", () => {
      spec.holes.splice(index, 1);
      session().selectedHole = null;
      const focus = Math.max(0, index - 1);
      renderHoles();
      (form.elements.namedItem("holes." + focus + ".x") ?? id("add-hole")).focus();
      onDraftChange();
    });
    row.append(remove);
    editor.append(row);
  });
  if (!spec.holes.length) {
    const edit = make("button", {type:"button", class:"button"}, "Edit corner pattern");
    edit.addEventListener("click", () => {
      spec.holes = defaultHoles(spec.width, spec.height);
      renderHoles();
      onDraftChange();
    });
    editor.append(edit);
  }
  const button = make("button", {type: "button", class: "button", id: "add-hole"}, icon("plus"), "Add hole");
  button.disabled = spec.holes.length >= 32;
  button.addEventListener("click", () => {
    const n = spec.holes.length;
    spec.holes.push({x: Math.min(spec.width - 4, 8 + n * 8), y: 8, diameter: 4});
    renderHoles();
    form.elements.namedItem("holes." + (spec.holes.length - 1) + ".x").focus();
    onDraftChange();
  });
  editor.append(button);
}

function adjustAxis(value) {
  const spec = session().draft;
  if (value === spec.axis) return;
  const clockwise = value === "x";
  const width = spec.width;
  const height = spec.height;
  const difference = (edge, value) =>
    Number.isFinite(edge) && Number.isFinite(value) ? Number((edge - value).toPrecision(14)) : null;
  const rotate = ({x, y}) =>
    clockwise ? {x: y, y: difference(width, x)} : {x: difference(height, y), y: x};
  for (const hole of spec.holes) Object.assign(hole, rotate(hole));
  if (spec.points) {
    for (const point of Object.values(spec.points)) Object.assign(point, rotate(point));
    const previous = session().previousSupports;
    if (previous) {
      for (const point of Object.values(previous)) Object.assign(point, rotate(point));
    }
  } else {
    Object.assign(spec, rotate(spec));
  }
  Object.assign(spec, {width: height, height: width, axis: value});
  renderForm();
  form.elements.namedItem("axis").focus();
}

function onDraftChange() {
  const state = session();
  state.message = kind !== "auto" && state.evaluatedSpec && isDirty(state) ? "Regenerate to apply constraint changes." : "";
  state.error = false;
  if (kind === "auto") {
    form.elements.namedItem("preset").value = selectedPointPreset(state.draft);
    if (isDirty(state)) {
      showMotion = false;
      motionPercent = 100;
    }
    renderWorkspace();
    return;
  }
  renderVerification();
  updateButtons();
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  search();
});
form.addEventListener("input", (event) => {
  const input = event.target;
  const spec = session().draft;
  if (input.name === "supportMode") {
    const state = session();
    state.searchRequest?.abort();
    state.searchRequest = null;
    state.supportMode = input.value;
    renderForm();
    form.elements.namedItem("supportMode").focus();
    onDraftChange();
    return;
  } else if (input.name === "preset") {
    const state = session();
    state.searchRequest?.abort();
    state.verifyRequest?.abort();
    state.searchRequest = state.verifyRequest = null;
    state.previousSupports = null;
    Object.assign(state, {supportMode: "fixed", tool: "move", placingBoth: false, selectedHole: null, restoreSize: null});
    state.draft = structuredClone(pointPresets[input.value]);
    zoom = 1;
    renderForm();
    form.elements.namedItem("preset").focus();
    onDraftChange();
    search();
    return;
  } else if (input.name === "material_id" || input.name === "process") {
    spec[input.name] = input.value;
    renderForm();
    form.elements.namedItem(input.name).focus();
  } else if (input.name === "axis") {
    adjustAxis(input.value);
  } else if (input.name?.startsWith("holes.") || input.name?.startsWith("points.")) {
    const [collection, index, field] = input.name.split(".");
    spec[collection][index][field] = Number.isFinite(input.valueAsNumber) ? input.valueAsNumber : null;
  } else if (input.name) {
    spec[input.name] = Number.isFinite(input.valueAsNumber) ? input.valueAsNumber : null;
    const coupler = form.elements.namedItem("coupler_mm");
    if (input.name === "ratio" && coupler) {
      // A 1:1 point design is a guide, which has no coupler.
      coupler.disabled = spec.ratio === 1;
      if (spec.ratio === 1) {
        spec.coupler_mm = null;
        coupler.value = "";
      }
    }
    if (input.name === "width" || input.name === "height") {
      const coordinate = input.name === "width" ? "x" : "y";
      spec.holes.forEach((_, index) => {
        form.elements.namedItem("holes." + index + "." + coordinate).max = input.value;
      });
      if (spec.points) {
        for (const key of Object.keys(spec.points)) {
          const field = form.elements.namedItem("points." + key + "." + coordinate);
          if (field) field.max = input.value || 500;
        }
      }
    }
  }
  onDraftChange();
});

function loadTab(next, focus = false, generate = true) {
  if (next !== kind) {
    kind = next;
    zoom = 1;
    showMotion = false;
    motionPercent = 100;
    renderForm();
  }
  for (const tab of Object.keys(sessions)) {
    id(tab + "-tab").setAttribute("aria-selected", String(tab === kind));
    id(tab + "-tab").tabIndex = tab === kind ? 0 : -1;
  }
  id("mechanism-panel").setAttribute("aria-labelledby", kind + "-tab");
  id("mechanism-panel").classList.toggle("point-workbench", kind === "auto");
  if (focus) id(kind + "-tab").focus();
  renderWorkspace();
  const state = session();
  if (generate && !state.evaluatedSpec && !state.searchRequest && !state.error && (kind !== "auto" || portsPlaced())) search();
}

const tabs = Object.keys(sessions);
for (const [index, tab] of tabs.entries()) {
  id(tab + "-tab").setAttribute("aria-controls", "mechanism-panel");
  id(tab + "-tab").addEventListener("click", () => loadTab(tab));
  id(tab + "-tab").addEventListener("keydown", (event) => {
    const destinations = {Home: tabs[0], End: tabs.at(-1), ArrowLeft: tabs[(index + tabs.length - 1) % tabs.length],
      ArrowRight: tabs[(index + 1) % tabs.length]};
    if (Object.hasOwn(destinations, event.key)) {
      event.preventDefault();
      loadTab(destinations[event.key], true);
    }
  });
}

function updateButtons() {
  const state = session();
  const candidate = currentCandidate();
  const verifyBusy = !!state.verifyRequest;
  const searchBusy = !!state.searchRequest;
  const automatic = kind === "auto" && state.supportMode === "automatic";
  id("generate-button").disabled = searchBusy;
  id("generate-button").innerHTML = icons("play") + (searchBusy && !state.suggesting ? "Generating…" : "Generate designs");
  if (kind === "auto") {
    id("suggest-supports").disabled = searchBusy;
    id("suggest-supports").textContent = searchBusy && state.searchMode === "suggest" ? "Suggesting…" : "Suggest supports";
    id("undo-supports").hidden = !state.previousSupports;
    id("undo-supports").disabled = searchBusy;
  }
  id("save-button").disabled = automatic && (!candidate || isDirty());
  id("save-button").title = id("save-button").disabled ? "Optimize the current sketch before saving." : "";
  id("verify-button").disabled = !candidate || searchBusy || verifyBusy || isDirty();
  id("verify-button").innerHTML = icons("check") + (verifyBusy ? "Running simulation…" :
    candidate?.verified ? "Rerun verification" : "Run verification");
  id("form-status").classList.toggle("error", state.error);
  id("form-status").textContent = state.message;
  for (const button of id("export-actions").querySelectorAll("[data-export]")) {
    button.disabled = !candidate?.verified || candidate.status !== "pass" || exportPending || isDirty() || searchBusy || verifyBusy;
  }
}

async function request(path, body, signal, file = false) {
  const response = await fetch("/api/studio/" + path, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    const detail = error?.detail;
    const message = typeof detail === "string" ? detail :
      Array.isArray(detail) ? detail.map((item) => item.loc?.at(-1) + " " + item.msg).join(". ") :
      "The request failed (" + response.status + ").";
    throw new Error(message);
  }
  return file ? response.blob() : response.json();
}

function validateForm(mode = "search") {
  const spec = session().draft;
  const messages = {
    x: spec.x >= spec.width ? "Place the mounting reference inside the plate." : "",
    y: spec.y >= spec.height ? "Place the mounting reference inside the plate." : "",
    span: spec.span <= 8 ? "Enter a spacing greater than 8 mm." : "",
    ratio: kind === "reducer" && spec.ratio <= 1 ? "Enter a reduction greater than 1." : "",
    tolerance: spec.tolerance < 0.001 || spec.tolerance >= 100 ?
      "Enter a tolerance from 0.001% to below 100%." :
      spec.ratio > 1 && spec.ratio * (1 - spec.tolerance / 100) <= 1 ?
        "The entire reduction range must be above 1:1." : "",
  };
  for (const key of ["max_force", "min_cross", "min_z", "max_drift"]) {
    messages[key] = spec[key] <= 0 ? "Enter a value greater than zero." : "";
  }
  for (const [key, message] of Object.entries(messages)) {
    form.elements.namedItem(key)?.setCustomValidity(message);
  }
  for (const key of optional) {
    const field = form.elements.namedItem(key);
    field.setCustomValidity(spec[key] !== null && spec[key] <= 0 ? "Enter a positive value or clear the field." : "");
  }
  const optionalPoints = mode === "suggest" ? ["a", "b"] : mode === "design" ? Object.keys(pointLabels) : [];
  const skipped = optionalPoints.flatMap(key => ["x", "y"].map(axis =>
    form.elements.namedItem("points." + key + "." + axis))).filter(field =>
      field && (mode === "design" || Number.isFinite(field.valueAsNumber)));
  for (const field of skipped) field.disabled = true;
  const invalid = form.querySelector(":invalid:not(form)");
  if (invalid) {
    const details = invalid.closest("details");
    if (details) details.open = true;
  }
  const valid = form.reportValidity();
  for (const field of skipped) field.disabled = false;
  return valid;
}

async function search(mode) {
  const state = session();
  mode ??= state.restoreSize ? "restore" : kind === "auto" && state.supportMode === "automatic" ? "optimize" : "search";
  if (state.searchRequest || !validateForm(mode)) return;
  state.verifyRequest?.abort();
  state.verifyRequest = null;
  state.searchRequest = new AbortController();
  state.searchMode = mode;
  const controller = state.searchRequest;
  const spec = structuredClone(state.draft);
  const snapshot = JSON.stringify(spec);
  const {kind: mechanism, points, ...constraints} = spec;
  const payload = mode === "design" ? constraints : mode === "optimize" ?
    {...constraints, input: points.input, output: points.output} : mode === "restore" ?
      {spec, ...sizeOf(state.restoreSize)} : spec;
  const autotune = mode === "optimize" || mode === "design";
  if (mode === "restore") state.restoreSize = null;
  state.message = "";
  state.error = false;
  renderWorkspace();
  try {
    const result = await request(mode, payload, controller.signal);
    if (controller.signal.aborted) return;
    if (JSON.stringify(state.draft) !== snapshot) return;
    if (mode === "suggest") {
      const {a, b} = spec.points;
      const suggested = {a: result.points?.a, b: result.points?.b};
      if (!Object.values(suggested).every(point => point && [point.x, point.y].every(Number.isFinite))) {
        throw new Error("The search did not return valid support coordinates.");
      }
      state.previousSupports = {a, b};
      Object.assign(spec.points, suggested);
      Object.assign(state.draft.points, structuredClone(suggested));
    }
    state.evaluatedSpec = spec;
    state.candidates = result.candidates;
    state.tried = result.tried;
    state.layoutsTried = result.layouts_tried ?? null;
    state.selected = 0;
    if (autotune && state.candidates.length) {
      applyCandidatePoints(state, state.candidates[0]);
      Object.assign(state, {tool: "move", placingBoth: false});
    }
    state.message = !state.candidates.length ? "No designs found for this sketch." :
      mode === "suggest" ? "Applied suggested supports." : "";
    if (state === session() && (mode === "suggest" || autotune && state.candidates.length)) renderForm();
    if (state === session() && !isDirty(state) && !pointDrag) {
      zoom = 1;
      showMotion = false;
      motionPercent = 100;
    }
  } catch (error) {
    if (controller.signal.aborted) return;
    state.message = error.message;
    state.error = true;
  } finally {
    if (state.searchRequest === controller) {
      state.searchRequest = null;
      state.searchMode = null;
    }
    if (state === session()) renderWorkspace();
  }
}

function candidatePayload(candidate, state = session()) {
  const spec = candidate.points ? {...state.evaluatedSpec, points: candidate.points} : state.evaluatedSpec;
  return {spec, ...sizeOf(candidate)};
}

function applyCandidatePoints(state, candidate) {
  if (!candidate.points) return;
  state.draft.points = structuredClone(candidate.points);
  state.evaluatedSpec.points = structuredClone(candidate.points);
}

async function verify() {
  const candidate = currentCandidate();
  const state = session();
  const index = state.selected;
  if (!candidate || state.verifyRequest || state.searchRequest || isDirty()) return;
  state.verifyRequest = new AbortController();
  const controller = state.verifyRequest;
  state.message = "";
  state.error = false;
  renderWorkspace();
  try {
    const result = await request("verify", candidatePayload(candidate, state), controller.signal);
    if (!controller.signal.aborted) state.candidates[index] = {...candidate, ...result, historical: false,
      points: candidate.points, footprint_mm2: candidate.footprint_mm2};
  } catch (error) {
    if (!controller.signal.aborted) {
      state.message = error.message;
      state.error = true;
      if (state === session()) announce(error.message, true);
    }
  } finally {
    if (controller === state.verifyRequest) state.verifyRequest = null;
    if (state === session()) renderWorkspace();
  }
}
id("verify-button").addEventListener("click", verify);

function selectCandidate(index) {
  const state = session();
  if (isDirty(state) || index === state.selected || !state.candidates[index]) return;
  state.selected = index;
  applyCandidatePoints(state, state.candidates[index]);
  if (state.candidates[index].points) renderForm();
  showMotion = false;
  motionPercent = 100;
  renderWorkspace();
}

function announce(text, isError = false) {
  clearTimeout(toastTimer);
  const toast = id("toast");
  toast.textContent = text;
  toast.classList.toggle("error", isError);
  toast.hidden = false;
  toastTimer = setTimeout(() => { toast.hidden = true; }, 4800);
}

function download(content, filename) {
  const url = URL.createObjectURL(content);
  const link = make("a", {href: url, download: filename});
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function downloadJSON(object, filename) {
  download(new Blob([JSON.stringify(object, null, 2) + "\n"], {type: "application/json"}), filename);
}

id("save-button").addEventListener("click", () => {
  if (!validateForm()) return;
  const selected = !isDirty() && currentCandidate();
  const size = selected ? sizeOf(selected) : null;
  downloadJSON({format: "flexure-designer-studio", version: 1, spec: session().draft, size},
    "flexure-" + kind + "-project.json");
  announce("Point design brief saved.");
});

function readSpec(project, allowDraft = false) {
  if (project?.format === "flexure-designer-studio" && project.version !== 1) {
    throw new Error("This project uses an unsupported file version.");
  }
  const spec = project?.format === "flexure-designer-studio" ? project.spec : project;
  if (!spec || !Object.hasOwn(presets, spec.kind)) {
    throw new Error("Choose a Flexure Designer project JSON file.");
  }
  const clean = structuredClone(presets[spec.kind]);
  if (Object.keys(spec).some(key => !Object.hasOwn(clean, key)) ||
      Object.keys(clean).some(key => key !== "holes" && !Object.hasOwn(stockDefaults, key) && !optional.includes(key) && !Object.hasOwn(spec, key))) {
    throw new Error("The project has missing or unsupported constraints.");
  }
  for (const [key, value] of Object.entries(clean)) {
    if (spec[key] === undefined) continue;
    if (key === "ratio" && spec.kind === "guide" && spec.ratio !== 1) {
      throw new Error("A translation guide requires a 1:1 travel ratio.");
    }
    if (key === "material_id" && Object.hasOwn(materials, spec[key])) clean[key] = spec[key];
    else if (key === "process" && Object.hasOwn(processes, spec[key])) clean[key] = spec[key];
    else if ((key === "stock_depth_mm" || key === "coupler_mm") && (spec[key] === null || Number.isFinite(spec[key]))) clean[key] = spec[key];
    else if (optional.includes(key) && (spec[key] === null || Number.isFinite(spec[key]))) clean[key] = spec[key];
    else if (Number.isFinite(value) && (Number.isFinite(spec[key]) || allowDraft && spec[key] === null)) clean[key] = spec[key];
    else if (key === "axis" && ["x", "y"].includes(spec.axis)) clean.axis = spec.axis;
    else if (key === "kind") continue;
    else if (key === "holes" && Array.isArray(spec.holes) && spec.holes.every((hole) =>
      hole && [hole.x, hole.y, hole.diameter].every(value => Number.isFinite(value) || allowDraft && value === null)) &&
      spec.holes.length <= 32) {
      clean.holes = spec.holes.map(({x, y, diameter}) => ({x, y, diameter}));
    } else if (key === "points" && spec.points && Object.keys(spec.points).length === Object.keys(pointLabels).length &&
        Object.keys(pointLabels).every(label => {
          const point = spec.points[label];
          return point && Object.keys(point).length === 2 &&
            [point.x, point.y].every(value => Number.isFinite(value) || allowDraft && value === null);
        })) {
      for (const label of Object.keys(pointLabels)) {
        const {x, y} = spec.points[label];
        clean.points[label] = {x, y};
      }
    } else {
      throw new Error("Invalid project field " + key + ".");
    }
  }
  return clean;
}

function pointRecord(candidate) {
  const {verified, status, checks, notes, output_k, output_travel, rotation_rad, scorecard, path, composition} = candidate;
  return {verified, status, checks, notes, output_k, output_travel, rotation_rad, scorecard, path, composition};
}

function openPointCandidate(candidate, state) {
  const {spec: brief, ...selection} = candidatePayload(candidate, state);
  const record = candidate.savedRecord?.verified && !candidate.verified ? candidate.savedRecord : pointRecord(candidate);
  const name = candidate.composition.label;
  const pointSource = {
    name, brief, selection, path: record.path,
    checks: record.checks, status: record.status, verified: record.verified,
    metrics: {output_travel: record.output_travel, output_k: record.output_k, rotation_rad: record.rotation_rad},
    notes: [
      "The editable parts and anchors approximate the Point plate. Its exact contour stays with the source.",
      "Point performance limits, plate and process checks, and their verdicts need separate evaluation.",
    ],
  };
  flexureWorkspace.open("/builder#studio", {composition: candidate.composition, pointSource}, name);
}

function capturePointProject() {
  const drafts = Object.entries(sessions).map(([name, state]) => {
    const {draft, evaluatedSpec, tried, layoutsTried, selected, supportMode, tool, placingBoth,
      selectedHole, previousSupports, restoreSize, candidates} = state;
    return [name, {draft, evaluatedSpec, tried, layoutsTried, selected, supportMode, tool, placingBoth,
      selectedHole, previousSupports, restoreSize, candidates}];
  });
  return JSON.parse(JSON.stringify({version: 1, kind, sessions: Object.fromEntries(drafts)}));
}

function validPointSize(size) {
  return size && [size.thickness, size.depth].every(value => Number.isFinite(value) && value > 0) &&
    [size.arm, size.coupler].every(value => value == null || Number.isFinite(value) && value > 0);
}

function readPointRecord(record) {
  if (!record || typeof record.path !== "string" || !Array.isArray(record.checks) ||
      !record.checks.every(check => check && typeof check.key === "string" && typeof check.label === "string" &&
        typeof check.unit === "string" && typeof check.op === "string")) {
    throw new Error("A saved Point candidate has invalid geometry or checks.");
  }
  const clean = pointRecord(record);
  clean.notes = Array.isArray(record.notes) ? record.notes.filter(note => typeof note === "string") : [];
  return clean;
}

function readPointSession(name, saved) {
  if (!saved || saved.draft?.kind !== name) throw new Error("The project is missing a Point design brief.");
  const draft = readSpec(saved.draft, true);
  const evaluatedSpec = saved.evaluatedSpec == null ? null : readSpec(saved.evaluatedSpec);
  const {candidates, selected, supportMode, tool, placingBoth} = saved;
  if ((evaluatedSpec && evaluatedSpec.kind !== name) || !Array.isArray(candidates) ||
      (candidates.length && !evaluatedSpec) || !Number.isInteger(selected) ||
      selected < 0 || selected >= Math.max(1, candidates.length) ||
      !["fixed", "automatic"].includes(supportMode) || !["move", "input", "output", "hole"].includes(tool) ||
      typeof placingBoth !== "boolean") {
    throw new Error("The project has an invalid Point design selection.");
  }
  const variants = candidates.map(candidate => {
    if (!validPointSize(candidate) || !Array.isArray(candidate.anchors) || !candidate.anchors.every(anchor =>
      anchor && typeof anchor.id === "string" && typeof anchor.role === "string" &&
        Number.isFinite(anchor.x) && Number.isFinite(anchor.y)) ||
        typeof candidate.layout !== "string") {
      throw new Error("A saved Point candidate has invalid dimensions or anchors.");
    }
    const record = readPointRecord(candidate);
    const savedRecord = candidate.savedRecord && (candidate.historical || !candidate.verified) ?
      readPointRecord(candidate.savedRecord) : record;
    const points = candidate.points == null ? undefined : readSpec({...evaluatedSpec, points: candidate.points}).points;
    const {anchors, thickness, depth, arm, coupler, layout, footprint_mm2} = candidate;
    return {...record, anchors, thickness, depth, arm, coupler, points, layout, footprint_mm2, savedRecord,
      historical: true, verified: false, status: "incomplete", scorecard: null};
  });
  const state = {...newSession(draft), evaluatedSpec, candidates: variants, selected, supportMode, tool, placingBoth};
  for (const key of ["tried", "layoutsTried", "selectedHole"]) {
    state[key] = Number.isSafeInteger(saved[key]) && saved[key] >= 0 ? saved[key] : null;
  }
  if (state.selectedHole !== null && state.selectedHole >= (draft.holes.length || 4)) state.selectedHole = null;
  if (name === "auto" && saved.previousSupports) {
    const {a, b} = saved.previousSupports;
    const restored = readSpec({...draft, points: {...draft.points, a, b}}, true);
    state.previousSupports = {a: restored.points.a, b: restored.points.b};
  }
  if (validPointSize(saved.restoreSize)) state.restoreSize = saved.restoreSize;
  return state;
}

async function restorePointProject(data) {
  if (data?.version !== 1 || !Object.hasOwn(sessions, data.kind)) {
    throw new Error("Unsupported Point design project.");
  }
  const restored = tabs.map(name => [name, readPointSession(name, data.sessions?.[name])]);
  for (const [name, state] of restored) {
    sessions[name].searchRequest?.abort();
    sessions[name].verifyRequest?.abort();
    sessions[name] = state;
  }
  if (placement) {
    clearTimeout(placement.timer);
    placement.controller.abort();
    placement = null;
  }
  clearCanvasCursor();
  groundDrag = pointDrag = sketchRelease = null;
  geometry.classList.remove("dragging-point");
  zoom = 1;
  showMotion = false;
  motionPercent = 100;
  if (kind === data.kind) renderForm();
  loadTab(data.kind, false, false);

  for (const [, state] of restored) {
    const variants = state.candidates;
    for (const [index, saved] of variants.entries()) {
      try {
        const {candidates} = await request("restore", candidatePayload(saved, state));
        if (!candidates?.length) throw new Error("The solver returned no candidate.");
        variants[index] = {...candidates[0], savedRecord: saved.savedRecord,
          points: saved.points, footprint_mm2: saved.footprint_mm2};
      } catch {
        state.message = "Some saved designs could not be rebuilt. Their previous results remain available.";
      }
    }
  }
  renderWorkspace();
}

function describePointProject() {
  const state = session();
  const candidate = currentCandidate();
  const {width, height, stroke, ratio, axis} = state.draft;
  const metrics = [
    {label: "Plate", value: formatNumber(width) + " × " + formatNumber(height) + " mm"},
    {label: "Input stroke", value: formatNumber(stroke) + " mm · " + axis.toUpperCase()},
    {label: "Target ratio", value: formatNumber(ratio) + ":1"},
    {label: "Candidate variants", value: String(state.candidates.length)},
  ];
  if (candidate) {
    for (const key of ["ratio", "force"]) {
      const check = checkByKey(candidate, key);
      if (check) metrics.push({label: check.label, value: checkText(check.value, check.unit)});
    }
  }
  const names = {auto: "Point design", guide: "Translation guide", reducer: "Lever reducer"};
  const status = !candidate ? "Draft" : isDirty(state) ? "Results outdated" : candidate.historical ?
    "Historical results" : candidate.verified ? (candidate.status === "pass" ? "Simulation passed" :
      statusLabels[candidate.status]) : "Beam estimate · plate verification available";
  return {name: candidate?.layout || names[kind], status, metrics};
}

id("load-button").addEventListener("click", () => id("load-file").click());
id("load-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  try {
    const project = JSON.parse(await file.text());
    if (flexureWorkspace.project.openFile(project)) return;
    const spec = readSpec(project);
    const old = sessions[spec.kind];
    old.searchRequest?.abort();
    old.verifyRequest?.abort();
    sessions[spec.kind] = newSession(spec);
    if (validPointSize(project.size)) {
      sessions[spec.kind].restoreSize = project.size;
    }
    if (spec.kind === kind) renderForm();
    loadTab(spec.kind);
    announce("Project opened.");
  } catch (error) {
    announce(error instanceof SyntaxError ? "The file does not contain valid JSON." : error.message, true);
  }
});

async function exportPlate(extension) {
  const candidate = currentCandidate();
  if (!candidate?.verified || candidate.status !== "pass" || exportPending || isDirty()) return;
  const mechanism = kind;
  exportPending = true;
  updateButtons();
  try {
    const file = await request("export/" + extension, candidatePayload(candidate), undefined, true);
    download(file, "flexure-" + mechanism + "-plate." + extension);
    announce(extension.toUpperCase() + " exported.");
  } catch (error) {
    announce(error.message, true);
  } finally {
    exportPending = false;
    updateButtons();
  }
}

function renderWorkspace() {
  renderDrawing();
  renderSketchControls();
  renderVerification();
  renderAlternatives();
  updateButtons();
}

function renderSketchControls() {
  const active = kind === "auto";
  id("sketch-controls").hidden = !active;
  const state = session();
  const placed = active && portsPlaced();
  const candidate = active && !isDirty() && currentCandidate();
  refreshPlacement();
  id("quick-alternative").hidden = !candidate;
  if (!active) {
    geometry.removeAttribute("data-tool");
    id("canvas-coordinate").hidden = true;
    return;
  }
  const busy = !!state.searchRequest;
  const automatic = state.supportMode === "automatic";
  const sketchStep = id("sketch-step");
  const hint = {
    input: state.placingBoth ? portPlaced(state.draft.points, "output") ?
      "2 of 2 · Click to place the input and find designs." : "1 of 2 · Click the plate to place the input." :
      "Click the plate to place the input.",
    output: state.placingBoth ? portPlaced(state.draft.points, "input") ?
      "2 of 2 · Click to place the output and find designs." : "1 of 2 · Click the plate to place the output." :
      "Click the plate to place the output.",
    hole: "Click the plate to add a mounting hole. The diameter starts at 3.2 mm.",
    move: "Drag to edit points. Select a hole to delete it." +
      (automatic && candidate ? " Drag A or B to fix the supports." : ""),
  }[state.tool];
  const snapGuide = state.draft.ratio === 1 && (state.tool === "input" || state.tool === "output");
  const modeMessage = {optimize: "Optimizing designs for your fixed ports…", design: "Finding port positions and compact layouts…",
    restore: "Reevaluating the saved design…", suggest: "Finding support positions…", search: "Generating designs…"};
  const message = state.error ? state.message : busy ? modeMessage[state.searchMode] : state.message ||
    (hint + (snapGuide ? " The guide’s ports snap to a shared " + state.draft.axis.toUpperCase() + " coordinate." : ""));
  if (sketchStep.textContent !== message) sketchStep.textContent = message;
  sketchStep.classList.toggle("error", state.error);
  geometry.dataset.tool = state.tool;
  for (const button of id("sketch-controls").querySelectorAll("[data-tool]")) {
    button.setAttribute("aria-pressed", String(state.tool === button.dataset.tool));
  }
  const optimize = id("optimize-button");
  optimize.disabled = busy || !placed;
  optimize.innerHTML = icons("play") + (busy ? "Working…" : automatic ? "Optimize designs" : "Generate designs");
  const design = id("design-for-me");
  const blank = ["input", "output"].every(key => {
    const port = state.draft.points[key];
    return port.x === null && port.y === null;
  });
  design.hidden = !automatic || !blank;
  optimize.hidden = !design.hidden;
  design.disabled = busy;
  design.innerHTML = icons("play") + (busy ? "Working…" : "Design for me");
  id("remove-sketch-hole").hidden = state.selectedHole === null;
  if (candidate) {
    id("active-layout").textContent = candidate.layout || (state.draft.ratio === 1 ? "Translation guide" : "Lever reducer");
    id("active-footprint").textContent = [
      Number.isFinite(candidate.footprint_mm2) ? formatNumber(candidate.footprint_mm2) + " mm² active footprint" : "",
      formatNumber(candidate.depth) + " mm plate depth",
    ].filter(Boolean).join(" · ");
    const picker = id("pick-alternative");
    picker.replaceChildren(...state.candidates.map((item, index) =>
      make("option", {value: index}, "Design " + (index + 1) + (item.layout ? " · " + item.layout : ""))));
    picker.value = state.selected;
    picker.disabled = state.candidates.length < 2;
  }
}

function placementContext() {
  const state = session();
  const {axis, width, height, ratio, points} = state.draft;
  const tool = pointDrag?.state === state ? pointDrag.key : state.tool;
  if (kind !== "auto" || state.supportMode !== "automatic" ||
      (tool !== "input" && tool !== "output") || !validDimension(width) || !validDimension(height) ||
      !Number.isFinite(ratio) || ratio < 1 || ratio > 200) return null;
  const otherKey = tool === "input" ? "output" : "input";
  const other = portPlaced(points, otherKey) ? {...points[otherKey]} : null;
  return {axis, width, height, ratio, tool, other};
}

function refreshPlacement() {
  const context = placementContext();
  const key = context && JSON.stringify(context);
  if (key === (placement?.key ?? null)) return;
  if (placement) {
    clearTimeout(placement.timer);
    placement.controller.abort();
  }
  clearCanvasCursor();
  placement = null;
  if (context) {
    const active = {key, context, controller: new AbortController(), result: placementCache.get(key)};
    placement = active;
    if (!active.result) {
      active.timer = setTimeout(async () => {
        try {
          const result = await request("placement", context, active.controller.signal);
          if (placement !== active) return;
          if (placementCache.size >= 24) placementCache.delete(placementCache.keys().next().value);
          placementCache.set(key, result);
          active.result = result;
        } catch {
          if (placement !== active) return;
          active.failed = true;
        }
        renderPlacement();
        if (active.pointer) updateCanvasCursor(active.pointer);
        if (active.pendingClick) tryPortPlacement(active.pendingClick);
        if (active.pendingDrop) commitPortDrop(context.tool, active.pendingDrop);
      }, 55);
    }
  }
  renderPlacement();
}

function renderPlacement() {
  const panel = id("placement-guidance");
  panel.hidden = !placement;
  drawPlacementZones();
  if (!placement) return;
  const {result, failed, feedback} = placement;
  id("placement-message").textContent = feedback ?? (failed
    ? "Placement guidance is unavailable. Use Point coordinates or retry."
    : result?.message || "Checking available room…");
  id("placement-message").classList.toggle("error", !!feedback || !!failed);
  const repair = id("repair-placement");
  repair.hidden = !failed && (!result?.repair || result.zones.length > 0);
  repair.textContent = failed ? "Retry guidance" : "Move " + (result?.repair?.role ?? "port") + " to X " +
    formatNumber(result?.repair?.x) + ", Y " + formatNumber(result?.repair?.y) + " mm";
  repair.disabled = !failed && !!pointDrag;
}

function drawPlacementZones() {
  const layer = geometry.querySelector(".placement-zones");
  if (!layer) return;
  layer.replaceChildren();
  if (!placement?.result) return;
  const {height} = placement.context;
  const scale = geometry.getScreenCTM()?.a || 1;
  for (const {x_min, y_min, x_max, y_max} of placement.result.zones) {
    if (x_min === x_max && y_min === y_max) {
      layer.append(svg("circle", {cx: x_min, cy: height - y_min, r: 5 / scale}));
    } else if (x_min === x_max || y_min === y_max) {
      layer.append(drawingLine(x_min, height - y_min, x_max, height - y_max, {class: "placement-line"}));
    } else {
      layer.append(svg("rect", {x: x_min, y: height - y_max, width: x_max - x_min, height: y_max - y_min}));
    }
  }
}

function nearestPlacement(point) {
  let nearest = null;
  let distance = Infinity;
  for (const zone of placement?.result?.zones ?? []) {
    const x = Math.min(zone.x_max, Math.max(zone.x_min, point.x));
    const y = Math.min(zone.y_max, Math.max(zone.y_min, point.y));
    const delta = (x - point.x) ** 2 + (y - point.y) ** 2;
    if (delta < distance) {
      nearest = {x, y};
      distance = delta;
    }
  }
  return {nearest, valid: distance < 1e-14};
}

function placementDirection(point, nearest) {
  if (!nearest) return "No placement room for this port.";
  const instructions = [];
  for (const [axis, positive, negative] of [["x", "right", "left"], ["y", "up", "down"]]) {
    const distance = nearest[axis] - point[axis];
    if (Math.abs(distance) >= 0.005) {
      instructions.push((distance > 0 ? positive : negative) + " " +
        formatNumber(Math.round(Math.abs(distance) * 100) / 100) + " mm");
    }
  }
  return instructions.length ? "Move " + instructions.join(" and ") + "." :
    "Try X " + formatNumber(nearest.x) + ", Y " + formatNumber(nearest.y) + " mm.";
}

id("repair-placement").addEventListener("click", () => {
  if (!placement) return;
  if (placement.failed) {
    placement = null;
    refreshPlacement();
    return;
  }
  const repair = placement.result?.repair;
  if (repair && !pointDrag && writePoint(repair.role, {x: repair.x, y: repair.y}, false)) {
    const tool = placement.context.tool;
    onDraftChange();
    id("sketch-controls").querySelector('[data-tool="' + tool + '"]').focus({preventScroll: true});
  }
});

function setCanvasTool(tool) {
  const state = session();
  const placingBoth = state.supportMode === "automatic" && !portsPlaced() &&
    (tool === "input" || tool === "output" || tool === "hole" && state.placingBoth);
  Object.assign(state, {tool, placingBoth, selectedHole: null, message: "", error: false});
  renderSketchControls();
  renderDrawing();
}

id("new-sketch").addEventListener("click", () => {
  startSketch(session());
  zoom = 1;
  renderForm();
  onDraftChange();
});
id("design-for-me").addEventListener("click", () => search("design"));
for (const button of id("sketch-controls").querySelectorAll("[data-tool]")) {
  button.addEventListener("click", () => setCanvasTool(button.dataset.tool));
}
id("pick-alternative").addEventListener("change", (event) => selectCandidate(Number(event.target.value)));

function checkByKey(candidate, key) {
  return candidate.checks.find((check) => check.key === key);
}

function checkText(value, unit, missing = "—") {
  if (!Number.isFinite(value)) return missing;
  if (unit === ":1" || unit === "%") return formatNumber(value) + unit;
  return unit ? formatNumber(value) + " " + unit : formatNumber(value);
}

function limitText(check, spec) {
  if (!Number.isFinite(check.limit)) return "—";
  if (check.op === "±") return checkText(check.limit, check.unit) + " ± " + spec.tolerance + "%";
  const comparison = {"<=": "≤", ">=": "≥"}[check.op] || check.op;
  return comparison + " " + checkText(check.limit, check.unit);
}

function renderCheck(check, spec, historical = false) {
  const meaning = historical ? "Historical result" :
    check.ok === true ? "Meets target" : check.ok === false ? "Misses target" : "Unavailable";
  const style = historical ? "" : check.ok === true ? " pass" : check.ok === false ? " fails" : "";
  const result = make("span", {class: "check-state" + style, role: "img", "aria-label": meaning, title: meaning},
    historical ? "–" : check.ok === true ? icon("check") : check.ok === false ? "×" : "–");
  return make("div", {class: "check-row", title: check.source || ""},
    make("dt", {class: "check-label"}, check.label),
    make("dd", {class: "check-value"}, checkText(check.value, check.unit),
      make("span", {class: "check-limit"}, limitText(check, spec))),
    result);
}

function details(heading, open, ...contents) {
  const element = make("details", {class: "results-details"}, make("summary", {}, heading), ...contents);
  element.open = open;
  return element;
}

function savedPointChecks(candidate, spec) {
  const saved = candidate.savedRecord ?? candidate;
  return details("Saved candidate results", false,
    make("p", {class: "stiffness-note"},
      saved.verified ? "Historical simulation values for this candidate." : "Historical beam estimates for this candidate."),
    make("dl", {class: "checks-list"}, ...saved.checks.map(check => renderCheck(check, spec, true))));
}

function renderVerification() {
  const state = session();
  const candidate = currentCandidate();
  const body = id("verification-body");
  const exports = id("export-actions");
  const openStiffness = body.querySelector("#stiffness-details")?.open;
  const openModel = body.querySelector("#model-details")?.open;
  body.replaceChildren();
  exports.replaceChildren();
  if (kind === "auto" && isDirty()) {
    body.append(make("p", {class: "verification-empty"},
      state.searchRequest ? "Evaluating candidates…" : candidate ?
        "Previous results are outdated. Generate designs to assess this sketch." :
        "Results will appear after you find designs for this sketch."));
    if (candidate) body.append(savedPointChecks(candidate, state.evaluatedSpec));
    return;
  }
  if (!candidate) {
    body.append(make("p", {class: "verification-empty"},
      state.searchRequest ? "Evaluating candidates…" : "Generate a design to view its targets."));
    return;
  }
  const descriptions = {
    candidate: "Preliminary estimates at the requested stroke.",
    fails: candidate.verified ? "One or more simulation checks missed the target." :
      "One or more preliminary estimates missed the target.",
    incomplete: candidate.verified ? "Some simulation results are unavailable." :
      "Some preliminary estimates are unavailable.",
    pass: "Plate and beam checks passed. Z stiffness is a 3D beam estimate.",
    provisional: "Checks passed on the browser mesher. Verify in the desktop app before cutting.",
  };
  const labels = {
    candidate: "Beam estimate", fails: "Outside target limits",
    incomplete: "Assessment incomplete", pass: "Simulation passed",
    provisional: "Provisional (browser)",
  };
  const stage = candidate.verified ? "Simulation" : "Beam estimate";
  const dirty = isDirty();
  const outdated = dirty || candidate.historical;
  const summary = make("div", {class: "verification-summary " + (outdated ? "incomplete" : candidate.status)},
    icon(!outdated && candidate.status === "pass" ? "shield" : "info"),
    make("div", {}, make("strong", {}, dirty ? "Previous constraints" :
      candidate.historical ? "Saved candidate" : labels[candidate.status]),
      make("p", {}, dirty ? "Generate designs to assess the current constraints." :
        candidate.historical ? "Rerun simulation to assess this candidate." : descriptions[candidate.status])));
  if (state.verifyRequest) summary.setAttribute("aria-busy", "true");
  body.append(summary);
  const preferred = ["ratio", "force", "cross", "z", "drift", "stress"];
  const checks = candidate.checks.filter((check) => preferred.includes(check.key)).map((check) =>
    check.key === "ratio" && candidate.verified ? {...check, label: "Linear plate ratio"} : check);
  const other = candidate.checks.filter((check) => !preferred.includes(check.key));
  body.append(make("dl", {class: "checks-list", "aria-label": stage + " results"},
    ...checks.map((check) => renderCheck(check, state.evaluatedSpec, outdated))));
  const optionalNotes = [];
  if (candidate.notes?.length) {
    optionalNotes.push(make("ul", {class: "assessment-notes"},
      ...candidate.notes.map((note) => make("li", {}, note))));
  }
  if (other.length || optionalNotes.length) {
    const model = details("Additional model checks", openModel ?? (optionalNotes.length > 0 || other.some((check) => check.ok !== true || check.key !== "beam_ratio")),
      make("dl", {class: "checks-list"}, ...other.map((check) => renderCheck(check, state.evaluatedSpec, outdated))),
      ...optionalNotes);
    model.id = "model-details";
    body.append(model);
  }
  if (candidate.output_k) {
    const k = candidate.output_k;
    const values = make("dl", {class: "stiffness-values"});
    for (const axis of ["x", "y", "z", "rx", "ry", "rz"]) {
      const label = axis.length === 1 ? axis.toUpperCase() : "R" + axis[1].toLowerCase();
      const unit = axis.length === 1 ? "N/mm" : "N·mm/rad";
      values.append(make("div", {},
        make("dt", {}, label), make("dd", {}, checkText(k[axis], unit))));
    }
    const stiffness = details("Output stiffness and travel", openStiffness,
      make("p", {class: "stiffness-note"}, "Linear beam stiffness at the output with free input."),
      values,
      make("p", {class: "stiffness-note"},
        "Output travel " + checkText(candidate.output_travel, "mm") +
        " · Rotation " + checkText(candidate.rotation_rad, "rad")));
    stiffness.id = "stiffness-details";
    body.append(stiffness);
  }
  if (candidate.composition) {
    const builder = make("button", {type: "button", class: "button",
      title: "Download the selected composition for the Freeform builder"}, icon("download"), "Builder JSON");
    builder.addEventListener("click", () => downloadJSON(candidate.composition, "flexure-" + kind + "-builder.json"));
    const edit = make("button", {type: "button", class: "button",
      title: "Open the selected design in Freeform Builder"}, icon("arrow-up-right"), "Edit in Builder");
    edit.disabled = dirty;
    edit.addEventListener("click", () => {
      openPointCandidate(candidate, state);
    });
    exports.append(edit, builder);
  }
  if (candidate.scorecard && !dirty) {
    const report = make("button", {type:"button", class:"button report-link"}, icon("download"), "Simulation report");
    report.addEventListener("click", () => downloadJSON({
      format: "flexure-designer-report", version: 1, ...candidatePayload(candidate),
      status: candidate.status, checks: candidate.checks, notes: candidate.notes,
      output_k: candidate.output_k, composition: candidate.composition,
      scorecard: candidate.scorecard,
      stock: candidate.stock,
      assumptions: stockLabel(state.evaluatedSpec) + ", ground at mount anchors. Free-input beam stiffness. No physical calibration."
    }, "flexure-" + kind + "-report.json"));
    body.append(report);
  }
  if (candidate.savedRecord && !candidate.historical) body.append(savedPointChecks(candidate, state.evaluatedSpec));
  if (candidate.stock && !dirty) {
    const stock = candidate.stock;
    const web = stock.web_between_loops_mm == null ? "" :
      " · " + formatNumber(stock.web_between_loops_mm) + " mm min. between cut loops";
    body.append(make("p", {class: "stock-note"}, stockLabel(state.evaluatedSpec) +
      " · " + stock.depth_mm + " mm · E " + stock.E_mpa / 1000 + " GPa · nominal yield " +
      stock.yield_mpa + " MPa" + web + ". Registry values. Fatigue life unchecked."));
  }
  const locations = candidate.anchors.map(a =>
    make("li", {}, a.role === "mount" ? "Mount " : a.role === "input" ? "Input " : "Output ",
      [a.x, a.y].map(formatNumber).join(", ") + " mm"));
  body.append(details("Interface coordinates (X, Y)", false, make("ul", {class:"assessment-notes"}, ...locations)));
  const plateReady = !dirty && candidate.verified && candidate.status === "pass";
  for (const extension of ["svg", "dxf"]) {
    const button = make("button", {type: "button", class: "button",
      title: plateReady ? "Download verified " + extension.toUpperCase() + " plate" : candidate.provisional ?
        "Verified plate files need the desktop app" : "Available after simulation passes",
      "aria-label": "Export " + extension.toUpperCase(), "data-export": extension}, icon("download"), extension.toUpperCase());
    button.disabled = !plateReady;
    button.addEventListener("click", () => exportPlate(extension));
    exports.append(button);
  }
}

function renderAlternatives() {
  const state = session();
  const head = id("alternatives-head");
  const body = id("alternatives-body");
  const placeholder = id("alternatives-placeholder");
  const focusIndex = body.contains(document.activeElement) ? document.activeElement?.dataset.index : undefined;
  head.replaceChildren();
  body.replaceChildren();
  const dirty = isDirty(state);
  const pendingPoints = kind === "auto" && dirty;
  const count = pendingPoints ? 0 : state.candidates.length;
  id("alternative-count").textContent = count ? count + " shown" : "";
  id("ranking-label").textContent = pendingPoints || state.tried === null ? "" :
    (state.layoutsTried === null || state.layoutsTried === undefined ? "" : state.layoutsTried + " layouts · ") +
    state.tried + " evaluated · Ranked by beam estimates";
  placeholder.hidden = count > 0;
  placeholder.textContent = state.searchRequest ? "Evaluating candidates…" :
    state.error ? "Candidate generation stopped. Review the design constraints." :
    pendingPoints ? "Place the ports or let Studio find a layout to see ranked designs." : "No candidates generated.";
  if (!count) return;
  const dimensions = [state.evaluatedSpec.ratio === 1 ? "Blade (mm)" : "Hinge (mm)", "Depth (mm)"];
  const hasArm = state.candidates.some(candidate => candidate.arm != null);
  if (hasArm) dimensions.push("First output arm (mm)");
  const hasCoupler = state.candidates.some(candidate => candidate.coupler != null);
  if (hasCoupler) dimensions.push("Coupler (mm)");
  const hasFootprint = state.candidates.some(candidate => Number.isFinite(candidate.footprint_mm2));
  if (hasFootprint) dimensions.push("Footprint (mm²)");
  const metricHeadings = ["Ratio", "Force (N)", "Cross-axis (×)", "Out-of-plane (×)", "Drift (%)", "Stress (MPa)"];
  head.append(make("tr", {}, ...["Design", ...(kind === "auto" ? ["Mechanism"] : []),
    ...dimensions, ...metricHeadings, "Assessment"].map((label) =>
    make("th", {scope: "col"}, label))));
  state.candidates.forEach((candidate, index) => {
    const selected = index === state.selected;
    const button = make("button", {type: "button", class: "row-button", "aria-pressed": String(selected),
      "data-index": index}, "Design " + (index + 1));
    const numbers = [candidate.thickness, candidate.depth];
    if (hasArm) numbers.push(candidate.arm);
    if (hasCoupler) numbers.push(candidate.coupler);
    if (hasFootprint) numbers.push(candidate.footprint_mm2);
    for (const key of ["ratio", "force", "cross", "z", "drift", "stress"]) {
      numbers.push(checkByKey(candidate, key)?.value);
    }
    const historical = candidate.historical || dirty;
    const status = make("span", {class: "row-status " + (historical ? "incomplete" : candidate.status)},
      make("span", {"aria-hidden": "true", class: "status-dot"}),
      historical ? "Historical results" : candidate.status === "pass" ? "Simulation passed" : statusLabels[candidate.status]);
    const tr = make("tr", {class: selected ? "selected" : "", "data-index": index},
      make("td", {}, button), ...(kind === "auto" ? [make("td", {}, candidate.layout ?? "—")] : []),
      ...numbers.map((value) => make("td", {class: "numeric"}, formatNumber(value))),
      make("td", {}, status));
    tr.addEventListener("click", () => selectCandidate(index));
    body.append(tr);
  });
  if (focusIndex !== undefined) body.querySelector('button[data-index="' + focusIndex + '"]')?.focus({preventScroll: true});
}

function drawingLine(x1, y1, x2, y2, attributes = {}) {
  return svg("line", {x1, y1, x2, y2, ...attributes});
}

function drawingText(x, y, value, attributes = {}) {
  return svg("text", {x, y, "dominant-baseline": "central", ...attributes}, value);
}

function dimension(spec, size, vertical) {
  const offset = size * 3.2;
  const tick = size * 0.63;
  const length = vertical ? spec.height : spec.width;
  const line = (x1, y1, x2, y2, className) =>
    drawingLine(x1, y1, x2, y2, {class: className, "vector-effect": "non-scaling-stroke"});
  const dimensions = svg("g", vertical ? {transform: "translate(0 " + spec.height + ") rotate(-90)"} : {},
    line(0, -offset, length, -offset, "dimension-line"),
    line(0, -offset - tick, 0, -tick / 2, "dimension-line"),
    line(length, -offset - tick, length, -tick / 2, "dimension-line"),
    line(-tick / 2, -offset + tick / 2, tick / 2, -offset - tick / 2, "dimension-tick"),
    line(length - tick / 2, -offset + tick / 2, length + tick / 2, -offset - tick / 2, "dimension-tick"),
    drawingText(length / 2, -offset - size * 0.82, formatNumber(length) + " mm", {
      class: "dimension-text", "font-size": size * 0.92, "text-anchor": "middle",
    }));
  return dimensions;
}

function datum(spec, size) {
  const x = 0;
  const y = spec.height + size * 2.3;
  return svg("g", {class: "axes", "aria-hidden": "true"},
    drawingLine(x, y, x + size * 2.8, y, {class: "datum", "vector-effect": "non-scaling-stroke"}),
    drawingLine(x, y, x, y - size * 2.1, {class: "datum", "vector-effect": "non-scaling-stroke"}),
    drawingText(x + size * 3.3, y, "X", {fill: "#607694", "font-size": size * 0.83}),
    drawingText(x - size * 0.45, y - size * 2.62, "Y", {fill: "#607694", "font-size": size * 0.83}));
}

function beamPath(motion, fraction) {
  let path = "";
  for (let index = 0; index < motion.rest.length; index += 1) {
    const rest = motion.rest[index];
    const end = motion.end[index];
    if (!rest.length || rest.length !== end?.length) continue;
    const points = rest.map(([rx, ry], point) => {
      const [ex, ey] = end[point];
      const x = rx + (ex - rx) * fraction;
      const y = -(ry + (ey - ry) * fraction);
      return x.toFixed(5) + "," + y.toFixed(5);
    });
    path += "M" + points.join("L") + "Z";
  }
  return path;
}

function drawAnchor(anchor, spec, candidate, size) {
  const role = anchor.role === "mount" ? "ground" : anchor.role;
  if (!["ground", "input", "output"].includes(role)) return null;
  const moving = role !== "ground";
  const x = anchor.x;
  const y = spec.height - anchor.y;
  const group = svg("g", {class: "anchor-" + role, transform: "translate(" + x + " " + y + ")"});
  const label = role[0].toUpperCase() + role.slice(1);
  group.append(svg("title", {}, label + " at " + formatNumber(anchor.x) + ", " + formatNumber(anchor.y) + " mm" +
    (moving ? "" : ". Drag to reposition the mechanism.")));
  if (!moving) {
    group.dataset.ground = anchor.id;
    group.append(svg("circle", {r: size * 1.24, fill: "transparent"}));
  }
  group.append(
    svg("circle", {class: "anchor-ring", r: size * (moving ? 0.66 : 0.72), "stroke-width": size * 0.16}),
    svg("circle", {class: "anchor-dot", r: size * (moving ? 0.3 : 0.31)}));
  if (!moving) return group;
  const travel = role === "output" ? candidate.output_travel : spec.stroke;
  const vertical = spec.axis === "y";
  const sign = travel < 0 ? -1 : 1;
  const direction = vertical ? -sign : sign;
  const angle = vertical ? 90 * direction : direction === 1 ? 0 : 180;
  const length = size * 4.12;
  if (Number.isFinite(travel) && travel !== 0) {
    group.append(svg("path", {
      class: "anchor-direction",
      transform: "rotate(" + angle + ")",
      "stroke-width": size * 0.33,
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
      d: "M" + size + ",0H" + length + "m" + -size * 0.82 + "," + -size * 0.56 +
        "L" + length + ",0l" + -size * 0.82 + "," + size * 0.56,
    }));
  }
  const textX = vertical ? size : length * direction / 2;
  const textY = vertical ? (length * direction / 2) : -size * 0.94;
  group.append(drawingText(textX, textY, label, {
    class: "anchor-text", "font-size": size * 0.98, "text-anchor": vertical ? "start" : "middle",
  }));
  return group;
}

function previewPoints(spec, draft, size) {
  const points = {};
  for (const [key, point] of Object.entries(draft.points)) {
    if (point.x === null && point.y === null) continue;
    const position = (value, limit, offset) => Number.isFinite(value)
      ? Math.min(limit + size * 2, Math.max(-size * 2, value)) : limit * offset;
    points[key] = {
      x: position(point.x, spec.width, key === "a" ? 0.7 : 0.3),
      y: spec.height - position(point.y, spec.height, key === "b" || key === "output" ? 0.7 : 0.3),
      valid: Number.isFinite(point.x) && Number.isFinite(point.y) &&
        point.x >= 0 && point.x <= spec.width && point.y >= 0 && point.y <= spec.height,
    };
  }
  return points;
}

function drawDraft(spec, points) {
  const path = ["M0,0H" + spec.width + "V" + spec.height + "H0Z"];
  const holes = spec.holes.length ? spec.holes : defaultHoles(spec.width, spec.height);
  for (const {x, y, diameter} of holes) {
    if (![x, y, diameter].every(Number.isFinite) || diameter <= 0) continue;
    const r = diameter / 2;
    const v = spec.height - y;
    path.push("M" + (x - r) + "," + v + "a" + r + "," + r + " 0 1 0 " + diameter + ",0a" +
      r + "," + r + " 0 1 0 " + -diameter + ",0Z");
  }
  const clip = svg("clipPath", {id: "draft-envelope"}, svg("rect", {width: spec.width, height: spec.height}));
  geometry.append(svg("defs", {}, clip),
    svg("path", {d: path.join(""), class: "draft-plate", "clip-path": "url(#draft-envelope)"}),
    svg("rect", {width: spec.width, height: spec.height, class: "draft-outline"}));
  geometry.append(svg("rect", {x: 11, y: 11, width: spec.width - 22, height: spec.height - 22,
    class: "draft-frame"}));
  const layout = points.a ? spec.ratio === 1 ? [["a", "b"], ["input", "output"]] :
    [["input", "a"], ["a", "b"], ["b", "output"]] : spec.ratio === 1 ? [["input", "output"]] : [];
  for (const [from, to] of layout) {
    const a = points[from];
    const b = points[to];
    if (a?.valid && b?.valid) geometry.append(drawingLine(a.x, a.y, b.x, b.y, {class: "draft-link"}));
  }
}

function drawPoint(key, view, draft, scale, candidate) {
  const ground = key === "a" || key === "b";
  const role = ground ? "ground" : key;
  const attributes = {
    class: "point-handle point-" + key + " anchor-" + role + (view.valid ? "" : " point-invalid"),
    transform: "translate(" + view.x + " " + view.y + ")",
    "data-point": key,
  };
  const label = pointLabels[key];
  const coordinates = draft.points[key];
  const viewport = geometry.viewBox.baseVal;
  const labelRight = view.x > viewport.x + viewport.width - 65 / scale ? false :
    ground || view.x < viewport.x + 65 / scale;
  const group = svg("g", attributes,
    svg("title", {}, label + " · X " + formatNumber(coordinates.x) + ", Y " + formatNumber(coordinates.y) + " mm · Drag to move" +
      (ground && session().supportMode === "automatic" ? " and fix this layout" : "")),
    svg("circle", {r: 13 / scale, fill: "transparent"}),
    svg("circle", {class: "anchor-ring", r: 6.7 / scale, "vector-effect": "non-scaling-stroke"}),
    svg("circle", {class: "anchor-dot", r: 2.7 / scale}),
    drawingText(labelRight ? 10 / scale : -10 / scale, 0, label, {
      class: "anchor-text", "text-anchor": labelRight ? "start" : "end",
    }));
  if (!ground && view.valid) {
    const sign = key === "output" && candidate?.output_travel < 0 ? -1 : 1;
    const rotation = draft.axis === "y" ? -90 * sign : sign > 0 ? 0 : 180;
    group.append(svg("path", {class: "anchor-direction port-arrow",
      d: "M10 0H30M25 -5L30 0L25 5",
      transform: "rotate(" + rotation + ") scale(" + 1 / scale + ")"}));
  }
  return group;
}

function drawHole(hole, index, spec, scale) {
  const {x, y, diameter} = hole;
  if (![x, y, diameter].every(Number.isFinite) || diameter <= 0) return null;
  const label = "Mounting hole " + (index + 1) + " · X " + formatNumber(x) + ", Y " + formatNumber(y) + " mm";
  const marker = svg("g", {class: "hole-handle", "data-hole": index, tabindex: "0", role: "button", "aria-label": label,
    "aria-pressed": String(session().selectedHole === index), transform: "translate(" + x + " " + (spec.height - y) + ")"},
  svg("title", {}, label + " · Drag to move"),
  svg("circle", {r: Math.max(diameter / 2, 8 / scale), fill: "transparent"}),
  svg("circle", {class: "hole-ring", r: diameter / 2}),
  svg("path", {class: "hole-cross", d: "M-3.5 0H3.5M0 -3.5V3.5", transform: "scale(" + 1 / scale + ")"}));
  return marker;
}

function validDimension(value) {
  return Number.isFinite(value) && value >= 25 && value <= 500;
}

function draftEnvelope(state) {
  return {
    width: validDimension(state.draft.width) ? state.draft.width : state.evaluatedSpec?.width ?? presets.auto.width,
    height: validDimension(state.draft.height) ? state.draft.height : state.evaluatedSpec?.height ?? presets.auto.height,
  };
}

function renderDrawing() {
  const state = session();
  const candidate = currentCandidate();
  const pointMode = kind === "auto";
  const draftLayout = pointMode && (isDirty() || !candidate?.path);
  const placeholder = id("drawing-placeholder");
  const isEmpty = !draftLayout && !candidate?.path;
  const motionAvailable = !draftLayout && !!candidate?.motion?.rest?.length && !!candidate.motion?.end?.length;
  placeholder.hidden = !isEmpty;
  placeholder.textContent = state.searchRequest ? "Generating geometry…" : "No geometry to preview";
  geometry.hidden = isEmpty;
  id("motion-controls").hidden = !motionAvailable;
  id("motion-slider").hidden = !showMotion;
  id("animate").hidden = !showMotion;
  if (!showMotion || !motionAvailable) stopAnimation();
  id("motion-legend").hidden = !motionAvailable || !showMotion;
  id("show-motion").checked = showMotion;
  id("motion-position").value = motionPercent;
  id("motion-amount").value = motionPercent + "%";
  id("zoom-in").disabled = isEmpty || zoom >= 4;
  id("zoom-out").disabled = isEmpty || zoom <= 0.76;
  id("fit-view").disabled = isEmpty;
  const focusedHole = geometry.contains(document.activeElement) ? document.activeElement.dataset.hole : undefined;
  geometry.replaceChildren();
  const caption = id("preview-detail");
  caption.textContent = "";
  if (isEmpty) return;
  const spec = draftLayout ? {...state.draft, ...draftEnvelope(state)} : state.evaluatedSpec;
  geometry.setAttribute("role", pointMode ? "group" : "img");
  const largest = Math.max(spec.width, spec.height);
  const size = Math.max(largest * 0.026, Math.min(spec.width, spec.height) * 0.028);
  const offset = size * 7.6;
  const width = (spec.width + offset * 2) / zoom;
  const height = (spec.height + offset * 1.8) / zoom;
  geometry.setAttribute("viewBox", [spec.width / 2 - width / 2, spec.height / 2 - height / 2, width, height].join(" "));
  const scale = geometry.getScreenCTM()?.a || 1;
  geometry.style.setProperty("--label", (12 / scale) + "px");
  geometry.style.setProperty("--halo", (2.5 / scale) + "px");
  const layoutName = candidate?.layout || (spec.ratio === 1 ? "Translation guide" : "Lever reducer");
  geometry.setAttribute("aria-label", (draftLayout ? "Draft point layout" : "Top view · " + layoutName) +
    ", " + formatNumber(spec.width) + " by " + formatNumber(spec.height) + " millimeters");

  const points = pointMode ? previewPoints(spec, state.draft, size) : null;
  if (pointMode && draftLayout && state.supportMode === "automatic") {
    delete points.a;
    delete points.b;
  }
  if (draftLayout) {
    drawDraft(spec, points);
  } else {
    geometry.append(svg("path", {d: candidate.path, transform: "translate(0 " + spec.height + ") scale(1 -1)",
      fill: "#dce7f5", stroke: "#667e9f", "stroke-width": "1.1", "fill-rule": "evenodd", "vector-effect": "non-scaling-stroke"}));
  }
  if (!draftLayout || validDimension(state.draft.width)) geometry.append(dimension(spec, size, false));
  if (!draftLayout || validDimension(state.draft.height)) geometry.append(dimension(spec, size, true));
  geometry.append(datum(spec, size));
  if (motionAvailable && showMotion) {
    geometry.append(svg("path", {class: "deflection", d: beamPath(candidate.motion, motionPercent / 100),
      transform: "translate(0 " + spec.height + ")", fill: "#b284df24", stroke: "#8651ba",
      "stroke-width": "1.25", "vector-effect": "non-scaling-stroke"}));
  }
  if (pointMode) {
    geometry.append(svg("g", {class: "placement-zones", "aria-hidden": "true"}));
    drawPlacementZones();
    const holes = spec.holes.length ? spec.holes : defaultHoles(spec.width, spec.height);
    holes.forEach((hole, index) => {
      const marker = drawHole(hole, index, spec, scale);
      if (marker) geometry.append(marker);
    });
    for (const [key, location] of Object.entries(points)) {
      geometry.append(drawPoint(key, location, state.draft, scale, draftLayout ? null : candidate));
    }
    if (focusedHole !== undefined) geometry.querySelector('[data-hole="' + focusedHole + '"]')?.focus({preventScroll: true});
  } else {
    for (const anchor of candidate.anchors || []) {
      const drawing = drawAnchor(anchor, spec, candidate, size);
      if (drawing) geometry.append(drawing);
    }
  }
  if (groundDrag) {
    const x = groundDrag.x;
    const y = spec.height - groundDrag.y;
    geometry.append(svg("circle", {cx: x, cy: y, r: size * 0.77,
      fill: "#fff", stroke: "#2458dc", "stroke-width": size * 0.16}),
    drawingText(x + size * 1.1, y, "New reference", {
      class: "dimension-text", "font-size": size, "text-anchor": "start",
    }));
  }
  caption.textContent = draftLayout ? "Dashed line · 11 mm frame" :
    stockLabel(spec) + " · " + formatNumber(candidate.depth) + " mm";
}

id("zoom-in").addEventListener("click", () => { zoom = Math.min(4, zoom * 1.25); renderDrawing(); });
id("zoom-out").addEventListener("click", () => { zoom = Math.max(0.76, zoom / 1.25); renderDrawing(); });
id("fit-view").addEventListener("click", () => { zoom = 1; renderDrawing(); });
id("toggle-grid").addEventListener("click", (event) => {
  const shown = !id("drawing").classList.toggle("grid-off");
  event.currentTarget.setAttribute("aria-pressed", String(shown));
});
id("show-motion").addEventListener("change", (event) => {
  showMotion = event.target.checked;
  renderDrawing();
});
let animation;
function stopAnimation() {
  cancelAnimationFrame(animation);
  animation = null;
  id("animate").textContent = "Play";
}
id("animate").addEventListener("click", () => {
  if (animation) return stopAnimation();
  const start = performance.now();
  id("animate").textContent = "Pause";
  function frame(now) {
    motionPercent = Math.round(50 - 50 * Math.cos((now - start) * Math.PI / 1400));
    const overlay = geometry.querySelector(".deflection");
    if (!showMotion || !overlay || !currentCandidate()?.motion) return stopAnimation();
    overlay.setAttribute("d", beamPath(currentCandidate().motion, motionPercent / 100));
    id("motion-position").value = motionPercent;
    id("motion-amount").value = motionPercent + "%";
    animation = requestAnimationFrame(frame);
  }
  animation = requestAnimationFrame(frame);
});
id("motion-position").addEventListener("input", (event) => {
  stopAnimation();
  motionPercent = Number(event.target.value);
  renderDrawing();
});

function pointerLocation(event) {
  const transform = geometry.getScreenCTM();
  return transform ? new DOMPoint(event.clientX, event.clientY).matrixTransform(transform.inverse()) : null;
}

function snapPort(spec, key, next) {
  if ((key === "input" || key === "output") && spec.ratio === 1) {
    const other = spec.points[key === "input" ? "output" : "input"];
    if (Number.isFinite(other[spec.axis])) next[spec.axis] = other[spec.axis];
  }
  return next;
}

function writePoint(key, next, snap = true) {
  const state = session();
  const spec = state.draft;
  const port = key === "input" || key === "output";
  if (snap) snapPort(spec, key, next);
  if (spec.points[key].x === next.x && spec.points[key].y === next.y) return false;
  Object.assign(spec.points[key], next);
  if (!port && state.supportMode === "automatic") {
    state.supportMode = "fixed";
    state.searchRequest?.abort();
    state.searchRequest = null;
    renderForm();
  } else {
    for (const axis of ["x", "y"]) {
      form.elements.namedItem("points." + key + "." + axis).value = next[axis];
    }
  }
  return true;
}

function editableHoles(state) {
  const spec = state.draft;
  if (!spec.holes.length) {
    const {width, height} = draftEnvelope(state);
    spec.holes = defaultHoles(width, height);
  }
  return spec.holes;
}

function removeCanvasHole(index) {
  const state = session();
  editableHoles(state).splice(index, 1);
  state.selectedHole = null;
  renderHoles();
  onDraftChange();
}

id("remove-sketch-hole").addEventListener("click", () => {
  removeCanvasHole(session().selectedHole);
  id("sketch-controls").querySelector('[data-tool="move"]').focus();
});

function completeCanvasAction() {
  const state = session();
  const {placingBoth} = state;
  state.tool = placingBoth && !portsPlaced()
    ? portPlaced(state.draft.points, "input") ? "output" : "input"
    : "move";
  if (state.tool === "move") state.placingBoth = false;
  onDraftChange();
  if (placingBoth && portsPlaced()) search();
}

function tryPortPlacement(point) {
  if (!placement) return false;
  if (!placement.result) {
    if (!placement.failed) placement.pendingClick = point;
    return false;
  }
  placement.pendingClick = null;
  const {nearest, valid} = nearestPlacement(point);
  if (!valid) {
    placement.feedback = nearest ? placementDirection(point, nearest) : null;
    renderPlacement();
    return false;
  }
  writePoint(placement.context.tool, point);
  completeCanvasAction();
  return true;
}

// Chrome rounds click coordinates to whole CSS pixels. Keep the precise
// release position so the point lands exactly where the ghost appeared.
let sketchRelease = null;
geometry.addEventListener("pointerup", (event) => {
  sketchRelease = kind === "auto" && session().tool !== "move" ? event : null;
});
geometry.addEventListener("click", (event) => {
  const release = sketchRelease;
  sketchRelease = null;
  if (kind !== "auto") return;
  const state = session();
  const {tool} = state;
  if (tool === "move") return;
  const point = pointerLocation(release && release.pointerId === event.pointerId ? release : event);
  if (!point) return;
  const {width, height} = draftEnvelope(state);
  const next = {x: Math.round(point.x * 100) / 100, y: Math.round((height - point.y) * 100) / 100};
  if (state.supportMode === "automatic" && (tool === "input" || tool === "output")) {
    refreshPlacement();
    tryPortPlacement(snapPort(state.draft, tool, next));
    return;
  }
  if (next.x < 0 || next.x > width || next.y < 0 || next.y > height) return;
  if (tool === "hole") {
    const holes = editableHoles(state);
    if (holes.length >= 32) {
      announce("The plate can hold up to 32 mounting holes.", true);
      return;
    }
    state.selectedHole = holes.length;
    holes.push({...next, diameter: 3.2});
    renderHoles();
  } else {
    writePoint(tool, next);
  }
  completeCanvasAction();
});

function clearCanvasCursor() {
  id("canvas-coordinate").hidden = true;
  id("placement-pointer-hint").hidden = true;
  geometry.querySelector(".placement-cursor")?.remove();
  geometry.querySelector(".placement-target")?.remove();
}

function updateCanvasCursor(point) {
  const state = session();
  const tool = placement?.context.tool ?? state.tool;
  const {height} = draftEnvelope(state);
  const coordinate = id("canvas-coordinate");
  coordinate.hidden = false;
  coordinate.value = "X " + point.x.toFixed(2) + " · Y " + point.y.toFixed(2) + " mm";
  if (tool === "move") return;
  const guidance = id("placement-pointer-hint");
  const {nearest, valid} = nearestPlacement(point);
  const status = !placement?.result ? "pending" : valid ? "available" : "invalid";
  if (placement) {
    if (placement.feedback && (valid || placement.feedback !== placementDirection(point, nearest))) {
      placement.feedback = null;
      renderPlacement();
    }
    guidance.hidden = !placement.result;
    guidance.dataset.status = status;
    guidance.textContent = valid ? "Within layout estimate" : placementDirection(point, nearest);
  }
  const scale = geometry.getScreenCTM()?.a || 1;
  const target = geometry.querySelector(".placement-target");
  if (!valid && nearest && Math.hypot(nearest.x - point.x, nearest.y - point.y) * scale > 10) {
    const marker = target ?? geometry.appendChild(svg("g", {class: "placement-target", "aria-hidden": "true"}));
    marker.replaceChildren(
      drawingLine(point.x, height - point.y, nearest.x, height - nearest.y),
      svg("circle", {cx: nearest.x, cy: height - nearest.y, r: 4 / scale}),
    );
  } else {
    target?.remove();
  }
  const ghost = geometry.querySelector(".placement-cursor") ??
    geometry.appendChild(svg("circle", {"aria-hidden": "true", class: "placement-cursor"}));
  ghost.setAttribute("cx", point.x);
  ghost.setAttribute("cy", height - point.y);
  ghost.setAttribute("r", tool === "hole" ? 1.6 : 8 / scale);
  ghost.dataset.status = status;
}

geometry.addEventListener("pointerleave", () => {
  if (placement) placement.pointer = null;
  clearCanvasCursor();
});
geometry.addEventListener("keydown", (event) => {
  if (kind !== "auto") return;
  const marker = event.target.closest("[data-hole]");
  if (!marker) return;
  const index = Number(marker.dataset.hole);
  const state = session();
  const directions = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowDown: [0, -1], ArrowUp: [0, 1]};
  if (event.key === "Delete" || event.key === "Backspace") {
    removeCanvasHole(index);
    geometry.querySelector('[data-hole="' + index + '"]')?.focus({preventScroll: true});
  } else if (event.key === "Enter" || event.key === " ") {
    state.selectedHole = index;
    renderDrawing();
    renderSketchControls();
  } else if (Object.hasOwn(directions, event.key)) {
    const [dx, dy] = directions[event.key];
    const step = event.shiftKey ? 2 : 0.5;
    const hole = editableHoles(state)[index];
    const {width, height} = draftEnvelope(state);
    hole.x = Math.min(width, Math.max(0, hole.x + dx * step));
    hole.y = Math.min(height, Math.max(0, hole.y + dy * step));
    state.selectedHole = index;
    renderHoles();
    onDraftChange();
  } else {
    return;
  }
  event.preventDefault();
});
id("drawing").addEventListener("keydown", (event) => {
  if (kind === "auto" && event.key === "Escape") setCanvasTool("move");
});

geometry.addEventListener("pointerdown", (event) => {
  if (event.button !== 0 || pointDrag || groundDrag) return;
  if (kind === "auto" && session().tool !== "move") return;
  const handle = event.target.closest("[data-point]");
  const hole = event.target.closest("[data-hole]");
  const ground = event.target.closest("[data-ground]");
  if (!handle && !hole && (!ground || isDirty() || session().searchRequest)) return;
  const point = pointerLocation(event);
  if (!point) return;
  event.preventDefault();
  const state = session();
  const spec = state.draft;
  if (handle || hole) {
    const position = (handle ?? hole).transform.baseVal.getItem(0).matrix;
    const {width, height} = draftEnvelope(state);
    // The preview can resize when the results clear. Keep the coordinate
    // transform from pointerdown for the entire drag.
    pointDrag = {state, spec, key: handle?.dataset.point, hole: hole ? Number(hole.dataset.hole) : null,
      pointer: event.pointerId,
      inverse: geometry.getScreenCTM().inverse(), point, width, height,
      originX: position.e, originY: height - position.f};
    geometry.classList.add("dragging-point");
    pointDrag.guided = state.supportMode === "automatic" && (pointDrag.key === "input" || pointDrag.key === "output");
    if (pointDrag.guided) {
      refreshPlacement();
      if (placement) placement.pendingDrop = null;
    }
    if (hole) {
      state.selectedHole = pointDrag.hole;
      renderDrawing();
      renderSketchControls();
    }
  } else {
    groundDrag = {pointer: event.pointerId, point, originX: spec.x, originY: spec.y, x: spec.x, y: spec.y};
  }
  geometry.setPointerCapture(event.pointerId);
});

geometry.addEventListener("pointermove", (event) => {
  if (kind === "auto" && !pointDrag?.guided) {
    const state = session();
    const cursor = pointerLocation(event);
    const {width, height} = draftEnvelope(state);
    const inside = cursor && cursor.x >= 0 && cursor.x <= width && cursor.y >= 0 && cursor.y <= height;
    if (inside) {
      const point = snapPort(state.draft, state.tool, {
        x: Math.round(cursor.x * 100) / 100, y: Math.round((height - cursor.y) * 100) / 100,
      });
      if (placement) placement.pointer = point;
      updateCanvasCursor(point);
    } else {
      if (placement) placement.pointer = null;
      clearCanvasCursor();
    }
  }
  if (pointDrag?.pointer === event.pointerId) {
    const {state, spec, key, hole, point, originX, originY, width, height} = pointDrag;
    if (state !== session() || spec !== state.draft) return;
    const next = pointDrag.guided ? pointerLocation(event) :
      new DOMPoint(event.clientX, event.clientY).matrixTransform(pointDrag.inverse);
    if (!next) return;
    let dx = next.x - point.x, dy = point.y - next.y;
    if (event.shiftKey) {
      if (Math.abs(dx) >= Math.abs(dy)) dy = 0;
      else dx = 0;
    }
    const move = (origin, delta, limit) =>
      delta === 0 ? origin : Math.min(limit, Math.max(0, Math.round((origin + delta) * 100) / 100));
    const x = move(originX, dx, width);
    const y = move(originY, dy, height);
    if (pointDrag.guided) {
      const candidate = snapPort(spec, key, {x, y});
      pointDrag.next = candidate;
      if (placement) placement.pointer = candidate;
      updateCanvasCursor(candidate);
      return;
    }
    if (hole !== null) {
      const current = spec.holes[hole];
      if (current ? x === current.x && y === current.y : x === originX && y === originY) return;
      Object.assign(editableHoles(state)[hole], {x, y});
      const prefix = "holes." + hole + ".";
      if (form.elements.namedItem(prefix + "x")) {
        form.elements.namedItem(prefix + "x").value = x;
        form.elements.namedItem(prefix + "y").value = y;
      }
    } else if (!writePoint(key, {x, y})) {
      return;
    }
    onDraftChange();
    return;
  }
  if (groundDrag?.pointer !== event.pointerId) return;
  const point = pointerLocation(event);
  if (!point) return;
  const spec = session().draft;
  const clamp = (value, limit) => Math.round(Math.max(0, Math.min(limit - 0.01, value)) * 100) / 100;
  groundDrag.x = clamp(groundDrag.originX + point.x - groundDrag.point.x, spec.width);
  groundDrag.y = clamp(groundDrag.originY - point.y + groundDrag.point.y, spec.height);
  renderDrawing();
});

function commitPortDrop(key, next) {
  const {nearest, valid} = nearestPlacement(next);
  if (valid) {
    if (writePoint(key, next)) onDraftChange();
  } else if (placement?.result?.repair && !nearest) {
    setCanvasTool(key);
  } else {
    announce(placement?.result ? placementDirection(next, nearest) :
      "Placement guidance is unavailable. Use Point coordinates to set the port.", true);
  }
  refreshPlacement();
}

function finishDrag(event) {
  if (pointDrag?.pointer === event.pointerId) {
    const {hole, spec, guided, next, key} = pointDrag;
    const sameDraft = spec === session().draft;
    pointDrag = null;
    geometry.classList.remove("dragging-point");
    if (hole !== null && sameDraft) renderHoles();
    if (guided && sameDraft) {
      if (event.type === "pointerup" && next) {
        if (placement && !placement.result && !placement.failed) {
          placement.pendingDrop = next;
          return;
        }
        commitPortDrop(key, next);
      } else {
        refreshPlacement();
      }
    }
  }
  if (groundDrag?.pointer !== event.pointerId) return;
  const {x, y, originX, originY} = groundDrag;
  groundDrag = null;
  if (event.type === "pointerup" && (x !== originX || y !== originY)) {
    Object.assign(session().draft, {x, y});
    renderForm(true);
    onDraftChange();
  }
  renderDrawing();
}
for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) {
  geometry.addEventListener(event, finishDrag);
}

new ResizeObserver(renderDrawing).observe(id("drawing"));
renderForm();
loadTab(kind);
flexureWorkspace.registerProject({capture: capturePointProject, restore: restorePointProject, describe: describePointProject});
