"use strict";

const interfaceEditor = (() => {
  const keys = ["a", "b", "input", "output"];
  const names = {a: "Ground A", b: "Ground B", input: "Input", output: "Output"};
  const modes = {fixed: "Fixed", bounded: "Bounded", free: "Free"};
  const modeHelp = {
    fixed: "Keep this point at its exact coordinates.",
    bounded: "Let the search move this point within the shaded region.",
    free: "The search may move this point anywhere inside the envelope.",
  };
  const presets = {
    folded15: {
      width: 130, height: 52, ratio: 15, tolerance: 10, max_force: 5, max_drift: 5,
      min_cross: 5, min_z: 0.5, positions: [[109, 13], [69, 38], [39, 19], [13, 34]],
    },
    guide: {
      width: 100, height: 100, ratio: 1, tolerance: 5, max_force: 30, max_drift: 0.1,
      min_cross: 200, min_z: 3, positions: [[45, 65], [45, 35], [45, 50], [71, 50]],
    },
  };
  const optional = ["min_cross_n_mm", "min_z_n_mm", "max_travel_n_mm", "max_rotation_deg"];
  const numeric = {
    width: ["Envelope width", "mm", 25, 500],
    height: ["Envelope height", "mm", 25, 500],
    stroke: ["Input stroke", "mm", 0.01, 3],
    ratio: ["Input/output ratio", "×", 1, 200],
    tolerance: ["Ratio tolerance", "%", 0.001, 100],
    max_force: ["Max. drive force", "N", 0, 1e6],
    max_drift: ["Max. lateral drift", "%", 0, 100],
    max_stress: ["Max. stress", "MPa", 1, 1500],
    min_cross: ["Min. cross-axis stiffness ratio", "×", 0, 1e8],
    min_z: ["Min. out-of-plane stiffness ratio", "×", 0, 1e8],
    min_cross_n_mm: ["Min. cross-axis stiffness", "N/mm", 0, 1e9],
    min_z_n_mm: ["Min. out-of-plane stiffness", "N/mm", 0, 1e9],
    max_travel_n_mm: ["Max. travel stiffness", "N/mm", 0, 1e9],
    max_rotation_deg: ["Max. rotation", "°", 1e-8, 180],
  };
  const fmt = new Intl.NumberFormat(undefined, {maximumFractionDigits: 3});
  const prefix = "interface-editor-";
  const extent = 500;
  const maxKeepouts = 32;
  let ui, draft, pending, result, drag;
  let verdict = 0;
  let selection = "input";
  let camera = {zoom: 1, x: 0, y: 0};
  let view;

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

  function button(label, action, id, attributes = {}) {
    const node = element("button", {type: "button", ...attributes}, label);
    if (id) node.id = prefix + id;
    node.addEventListener("click", action);
    return node;
  }

  function format(value, unit = "") {
    if (!Number.isFinite(value)) return "—";
    const display = value && Math.abs(value) < 0.001 ? value.toExponential(2) : fmt.format(value);
    return unit ? `${display} ${unit}` : display;
  }

  function example(key) {
    const {positions, ...values} = presets[key];
    return {axis: "y", stroke: 1, max_stress: 750, ...values,
      points: Object.fromEntries(keys.map((name, i) => [name, {
        x: positions[i][0], y: positions[i][1], mode: "fixed", dx: 4, dy: 4,
      }])), keepouts: [], holes: []};
  }

  function validNumber(value, min, max) {
    return Number.isFinite(value) && value >= min && value <= max;
  }

  function dims() {
    return [validNumber(draft.width, 25, extent) ? draft.width : 130,
      validNumber(draft.height, 25, extent) ? draft.height : 52];
  }

  function field(key, label, unit, value, onInput, min, max) {
    const input = element("input", {id: prefix + key.replace(/_/g, "-"), type: "number", step: "any",
      min, max, inputmode: "decimal", required: ""});
    input.value = value ?? "";
    input.addEventListener("input", () => onInput(Number.isFinite(input.valueAsNumber) ? input.valueAsNumber : null));
    const control = element("span", {class: "ie-value"}, input,
      unit ? element("span", {"aria-hidden": "true"}, unit) : "");
    return {input, label: element("label", {class: "ie-field"}, label, control)};
  }

  function selectField(key, label, pairs, action) {
    const node = element("select", {id: prefix + key}, ...pairs.map(([value, name]) => element("option", {value}, name)));
    node.addEventListener("change", () => action(node.value));
    return {input: node, label: element("label", {class: "ie-field"}, label, node)};
  }

  function build() {
    const dialog = element("dialog", {id: prefix + "dialog", "aria-labelledby": prefix + "title"});
    const close = button("×", closeDialog, "close", {"aria-label": "Close interface designer", class: "ie-close", autofocus: ""});
    const header = element("div", {class: "ie-header"}, element("div", {},
      element("h2", {id: prefix + "title"}, "Design from interfaces"),
      element("p", {}, "Set the mounting, input and output locations. Search for a flexure that fits.")), close);
    const picker = selectField("example", "Load example", [
      ["", "Choose an example"], ["folded15", "Folded reducer · 15:1"], ["guide", "Translation guide · 1:1"],
    ], key => {
      if (!key) return;
      useDraft(example(key));
      message("Example loaded.");
    });
    const load = button("Use canvas anchors", () => importAnchors(true), "import");
    const fit = button("Fit", fitView, "fit", {"aria-label": "Fit layout to view"});
    const zoomOut = button("−", () => zoomBy(1 / 1.35), "zoom-out", {"aria-label": "Zoom out"});
    const zoomIn = button("+", () => zoomBy(1.35), "zoom-in", {"aria-label": "Zoom in"});
    const add = button("+ Keep-out", addKeepout, "add-keepout", {"aria-label": "Add keep-out"});
    const canvas = svg("svg", {id: prefix + "canvas", role: "img", "aria-labelledby": prefix + "canvas-title"});
    const caption = element("span", {}, "");
    const readout = element("span", {class: "ie-map-readout"});
    const map = element("div", {class: "ie-map"}, canvas);
    canvas.addEventListener("pointerdown", beginDrag);
    canvas.addEventListener("pointermove", moveDrag);
    for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) {
      canvas.addEventListener(event, finishDrag);
    }
    const toolbar = element("div", {class: "ie-map-tools"}, add,
      element("div", {class: "ie-zoom-tools"}, zoomOut, zoomIn, fit));
    const board = element("section", {class: "ie-board", "aria-label": "Layout diagram"}, toolbar, map,
      element("div", {class: "ie-map-footer"}, caption, readout));

    const points = element("div", {class: "ie-point-list", role: "group", "aria-label": "Point selection"});
    const pointButtons = Object.fromEntries(keys.map(key => {
      const mode = element("small");
      const control = button(names[key], () => choose(key), "select-" + key,
        {class: "ie-point-row", "data-kind": key, "aria-pressed": "false"});
      control.prepend(element("span", {class: "ie-dot", "aria-hidden": "true"}));
      control.append(mode);
      points.append(control);
      return [key, {mode, control}];
    }));
    const keepouts = element("div", {class: "ie-keepout-list", role: "group", "aria-label": "Keep-out selection"});
    const inspector = element("div", {class: "ie-inspector"});
    const sidebar = element("section", {class: "ie-sidebar", "aria-labelledby": prefix + "points-title"},
      element("h3", {id: prefix + "points-title"}, "Interfaces"), points, keepouts, inspector);

    const inputs = {};
    for (const [key, [label, unit, min, max]] of Object.entries(numeric)) {
      inputs[key] = field(key, label, unit, null, value => {
        draft[key] = value;
        changed();
        draw();
      }, min, max);
      if (optional.includes(key)) {
        inputs[key].input.required = false;
        inputs[key].input.placeholder = "Optional";
      }
    }
    const axis = selectField("axis", "Motion axis", [["y", "Y"], ["x", "X"]], value => {
      draft.axis = value;
      changed();
      draw();
    });
    const stock = element("p", {class: "ie-help"});
    const outputTarget = element("p", {class: "ie-help ie-output-target"});
    const motion = element("section", {class: "ie-motion", "aria-labelledby": prefix + "motion-title"},
      element("div", {class: "ie-heading"}, element("h3", {id: prefix + "motion-title"}, "Motion targets"), outputTarget),
      element("div", {class: "ie-fields"}, axis.label, inputs.stroke.label, inputs.ratio.label), stock);
    const advanced = element("details", {class: "ie-advanced"}, element("summary", {}, "Envelope and design limits"),
      element("div", {class: "ie-fields"}, ...["width", "height", "tolerance", "max_force", "max_drift", "max_stress",
        "min_cross", "min_z", ...optional].map(key => inputs[key].label)));
    const source = element("p", {class: "ie-source", hidden: ""});
    const results = element("section", {id: prefix + "results", class: "ie-results", hidden: ""});
    const body = element("div", {class: "ie-body"},
      element("div", {class: "ie-setup"}, picker.label, load), source,
      element("div", {class: "ie-workspace"}, board, sidebar), motion, advanced, results);
    const status = element("p", {id: prefix + "status", class: "ie-status", role: "status", "aria-live": "polite"});
    const run = element("button", {type: "submit", id: prefix + "run", class: "ie-primary"}, "Search designs");
    const cancel = button("Cancel search", cancelSearch, "cancel", {hidden: ""});
    const openResult = button("Edit in Freeform", transfer, "open-result", {class: "ie-primary", hidden: ""});
    const footer = element("div", {class: "ie-footer"}, status, element("div", {class: "ie-actions"}, run, cancel, openResult));
    const form = element("form", {novalidate: ""}, header, body, footer);
    form.addEventListener("submit", event => {
      event.preventDefault();
      if (!pending) search();
    });
    dialog.addEventListener("keydown", event => event.stopPropagation());
    dialog.addEventListener("cancel", event => {
      event.preventDefault();
      closeDialog();
    });
    dialog.addEventListener("close", () => {
      if (!dialog.open) stop();
    });
    dialog.append(form);
    document.body.append(dialog);
    new ResizeObserver(() => {
      if (dialog.open) draw();
    }).observe(map);
    return {dialog, body, source, stock, status, run, cancel, openResult, picker, load, add, canvas, caption, readout,
      zoomIn, zoomOut, pointButtons, keepouts, inspector, inputs, axis, advanced, outputTarget, results, pointInputs: {}};
  }

  function message(text, error = false) {
    ui.status.textContent = text;
    ui.status.classList.toggle("ie-error", error);
  }

  function sourceNote(text, error = false) {
    ui.source.hidden = !text;
    ui.source.textContent = text;
    ui.source.classList.toggle("ie-error", error);
  }

  function useDraft(next) {
    draft = next;
    selection = "input";
    drag = null;
    changed();
    sourceNote("");
    ui.picker.input.value = "";
    renderFields();
    fitView();
  }

  function pointFromAnchor(anchor, fallback) {
    if (!anchor) return fallback;
    return {...fallback, x: anchor.x_mm, y: anchor.y_mm, mode: "fixed"};
  }

  function importAnchors(explicit) {
    const {anchors = [], envelope = {}, mounting_holes: holes = [], modules = []} = state.composition;
    const reject = text => sourceNote(explicit ? text : `Example shown. ${text}`, true);
    if (!anchors.length && !holes.length && !explicit) {
      if (modules.length) sourceNote("This canvas has no anchors to import. The example is ready to edit.");
      return;
    }
    if (!anchors.length && !holes.length) return reject("Add anchors or mounting holes on the Freeform canvas first.");
    const {width_mm: width, height_mm: height} = envelope;
    if (!validNumber(width, 25, extent) || !validNumber(height, 25, extent)) {
      return reject("Canvas import requires width and height from 25 to 500 mm.");
    }
    const mounts = anchors.filter(anchor => anchor.role === "mount");
    const inputs = anchors.filter(anchor => anchor.role === "input");
    const outputs = anchors.filter(anchor => anchor.role === "output");
    if (mounts.length > 2 || inputs.length > 1 || outputs.length > 1) {
      return reject("Canvas import supports up to two mounting anchors and one input and output anchor each.");
    }
    if (anchors.some(anchor => !validNumber(anchor.x_mm, 0, width) || !validNumber(anchor.y_mm, 0, height))) {
      return reject("Move the canvas anchors inside the envelope before importing.");
    }
    const inputAxis = inputs[0] ? inputs[0].force_axis ?? "y" : null;
    const outputAxis = outputs[0] ? outputs[0].motion_axis ?? "y" : null;
    if (inputAxis && outputAxis && inputAxis !== outputAxis) {
      return reject("Set the canvas input and output to the same motion axis before importing.");
    }
    const importedHoles = holes.map(hole => ({x: hole.x_mm, y: hole.y_mm, diameter: hole.diameter_mm ?? 3.2}));
    if (importedHoles.length > 32) return reject("Canvas import supports up to 32 mounting holes.");
    if (importedHoles.some(hole => !holeFits(hole, width, height))) {
      return reject("Each canvas mounting hole must fit inside the envelope and have a diameter of 0.35 to 100 mm.");
    }
    const axis = inputAxis ?? outputAxis ?? draft.axis;
    if (axis !== "x" && axis !== "y") return reject("Choose X or Y as the canvas motion axis before importing.");
    const defaults = example(draft.ratio === 1 ? "guide" : "folded15");
    const sources = [mounts[0], mounts[1], inputs[0], outputs[0]];
    const points = Object.fromEntries(keys.map((key, index) => {
      const fallback = defaults.points[key];
      const position = axis === "y"
        ? {x: fallback.x * width / defaults.width, y: fallback.y * height / defaults.height}
        : {x: fallback.y * width / defaults.height, y: fallback.x * height / defaults.width};
      return [key, pointFromAnchor(sources[index], {...fallback,
        x: round(position.x), y: round(position.y), mode: "free"})];
    }));
    if (draft.keepouts.some(rect => !rectFits(rect, width, height))) {
      return reject("One or more keep-outs extend beyond the canvas envelope. Resize them before importing.");
    }
    useDraft({...draft, width, height, axis, points, holes: importedHoles});
    const details = [];
    if (anchors.length) details.push("Canvas anchors imported as Fixed.");
    if (sources.some(anchor => !anchor)) details.push("Missing points are set to Free.");
    if (importedHoles.length) details.push("Canvas holes are reserved as circular keep-outs.");
    if (modules.length) details.push("The search builds new geometry from these interfaces.");
    sourceNote(details.join(" "));
    message("");
  }

  function renderFields() {
    for (const [key, {input}] of Object.entries(ui.inputs)) input.value = draft[key] ?? "";
    ui.axis.input.value = draft.axis;
    ui.stock.textContent = [
      {Al6061T6: "6061-T6 aluminum", ss304_annealed: "304 stainless, annealed",
        sae1008_hr: "SAE 1008 hot-rolled sheet", pla: "PLA", petg: "PETG"}[draft.material_id] ?? "Spring steel",
      {laser: "Laser cutting", fdm: "FDM"}[draft.process] ?? "Wire EDM",
      draft.stock_depth_mm ? draft.stock_depth_mm + " mm sheet" : "Automatic thickness",
    ].join(" · ");
    ui.load.disabled = !(state.composition.anchors?.length || state.composition.mounting_holes?.length);
    renderChoices();
    renderInspector();
  }

  function keepoutIndex(key) {
    return Number(key.slice(1));
  }

  function choose(key) {
    if (key === selection) return;
    const focused = document.activeElement?.id;
    selection = key;
    renderChoices();
    renderInspector();
    draw();
    if (focused?.startsWith(prefix + "select-keepout-")) document.getElementById(focused)?.focus({preventScroll: true});
  }

  function renderChoices() {
    for (const key of keys) {
      const {control, mode} = ui.pointButtons[key];
      mode.textContent = modes[draft.points[key].mode];
      control.setAttribute("aria-pressed", String(key === selection));
    }
    ui.keepouts.replaceChildren(...draft.keepouts.map((_, index) => button(`Keep-out ${index + 1}`,
      () => choose(`k${index}`), "select-keepout-" + index, {"aria-pressed": String(selection === `k${index}`)})));
    if (draft.holes.length) {
      ui.keepouts.append(element("p", {class: "ie-hole-note"}, `${draft.holes.length} reserved mounting ${draft.holes.length === 1 ? "hole" : "holes"}`,
        " ", button("Remove reservations", () => {
          draft.holes = [];
          changed();
          renderChoices();
          draw();
        }, "remove-holes")));
    }
    ui.add.disabled = draft.keepouts.length >= maxKeepouts;
  }

  function pointField(key, record, coordinate, name, min = 0) {
    const result = field(key, name, "mm", record[coordinate], value => {
      record[coordinate] = value;
      changed();
      draw();
    }, min, extent);
    ui.pointInputs[coordinate] = result.input;
    return result.label;
  }

  function renderInspector() {
    ui.pointInputs = {};
    ui.resolved = null;
    if (Object.hasOwn(names, selection)) {
      const point = draft.points[selection];
      const mode = selectField("point-mode", "Placement", Object.entries(modes), value => {
        point.mode = value;
        changed();
        renderChoices();
        renderInspector();
        draw();
        document.getElementById(prefix + "point-mode").focus();
      });
      mode.input.value = point.mode;
      const position = element("div", {class: "ie-fields"}, pointField("point-x", point, "x", "X"),
        pointField("point-y", point, "y", "Y"));
      const bounds = point.mode === "bounded" ? element("div", {class: "ie-fields"},
        pointField("point-dx", point, "dx", "X allowance ±"), pointField("point-dy", point, "dy", "Y allowance ±")) : "";
      ui.resolved = element("p", {class: "ie-help ie-resolved-coordinates", hidden: ""});
      ui.inspector.replaceChildren(element("h4", {}, names[selection]), mode.label,
        element("p", {class: "ie-help"}, modeHelp[point.mode]), position, bounds, ui.resolved);
      return;
    }
    const index = keepoutIndex(selection);
    const rect = draft.keepouts[index];
    ui.inspector.replaceChildren(element("h4", {}, `Keep-out ${index + 1}`),
      element("p", {class: "ie-help"}, "Reserved rectangle · X and Y mark its lower-left corner."),
      element("div", {class: "ie-fields"}, pointField("keepout-x", rect, "x", "X"),
        pointField("keepout-y", rect, "y", "Y"),
        pointField("keepout-width", rect, "width", "Width"), pointField("keepout-height", rect, "height", "Height")),
      button("Remove keep-out", () => {
        draft.keepouts.splice(index, 1);
        changed();
        selection = draft.keepouts.length ? `k${Math.min(index, draft.keepouts.length - 1)}` : "input";
        renderChoices();
        renderInspector();
        draw();
        ui.add.focus();
      }, "remove-keepout", {class: "ie-remove"}));
  }

  function addKeepout() {
    const [width, height] = dims();
    const offset = draft.keepouts.length % 5 * 0.04;
    const rect = {x: round(width * (0.72 - offset)), y: round(height * (0.72 - offset)),
      width: round(width * 0.14), height: round(height * 0.14)};
    draft.keepouts.push(rect);
    changed();
    choose(`k${draft.keepouts.length - 1}`);
    ui.pointInputs.x.focus();
  }

  function rectFits(rect, width, height) {
    return validNumber(rect.x, 0, width) && validNumber(rect.y, 0, height) &&
      rect.width > 0 && rect.height > 0 && rect.x + rect.width <= width && rect.y + rect.height <= height;
  }

  function holeFits({x, y, diameter}, width, height) {
    const radius = diameter / 2;
    return validNumber(diameter, 0.35, 100) &&
      validNumber(x, radius, width - radius) && validNumber(y, radius, height - radius);
  }

  function round(value) {
    return Math.round(value * 1000) / 1000;
  }

  function fitView() {
    camera = {zoom: 1, x: 0, y: 0};
    draw();
  }

  function zoomBy(factor) {
    const zoom = Math.max(1, Math.min(5, camera.zoom * factor));
    if (zoom === 1) return fitView();
    camera.zoom = zoom;
    draw();
  }

  function diagramPoint(key, point, resolved = false, movable = true, directionSign = 1) {
    const [x, y] = view.project(point.x, point.y);
    const selected = !resolved && selection === key;
    const attrs = {transform: `translate(${x} ${y})`, "data-kind": key,
      class: `ie-mark ie-${resolved ? "resolved" : point.mode}${selected ? " ie-selected" : ""}`};
    if (movable) attrs["data-point"] = key;
    const labelOnLeft = x > view.width - (names[key].length * 7 + 34);
    const labelX = labelOnLeft ? -12 : 12;
    const labelY = key === "a" || key === "output" ? -12 : 17;
    const mark = key === "a" || key === "b"
      ? svg("rect", {x: -5, y: -5, width: 10, height: 10, rx: 1, class: "ie-core"})
      : svg("circle", {r: 5.4, class: "ie-core"});
    const angle = (draft.axis === "y" ? -90 : 0) + (directionSign < 0 ? 180 : 0);
    const direction = key === "input" || key === "output"
      ? svg("path", {class: "ie-direction", d: "M8 0h13m-4-3 4 3-4 3",
        transform: `rotate(${angle})`})
      : svg("g");
    return svg("g", attrs,
      svg("title", {}, `${names[key]} · ${format(point.x)} X, ${format(point.y)} Y`),
      direction, svg("circle", {r: 12, class: "ie-mark-area"}), svg("circle", {r: 9, class: "ie-halo"}), mark,
      svg("text", {x: labelX, y: labelY, "text-anchor": labelOnLeft ? "end" : "start"}, names[key]));
  }

  function draw() {
    if (!ui?.dialog.open) return;
    ui.outputTarget.textContent = draft.stroke > 0 && draft.ratio >= 1
      ? `Target output travel ${format(draft.stroke / draft.ratio, "mm")}` : "";
    const [worldWidth, worldHeight] = dims();
    const width = ui.canvas.clientWidth || 640;
    const height = ui.canvas.clientHeight || 330;
    const pad = Math.min(38, width * 0.09);
    const baseScale = Math.min((width - 2 * pad) / worldWidth, (height - 2 * pad) / worldHeight);
    const scale = baseScale * camera.zoom;
    const x0 = (width - worldWidth * scale) / 2 + camera.x;
    const y0 = (height + worldHeight * scale) / 2 + camera.y;
    view = {width, height, x0, y0, scale, project: (x, y) => [x0 + x * scale, y0 - y * scale]};
    const gridStep = [1, 2, 5, 10, 20, 50, 100, 200].find(step => step * scale >= 25) ?? 200;
    const world = svg("g", {transform: `translate(${x0} ${y0}) scale(${scale} ${-scale})`});
    const shapes = svg("g", {"clip-path": `url(#${prefix}clip)`});
    const defs = svg("defs", {}, svg("pattern", {id: prefix + "grid", width: gridStep, height: gridStep,
      patternUnits: "userSpaceOnUse"}, svg("path", {class: "ie-grid-line", d: `M0 ${gridStep}V0H${gridStep}`})),
    svg("clipPath", {id: prefix + "clip"}, svg("rect", {width: worldWidth, height: worldHeight})));
    const frame = svg("rect", {width: worldWidth, height: worldHeight, class: "ie-envelope"});
    world.append(defs, frame, svg("rect", {width: worldWidth, height: worldHeight, fill: `url(#${prefix}grid)`}));
    const candidate = result?.candidates[verdict];
    if (ui.resolved) {
      const placed = candidate?.points?.[selection];
      ui.resolved.hidden = !placed;
      ui.resolved.textContent = placed ? `Resolved at X ${format(placed.x)}, Y ${format(placed.y, "mm")}` : "";
    }
    if (candidate?.path) shapes.append(svg("path", {d: candidate.path, "fill-rule": "evenodd", class: "ie-geometry"}));
    for (const key of keys) {
      const {x, y, dx, dy, mode} = draft.points[key];
      if (mode === "bounded" && [x, y, dx, dy].every(Number.isFinite)) {
        const attrs = {class: `ie-bounds${selection === key ? " ie-selected" : ""}`, "data-kind": key};
        if (dx * dy === 0) {
          shapes.append(svg("line", {x1: x - dx, y1: y - dy, x2: x + dx, y2: y + dy, ...attrs}));
        } else {
          shapes.append(svg("rect", {x: x - dx, y: y - dy, width: dx * 2, height: dy * 2, ...attrs}));
        }
      }
    }
    draft.holes.forEach(hole => shapes.append(svg("circle", {cx: hole.x, cy: hole.y, r: hole.diameter / 2, class: "ie-hole"})));
    world.append(shapes);
    draft.keepouts.forEach(({x, y, width, height}, index) => {
      if ([x, y, width, height].every(Number.isFinite) && width > 0 && height > 0) {
        world.append(svg("rect", {x, y, width, height, "data-keepout": `k${index}`,
          class: `ie-keepout${selection === `k${index}` ? " ie-selected" : ""}`}));
        const [px, py] = view.project(x + width / 2, y + height / 2);
        // Keep a small rectangle draggable at full fit.
        world.append(svg("circle", {cx: (px - x0) / scale, cy: (y0 - py) / scale, r: 8 / scale,
          class: "ie-keepout-hit", "data-keepout": `k${index}`}));
      }
    });
    const marks = svg("g");
    const order = [...keys.filter(key => key !== selection), ...keys.filter(key => key === selection)];
    for (const key of order) {
      const point = draft.points[key];
      const placed = candidate?.points?.[key];
      const moved = placed && Number.isFinite(placed.x) && Number.isFinite(placed.y) &&
        (Math.abs(placed.x - point.x) > 1e-6 || Math.abs(placed.y - point.y) > 1e-6);
      if (Number.isFinite(point.x) && Number.isFinite(point.y) && (!placed || moved)) marks.append(diagramPoint(key, point));
      if (placed && Number.isFinite(placed.x) && Number.isFinite(placed.y)) {
        marks.append(diagramPoint(key, placed, true, !moved, key === "output" ? candidate.metrics?.output_sign : 1));
      }
    }
    ui.canvas.setAttribute("viewBox", `0 0 ${width} ${height}`);
    ui.canvas.replaceChildren(svg("title", {id: prefix + "canvas-title"}, "Interface layout in millimetres. Positive Y is up."),
      world, marks);
    ui.caption.textContent = candidate ? "Outlined markers show resolved locations." : "Drag markers or use the coordinate fields.";
    ui.readout.textContent = `${format(worldWidth)} × ${format(worldHeight)} mm · Y up`;
    ui.zoomIn.disabled = camera.zoom >= 5;
    ui.zoomOut.disabled = camera.zoom <= 1;
  }

  function beginDrag(event) {
    if (event.button !== 0 || !view || drag) return;
    const key = event.target.closest("[data-point],[data-keepout]")?.dataset;
    const id = key?.point || key?.keepout;
    if (!id && camera.zoom === 1) return;
    event.preventDefault();
    if (id) choose(id);
    const item = key?.point ? draft.points[id] : key?.keepout ? draft.keepouts[keepoutIndex(id)] : camera;
    drag = {id, item, pointer: event.pointerId, startX: event.clientX, startY: event.clientY,
      x: item.x, y: item.y, scale: view.scale};
    ui.canvas.setPointerCapture(event.pointerId);
    ui.canvas.classList.add("ie-dragging");
  }

  function moveDrag(event) {
    if (!drag || drag.pointer !== event.pointerId) return;
    const [width, height] = dims();
    const {id, item, startX, startY, x, y, scale} = drag;
    const dx = event.clientX - startX;
    const dy = event.clientY - startY;
    if (!id) {
      camera.x = x + dx;
      camera.y = y + dy;
    } else {
      const positionX = clampPosition(x + dx / scale, width - (item.width || 0));
      const positionY = clampPosition(y - dy / scale, height - (item.height || 0));
      if (item.x === positionX && item.y === positionY) return;
      item.x = positionX;
      item.y = positionY;
      ui.pointInputs.x.value = item.x;
      ui.pointInputs.y.value = item.y;
      changed();
    }
    draw();
  }

  function clampPosition(value, limit) {
    return Math.max(0, Math.min(Math.floor(limit * 1000) / 1000, round(value)));
  }

  function finishDrag(event) {
    if (drag?.pointer !== event.pointerId) return;
    drag = null;
    ui.canvas.classList.remove("ie-dragging");
  }

  function issue() {
    for (const [key, [name, unit, min, max]] of Object.entries(numeric)) {
      if (optional.includes(key) && draft[key] == null && !ui.inputs[key].input.validity.badInput) continue;
      if (min === 0 && draft[key] === 0) return {key, message: `${name} must be greater than zero.`};
      if (key === "tolerance" && draft[key] === max) return {key, message: "Ratio tolerance must be below 100%."};
      if (!validNumber(draft[key], min, max)) {
        return {key, message: `${name} must be between ${format(min)} and ${format(max, unit)}.`};
      }
    }
    const {width, height} = draft;
    for (const key of keys) {
      const {x, y, mode, dx, dy} = draft.points[key];
      if (!validNumber(x, 0, width) || !validNumber(y, 0, height)) {
        return {selection: key, coordinate: !validNumber(x, 0, width) ? "x" : "y",
          message: `Place ${names[key]} within the envelope.`};
      }
      if (mode === "bounded" && (!validNumber(dx, 0, extent) || !validNumber(dy, 0, extent))) {
        return {selection: key, coordinate: !validNumber(dx, 0, extent) ? "dx" : "dy",
          message: `${names[key]} allowances must be between 0 and ${extent} mm.`};
      }
    }
    const rectIndex = draft.keepouts.findIndex(rect => !rectFits(rect, width, height));
    if (rectIndex !== -1) return {selection: `k${rectIndex}`, coordinate: "x",
      message: `Keep-out ${rectIndex + 1} needs a positive size and must fit inside the envelope.`};
    if (draft.holes.some(hole => !holeFits(hole, width, height))) {
      return {key: "width", message: "Restore enough envelope space for the reserved mounting holes."};
    }
    return null;
  }

  function focusIssue(problem) {
    if (problem.selection) {
      choose(problem.selection);
      ui.pointInputs[problem.coordinate]?.focus();
    } else {
      const input = ui.inputs[problem.key]?.input;
      if (input?.closest("details")) ui.advanced.open = true;
      input?.focus();
    }
  }

  function stop() {
    pending?.abort();
    pending = null;
  }

  function cancelSearch() {
    stop();
    actions();
    message("Search canceled.");
    ui.run.focus();
  }

  function actions() {
    ui.run.disabled = !!pending;
    ui.cancel.hidden = !pending;
    ui.openResult.hidden = !result?.candidates[verdict]?.composition;
    ui.results.setAttribute("aria-busy", String(!!pending));
  }

  function changed() {
    const stale = pending || result;
    stop();
    result = null;
    verdict = 0;
    ui.results.hidden = true;
    ui.results.replaceChildren();
    actions();
    message(stale ? "Layout changed. Search again to update the designs." : "");
  }

  function responseMessage(body, status) {
    if (typeof body?.detail === "string") return body.detail;
    if (Array.isArray(body?.detail) && body.detail.length) {
      const {loc, msg} = body.detail[0];
      const label = loc?.slice(1).join(" ").replaceAll("_", " ");
      return [label, msg].filter(Boolean).join(" · ");
    }
    return `Search failed (HTTP ${status}).`;
  }

  async function search() {
    const problem = issue();
    if (problem) {
      message(problem.message, true);
      focusIssue(problem);
      return;
    }
    changed();
    draw();
    const snapshot = structuredClone(draft);
    for (const point of Object.values(snapshot.points)) {
      if (point.mode !== "bounded") point.dx = point.dy = 0;
    }
    const controller = new AbortController();
    pending = controller;
    actions();
    message("Searching for designs that fit these interfaces…");
    ui.cancel.focus();
    try {
      const response = await fetch("/api/builder/interfaces", {
        method: "POST", headers: {"Content-Type": "application/json"},
        signal: controller.signal, body: JSON.stringify(snapshot),
      });
      const payload = await response.json();
      if (pending !== controller || !ui.dialog.open) return;
      if (!response.ok) throw new Error(responseMessage(payload, response.status));
      if (!Array.isArray(payload.candidates)) throw new Error("The search response did not contain designs.");
      result = payload;
      freeformProject.record("interfaces", snapshot, payload);
      verdict = 0;
      renderResults();
      draw();
      message(payload.candidates.length
        ? `${payload.candidates.length} ${payload.candidates.length === 1 ? "design" : "designs"} ready to compare.`
        : "Search completed with no fitting layouts.");
      ui.results.querySelector("h3").focus({preventScroll: true});
      ui.results.scrollIntoView({block: "nearest"});
    } catch (error) {
      if (pending === controller && ui.dialog.open) {
        message(error instanceof Error ? error.message : "The search did not complete.", true);
      }
    } finally {
      if (pending === controller) {
        pending = null;
        actions();
        if (!result && ui.dialog.open) ui.run.focus();
      }
    }
  }

  function preview(candidate) {
    if (!candidate.path) return element("div", {class: "ie-preview ie-help"}, "Outline unavailable");
    const [width, height] = dims();
    const pad = Math.max(width, height) * 0.035;
    return svg("svg", {class: "ie-preview", "aria-hidden": "true",
      viewBox: `${-pad} ${-height - pad} ${width + 2 * pad} ${height + 2 * pad}`},
    svg("path", {class: "ie-geometry", d: candidate.path, transform: "scale(1 -1)", "fill-rule": "evenodd"}));
  }

  function metricTable(candidate) {
    const percent = draft.tolerance / 100;
    const targetRange = `${format(draft.ratio * (1 - percent))}–${format(draft.ratio * (1 + percent), "×")}`;
    const rows = [
      ["Output travel", "travel_mm", "mm", format(draft.stroke / draft.ratio, "mm") + " target"],
      ["Input/output ratio", "ratio", "×", targetRange],
      ["Drive force", "force", "N", "≤ " + format(draft.max_force, "N")],
      ["Lateral drift", "drift", "%", "≤ " + format(draft.max_drift, "%")],
      ["Peak stress", "stress", "MPa", "≤ " + format(draft.max_stress, "MPa")],
      ["Cross-axis stiffness ratio", "cross", "×", "≥ " + format(draft.min_cross, "×")],
      ["Out-of-plane stiffness ratio", "z", "×", "≥ " + format(draft.min_z, "×")],
    ];
    for (const check of candidate.checks ?? []) {
      if (!["k_cross", "k_z", "k_travel", "rotation"].includes(check.key)) continue;
      const symbol = check.op === "<=" ? "≤" : "≥";
      rows.push([check.label, check.key, check.unit, symbol + " " + format(check.limit, check.unit)]);
    }
    const header = element("tr", {}, ...["Metric", "Estimate", "Target or limit"].map(name => element("th", {scope: "col"}, name)));
    return element("div", {class: "ie-table-wrap"}, element("table", {class: "ie-table"},
      element("thead", {}, header), element("tbody", {}, ...rows.map(([name, key, unit, limit]) => element("tr", {},
        element("th", {scope: "row"}, name), element("td", {}, format(candidate.metrics?.[key], unit)), element("td", {}, limit))))));
  }

  function notes(messages, title, css = "") {
    if (!Array.isArray(messages) || !messages.length) return "";
    return element("div", {class: `ie-notes ${css}`}, element("p", {}, title),
      element("ul", {}, ...messages.map(note => element("li", {}, String(note)))));
  }

  function renderResults() {
    const {candidates, tried} = result;
    const candidate = candidates[verdict];
    const title = element("h3", {tabindex: "-1"}, candidate ? "Compare designs" : "No fitting layout");
    const summary = Number.isFinite(tried) ? element("span", {class: "ie-help"}, `${tried} configurations tried`) : "";
    const cards = element("div", {class: "ie-cards", role: "group", "aria-label": "Candidate designs"});
    candidates.forEach((entry, index) => {
      const outside = entry.failed?.length > 0;
      const control = button("", () => {
        verdict = index;
        renderResults();
        draw();
        actions();
        document.getElementById(prefix + "candidate-" + index).focus({preventScroll: true});
      }, "candidate-" + index, {"aria-pressed": String(verdict === index), class: "ie-candidate"});
      control.replaceChildren(preview(entry),
        element("span", {class: "ie-candidate-name"}, candidates.length > 1 ? `${index + 1}. ${entry.name}` : entry.name),
        element("span", {class: outside ? "ie-error" : "ie-pass"}, outside ? "Limits missed" : "Limits met"),
        element("span", {class: "ie-candidate-metric"}, `${format(entry.metrics?.travel_mm, "mm")} travel · ${format(entry.metrics?.force, "N")} drive`));
      cards.append(control);
    });
    const positions = keys.filter(key => candidate?.points?.[key] && draft.points[key].mode !== "fixed")
      .map(key => {
        const {x, y} = candidate.points[key];
        return names[key] + " (" + format(x) + ", " + format(y) + ") mm";
      });
    const details = candidate ? element("div", {class: "ie-candidate-details"},
      element("div", {class: "ie-heading"}, element("h4", {}, candidate.name),
        element("span", {class: "ie-help"}, "Linear beam estimates")),
      positions.length ? element("p", {class: "ie-help"}, positions.join(" · ")) : "",
      metricTable(candidate), notes(candidate.failed, "Limits missed", "ie-error")) : "";
    ui.results.replaceChildren(element("div", {class: "ie-heading"}, title, summary),
      candidate ? cards : "", details, notes(result.notes, candidate ? "Search notes" : "Try adjusting the brief"));
    ui.results.hidden = false;
  }

  function transfer() {
    const composition = result?.candidates[verdict]?.composition;
    if (!composition) return;
    try {
      openInterfaceResult(composition, save(), {selected: verdict, ...result});
    } catch (error) {
      message(error instanceof Error ? error.message : "The design could not be opened.", true);
    }
  }

  function closeDialog() {
    stop();
    drag = null;
    ui.canvas.classList.remove("ie-dragging");
    ui.dialog.close();
  }

  function open(fresh = false) {
    ui ??= build();
    if (ui.dialog.open) return;
    ui.dialog.showModal();
    ui.body.scrollTop = 0;
    if (fresh || !draft) {
      useDraft(example("folded15"));
      if (!fresh) importAnchors(false);
    } else {
      renderFields();
      fitView();
      actions();
      if (!result) message("");
    }
  }

  function restore(value) {
    if (ui?.dialog.open) closeDialog();
    if (ui) {
      changed();
      sourceNote("");
    }
    selection = "input";
    draft = null;
    if (!value?.points || !keys.every(key => value.points[key])) return;
    draft = example("folded15");
    const numberOrNull = (value, fallback) => value === null || Number.isFinite(value) ? value : fallback;
    for (const key of Object.keys(numeric)) draft[key] = numberOrNull(value[key], draft[key]);
    draft.axis = value.axis === "x" ? "x" : "y";
    for (const key of ["material_id", "process", "stock_depth_mm", "coupler_mm"]) {
      if (Object.hasOwn(value, key)) draft[key] = value[key];
    }
    for (const key of keys) {
      const point = value.points[key];
      for (const coord of ["x", "y", "dx", "dy"]) draft.points[key][coord] = numberOrNull(point[coord], draft.points[key][coord]);
      if (Object.hasOwn(modes, point.mode)) draft.points[key].mode = point.mode;
    }
    if (Array.isArray(value.keepouts)) {
      draft.keepouts = value.keepouts.slice(0, maxKeepouts).filter(rect => rect && typeof rect === "object")
        .map(rect => Object.fromEntries(["x", "y", "width", "height"].map(key => [key, numberOrNull(rect[key], null)])));
    }
    if (Array.isArray(value.holes)) {
      draft.holes = value.holes.slice(0, 32).filter(hole => hole && [hole.x, hole.y, hole.diameter].every(Number.isFinite))
        .map(({x, y, diameter}) => ({x, y, diameter}));
    }
  }

  function save() {
    return draft ? structuredClone(draft) : null;
  }

  return {open, reset: () => restore(), save, restore};
})();
