"use strict";

const stageInterfaces = (() => {
  const maxKeepouts = 8;
  const modes = {free: "Free", fixed: "Fixed", bounded: "Bounded"};
  const modeDescriptions = {
    free: "Search for a drive position that fits.",
    fixed: "Keep the selected drive position.",
    bounded: "The search can move each contact within the limits below.",
  };
  const button = (label, className = "") => element("button", {type: "button", class: "button " + className}, label);
  const close = button("Close");
  const cancel = button("Cancel");
  const apply = button("Apply");
  const generate = button("Apply and generate", "primary");
  const drawButton = button("Draw rectangle");
  const addButton = button("Add by coordinates");
  const removeButton = button("Delete", "stage-interface-remove");
  const modeHint = element("p", {class: "stage-interface-hint"});
  const placement = element("div", {class: "stage-interface-placement"});
  const limits = element("div");
  const keepoutList = element("select", {id: "stage-interface-keepout"});
  const keepoutFields = element("div", {class: "stage-interface-keepout-fields"});
  const keepoutEditor = element("div", {class: "stage-interface-keepout-editor"},
    element("div", {class: "stage-interface-keepout-picker"},
      element("label", {class: "field"}, element("span", {class: "field-label"}, "Selected rectangle"),
        element("span", {class: "field-box"}, keepoutList)), removeButton),
    keepoutFields);
  const selectionStatus = element("p", {class: "stage-interface-hint", role: "status"});
  const validation = element("p", {class: "stage-interface-error", role: "alert"});
  const map = svg("svg", {class: "stage-interface-map", role: "img", "aria-label": "Stage interface map in millimetres. X increases right and Y increases up."});
  const dimensions = element("span", {class: "stage-interface-dimensions"});
  const mapStatus = element("p", {class: "stage-interface-hint", role: "status"});
  const modeFields = element("fieldset", {class: "stage-interface-mode"},
    element("legend", {class: "field-label"}, "Position constraint"),
    element("div", {class: "stage-interface-segments"}, ...Object.entries(modes).map(([name, label]) =>
      element("label", {}, element("input", {type: "radio", name: "stage-interface-mode", value: name}),
        element("span", {}, label)))));
  const swatch = (kind, label) => element("span", {}, element("i", {class: "stage-interface-key-" + kind}), label);
  const dialog = element("dialog", {id: "stage-interface-dialog", "aria-labelledby": "stage-interface-heading"},
    element("header", {},
      element("div", {},
        element("h2", {id: "stage-interface-heading"}, "Interfaces & keep-outs"),
        element("p", {}, "The fixed edge and opposite rail come from Stage setup. Choose where the drive can fit.")), close),
    element("div", {class: "stage-interface-body"},
      element("section", {class: "stage-interface-figure", "aria-labelledby": "stage-interface-map-heading"},
        element("div", {class: "stage-interface-row"},
          element("h3", {id: "stage-interface-map-heading"}, "Plate map"), dimensions),
        map,
        element("div", {class: "stage-interface-key"}, swatch("fixed", "Fixed edge"), swatch("moving", "Moving rail"),
          swatch("drive", "Drive"), swatch("keepout", "Keep-out")),
        mapStatus),
      element("div", {class: "stage-interface-controls"},
        element("section", {"aria-labelledby": "stage-interface-drive-heading"},
          element("h3", {id: "stage-interface-drive-heading"}, "Drive interface"),
          modeFields, modeHint, placement, limits, selectionStatus),
        element("section", {"aria-labelledby": "stage-interface-keepout-heading"},
          element("h3", {id: "stage-interface-keepout-heading"}, "Keep-outs"),
          element("p", {class: "stage-interface-hint"}, "Reserve empty space in the resting plate and around the drive."),
          element("div", {class: "stage-interface-tools"}, drawButton, addButton),
          keepoutEditor))),
    element("footer", {}, validation, element("div", {class: "stage-interface-tools"}, cancel, apply, generate)));
  document.body.append(dialog);

  let active;
  const round = (value) => Math.round(value * 1000) / 1000;
  const coordinate = (value) => number(value, "mm");
  const xy = (x, y) => "X " + number(x) + " · Y " + coordinate(y);
  const finite = (...values) => values.every(Number.isFinite);

  function hasSameContacts(first, second) {
    const samePoint = (first, second) => ["x", "y", "rx", "ry"].every(key => {
      const a = first[key], b = second[key];
      return a === b || (finite(a, b) && Math.abs(a - b) < 1e-8);
    });
    return first.length === second.length &&
      (first.every((point, index) => samePoint(point, second[index])) ||
        (first.length === 2 && samePoint(first[0], second[1]) && samePoint(first[1], second[0])));
  }

  function scalar(object, key, label, unit, min, max, optional = false) {
    const field = numericField("stage-interface-" + key, label, unit, min, max);
    const input = field.querySelector("input");
    input.required = !optional;
    input.value = optional && object[key] === 180 ? "" : object[key];
    input.addEventListener("input", () => {
      object[key] = optional && input.value === "" && !input.validity.badInput ? 180 : input.valueAsNumber;
      report();
      drawMap();
    });
    return field;
  }

  function pickPlacement(option) {
    active.autoSeed = false;
    active.settings.contacts = structuredClone(option.contacts);
    report();
    renderDrive();
    drawMap();
  }

  function renderDrive() {
    const {spec, settings, options, current, loading, optionError} = active;
    const focused = document.activeElement?.name;
    const returnFocus = placement.contains(document.activeElement) || limits.contains(document.activeElement);
    const piezo = spec.drive === "piezo";
    const constrained = settings.mode !== "free";
    const choices = current ? [current, ...options] : options;
    const {contacts} = settings;
    modeHint.textContent = modeDescriptions[settings.mode];
    placement.replaceChildren();
    limits.replaceChildren();
    selectionStatus.textContent = "";
    for (const radio of modeFields.querySelectorAll("input")) radio.checked = radio.value === settings.mode;
    if (!constrained) return;

    if (choices.length) {
      const field = selectField("stage-interface-placement", "Reference position", {});
      const select = field.querySelector("select");
      const selected = choices.findIndex(option => hasSameContacts(option.contacts, contacts));
      if (selected < 0) select.append(element("option", {value: ""}, piezo
        ? (contacts.length ? "Saved drive position" : "Choose a position")
        : "Custom drive point"));
      choices.forEach((option, index) => select.append(element("option", {value: index}, option.label)));
      select.value = selected < 0 ? "" : String(selected);
      select.addEventListener("change", () => {
        if (select.value !== "") pickPlacement(choices[Number(select.value)]);
      });
      placement.append(field);
    }
    if (piezo && contacts.length) {
      const positions = element("dl", {class: "stage-interface-contacts"});
      for (const [index, contact] of contacts.entries()) {
        const label = contacts.length > 1 ? "Stack " + String.fromCharCode(65 + index) + " · " : "";
        positions.append(element("dt", {}, label + "Drive seat"), element("dd", {}, xy(contact.x, contact.y)),
          element("dt", {}, label + "Reaction seat"), element("dd", {}, xy(contact.rx, contact.ry)));
      }
      placement.append(positions);
    }
    if (!piezo && contacts.length) {
      const [point] = contacts;
      const inputs = element("div", {class: "field-pair stage-interface-point-fields"},
        scalar(point, "x", "Drive X", "mm", 0, spec.width),
        scalar(point, "y", "Drive Y", "mm", 0, spec.height));
      inputs.addEventListener("input", () => {
        active.autoSeed = false;
        const select = placement.querySelector("select");
        if (!select) return;
        const selected = choices.findIndex(option => hasSameContacts(option.contacts, contacts));
        if (selected < 0 && !select.querySelector('[value=""]')) {
          select.prepend(element("option", {value: ""}, "Custom drive point"));
        }
        select.value = selected < 0 ? "" : String(selected);
      });
      placement.append(inputs);
    }
    if (settings.mode === "bounded") {
      limits.append(element("div", {class: "field-pair"}, scalar(settings, "dx", "X tolerance ±", "mm", 0, 250),
        scalar(settings, "dy", "Y tolerance ±", "mm", 0, 250)));
      if (piezo) {
        const angle = scalar(settings, "angle", "Angle tolerance ±", "°", 0, 180, true);
        angle.querySelector("input").placeholder = "Any angle";
        limits.append(angle);
      }
    }
    if (loading) selectionStatus.textContent = "Finding drive positions…";
    else if (optionError) selectionStatus.textContent = optionError;
    else if (piezo && !choices.length && !contacts.length) {
      selectionStatus.textContent = "No stack positions fit this setup. Adjust the plate or drive settings.";
    }
    if (returnFocus) dialog.querySelector('[name="' + focused + '"]')?.focus({preventScroll: true});
  }

  function renderKeepouts() {
    const {settings, spec, selected, drawing} = active;
    const {keepouts} = settings;
    drawButton.disabled = addButton.disabled = keepouts.length >= maxKeepouts;
    drawButton.textContent = drawing ? "Cancel drawing" : "Draw rectangle";
    drawButton.setAttribute("aria-pressed", drawing);
    keepoutEditor.hidden = selected === null;
    keepoutList.replaceChildren(...keepouts.map((_, index) =>
      element("option", {value: index}, "Keep-out " + (index + 1))));
    keepoutList.value = selected;
    keepoutFields.replaceChildren();
    if (selected === null) return;
    const bounds = keepouts[selected];
    keepoutFields.append(
      scalar(bounds, "x", "Lower-left X", "mm", 0, spec.width),
      scalar(bounds, "y", "Lower-left Y", "mm", 0, spec.height),
      scalar(bounds, "width", "Width", "mm", 0, spec.width),
      scalar(bounds, "height", "Height", "mm", 0, spec.height),
    );
  }

  function rectangle(x, y, width, height, className, label, attributes = {}) {
    return svg("rect", {x, y, width, height, class: className, ...attributes}, svg("title", {}, label));
  }

  function drawableRect(rect) {
    return finite(rect.x, rect.y, rect.width, rect.height) && rect.width > 0 && rect.height > 0;
  }

  function drawConstraints(group, settings, selected = null, editable = false) {
    if (!settings) return;
    for (const [index, rect] of settings.keepouts.entries()) {
      if (!drawableRect(rect)) continue;
      const {x, y, width, height} = rect;
      const selectedClass = index === selected ? " selected" : "";
      group.append(rectangle(x, y, width, height, "stage-interface-keepout" + selectedClass,
        "Keep-out " + (index + 1), editable ? {"data-keepout": index} : {}));
    }
    if (settings.mode !== "bounded" || !finite(settings.dx, settings.dy) || settings.dx < 0 || settings.dy < 0) return;
    const {dx, dy} = settings;
    for (const contact of settings.contacts) {
      for (const [x, y] of [[contact.x, contact.y], [contact.rx, contact.ry]]) {
        if (!finite(x, y) || (!dx && !dy)) continue;
        const className = "stage-interface-tolerance";
        if (!dx || !dy) {
          group.append(svg("line", {x1: x - dx, y1: y - dy, x2: x + dx, y2: y + dy, class: className},
            svg("title", {}, "Allowed drive position from reference")));
        } else {
          group.append(rectangle(x - dx, y - dy, 2 * dx, 2 * dy, className, "Allowed drive position"));
        }
      }
    }
  }

  function drawDrive(group, contacts, spec, radius) {
    for (const [index, {x, y, rx, ry}] of contacts.entries()) {
      if (!finite(x, y)) continue;
      if (!finite(rx, ry)) {
        const hit = Math.max(2 * radius, 0.024 * Math.max(spec.width, spec.height));
        group.append(svg("circle", {cx: x, cy: y, r: radius, class: "stage-interface-drive"}),
          svg("circle", {cx: x, cy: y, r: hit, class: "stage-interface-drive-hit", "data-drive": ""},
            svg("title", {}, "External drive point")));
        continue;
      }
      const label = contacts.length > 1 ? "Stack " + String.fromCharCode(65 + index) : "Piezo stack";
      const length = Math.hypot(x - rx, y - ry);
      const angle = Math.atan2(y - ry, x - rx) * 180 / Math.PI;
      const half = spec.stack_width / 2;
      const stack = svg("g", {transform: "translate(" + rx + " " + ry + ") rotate(" + angle + ")"});
      stack.append(rectangle(0, -half, length, 2 * half, "stage-interface-stack", label),
        svg("line", {x1: 0, y1: -half, x2: 0, y2: half, class: "stage-interface-reaction"},
          svg("title", {}, label + " reaction seat")),
        svg("line", {x1: length, y1: -half, x2: length, y2: half, class: "stage-interface-seat"},
          svg("title", {}, label + " drive seat")));
      group.append(stack);
    }
  }

  function drawMap() {
    const {spec, settings, current, options, selected, drawing, gesture} = active;
    const {width, height} = spec;
    const size = Math.min(width, height);
    const pad = size * 0.19;
    map.setAttribute("viewBox", [-pad, -height - pad, width + 2 * pad, height + 2 * pad].join(" "));
    map.toggleAttribute("data-drawing", drawing);
    map.toggleAttribute("data-dragging", Boolean(gesture));
    map.toggleAttribute("data-drive-editable", settings.mode !== "free" && spec.drive === "external");
    const reference = settings.mode === "free" ? current : [current, ...options].find(option =>
      option && hasSameContacts(option.contacts, settings.contacts));
    const plate = svg("g", {transform: "scale(1 -1)", class: "stage-interface-world"});
    plate.append(rectangle(0, 0, width, height, "stage-interface-envelope", "Plate envelope", {"data-plate": ""}));
    if (reference?.path) {
      plate.append(svg("path", {d: reference.path, class: "stage-interface-outline", "fill-rule": "evenodd"}));
    }
    plate.append(edge(spec, spec.fixed, "stage-interface-fixed"), edge(spec, opposite[spec.fixed], "stage-interface-moving"));
    drawConstraints(plate, settings, selected, true);
    if (gesture?.kind === "create" && drawableRect(gesture.rect)) {
      const {x, y, width, height} = gesture.rect;
      plate.append(rectangle(x, y, width, height, "stage-interface-keepout selected", "New keep-out"));
    }
    drawDrive(plate, settings.mode === "free" ? (current?.contacts ?? []) : settings.contacts, spec, size * 0.022);
    const origin = pad * 0.45;
    const end = pad * 0.13;
    const axis = svg("g", {class: "stage-interface-axes", "font-size": size * 0.058},
      svg("path", {d: "M " + -origin + " " + end + " V " + -end + " M " + -origin + " " + end + " H " + origin}),
      svg("text", {x: origin + end * 0.5, y: end * 2.1}, "X"),
      svg("text", {x: -origin, y: -end - end * 0.5, "text-anchor": "middle"}, "Y"));
    map.replaceChildren(plate, axis);

    let instructions;
    if (drawing) instructions = "Drag between two corners inside the plate.";
    else if (settings.mode !== "free" && spec.drive === "external") {
      instructions = settings.keepouts.length ? "Drag the drive point or a keep-out to move it."
        : "Drag the drive point or edit its coordinates.";
    } else {
      instructions = settings.keepouts.length
        ? "Drag a keep-out to move it, or edit its coordinates."
        : "Coordinates are measured from the lower-left corner.";
    }
    if (mapStatus.textContent !== instructions) mapStatus.textContent = instructions;
  }

  function report(message = "") {
    validation.textContent = message;
  }

  function validate() {
    const {settings, spec} = active;
    for (const input of dialog.querySelectorAll('input[type="number"]')) {
      if (!input.reportValidity()) return false;
    }
    if (settings.mode !== "free" && !settings.contacts.length) {
      report("Choose a drive position before applying a constraint.");
      return false;
    }
    if (settings.mode !== "free" && settings.contacts.some(contact =>
      [[contact.x, contact.y], [contact.rx, contact.ry]].some(([x, y]) =>
        finite(x, y) && (x < 0 || y < 0 || x > spec.width || y > spec.height)))) {
      report("Choose a drive position inside the plate.");
      return false;
    }
    const invalid = settings.keepouts.findIndex(rect => !drawableRect(rect) || rect.x < 0 || rect.y < 0 ||
      rect.x + rect.width > spec.width + 1e-6 || rect.y + rect.height > spec.height + 1e-6);
    if (invalid >= 0) {
      active.selected = invalid;
      renderKeepouts();
      drawMap();
      report("Enter positive dimensions and keep rectangle " + (invalid + 1) + " inside the plate.");
      keepoutFields.querySelector("input").focus();
      return false;
    }
    return true;
  }

  function submit(generateNow) {
    report();
    if (!validate()) return;
    const {settings} = active;
    const {mode, dx, dy, angle, contacts, keepouts} = settings;
    const constrained = mode !== "free";
    const bounded = mode === "bounded";
    const result = constrained || keepouts.length ? {
      mode, dx: bounded ? dx : 0, dy: bounded ? dy : 0,
      angle: bounded && active.spec.drive === "piezo" ? angle : 0,
      contacts: constrained ? contacts : [], keepouts,
    } : null;
    closeSession();
    applyStageInterfaces(result, generateNow);
  }

  async function loadPlacements(session) {
    try {
      const {options} = await request("interfaces", {...session.spec, interfaces: null}, session.request.signal);
      if (active !== session) return;
      session.options = options.filter(option => option.contacts.length &&
        (!session.current || !hasSameContacts(session.current.contacts, option.contacts)));
      if (session.autoSeed && session.options.length) {
        session.settings.contacts = structuredClone(session.options[0].contacts);
        session.autoSeed = false;
      }
    } catch (error) {
      if (active !== session) return;
      session.optionError = "Drive positions could not be loaded. " + error.message;
    } finally {
      if (active === session) {
        session.loading = false;
        renderDrive();
        drawMap();
      }
    }
  }

  function open() {
    if (!state.draft || dialog.open) return;
    const spec = structuredClone(state.draft);
    if (!finite(spec.width, spec.height) || Math.min(spec.width, spec.height) < 35 || Math.max(spec.width, spec.height) > 250) {
      toast("Enter valid plate dimensions to set interfaces.", true);
      return;
    }
    const design = candidate();
    const current = design?.contacts?.length ? {label: "Current design · " + design.name,
      contacts: design.contacts, path: design.path} : null;
    const saved = spec.interfaces;
    const savedContacts = saved?.contacts?.length && (spec.drive === "piezo"
      ? saved.contacts.every(contact => finite(contact.rx, contact.ry))
      : saved.contacts.length === 1 && saved.contacts[0].rx === null && saved.contacts[0].ry === null)
      ? saved.contacts : null;
    const contacts = savedContacts ?? current?.contacts ?? (spec.drive === "external"
      ? [{x: round(spec.width / 2), y: round(spec.height / 2), rx: null, ry: null}] : []);
    const settings = {mode: saved?.mode ?? "free", dx: saved?.mode === "bounded" ? saved.dx : 2,
      dy: saved?.mode === "bounded" ? saved.dy : 2, angle: saved?.mode === "bounded" ? saved.angle : 180,
      contacts: structuredClone(contacts), keepouts: structuredClone(saved?.keepouts ?? [])};
    active = {spec, settings, current, options: [], selected: settings.keepouts.length ? 0 : null,
      drawing: false, gesture: null, loading: true, request: new AbortController(),
      autoSeed: !savedContacts && !current};
    dimensions.textContent = number(spec.width) + " × " + coordinate(spec.height);
    report();
    renderDrive();
    renderKeepouts();
    drawMap();
    dialog.showModal();
    loadPlacements(active);
  }

  function closeSession() {
    active?.request.abort();
    active = null;
    dialog.close();
  }

  function needsNewDrive(spec) {
    const contacts = spec.interfaces?.contacts;
    return contacts?.length && (spec.drive === "piezo") !== finite(contacts[0].rx, contacts[0].ry);
  }

  function refresh() {
    const summary = id("stage-interface-summary");
    if (!summary || !state.draft) return;
    const {interfaces} = state.draft;
    const count = interfaces?.keepouts.length ?? 0;
    const drive = needsNewDrive(state.draft) ? "Choose a new drive position" : modes[interfaces?.mode ?? "free"] + " drive";
    summary.textContent = drive +
      (count ? " · " + count + (count === 1 ? " keep-out" : " keep-outs") : "");
    const reference = interfaces?.contacts[0];
    const actual = candidate()?.contacts?.[0];
    if (reference && state.draft.drive === "external" && !needsNewDrive(state.draft)) {
      const shown = actual ?? reference;
      const position = "X " + number(shown.x) + " · Y " + coordinate(shown.y);
      summary.append(element("br"), (actual ? "Placed at " : "Target "), position);
    }
  }

  function draw(group, spec) {
    if (!spec.interfaces) return;
    const overlay = svg("g", {class: "stage-interface-overlay"});
    const settings = needsNewDrive(spec) ? {...spec.interfaces, contacts: []} : spec.interfaces;
    drawConstraints(overlay, settings);
    if (!candidate()) drawDrive(overlay, settings.contacts, spec, Math.min(spec.width, spec.height) * 0.022);
    group.append(overlay);
  }

  function addKeepout(rect, focus = false) {
    active.selected = active.settings.keepouts.push(rect) - 1;
    active.drawing = false;
    renderKeepouts();
    drawMap();
    if (focus) keepoutFields.querySelector("input").focus();
  }

  function worldPoint(event, limit = true) {
    const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(map.getScreenCTM().inverse());
    const {width, height} = active.spec;
    return limit
      ? [clampCoordinate(point.x, width), clampCoordinate(-point.y, height)]
      : [point.x, -point.y];
  }

  function clampCoordinate(value, maximum) {
    return Math.max(0, Math.min(round(value), maximum));
  }

  modeFields.addEventListener("change", event => {
    active.settings.mode = event.target.value;
    report();
    renderDrive();
    drawMap();
  });
  keepoutList.addEventListener("change", () => {
    active.selected = Number(keepoutList.value);
    report();
    renderKeepouts();
    drawMap();
  });
  drawButton.addEventListener("click", () => {
    active.drawing = !active.drawing;
    report();
    renderKeepouts();
    drawMap();
  });
  addButton.addEventListener("click", () => {
    const {width, height} = active.spec;
    report();
    addKeepout({x: round(width * 0.42), y: round(height * 0.42),
      width: round(width * 0.16), height: round(height * 0.16)}, true);
  });
  removeButton.addEventListener("click", () => {
    const {keepouts} = active.settings;
    keepouts.splice(active.selected, 1);
    active.selected = keepouts.length ? Math.min(active.selected, keepouts.length - 1) : null;
    report();
    renderKeepouts();
    drawMap();
    (keepouts.length ? keepoutList : addButton).focus();
  });

  map.addEventListener("pointerdown", event => {
    if (event.button !== 0 || !event.isPrimary || active.gesture) return;
    const [x, y] = worldPoint(event, false);
    const {spec, settings} = active;
    if (x < 0 || x > spec.width || y < 0 || y > spec.height) return;
    const index = event.target.closest("[data-keepout]")?.dataset.keepout;
    const editingDrive = event.target.closest("[data-drive]") && map.hasAttribute("data-drive-editable");
    let gesture;
    if (active.drawing) {
      gesture = {kind: "create", rect: {x, y, width: 0, height: 0}};
    } else if (editingDrive) {
      const point = settings.contacts[0];
      gesture = {kind: "drive", point, origin: {...point}};
    } else if (index !== undefined) {
      active.selected = Number(index);
      const rect = settings.keepouts[index];
      gesture = {kind: "move", rect, origin: {...rect}};
      renderKeepouts();
    } else {
      return;
    }
    event.preventDefault();
    active.gesture = {...gesture, start: [x, y], pointer: event.pointerId};
    map.setPointerCapture(event.pointerId);
    report();
    drawMap();
  });

  map.addEventListener("pointermove", event => {
    const gesture = active?.gesture;
    if (!gesture || event.pointerId !== gesture.pointer) return;
    const [x, y] = worldPoint(event);
    const [startX, startY] = gesture.start;
    const {spec} = active;
    if (gesture.kind === "create") {
      const a = clampCoordinate(startX, spec.width), b = clampCoordinate(startY, spec.height);
      Object.assign(gesture.rect, {x: Math.min(a, x), y: Math.min(b, y),
        width: Math.min(round(Math.abs(x - a)), spec.width - Math.min(a, x)),
        height: Math.min(round(Math.abs(y - b)), spec.height - Math.min(b, y))});
    } else if (gesture.kind === "move") {
      const {origin, rect} = gesture;
      rect.x = clampCoordinate(origin.x + x - startX, spec.width - rect.width);
      rect.y = clampCoordinate(origin.y + y - startY, spec.height - rect.height);
      for (const key of ["x", "y"]) keepoutFields.querySelector('[name="stage-interface-' + key + '"]').value = rect[key];
    } else {
      active.autoSeed = false;
      const {origin, point} = gesture;
      point.x = clampCoordinate(origin.x + x - startX, spec.width);
      point.y = clampCoordinate(origin.y + y - startY, spec.height);
      const inputs = placement.querySelectorAll(".stage-interface-point-fields input");
      inputs[0].value = point.x;
      inputs[1].value = point.y;
      inputs[0].dispatchEvent(new Event("input", {bubbles: true}));
    }
    drawMap();
  });

  function endGesture(event) {
    const gesture = active?.gesture;
    if (!gesture || event.pointerId !== gesture.pointer) return;
    active.gesture = null;
    if (event.type === "pointerup" && gesture.kind === "create" && drawableRect(gesture.rect)) {
      addKeepout(gesture.rect);
    } else {
      drawMap();
    }
  }
  for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) map.addEventListener(event, endGesture);
  close.addEventListener("click", closeSession);
  cancel.addEventListener("click", closeSession);
  apply.addEventListener("click", () => submit(false));
  generate.addEventListener("click", () => submit(true));
  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    if (active?.drawing && !active.gesture) {
      active.drawing = false;
      renderKeepouts();
      drawMap();
    } else {
      closeSession();
    }
  });
  refresh();
  return {open, refresh, draw};
})();
