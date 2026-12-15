"use strict";

(() => {
  const trigger = id("new-design");
  if (!trigger) return;

  const drives = {
    external: {
      label: "External actuator", stroke: 1000, travel: 66.667, limits: {},
    },
    single: {
      label: "One piezo stack", stroke: 20, travel: 20, stackLength: 10,
      limits: {max_force: 100, max_spread: 10, max_seat_skew: 1},
    },
    pair: {
      label: "Two inclined piezo stacks", stroke: 20, travel: 40, stackLength: 30,
      limits: {max_force: 100, max_spread: 25, max_seat_skew: 1, max_stack_side: 2, min_rotation: 1500},
    },
    either: {
      label: "Compare one and two stacks", stroke: 20, travel: 40, stackLength: 30,
      limits: {max_force: 100, max_spread: 25, max_seat_skew: 1, max_stack_side: 2},
    },
  };
  const names = ["Plate", "Actuator", "Travel", "Review"];
  const dialog = element("dialog", {id: "stage-wizard", "aria-labelledby": "stage-wizard-title"});
  dialog.innerHTML = `
    <form novalidate>
      <header class="wizard-header">
        <h2 id="stage-wizard-title" tabindex="-1">New moving stage</h2>
        <ol class="wizard-steps" aria-label="Setup progress"></ol>
      </header>
      <div class="wizard-body">
        <section data-step="0" aria-labelledby="wizard-plate-title">
          <h3 id="wizard-plate-title" tabindex="-1">What space do you have?</h3>
          <p>Enter the plate dimensions and select the edge you’ll bolt down. The opposite edge moves perpendicular to it.</p>
          <div class="wizard-grid" id="wizard-dimensions"></div>
          <fieldset class="wizard-mount">
            <legend>Fixed edge</legend>
            <div class="wizard-plate" id="wizard-plate">
              <div class="wizard-blank" aria-hidden="true">
                <svg viewBox="0 0 64 64" focusable="false">
                  <path d="M32 50V16M20 28l12-12 12 12" fill="none" stroke="currentColor"
                    stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
                </svg>
              </div>
            </div>
            <p class="wizard-edge-summary" id="wizard-edge-summary" aria-live="polite"></p>
          </fieldset>
        </section>
        <section data-step="1" aria-labelledby="wizard-drive-title" hidden>
          <h3 id="wizard-drive-title" tabindex="-1">What moves the stage?</h3>
          <p>Choose a separate drive or mount piezo stacks inside the plate.</p>
          <fieldset class="wizard-choices">
            <legend class="wizard-sr">Actuator</legend>
          </fieldset>
          <div id="wizard-stack" hidden>
            <div class="wizard-grid" id="wizard-stack-size"></div>
            <details>
              <summary>Stack stiffness and preload</summary>
              <p>Use your stack datasheet and preload design if known. For two stacks, enter the values for each stack.</p>
              <div class="wizard-grid" id="wizard-stack-extra"></div>
            </details>
          </div>
        </section>
        <section data-step="2" aria-labelledby="wizard-travel-title" hidden>
          <h3 id="wizard-travel-title" tabindex="-1">How far should it move?</h3>
          <p id="wizard-travel-help"></p>
          <div class="wizard-grid" id="wizard-travel-fields"></div>
          <p class="wizard-ratio" id="wizard-ratio" aria-live="polite"></p>
          <p id="wizard-plan" aria-live="polite"></p>
          <details>
            <summary>Manufacturing and performance limits</summary>
            <p>Start with the suggested limits if you don’t have requirements yet. You can refine them in the left panel after setup.</p>
            <div class="wizard-grid" id="wizard-performance"></div>
            <div class="wizard-grid" id="wizard-seat-limits" hidden></div>
          </details>
        </section>
        <section data-step="3" aria-labelledby="wizard-review-title" hidden>
          <h3 id="wizard-review-title" tabindex="-1">Review your starting point</h3>
          <p>Apply fills in the fields on the left. Generate also searches for layouts that meet these settings.</p>
          <dl id="wizard-review"></dl>
        </section>
      </div>
      <footer class="wizard-footer">
        <button type="button" class="button" id="wizard-cancel">Cancel</button>
        <div class="wizard-navigation">
          <button type="button" class="button" id="wizard-back" hidden>Back</button>
          <button type="button" class="button" id="wizard-apply" hidden>Apply settings</button>
          <button type="submit" class="button primary" id="wizard-next">Continue</button>
        </div>
      </footer>
    </form>`;
  document.body.append(dialog);

  const wizardForm = dialog.querySelector("form");
  const steps = [...dialog.querySelectorAll("[data-step]")];
  const indicators = names.map(name => element("li", {}, name));
  dialog.querySelector(".wizard-steps").append(...indicators);

  function addNumber(container, name, label, unit, hint = "", positive = false) {
    const source = form.elements.namedItem(name);
    const input = element("input", {type: "number", name, id: "wizard-" + name, step: "any", required: ""});
    if (source?.min) input.min = source.min;
    if (source?.max) input.max = source.max;
    if (positive) input.dataset.positive = "";
    const caption = element("label", {class: "wizard-field-label", for: input.id}, label);
    const entry = element("div", {class: "wizard-entry"}, input);
    if (unit) entry.append(element("span", {class: "wizard-unit"}, unit));
    const field = element("div", {class: "wizard-field"}, caption, entry);
    if (hint) field.append(element("small", {}, hint));
    id(container).append(field);
    return {entry, input, caption};
  }

  // The main form's numeric bounds are available only after stage.js has built its fields.
  addNumber("wizard-dimensions", "width", "Plate width", "mm");
  addNumber("wizard-dimensions", "height", "Plate height", "mm");
  addNumber("wizard-dimensions", "depth", "Thickness", "mm");
  addNumber("wizard-stack-size", "stack_length", "Stack length", "mm");
  addNumber("wizard-stack-size", "stack_width", "Stack width", "mm");
  addNumber("wizard-stack-extra", "stack_k", "Stack stiffness", "N/mm", "", true);
  addNumber("wizard-stack-extra", "preload", "Preload", "N");
  addNumber("wizard-performance", "min_web", "Thinnest flexure", "mm", "Set this to what your process can reliably make.");
  addNumber("wizard-performance", "max_force", "Drive force limit", "N", "Maximum force for each actuator. Piezo force is incremental.", true);
  addNumber("wizard-performance", "tolerance", "Travel ratio tolerance", "%", "Allowed deviation from the target ratio.");
  addNumber("wizard-performance", "min_rotation", "Rail rotational stiffness", "N·m/rad", "Resistance to twisting in the plate. Use 0 to skip.");
  addNumber("wizard-performance", "max_input_drift", "Drive point lateral motion", "%", "Maximum sideways motion as a share of the input stroke. Use 0 to skip.");
  addNumber("wizard-performance", "max_spread", "Travel variation under load", "µm/N", "Limits how much travel can vary across the rail under load. Use 0 to skip.");
  addNumber("wizard-seat-limits", "max_seat_skew", "Piezo seat gap variation", "µm", "Limits uneven contact across a piezo seat. Use 0 to skip.");
  addNumber("wizard-seat-limits", "max_stack_side", "Sideways seat motion", "µm", "Limits motion across the stack axis. Use 0 to skip. Applies to pairs.");

  function travelField(name, label) {
    const {entry, input, caption} = addNumber("wizard-travel-fields", name, label, "");
    const unit = element("select", {name: name + "_unit", "aria-label": label + " unit"},
      element("option", {value: "um"}, "µm"), element("option", {value: "mm"}, "mm"));
    entry.after(unit);
    entry.parentElement.classList.add("wizard-travel-field");
    unit.addEventListener("change", () => {
      if (Number.isFinite(input.valueAsNumber)) {
        const scale = unit.value === "mm" ? 0.001 : 1000;
        input.value = Number((input.valueAsNumber * scale).toPrecision(12));
      }
      showRatio();
    });
    function set(microns) {
      input.value = unit.value === "um" ? microns : microns / 1000;
    }
    function millimetres() {
      return unit.value === "um" ? input.valueAsNumber / 1000 : input.valueAsNumber;
    }
    return {input, unit, caption, set, millimetres};
  }

  const stroke = travelField("stroke", "Drive stroke");
  const travel = travelField("travel", "Wanted output travel");
  // Units are validated in millimetres below.
  stroke.input.removeAttribute("min");
  stroke.input.removeAttribute("max");

  const edgeChoices = Object.keys(opposite).map(edge => {
    const input = element("input", {type: "radio", name: "fixed", value: edge});
    const label = element("label", {class: "wizard-edge wizard-edge-" + edge},
      input, element("span", {}, title(edge)));
    id("wizard-plate").append(label);
    return label;
  });

  const descriptions = {
    external: "A motor, screw, or other actuator pushes the input.",
    single: "Use one stack with a guide, reducer, or amplifier.",
    pair: "Use two matching stacks to drive a shared output rail.",
    either: "Enter the size of one stack and search both layouts.",
  };
  for (const [value, drive] of Object.entries(drives)) {
    dialog.querySelector(".wizard-choices").append(element("label", {class: "wizard-choice"},
      element("input", {type: "radio", name: "actuator", value}),
      element("span", {}, element("strong", {}, drive.label), element("small", {}, descriptions[value]))));
  }

  const controls = wizardForm.elements;
  const limitKeys = ["max_force", "max_spread", "max_input_drift", "max_seat_skew", "max_stack_side", "min_rotation"];
  const stackKeys = ["stack_length", "stack_width", "stack_k", "preload"];
  const driveValues = new Map();
  let selectedDrive;
  let step = 0;

  function syncEdge() {
    const fixed = controls.fixed.value;
    for (const label of edgeChoices) {
      label.toggleAttribute("data-output", label.firstElementChild.value === opposite[fixed]);
    }
    id("wizard-plate").dataset.fixed = fixed;
    id("wizard-edge-summary").textContent = title(fixed) + " fixed · " + title(opposite[fixed]) + " moving";
  }

  function syncDrive() {
    const actuator = controls.actuator.value;
    if (selectedDrive) {
      driveValues.set(selectedDrive, {
        stroke: stroke.input.value, travel: travel.input.value, strokeUnit: stroke.unit.value, travelUnit: travel.unit.value,
        fields: Object.fromEntries([...limitKeys, ...stackKeys].map(key => [key, controls[key].value])),
      });
    }
    const drive = drives[actuator];
    const previous = driveValues.get(actuator);
    for (const key of limitKeys) controls[key].value = previous?.fields[key] ?? drive.limits[key] ?? state.defaults[key];
    for (const key of stackKeys) controls[key].value = previous?.fields[key] ?? state.defaults[key];
    if (!previous && drive.stackLength) controls.stack_length.value = drive.stackLength;
    if (previous) {
      stroke.unit.value = previous.strokeUnit;
      travel.unit.value = previous.travelUnit;
      stroke.input.value = previous.stroke;
      travel.input.value = previous.travel;
    } else {
      stroke.set(drive.stroke);
      travel.set(drive.travel);
    }
    selectedDrive = actuator;
    const external = actuator === "external";
    controls.max_input_drift.closest(".wizard-field").hidden = !external;
    id("wizard-stack").hidden = external;
    id("wizard-seat-limits").hidden = external;
    controls.max_stack_side.closest(".wizard-field").hidden = external || actuator === "single";
    stroke.caption.textContent = external ? "Available drive stroke" : "Stack free stroke";
    stroke.unit.setAttribute("aria-label", stroke.caption.textContent + " unit");
    id("wizard-travel-help").textContent = external
      ? "Enter the available motion at the input and the travel you need at the moving edge."
      : "Use the free stroke of one stack from its datasheet. The travel target is nominal because the stack moves less under load.";
    showRatio();
  }

  function ratio() {
    const value = stroke.millimetres() / travel.millimetres();
    return Number(value.toPrecision(12));
  }

  function showRatio() {
    const value = ratio();
    let message = "Enter two positive travel values.";
    if (value >= minRatio && value <= maxRatio) {
      if (value === 1) message = "1:1 direct motion · Output travel equals input stroke.";
      else if (value < 1) message = motionRatio(value) + " amplification · Output travels farther than the input.";
      else message = motionRatio(value) + " reduction · Output travels less than the input.";
    } else if (stroke.millimetres() > 0 && travel.millimetres() > 0) {
      message = "Choose a target between 100:1 reduction and 20× amplification.";
    }
    id("wizard-ratio").textContent = message;
    if (step === 2) updatePlan();
  }

  const familyNames = {
    guide: "parallel guides", mirror: "mirrored arms", single: "single levers",
    cascade: "cascaded levers", transverse: "transverse drives",
    inclined: "paired piezos", crank: "paired piezo cranks",
  };
  let planRequest, planTimer;
  function cancelPlan() {
    clearTimeout(planTimer);
    planRequest?.abort();
    planRequest = null;
    id("wizard-next").disabled = false;
  }

  // This checks the same family rules as generation. Fit, motion and
  // performance still need a search on the actual dimensions.
  function updatePlan() {
    cancelPlan();
    const plan = id("wizard-plan");
    plan.textContent = "";
    plan.classList.remove("stage-warning");
    if (!validate(false)) {
      plan.textContent = "Check the travel values and limits before continuing.";
      plan.classList.add("stage-warning");
      return;
    }
    const controller = new AbortController();
    planRequest = controller;
    id("wizard-next").disabled = true;
    planTimer = setTimeout(async () => {
      try {
        const {families} = await request("plan", spec(), controller.signal);
        if (controller.signal.aborted) return;
        const names = families.map(key => familyNames[key] ?? key);
        plan.textContent = "The search will try " + new Intl.ListFormat("en").format(names) +
          ". Fit and performance are checked during generation.";
        id("wizard-next").disabled = false;
      } catch (error) {
        if (controller.signal.aborted) return;
        plan.textContent = error.message + " Change the travel or go back to adjust the plate and drive.";
        plan.classList.add("stage-warning");
      }
    }, 140);
  }

  function showStep(next) {
    cancelPlan();
    step = next;
    steps.forEach((section, index) => {
      section.hidden = index !== step;
      indicators[index].classList.toggle("is-done", index < step);
      if (index === step) indicators[index].setAttribute("aria-current", "step");
      else indicators[index].removeAttribute("aria-current");
    });
    const final = step === steps.length - 1;
    id("wizard-back").hidden = step === 0;
    id("wizard-apply").hidden = !final;
    id("wizard-next").textContent = final ? "Generate designs" : "Continue";
    dialog.querySelector(".wizard-body").scrollTop = 0;
    if (step === 2) updatePlan();
    if (dialog.open) steps[step].querySelector("h3").focus({preventScroll: true});
  }

  function validate(report = true) {
    const numeric = steps[step].querySelectorAll('input[type="number"]');
    for (const input of numeric) input.setCustomValidity("");
    if (step === 1 && selectedDrive !== "external") {
      const length = controls.stack_length.valueAsNumber;
      const width = controls.stack_width.valueAsNumber;
      const diagonal = Math.hypot(controls.width.valueAsNumber, controls.height.valueAsNumber);
      if (Math.hypot(length, width) > diagonal) {
        controls.stack_length.setCustomValidity("This stack is larger than the plate. Change the stack size or go back to enlarge the plate.");
      }
    }
    if (step === 2) {
      if (stroke.millimetres() < 0.001 || stroke.millimetres() > 2) {
        stroke.input.setCustomValidity("Drive stroke must be between 1 µm and 2 mm.");
      }
      if (travel.millimetres() <= 0) {
        travel.input.setCustomValidity("Enter output travel greater than zero.");
      } else if (ratio() < minRatio || ratio() > maxRatio) {
        travel.input.setCustomValidity("Enter travel between 1/100 and 20 times the drive stroke.");
      }
    }
    for (const input of numeric) {
      if (input.closest("[hidden]")) continue;
      if (Object.hasOwn(input.dataset, "positive") && input.valueAsNumber <= 0) {
        input.setCustomValidity("Enter a value greater than zero.");
      }
      if (!input.validity.valid) {
        if (!report) return false;
        const details = input.closest("details");
        if (details) details.open = true;
        input.reportValidity();
        return false;
      }
    }
    return true;
  }

  function spec() {
    const draft = {...state.defaults, fixed: controls.fixed.value, stroke: stroke.millimetres(), ratio: ratio()};
    for (const name of ["width", "height", "depth", "min_web", "max_force", "tolerance", "min_rotation", "max_spread"]) {
      draft[name] = controls[name].valueAsNumber;
    }
    if (selectedDrive === "external") {
      draft.max_input_drift = controls.max_input_drift.valueAsNumber;
      return draft;
    }
    draft.drive = "piezo";
    for (const name of [...stackKeys, "max_seat_skew"]) {
      draft[name] = controls[name].valueAsNumber;
    }
    if (selectedDrive === "pair" || selectedDrive === "either") {
      Object.assign(draft, {
        family: selectedDrive === "pair" ? "inclined" : "auto", orientation: "explore",
        pair_path: "auto", pair_seats: "auto", crank_direction: "auto", max_stack_side: controls.max_stack_side.valueAsNumber,
      });
    }
    return draft;
  }

  function review() {
    const draft = spec();
    const rows = [
      ["Plate", `${draft.width} × ${draft.height} × ${draft.depth} mm · ${title(draft.fixed)} fixed · ${title(opposite[draft.fixed])} moving`],
      ["Actuator", drives[selectedDrive].label],
      ["Travel", number(draft.stroke * 1000, "µm") + " in → " + number(travel.millimetres() * 1000, "µm") + " out · " + motionRatio(draft.ratio)],
      ["Limits", number(draft.max_force, "N") + " max. drive force · " + number(draft.tolerance, "%") + " ratio tolerance · " + number(draft.min_web, "mm") + " min. flexure"],
    ];
    if (draft.drive === "external") {
      const limit = draft.max_input_drift;
      rows.push(["Input support", limit ? number(limit * draft.stroke * 10, "µm") + " max. lateral motion · " +
        number(limit, "%") + " of stroke" : "Structural check only · Lateral motion limit off"]);
    }
    if (draft.drive === "piezo") {
      rows.splice(2, 0, ["Each stack", `${draft.stack_length} × ${draft.stack_width} mm · ${number(draft.stack_k, "N/mm")} stiffness · ${number(draft.preload, "N")} preload`]);
      if (draft.max_seat_skew || draft.max_stack_side) {
        const seats = [];
        if (draft.max_seat_skew) seats.push(number(draft.max_seat_skew, "µm") + " seat gap variation");
        if (draft.max_stack_side) seats.push(number(draft.max_stack_side, "µm") + " sideways seat motion");
        rows.push(["Piezo limits", seats.join(" · ")]);
      }
    }
    if (draft.min_rotation || draft.max_spread) {
      const rail = [];
      if (draft.min_rotation) rail.push(number(draft.min_rotation, "N·m/rad") + " min. rotational stiffness");
      if (draft.max_spread) rail.push(number(draft.max_spread, "µm/N") + " max. travel variation");
      rows.push(["Rail limits", rail.join(" · ")]);
    }
    id("wizard-review").replaceChildren(...rows.map(([label, value]) =>
      element("div", {}, element("dt", {}, label), element("dd", {}, value))));
  }

  function apply(runSearch) {
    const draft = spec();
    for (const key of ["searchRequest", "checkRequest", "stockRestore"]) {
      state[key]?.abort();
      state[key] = null;
    }
    state.draft = draft;
    writeInputs();
    clearDesigns();
    dialog.close();
    if (runSearch) generate();
    else toast("New stage settings applied.");
  }

  function open() {
    if (!state.defaults || dialog.open) return;
    wizardForm.reset();
    selectedDrive = null;
    driveValues.clear();
    for (const details of dialog.querySelectorAll("details")) details.open = false;
    for (const input of wizardForm.querySelectorAll('input[type="number"]')) {
      input.setCustomValidity("");
      if (Object.hasOwn(state.defaults, input.name)) input.value = state.defaults[input.name];
    }
    controls.height.value = 60;
    controls.fixed.value = state.defaults.fixed;
    controls.actuator.value = "external";
    syncEdge();
    syncDrive();
    showStep(0);
    dialog.showModal();
    id("stage-wizard-title").focus();
  }

  wizardForm.addEventListener("input", event => {
    const {name} = event.target;
    if (name === "fixed") syncEdge();
    if (name === "actuator") syncDrive();
    if (name === "stroke" || name === "travel") showRatio();
    else if (step === 2 && event.target.type === "number") updatePlan();
  });
  wizardForm.addEventListener("submit", event => {
    event.preventDefault();
    if (id("wizard-next").disabled || !validate()) return;
    if (step === steps.length - 1) {
      apply(true);
      return;
    }
    if (step === steps.length - 2) review();
    showStep(step + 1);
  });
  id("wizard-back").addEventListener("click", () => showStep(step - 1));
  id("wizard-cancel").addEventListener("click", () => dialog.close());
  id("wizard-apply").addEventListener("click", () => apply(false));
  dialog.addEventListener("close", cancelPlan);
  trigger.addEventListener("click", open);

  const url = new URL(location.href);
  const fromLink = url.searchParams.get("new") === "1";
  function ready() {
    trigger.disabled = !state.defaults;
    if (!state.defaults) return;
    if (fromLink) {
      url.searchParams.delete("new");
      history.replaceState(history.state, "", url);
      open();
    }
  }

  if (state.defaults) ready();
  else {
    trigger.disabled = true;
    document.addEventListener("stage-ready", ready, {once: true});
  }
})();
