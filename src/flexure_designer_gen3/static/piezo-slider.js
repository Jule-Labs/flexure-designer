"use strict";

// The linked stage's actuator command is a free extension, in mm. The actual
// extension depends on the stage compliance, the stack stiffness and mismatch.
const piezoSlider = (() => {
  const el = id => document.getElementById(id);
  const slider = el("input-slider"), select = el("stroke-drive");
  let link = null, active = null;
  let previousScale = 1;

  const source = () => active;

  function configure(settings) {
    const tuning = stageReference.source()?.tuning;
    const next = tuning?.spec?.drive === "piezo" ? tuning : null;
    if (link === next && !settings) return;
    if (source()) state.deformScale = previousScale;
    link = next;
    select.hidden = !link;
    select.value = link && settings?.drive !== "freeform" ? "piezo" : "freeform";
    active = select.value === "piezo" ? link : null;
    const limit = active ? active.spec.stroke : 5;
    slider.min = String(-limit);
    slider.max = String(limit);
    slider.step = active ? String(limit / 100) : "0.01";
    slider.value = "0";
    state.inputStroke = 0;
    el("slider-readout").textContent = "+0.000";
    el("stroke-label").textContent = active ? "Free stroke (mm)" : "Input stroke (mm):";
    slider.title = active ? "Commanded free extension of the piezo. Negative values command contraction." : "";
    el("slider-row").classList.toggle("piezo-active", !!active);
    el("piezo-reading").hidden = !active;
    el("piezo-reading").textContent = "";
    el("svg-canvas").classList.remove("piezo-moving");
    el("piezo-stacks")?.remove();
    if (active) {
      previousScale = state.deformScale;
      // Keep subpixel strokes visible. Only the displayed displacement is scaled.
      const scale = settings?.deformScale ?? (limit <= 0.05 ? 50 : limit <= 0.1 ? 10 : 1);
      state.deformScale = [1, 2, 5, 10, 25, 50].includes(scale) ? scale : 1;
      for (const id of ["realized", "forcefeel", "stress", "bistable"]) el(id + "-mode-cb").checked = false;
      if (state.realizedMode) setRealizedMode(false);
      if (state.stressMode) setStressMode(false);
    }
    el("deform-scale").value = String(state.deformScale);
    _updateStretchIndicator(0);
  }

  select.addEventListener("change", () => {
    configure({drive: select.value});
    schedulePrbm();
    redraw();
  });

  function pending(message = "") {
    el("stat-status").textContent = message ? "Piezo preview unavailable" : "Solving piezos…";
    el("stat-status").className = "warning";
    el("stat-output-label").textContent = "Rail travel";
    for (const id of ["stat-output", "stat-gain", "stat-parasitic-x", "stat-parasitic-y"]) el(id).textContent = "—";
    el("preview-provenance").hidden = true;
    el("piezo-reading").textContent = "";
    el("output-hint").textContent = message;
    el("output-hint").style.display = message ? "block" : "none";
    el("svg-canvas").classList.remove("piezo-moving");
    el("piezo-stacks")?.remove();
  }

  function draw(root) {
    const stacks = state.feRef?.data.stacks;
    if (!source() || !stacks || !root) return;
    const ns = "http://www.w3.org/2000/svg";
    const group = document.createElementNS(ns, "g");
    group.id = "piezo-stacks";
    group.setAttribute("pointer-events", "none");
    group.setAttribute("fill", "#eab555");
    group.setAttribute("fill-opacity", ".52");
    group.setAttribute("stroke", "#b6791d");
    group.setAttribute("stroke-width", ".14");
    for (const [index, stack] of stacks.entries()) {
      const polygon = document.createElementNS(ns, "polygon");
      polygon.setAttribute("points", stack.corners.map(p => p.join(",")).join(" "));
      const label = document.createElementNS(ns, "text");
      label.setAttribute("text-anchor", "middle");
      label.setAttribute("dominant-baseline", "central");
      label.setAttribute("font-size", "2.2");
      label.setAttribute("font-weight", "700");
      label.setAttribute("fill", "#593909");
      label.setAttribute("fill-opacity", "1");
      label.setAttribute("stroke", "none");
      label.textContent = String.fromCharCode(65 + index);
      group.append(polygon, label);
    }
    root.append(group);
    update(state.feRef.data, state.feRefFactor);
  }

  function update(data, factor) {
    const scale = factor * state.deformScale;
    const group = el("piezo-stacks");
    el("svg-canvas").classList.toggle("piezo-moving", Math.abs(scale) > 1e-9);
    const readings = data.stacks.map((stack, index) => {
      let cx = 0, cy = 0;
      const corners = stack.corners.map(([x, y], i) => {
        const [dx, dy] = stack.offsets[i];
        cx += (x + dx * scale) / 4;
        cy += (y + dy * scale) / 4;
        return [x + dx * scale, y + dy * scale].join(",");
      });
      group?.children[2 * index]?.setAttribute("points", corners.join(" "));
      group?.children[2 * index + 1]?.setAttribute("transform", "translate(" + cx + " " + cy + ") scale(1 -1)");
      return String.fromCharCode(65 + index) + " " + (stack.extension_mm * factor * 1000).toFixed(2) + " µm";
    });
    el("piezo-reading").textContent = readings.join(" · ");
    const unloaded = data.stacks.some(stack => link.spec.preload + stack.force_n * factor <= 0);
    el("stat-status").textContent = unloaded ? "Contact may be lost" : "Piezo beam";
    el("stat-status").className = unloaded ? "warning" : "";
    const anchor = document.querySelector('#svg-canvas [data-anchor-id="moving_rail"]');
    if (anchor) anchor.setAttribute("transform", "translate(" + data.rail_offset_mm.map(d => d * scale).join(" ") + ")");
    const drive = document.querySelector('#svg-canvas [data-anchor-id="drive"]');
    if (drive) drive.setAttribute("transform", "translate(" + data.drive_offset_mm.map(d => d * scale).join(" ") + ")");
  }

  return {source, configure, pending, draw, update,
    settings: () => link ? {drive: select.value, deformScale: state.deformScale} : {}};
})();
