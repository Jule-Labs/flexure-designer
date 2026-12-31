"use strict";

const stockObjectives = {rotation: "rotational stiffness", force: "drive force", spread: "loaded travel spread"};

function stockResultSettings(design) {
  const selection = state.stockSelections.get(design);
  if (!selection) return null;
  const {kerf, objective, scope, variant, optimization, searchKerf, searchObjective, selected, standardCheck} = selection;
  return {kerf, objective, scope: scope ?? "profile", variant: variant ?? null, selected: selected ?? null, optimization: optimization ?? null,
    searchKerf: searchKerf ?? null, searchObjective: searchObjective ?? null, standardCheck: standardCheck ?? null,
    widthStudy: selection.widthStudy ?? null};
}

(() => {
  const dialog = id("stock-dialog"), preview = id("stock-preview");
  const check = id("stock-check"), status = id("stock-status"), results = id("stock-results");
  const kerf = id("stock-kerf"), screen = id("stock-screen"), edit = id("stock-edit");
  const original = id("stock-original"), problem = id("stock-error");
  const optimize = id("stock-optimize"), objective = id("stock-objective"), progress = id("stock-progress");
  const stop = id("stock-stop"), searchStatus = id("stock-search-status"), options = id("stock-options");
  const list = id("stock-option-list"), profile = id("stock-profile");
  const scope = id("stock-scope"), layoutName = id("stock-layout-name");
  const architectures = id("stock-architectures"), architectureList = id("stock-architectures-list");
  const formats = ["dxf", "svg"];
  const comparisons = state.stockChecks;
  let active, refreshTimer;

  function report(message = "") {
    problem.hidden = !message;
    problem.textContent = message;
  }

  function bodyFor(session) {
    const {kerf, variant} = session.selection;
    return {...session.body, kerf, ...(variant ? {variant} : {})};
  }

  function updateControls() {
    const ready = !!active.data && kerf.validity.valid;
    const searching = !!active.search;
    for (const fmt of formats) id("stock-" + fmt).disabled = !ready || !active.data.drawing.eligible;
    edit.disabled = !ready;
    check.disabled = !ready || searching || !!active.comparison;
    optimize.disabled = !kerf.validity.valid || searching || !!active.comparison;
    optimize.textContent = scope.value === "explore" ? "Explore layouts" :
      scope.value === "layouts" ? "Compare layouts" : "Optimize plate";
    id("stock-test-width").disabled = !ready || searching || !!active.comparison || !id("stock-width").validity.valid;
    id("stock-width").disabled = searching || !!active.comparison;
    for (const button of dialog.querySelectorAll("#stock-matrix button, #stock-project-history button")) {
      button.disabled = searching || !!active.comparison ||
        button.dataset.unavailable === "true";
    }
    scope.disabled = searching;
    objective.disabled = searching;
    options.disabled = searching || !!active.comparison;
    stop.hidden = !searching;
    progress.hidden = !searching;
  }

  function draw() {
    preview.replaceChildren();
    const saved = active.selection.geometryError && active.selection.geometry;
    const data = active.data ?? saved;
    const d = original.checked ? active.design.path : data?.path;
    const detail = id("stock-detail");
    detail.replaceChildren();
    showClearance(null, preview);
    id("stock-stress").hidden = true;
    layoutName.textContent = original.checked ? "Original outline" : data?.layout_label ?? "";
    if (!original.checked && Number.isFinite(active.data?.angle)) {
      layoutName.textContent += " · " + number(active.data.angle) + "°";
    }
    if (!original.checked && saved) layoutName.textContent += " · Saved outline";
    layoutName.hidden = !layoutName.textContent;
    if (!d) return;
    const outline = svg("path", {d, transform: "scale(1 -1)", "fill-rule": "evenodd"});
    preview.append(outline);
    for (const zone of active.body.spec.interfaces?.keepouts ?? []) {
      preview.append(svg("rect", {x: zone.x, y: -zone.y - zone.height, width: zone.width, height: zone.height,
        fill: "#fce0e1", stroke: "#bf4143", "stroke-width": 0.18}, svg("title", {}, "Keep-out")));
    }
    if (!original.checked) for (const corners of previewStacks(data?.stacks)) {
      preview.append(svg("polygon", {points: corners.map(([x, y]) => x + "," + -y).join(" "),
        fill: "#edbb5638", stroke: "#ae7311", "stroke-width": 0.16}, svg("title", {}, "Piezo footprint")));
    }
    const drive = original.checked ? active.design.drive : active.data?.drive;
    if (active.body.spec.drive === "external" && drive) {
      preview.append(svg("circle", {cx: drive[0], cy: -drive[1], r: 0.8, fill: "var(--blue-deep)",
        stroke: "white", "stroke-width": 0.18}, svg("title", {}, "External drive point")));
    }
    const plate = comparisons.get(active.design)?.plate;
    if (!original.checked && active.data) showClearance(plate, preview);
    if (!plate?.stress_xy || original.checked || !active.data) return;
    const [x, y] = plate.stress_xy;
    id("stock-stress").hidden = false;
    const marker = (r, width) => svg("circle", {cx: x, cy: -y, r,
      fill: "#f88020", stroke: "white", "stroke-width": width});
    preview.append(marker(active.body.spec.width / 185, active.body.spec.width / 700));
    detail.setAttribute("viewBox", [x - 4, -y - 2, 8, 4].join(" "));
    detail.append(outline.cloneNode(), marker(0.10, 0.035));
    id("stock-peak").textContent = number(plate.neck_stress, "MPa");
    id("stock-location").textContent = "X " + number(x, "mm") + " · Y " + number(y, "mm");
  }

  function showDrawing(data) {
    const {drawing, fraction, original_fraction, profile_count, link_count, min_web, angle} = data;
    const percent = x => Math.round(x * 100) + "%";
    id("stock-fill").textContent = "Retained stock " + percent(fraction) + " (original " + percent(original_fraction) +
      ") · " + profile_count + " of " + link_count + " profiled links · Minimum web " + number(min_web, "mm");
    const dimensions = data.variant?.profile;
    const angleLabel = Number.isFinite(angle) ? "Angle " + number(angle) + "°" : "";
    const profileLabels = dimensions ? [
      dimensions.waist_floor ? "Neck floor " + number(dimensions.waist_floor, "mm") : "Original widths",
      "Target neck length " + number(dimensions.neck_fraction * 100) + "% per end",
      "Center width cap " + number(dimensions.center_width, "mm"),
      "Radius " + number(dimensions.radius, "mm"), "Frame gap target " + number(dimensions.gap, "mm"),
    ] : [];
    profile.textContent = [...profileLabels, angleLabel].filter(Boolean).join(" · ");
    screen.replaceChildren(element("strong", {}, drawing.cut_profile_count + " closed contours · " +
      drawing.hole_count + " internal · " + (drawing.eligible ? (drawing.warnings.length ? "Review radii" : "Kerf fits") : "Check kerf")));
    for (const message of [...drawing.errors, ...drawing.warnings]) {
      screen.append(element("p", {class: "stage-warning"}, message));
    }
    if (drawing.eligible && drawing.hole_count) {
      const starts = drawing.starter_positions.map(p => element("li", {},
        "X " + number(p.x_mm) + " · Y " + number(p.y_mm) + " · edge clearance " + number(p.clearance_mm)));
      screen.append(element("details", {}, element("summary", {}, "Possible threading locations (mm)"),
        element("p", {}, "Measured from the lower left. Check the starting hole diameter and lead-in for each cut."),
        element("ol", {}, ...starts)));
    }
  }

  function invalidatePreview(session, message = "Preparing plate…") {
    session.revision++;
    session.data = null;
    screen.textContent = message;
    profile.textContent = "";
    id("stock-fill").textContent = "";
    draw();
    updateControls();
  }

  async function refresh(session) {
    const revision = session.revision;
    try {
      const {selection} = session;
      if (selection.geometryError) {
        screen.textContent = selection.geometryError;
        return;
      }
      const data = await request("stock", bodyFor(session));
      if (session !== active || revision !== session.revision) return;
      if (selection.geometry && !sameStageStockGeometry(selection.geometry, data)) {
        selection.geometryError = "The rebuilt plate differs from the saved contour. Search again to check a new plate.";
        comparisons.delete(session.design);
        renderComparison(session);
        screen.textContent = selection.geometryError;
        return;
      }
      selection.geometry = stageStockGeometry(data);
      session.data = data;
      draw();
      showDrawing(data);
    } catch (error) {
      if (session === active && revision === session.revision) {
        report(error.message + " You can still search other profiles or layouts.");
        screen.replaceChildren();
      }
    } finally {
      if (session === active && revision === session.revision) updateControls();
    }
  }

  function verdict(result) {
    const issues = [];
    if (!result.converged) issues.push("Mesh comparison inconclusive");
    if (result.unresolved?.length) issues.push("Unresolved · " + failureList(result.unresolved));
    if (result.failed.length) issues.push("Missed limits · " + failureList(result.failed));
    return (issues.join(" · ") || "Within checked in-plane limits") +
      (result.provisional ? " · provisional (browser)" : "");
  }

  function renderComparison(session) {
    draw();
    const {design, selection} = session;
    const originalCheck = state.checks.get(design.id), after = comparisons.get(design);
    const control = ["layouts", "explore"].includes(selection.optimization?.scope) && selection.selected !== selection.optimization.control
      ? selection.optimization.options[selection.optimization.control] : null;
    const before = control?.check ?? (selection.variant ? selection.standardCheck : originalCheck);
    results.replaceChildren();
    status.className = "";
    status.textContent = "";
    check.hidden = !!(before && after);
    id("stock-sensitivity").hidden = !after;
    showWidthStudy(selection);
    if (!after) return;
    status.className = !after.converged || after.failed.length || after.unresolved?.length || after.provisional ? "stage-warning" : "stock-good";
    status.textContent = (selection.variant ? "Selected plate" : "Slotted plate") + " · " + verdict(after);
    const row = (label, read) => [label, before ? number(read(before.plate)) : "—", number(read(after.plate))];
    const rows = [row("Travel (µm)", p => p.travel_mm * 1000),
      ["Motion ratio", before ? motionRatio(before.plate.ratio) : "—", motionRatio(after.plate.ratio)]];
    for (const key of ["rotation", "force", "input_side_um", "spread", "bow", "tilt", "drift", "cross", "seat_skew"]) {
      if (after.plate[key] != null || (key === "input_side_um" && before?.plate[key] != null)) {
        rows.push(row(metrics[key].label + " (" + metrics[key].unit + ")", p => p[key]));
      }
    }
    if (after.plate.neck_stress != null) rows.push(row("Est. neck stress (MPa)", p => p.neck_stress));
    if (after.plate.stacks) rows.push(row("Seat motion (µm)", p => p.stacks?.length ? Math.max(...p.stacks.map(t => Math.abs(t.face_side_um))) : null));
    if (after.plate.reverse_compression != null) rows.push(row("Reverse compression (N)", p => p.reverse_compression));
    const baseline = control?.check ? "Current layout · optimized" : selection.variant ? "Standard slotted" : "Original";
    const remaining = after.plate.reverse_compression;
    if (Number.isFinite(remaining) && session.body.spec.preload > 0 && remaining <= session.body.spec.preload * 0.1) {
      results.append(element("p", {class: "stage-warning"}, "Minimum compression on reversal is " +
        number(remaining, "N") + ". Check preload and contact margins."));
    }
    results.append(comparisonTable("In-plane results", baseline, selection.variant ? "Selected" : "Slotted", rows));
    showOperatingCases(results, after, session.body.spec);
    if (before) results.append(element("p", {}, baseline + " · " + verdict(before)));
    results.append(element("details", {}, element("summary", {}, "Model notes"), makeNotes(after.notes)));
  }

  function showWidthStudy(selection) {
    const output = id("stock-width-results");
    output.replaceChildren();
    if (!selection.widthStudy) return;
    id("stock-width").value = selection.widthStudy.width_um;
    for (const test of selection.widthStudy.cases) {
      const p = test.check?.plate;
      const summary = p ? [verdict(test.check), number(p.travel_mm * 1000, "µm") + " travel",
        number(p.force, "N"), number(p.neck_stress, "MPa"), number(p.rotation, "N·m/rad")].join(" · ") : test.error;
      output.append(element("p", {}, number(test.bias_um, "µm") + " · " + summary));
    }
  }
  id("stock-width").addEventListener("input", () => {
    if (id("stock-width").validity.valid) active.selection.widthUm = id("stock-width").valueAsNumber;
    delete active.selection.widthStudy;
    showWidthStudy(active.selection);
    updateControls();
  });
  id("stock-test-width").addEventListener("click", async () => {
    const session = active;
    const width_um = id("stock-width").valueAsNumber;
    session.comparison = new AbortController();
    const {signal} = session.comparison;
    updateControls();
    id("stock-width-results").textContent = "Solving both neck widths…";
    try {
      const data = await request("stock/sensitivity", {...bodyFor(session), width_um}, signal);
      if (signal.aborted || session !== active) return;
      session.selection.widthStudy = {width_um, cases: data.cases};
      session.selection.widthUm = width_um;
      showWidthStudy(session.selection);
    } catch (error) {
      if (active === session && !signal.aborted) id("stock-width-results").textContent = error.message;
    } finally {
      session.comparison = null;
      if (active === session) updateControls();
    }
  });

  check.addEventListener("click", async () => {
    const session = active;
    const {design, selection} = session;
    session.comparison = new AbortController();
    const {signal} = session.comparison;
    updateControls();
    report();
    try {
      if (!comparisons.has(design)) {
        status.textContent = "Meshing and solving the slotted plate…";
        const result = await request("stock/check", bodyFor(session), signal);
        if (signal.aborted) return;
        comparisons.set(design, result);
        if (!selection.variant) selection.standardCheck = result;
      }
      renderComparison(session);
      if (selection.variant && !selection.standardCheck) {
        results.append(element("p", {}, "Solving the standard slotted plate…"));
        const result = await request("stock/check", session.body, signal);
        if (!signal.aborted) selection.standardCheck = result;
      } else if (!selection.variant && !state.checks.has(design.id)) {
        results.append(element("p", {}, "Solving the original plate…"));
        const result = await request("check", session.body, signal);
        if (signal.aborted || state.evaluated !== session.body.spec) return;
        state.checks.set(design.id, result);
        renderResults();
      }
    } catch (error) {
      if (active === session && !signal.aborted) report(error.message);
    } finally {
      session.comparison = null;
      if (active === session) {
        renderComparison(session);
        updateControls();
      }
    }
  });

  function selectOption(session, index) {
    clearTimeout(refreshTimer);
    const {design, selection} = session;
    const {options: finalists} = selection.optimization;
    const option = finalists[index];
    changeStageStockVariant(selection, index === 0 ? null : option.variant);
    selection.selected = index;
    if (option.check) comparisons.set(design, option.check);
    else comparisons.delete(design);
    report();
    invalidatePreview(session);
    renderOptions(session);
    renderComparison(session);
    refresh(session);
  }

  function selectSavedContour(session, variant) {
    clearTimeout(refreshTimer);
    changeStageStockVariant(session.selection, variant);
    comparisons.delete(session.design);
    report();
    invalidatePreview(session);
    renderOptions(session);
    renderComparison(session);
    refresh(session);
  }

  function renderOptions(session) {
    const {optimization, searchKerf, searchObjective, selected, kerf, objective} = session.selection;
    options.hidden = !optimization;
    architectures.hidden = !optimization?.architectures?.length;
    renderSavedStockComparison(session.selection, variant => selectSavedContour(session, variant));
    if (!optimization) {
      id("stock-tradeoffs").hidden = true;
      id("stock-matrix").replaceChildren();
      return;
    }
    const layoutSearch = ["layouts", "explore"].includes(optimization.scope);
    const changed = !id("stock-kerf").validity.valid || searchKerf !== kerf || searchObjective !== objective ||
      (optimization.scope ?? "profile") !== scope.value;
    showTradeoffs(session, selectOption, changed);
    id("stock-options-heading").textContent = layoutSearch ? "Layout finalists" : "Plate options";
    const {tried, screened} = optimization;
    const recommended = changed ? null : optimization.recommended;
    const recommendation = changed
      ? "Run again for a recommendation. " + (layoutSearch ? "Layout" : "Current layout") + " search used " + number(searchKerf, "mm") + " kerf and the " +
        stockObjectives[searchObjective] + " objective."
      : recommended == null ? "No option passed both screens." : optimization.options[recommended].label + " recommended.";
    const refined = optimization.solves ? optimization.solves.refined + " refined · " : "";
    searchStatus.textContent = tried + " tried · " + screened + " screened · " + refined + recommendation;
    const focusedOption = list.contains(document.activeElement) ? document.activeElement.value : null;
    list.replaceChildren(...optimization.options.map((option, index) => {
      const {plate} = option.check ?? {};
      const values = plate ? [number(plate.rotation, "N·m/rad"), number(plate.force, "N"),
        number(plate.travel_mm * 1000, "µm") + " travel", number(plate.neck_stress, "MPa") + " neck stress"] : [];
      if (plate && searchObjective === "spread") values.push(number(plate.spread, "µm/N") + " travel spread");
      const detail = [];
      if (option.check) detail.push(verdict(option.check));
      if (option.error) detail.push(option.error);
      const kerfNotes = [...(option.kerf_errors ?? []), ...(option.kerf_warnings ?? [])];
      if (kerfNotes.length) detail.push(...kerfNotes);
      else if (!option.eligible && !option.error && (!option.check || (option.check.converged && !option.check.failed.length))) {
        detail.push("Kerf access or radius flagged");
      }
      if (!detail.length) detail.push(option.eligible ? "Kerf fits" : "Did not pass screening");
      const radio = element("input", {type: "radio", name: "stock-option", value: index});
      radio.checked = index === selected;
      radio.disabled = option.fraction === null;
      radio.addEventListener("change", () => selectOption(session, index));
      const label = element("label", {class: "stock-choice"}, radio, element("span", {},
        element("strong", {}, (index + 1) + ". " + option.label + (index === recommended ? " · Recommended" : "") +
          (layoutSearch && index === optimization.control ? " · Current layout" : "")),
        element("small", {class: option.eligible ? "" : "stage-warning"}, detail.join(" · "))));
      if (values.length) label.lastChild.append(element("small", {}, values.join(" · ")));
      return label;
    }));
    if (optimization.notes?.length) {
      list.append(element("details", {}, element("summary", {}, "Search notes"), makeNotes(optimization.notes)));
    }
    if (!architectures.hidden) {
      id("stock-architectures-summary").textContent = optimization.architectures.length + " layouts considered";
      architectureList.replaceChildren(...optimization.architectures.map(entry => element("li", {},
        element("strong", {}, entry.label),
        " · " + entry.tried + " tried · " + entry.screened + " screened · " + entry.status,
        entry.reason ? element("p", {}, entry.reason) : "")));
    }
    if (focusedOption != null) list.querySelector('input[value="' + focusedOption + '"]')?.focus();
  }

  optimize.addEventListener("click", async () => {
    const session = active;
    const {selection} = session;
    const search = new AbortController();
    const {signal} = search;
    const searchKerf = selection.kerf, searchObjective = selection.objective, searchScope = scope.value;
    session.search = search;
    updateControls();
    report();
    progress.removeAttribute("value");
    searchStatus.textContent = searchScope !== "profile" ? "Preparing layout search…" : "Preparing plate search…";
    try {
      const response = await fetch("/api/stage/stock/optimize", {
        method: "POST", headers: {"Content-Type": "application/json"}, signal,
        body: JSON.stringify({...session.body, kerf: searchKerf, objective: searchObjective, scope: searchScope}),
      });
      if (!response.ok) {
        const {detail} = await response.json();
        throw new Error(typeof detail === "string" ? detail : "The plate search request failed.");
      }
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let pending = "", result;
      const readEvent = line => {
        if (!line.trim() || signal.aborted) return;
        const event = JSON.parse(line);
        if (event.error) throw new Error(event.error);
        if (event.progress) {
          progress.max = event.total;
          progress.value = event.done;
          searchStatus.textContent = event.progress;
        }
        if (event.result) result = event.result;
      };
      try {
        while (true) {
          const chunk = await reader.read();
          if (chunk.done) break;
          const lines = (pending + chunk.value).split("\n");
          pending = lines.pop();
          for (const line of lines) readEvent(line);
        }
        readEvent(pending);
      } finally {
        await reader.cancel();
      }
      if (active !== session || signal.aborted) return;
      if (!result) throw new Error("The plate search ended before returning options.");
      Object.assign(selection, {optimization: result, searchKerf, searchObjective, standardCheck: result.options[0].check});
      selection.spreadLimit = session.body.spec.max_spread;
      const fallback = result.options.findIndex(option => option.fraction !== null);
      selectOption(session, result.recommended ?? (fallback < 0 ? 0 : fallback));
    } catch (error) {
      if (active === session && !signal.aborted) {
        report(error.message);
        searchStatus.textContent = "Search ended early.";
      }
    } finally {
      session.search = null;
      if (active === session) updateControls();
    }
  });

  stop.addEventListener("click", () => {
    active.search?.abort();
    searchStatus.textContent = "Search stopped.";
  });

  for (const fmt of formats) {
    id("stock-" + fmt).addEventListener("click", async () => {
      const session = active, revision = session.revision;
      try {
        const response = await fetch("/api/stage/stock/" + fmt, {
          method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(bodyFor(session)),
        });
        if (!response.ok) throw new Error((await response.json()).detail);
        const blob = await response.blob();
        if (active !== session || !dialog.open || revision !== session.revision) return;
        const href = URL.createObjectURL(blob);
        element("a", {href, download: "stage-nominal." + fmt}).click();
        setTimeout(() => URL.revokeObjectURL(href), 1000);
      } catch (error) {
        if (active === session && revision === session.revision) report(error.message);
      }
    });
  }

  kerf.addEventListener("input", () => {
    clearTimeout(refreshTimer);
    report();
    if (kerf.validity.valid) active.selection.kerf = kerf.valueAsNumber;
    invalidatePreview(active, kerf.validity.valid ? "Checking kerf…" : "Enter a kerf between 0.001 and 5 mm.");
    const searching = !!active.search;
    if (searching) active.search.abort();
    renderOptions(active);
    if (searching) searchStatus.textContent = "Kerf changed. Search again to check the new setting.";
    if (kerf.validity.valid) refreshTimer = setTimeout(refresh, 250, active);
  });
  objective.addEventListener("change", () => {
    active.selection.objective = objective.value;
    renderOptions(active);
  });
  scope.addEventListener("change", () => {
    active.selection.scope = scope.value;
    renderOptions(active);
    updateControls();
  });
  id("stock-limit").addEventListener("input", event => {
    if (event.target.validity.valid) active.selection.spreadLimit = event.target.valueAsNumber;
  });
  id("stock-reset-limit").addEventListener("click", () => {
    active.selection.spreadLimit = active.body.spec.max_spread;
  });
  original.addEventListener("change", draw);
  edit.addEventListener("click", () => {
    if (!active.data) return;
    const {path, stacks, contour_mm, layout_label: layoutLabel} = active.data;
    const {kerf, objective, variant, scope: searchScope} = active.selection;
    editStage({path, stacks, contour_mm, layoutLabel, kerf, objective, variant, scope: searchScope}, active.design, report);
  });
  id("stock-project").addEventListener("click", () => flexureWorkspace.projectDialog?.());
  function closeSession() {
    clearTimeout(refreshTimer);
    active?.search?.abort();
    active?.comparison?.abort();
    active = null;
  }
  id("stock-close").addEventListener("click", () => {
    closeSession();
    dialog.close();
  });
  dialog.addEventListener("cancel", closeSession);
  dialog.addEventListener("close", () => {
    if (!dialog.open) closeSession();
  });
  id("stock-stage").addEventListener("click", () => {
    const design = candidate(), spec = state.evaluated;
    if (!design || !spec) return;
    const selection = state.stockSelections.get(design) ?? {kerf: 0.25, objective: "rotation"};
    state.stockSelections.set(design, selection);
    active = {design, body: {spec, id: design.id}, selection, revision: 0};
    id("stock-name").textContent = "Source · " + design.name + " · " + [spec.width, spec.height, spec.depth].join(" × ") + " mm";
    original.checked = false;
    kerf.value = selection.kerf;
    objective.value = selection.objective;
    scope.value = selection.scope ?? "profile";
    id("stock-width").value = selection.widthUm ?? 10;
    architectures.open = false;
    preview.setAttribute("viewBox", [-1, -spec.height - 1, spec.width + 2, spec.height + 2].join(" "));
    report();
    searchStatus.textContent = "";
    id("stock-content").hidden = false;
    id("stock-project-history").open = !!selection.history;
    dialog.showModal();
    renderOptions(active);
    renderComparison(active);
    invalidatePreview(active);
    refresh(active);
  });
})();
