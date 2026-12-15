"use strict";

// Re-rate the already solved geometries. Only the spread limit changes here.
function plateScenario(option, limit) {
  const result = option.check;
  if (!result || option.error) return "Unavailable";
  if (!option.eligible) return "Drawing flagged";
  const failed = result.failed.filter(name => name !== "spread");
  if (!result.converged) failed.push("Mesh disagreement");
  if (result.unresolved?.length) failed.push("Unresolved · " + failureList(result.unresolved));
  if (limit > 0) {
    if (!Number.isFinite(result.plate.spread)) failed.push("Spread unknown");
    if (result.plate.spread > limit) failed.push("spread");
  }
  return failed.length ? failureList(failed) : "Pass";
}

function showTradeoffs(session, select, changed) {
  const {optimization, selected, searchObjective} = session.selection;
  const panel = id("stock-tradeoffs"), limit = id("stock-limit");
  panel.hidden = !optimization;
  if (!optimization) return;
  const {spec} = session.body;
  if (session.tableResult !== optimization) {
    session.tableResult = optimization;
    limit.value = spec.max_spread;
  }
  const render = () => {
    const matrix = id("stock-matrix"), message = id("stock-scenario");
    matrix.replaceChildren();
    if (!limit.validity.valid) {
      message.textContent = "Enter a nonnegative limit. Zero disables the spread check.";
      return;
    }
    const cap = limit.valueAsNumber;
    const finalists = optimization.options;
    const passing = finalists.map(option => plateScenario(option, cap));
    const score = p => searchObjective === "rotation" ? -p.rotation : Math.abs(p[searchObjective]);
    const ranked = finalists.map((_, i) => i).filter(i => passing[i] === "Pass")
      .sort((a, b) => score(finalists[a].check.plate) - score(finalists[b].check.plate));
    const best = ranked[0];
    const start = changed ? "Prior search settings. " : "";
    const outcome = best === undefined ? "No passing finalist." :
      "Best for " + stockObjectives[searchObjective] + " · " + (best + 1) + ". " + finalists[best].label;
    message.textContent = start + ranked.length + " of " + finalists.length + " pass. " + outcome +
      (cap === spec.max_spread ? " Using the brief." : " Preview only. The brief and selection stay unchanged.");
    const header = element("tr", {}, element("th", {scope: "col"}, "Checked plates"));
    const body = element("tbody");
    const table = element("table", {class: "stage-check-comparison"}, element("thead", {}, header), body);
    finalists.forEach((option, i) => {
      const button = element("button", {type: "button", "aria-pressed": String(i === selected)},
        (i + 1) + ". " + option.label);
      button.dataset.unavailable = String(option.fraction === null);
      button.disabled = option.fraction === null || !!session.search || !!session.comparison;
      button.onclick = () => select(session, i);
      header.append(element("th", {scope: "col"}, button));
    });
    function row(name, read) {
      const tr = element("tr", {}, element("th", {scope: "row"}, name));
      finalists.forEach((option, i) => {
        const cell = element("td", {}, read(option.check?.plate, i));
        if (name === "Limits") cell.className = passing[i] === "Pass" ? "stock-good" : "stage-warning";
        if (i === selected) cell.classList.add("is-selected");
        tr.append(cell);
      });
      body.append(tr);
    }
    row("Limits", (_, i) => passing[i]);
    if (finalists.some(o => o.angle != null)) row("Angle (°)", (_, i) => number(finalists[i].angle));
    row("Travel (µm)", p => number(p?.travel_mm * 1000));
    row("Travel error (µm)", p => number(1000 * (p?.travel_mm - p?.input_mm / spec.ratio)));
    row("Force (N)", p => number(Math.abs(p?.force)));
    row("Spread (µm/N)", p => number(p?.spread));
    row("Stiffness (N·m/rad)", p => number(p?.rotation));
    row("Tilt (µrad)", p => number(p?.tilt));
    row("Bow (µm)", p => number(p?.bow));
    row("Neck (MPa)", p => number(p?.neck_stress));
    row("Gap (mm)", p => number(p?.motion?.gap_mm));
    if (spec.drive === "piezo") row("Min. compression (N)", p => number(Math.min(
      p?.combined?.extension?.compression_n, p?.combined?.contraction?.compression_n)));
    if (spec.payload_n) {
      for (const [label, key] of [["Loaded +", "extension"], ["Loaded −", "contraction"]]) {
        row(label + " (µm)", p => number(p?.combined?.[key]?.travel_mm * 1000));
        row(label + " (N)", p => number(p?.combined?.[key]?.force));
      }
    }
    matrix.append(table, element("p", {}, "Travel error uses actual input motion divided by the target ratio. " +
      "Force, tilt, bow and neck stress use the drive alone. Zero disables the spread limit."));
  };
  limit.oninput = render;
  id("stock-reset-limit").onclick = () => { limit.value = spec.max_spread; render(); };
  render();
}

function showClearance(plate, preview) {
  const panel = id("stock-clearance"), motion = plate?.motion;
  panel.hidden = !motion;
  if (!motion) return;
  const clean = motion.status === "clear";
  const label = clean ? "Sampled clearance" : motion.status === "collision" ? "Collision" : "Clearance unresolved";
  const surface = {self: "plate faces", keepout: "keep-out", pocket: "actuator pocket",
    "stack-zone": "stack and keep-out", stacks: "between stacks"}[motion.kind];
  const details = [label, Number.isFinite(motion.gap_mm) ? number(1000 * motion.gap_mm, "µm") : "",
    surface, Number.isFinite(motion.fraction) ? number(100 * motion.fraction) + "% command" : ""];
  if (motion.xy) {
    const [x, y] = motion.xy;
    details.push("X " + number(x) + " · Y " + number(y, "mm"));
    preview.append(svg("circle", {cx: x, cy: -y, r: 1.15, fill: "none", stroke: clean ? "#04978b" : "#c13127",
      "stroke-width": 0.4}, svg("title", {}, details.filter(Boolean).join(" · "))));
  }
  panel.replaceChildren(element("strong", {class: clean ? "stock-good" : "stage-warning"}, details.filter(Boolean).join(" · ")),
    element("p", {}, (motion.reason || "") + " " + (motion.samples?.length ?? 0) +
      " linear positions from reverse to forward. The ring marks the sampled location on the rest drawing."));
}

function showOperatingCases(results, check, spec) {
  const combined = check.plate.combined;
  const tight = Object.entries(check.usage ?? {}).sort((a, b) => b[1] - a[1])[0];
  if (tight) results.append(element("p", {}, "Closest to a limit · " + (metrics[tight[0]]?.label ?? tight[0]) +
    " · " + number(tight[1] * 100) + "% used"));
  if (!combined) return;
  const {extension: plus, contraction: minus} = combined;
  const rows = [];
  function add(name, read) {
    if ([plus, minus].some(c => Number.isFinite(read(c)))) rows.push([name, number(read(plus)), number(read(minus))]);
  }
  add("Travel (µm)", c => c.travel_mm * 1000);
  add("Face tilt (µrad)", c => c.tilt);
  add("Face bow (µm)", c => c.bow);
  add("Rail sideways (µm)", c => c.rail_side_um);
  add("Neck stress (MPa)", c => c.neck_stress);
  if (!plus.stacks.length) {
    add("Drive force (N)", c => c.force);
    add("Drive sideways (µm)", c => c.input_side_um);
  }
  plus.stacks.forEach((_, i) => {
    const tag = plus.stacks.length > 1 ? String.fromCharCode(65 + i) + " · " : "";
    add(tag + "Force (N)", c => c.stacks[i].force);
    add(tag + "Seat tilt (mrad)", c => c.stacks[i].seat_rotation_mrad);
    add(tag + "Sideways (µm)", c => c.stacks[i].face_side_um);
  });
  add("Min. compression (N)", c => c.compression_n);
  const shift = (plus.travel_mm + minus.travel_mm) * 500;
  results.append(comparisonTable("Centre load · " + number(combined.payload_n, "N"), "+ Stroke", "− Stroke", rows),
    element("p", {class: combined.converged ? "" : "stage-warning"},
      (combined.converged ? "Combined meshes agree. " : "Combined mesh agreement unresolved. ") +
      (combined.payload_n ? "Centre load shifts the zero-command rail by " + number(shift, "µm") + ". " : "") +
      "Drive force is signed. Compression assumes continuous contact."));
  if (!plus.stacks.length) return;
  const preload = element("input", {id: "stock-preload", type: "number", min: 0, max: 10000,
    step: "any", value: spec.preload, required: ""});
  const outcome = element("p", {"aria-live": "polite", id: "stock-compression"});
  const update = () => {
    if (!preload.validity.valid) {
      outcome.textContent = "Enter a preload from 0 to 10,000 N.";
      return;
    }
    const margin = endpoint => preload.valueAsNumber + Math.min(...endpoint.stacks.map(t => t.force));
    const forward = margin(plus), reverse = margin(minus);
    const separated = Math.min(forward, reverse) <= 0;
    outcome.className = separated ? "stage-warning" : "";
    outcome.textContent = "Estimated compression · forward " + number(forward, "N") +
      " · reverse " + number(reverse, "N") +
      (separated ? ". Contact may be lost. The linear model assumes contact." : ".") +
      " Preview only. The brief keeps " + number(spec.preload, "N") + " per stack.";
  };
  preload.oninput = update;
  update();
  results.append(element("div", {class: "stage-copy-actions"},
    element("label", {}, "Try preload per stack (N) ", preload)), outcome);
}
