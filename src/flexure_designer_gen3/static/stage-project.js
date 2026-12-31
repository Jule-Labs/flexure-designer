"use strict";

function canonicalStageValue(value) {
  if (Array.isArray(value)) return value.map(canonicalStageValue);
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.keys(value).sort().map(key => [key, canonicalStageValue(value[key])]));
  }
  return value;
}

function sameStageFields(saved, current, fields) {
  return fields.every(key => sameSpec(canonicalStageValue(saved[key]), canonicalStageValue(current[key])));
}

function stageStockGeometry(data) {
  const {path, contour_mm, stacks, drive, layout_label, angle} = data;
  return {path, contour_mm: contour_mm ?? null, stacks, drive, layout_label, angle};
}

function sameStageStockGeometry(saved, current) {
  const fields = ["path", "stacks", "drive"];
  if (saved.contour_mm) fields.push("contour_mm");
  return sameStageFields(saved, current, fields);
}

function sameStageStockVariant(first, second) {
  return sameSpec(canonicalStageValue(first ?? null), canonicalStageValue(second ?? null));
}

function stageStockPreviewed(selection, variant) {
  if (selection.geometry && sameStageStockVariant(selection.variant, variant)) return selection.geometry;
  return selection.contours?.find(entry => sameStageStockVariant(entry.variant, variant))?.geometry;
}

function changeStageStockVariant(selection, variant) {
  const geometry = stageStockPreviewed(selection, variant);
  if (selection.geometry && !sameStageStockVariant(selection.variant, variant)) {
    selection.contours = [...(selection.contours ?? []).filter(entry => !sameStageStockVariant(entry.variant, selection.variant)),
      {variant: selection.variant ?? null, geometry: selection.geometry}];
  }
  Object.assign(selection, {variant, geometry});
  delete selection.geometryError;
  delete selection.widthStudy;
}

function previewStacks(stacks) {
  if (!Array.isArray(stacks)) return [];
  return stacks.filter(corners => Array.isArray(corners) && corners.length === 4 &&
    corners.every(point => Array.isArray(point) && point.length === 2 && point.every(Number.isFinite)));
}

function captureStageStock(design) {
  const selection = state.stockSelections.get(design);
  if (!selection) return null;
  const {kerf, objective, scope, variant = null, geometry, widthUm, optimization, history} = selection;
  const check = state.stockChecks.get(design);
  return {
    kerf, objective, scope: scope ?? "profile", variant, geometry: geometry ?? null,
    contours: selection.contours?.filter(entry => !sameStageStockVariant(entry.variant, variant)) ?? [],
    widthUm: widthUm ?? 10,
    search: optimization ? {
      result: optimization, kerf: selection.searchKerf, objective: selection.searchObjective,
      scope: optimization.scope ?? "profile", selected: selection.selected, spreadLimit: selection.spreadLimit,
    } : history?.search ?? null,
    plate: check ? {variant, result: check} : history?.plate ?? null,
    baseline: selection.standardCheck ?? history?.baseline ?? null,
    widthStudy: selection.widthStudy ? {variant, result: selection.widthStudy} : history?.widthStudy ?? null,
  };
}

function captureStageProject() {
  const {draft, evaluated, projectArchive, selected, zoom, panX, panY, deformation} = state;
  let result = state.result;
  const live = new Map((result?.candidates ?? []).map(design => [design.id, design]));
  const archived = new Map((projectArchive?.analyses ?? []).map(record => [record.id, record]));
  if (projectArchive?.result) {
    result = {...(result ?? projectArchive.result), candidates: projectArchive.result.candidates.map(design => live.get(design.id) ?? design)};
  }
  const analyses = (result?.candidates ?? []).map(({id}) => ({
    id, plate: state.checks.get(id) ?? archived.get(id)?.plate ?? null,
    stock: live.has(id) ? captureStageStock(live.get(id)) : archived.get(id)?.stock ?? null,
  }));
  return JSON.parse(JSON.stringify({version: 1, draft, evaluated, result, selected: selected ?? projectArchive?.selected ?? null,
    analyses, view: {zoom, panX, panY, deformation, stockOpen: id("stock-dialog").open}}));
}

function stageProjectSpec(data, draft = false) {
  if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error("This project is missing the stage brief.");
  const spec = {...state.defaults};
  for (const [key, defaultValue] of Object.entries(spec)) {
    if (!Object.hasOwn(data, key)) continue;
    const value = data[key];
    const input = form.elements.namedItem(key);
    let valid;
    if (key === "interfaces") {
      valid = value === null || (value && ["fixed", "bounded", "free"].includes(value.mode) &&
        [value.dx, value.dy, value.angle].every(Number.isFinite) && Array.isArray(value.contacts) &&
        value.contacts.length <= 2 && value.contacts.every(contact => contact &&
          [contact.x, contact.y].every(Number.isFinite) && [contact.rx, contact.ry].every(x => x == null || Number.isFinite(x))) &&
        Array.isArray(value.keepouts) && value.keepouts.length <= 8 && value.keepouts.every(zone => zone &&
          [zone.x, zone.y, zone.width, zone.height].every(Number.isFinite)));
    } else if (typeof defaultValue === "number") {
      const min = key === "ratio" ? minRatio : input?.min || -Infinity;
      const max = key === "ratio" ? maxRatio : input?.max || Infinity;
      valid = (draft && value === null) || (Number.isFinite(value) && (draft || (value >= min && value <= max)));
    } else {
      valid = key === "fixed" ? Object.hasOwn(opposite, value) : [...input.options].some(option => option.value === value);
    }
    if (!valid) throw new Error("The project contains an invalid " + key.replaceAll("_", " ") + " setting.");
    spec[key] = value;
  }
  return spec;
}

async function restoreStageStock(spec, design, stock) {
  const {kerf, objective, scope, variant, geometry, widthUm} = stock;
  const contours = Array.isArray(stock.contours) ? stock.contours.filter(entry => typeof entry?.geometry?.path === "string") : [];
  const selection = {kerf, objective, scope, variant, geometry, contours, widthUm, history: stock};
  if (!Number.isFinite(kerf) || kerf < 0.001 || kerf > 5 || !Object.hasOwn(stockObjectives, objective) ||
      !["profile", "layouts", "explore"].includes(scope) ||
      (widthUm != null && (!Number.isFinite(widthUm) || widthUm < 0.001 || widthUm > 100))) {
    throw new Error("The project contains invalid slotted plate settings.");
  }
  try {
    const stockBody = {spec, id: design.id, kerf, ...(variant ? {variant} : {})};
    const rebuilt = await request("stock", stockBody);
    if (geometry && !sameStageStockGeometry(geometry, rebuilt)) {
      throw new Error("The rebuilt plate differs from the saved contour.");
    }
    selection.geometry = stageStockGeometry(rebuilt);
    if (variant) selection.variant = rebuilt.variant;
  } catch (error) {
    selection.geometryError = error.message + " Search again to check a new plate.";
  }
  return [design, selection];
}

async function restoreStageProject(saved) {
  if (saved?.version !== 1 || !Array.isArray(saved.analyses) ||
      (saved.result !== null && (!Array.isArray(saved.result?.candidates) ||
        !saved.result.candidates.every(design => typeof design?.id === "string" && typeof design.path === "string"))) ||
      !saved.analyses.every(record => typeof record?.id === "string")) {
    throw new Error("This project has an invalid moving-stage record.");
  }
  const draft = stageProjectSpec(saved.draft, true);
  const evaluated = saved.result ? stageProjectSpec(saved.evaluated) : null;
  const analyses = new Map(saved.analyses.map(record => [record.id, record]));
  let result = null;
  let issue = "";
  if (evaluated && !sameStageFields(draft, evaluated, Object.keys(evaluated))) {
    issue = "The saved shortlist used a different brief. Generate designs to check the current brief.";
  } else if (evaluated) {
    try {
      result = await request("search", evaluated);
      const candidates = new Map(result.candidates.map(design => [design.id, design]));
      // Check the source outline plus its drive and reaction geometry before using the server recipe.
      const keys = ["path", "stack", "stacks", "drive", "reaction", "contacts"];
      result.candidates = saved.result.candidates.flatMap(savedDesign => {
        const current = candidates.get(savedDesign.id);
        return current && sameStageFields(savedDesign, current, keys) ? [current] : [];
      });
    } catch (error) {
      result = null;
      issue = error.message;
    }
  }
  const selections = await Promise.all((result?.candidates ?? []).filter(design => analyses.get(design.id)?.stock)
    .map(design => restoreStageStock(evaluated, design, analyses.get(design.id).stock)));
  for (const key of ["searchRequest", "checkRequest", "stockRestore"]) {
    state[key]?.abort();
    state[key] = null;
  }
  const {view} = saved;
  Object.assign(state, {draft, evaluated, result, projectArchive: {...saved, issue},
    selected: result?.candidates.some(design => design.id === saved.selected) ? saved.selected : null,
    checks: new Map(), deformation: view?.deformation === true,
    zoom: Number.isFinite(view?.zoom) ? Math.min(6, Math.max(1, view.zoom)) : 1,
    panX: Number.isFinite(view?.panX) ? view.panX : 0,
    panY: Number.isFinite(view?.panY) ? view.panY : 0,
  });
  for (const [design, selection] of selections) state.stockSelections.set(design, selection);
  id("show-deformation").checked = state.deformation;
  writeInputs();
  renderResults();
  renderActions();
  if (view?.stockOpen && candidate() && !id("stock-dialog").open) id("stock-stage").click();
}

function stageProjectMeasurements(plate, prefix = "") {
  const values = [
    ["Travel", plate?.travel_mm * 1000, "µm"], ["Force", plate?.force, "N"],
    ["Spread", plate?.spread, "µm/N"], ["Rotational stiffness", plate?.rotation, "N·m/rad"],
  ];
  return values.filter(([, value]) => Number.isFinite(value))
    .map(([label, value, unit]) => [prefix + label, number(value, unit)]);
}

function describeStageProject() {
  const design = candidate();
  const selection = state.stockSelections.get(design);
  const record = state.projectArchive?.analyses.find(item => item.id === design?.id);
  const check = selection?.geometry ? state.stockChecks.get(design) : state.checks.get(design?.id);
  const savedStock = record?.stock?.plate;
  const stockMatches = savedStock && sameStageStockVariant(savedStock.variant, selection?.variant);
  const savedCheck = selection?.geometry ? (stockMatches ? savedStock.result : null) : record?.plate;
  let status = design ? "Beam estimate" : "Stage brief";
  if (check) status = !check.converged || check.unresolved?.length ? "Plate check incomplete" :
    check.failed.length ? "Outside checked plate limits" :
    check.provisional ? "Provisional plate check (browser)" : "Within checked plate limits";
  else if (selection?.geometryError) status = "Saved slotted contour · unavailable for checks";
  else if (savedCheck) status = "Saved plate evidence · recheck required";
  else if (selection?.geometry) status = "Slotted plate · awaiting check";
  else if (!design && state.projectArchive?.result?.candidates.length) status = "Saved contour · unavailable for checks";
  const estimate = check?.plate ?? savedCheck?.plate ?? (!selection?.geometry && design?.beam);
  const prefix = check ? "" : savedCheck ? "Saved " : "Beam ";
  return {name: selection?.geometry?.layout_label ?? design?.name ?? "Moving stage", status,
    metrics: stageProjectMeasurements(estimate, prefix).map(([label, value]) => ({label, value}))};
}

function renderStageProjectHistory() {
  const panel = id("stage-project-history");
  const archived = state.projectArchive;
  const missing = (archived?.result?.candidates ?? []).filter(saved => !state.result?.candidates.some(design => design.id === saved.id));
  const check = archived?.analyses.find(record => record.id === state.selected)?.plate;
  panel.replaceChildren();
  panel.hidden = !missing.length && !check;
  if (check) {
    panel.append(element("details", {}, element("summary", {}, "Saved plate measurements"),
      element("p", {}, "Previous session. Run the plate cross-check for a current verdict."),
      metricList(stageProjectMeasurements(check.plate))));
  }
  if (!missing.length) return;
  const {width, height} = state.evaluated;
  const details = element("details", {open: ""}, element("summary", {}, "Unavailable saved layouts"),
    element("p", {}, archived.issue || "These saved outlines could not be matched to the rebuilt layouts."));
  for (const saved of missing) {
    const stock = archived.analyses.find(record => record.id === saved.id)?.stock?.geometry;
    const picture = svg("svg", {viewBox: [0, -height, width, height].join(" "), role: "img", "aria-label": "Saved outline in millimetres"},
      svg("path", {d: stock?.path ?? saved.path, transform: "scale(1 -1)", class: "stage-solid", "fill-rule": "evenodd"}));
    for (const corners of previewStacks(stock?.stacks ?? saved.stacks?.map?.(stack => stack?.corners))) {
      picture.append(svg("polygon", {points: corners.map(([x, y]) => x + "," + -y).join(" "), class: "stage-stack"}));
    }
    details.append(element("h3", {}, String(saved.name ?? saved.id)), picture);
  }
  panel.append(details);
}

function renderSavedStockComparison(selection, select) {
  const panel = id("stock-project-history");
  const {search, plate, baseline, widthStudy} = selection.history ?? {};
  panel.replaceChildren();
  panel.hidden = !(search || plate || baseline || widthStudy);
  if (panel.hidden) return;
  panel.append(element("summary", {}, search ? "Saved finalist comparison" : "Saved slotted plate measurements"),
    element("p", {}, "Previous session. Run a new comparison for current verdicts and recommendations."));
  if (search) {
    const scope = {profile: "Current layout", layouts: "Layout comparison", explore: "Broader layout search"};
    panel.append(element("p", {}, [scope[search.scope], stockObjectives[search.objective],
      number(search.kerf, "mm") + " kerf",
      Number.isFinite(search.spreadLimit) ? number(search.spreadLimit, "µm/N") + " spread preview" : ""].filter(Boolean).join(" · ")));
    const options = search.result?.options;
    if (Array.isArray(options)) {
      const header = element("tr", {}, ...["Finalist", "Travel (µm)", "Force (N)", "Spread (µm/N)", "Stiffness (N·m/rad)"]
        .map(label => element("th", {scope: "col"}, label)));
      const body = element("tbody", {}, ...options.map((option, index) => {
        const p = option?.check?.plate;
        const label = String(option?.label ?? "Finalist") + (index === search.selected ? " · Saved selection" : "") +
          (index === search.result.control ? " · Current layout control" : "");
        const titleCell = element("th", {scope: "row"}, label);
        const variant = index === 0 ? null : option?.variant;
        if (!selection.optimization && variant !== undefined && stageStockPreviewed(selection, variant)) {
          const button = element("button", {type: "button", "aria-pressed": String(sameStageStockVariant(selection.variant, variant))}, "Use saved contour");
          button.addEventListener("click", () => select(variant));
          titleCell.append(element("br"), button);
        }
        return element("tr", {}, titleCell,
          ...[p?.travel_mm * 1000, p?.force, p?.spread, p?.rotation].map(value => element("td", {}, number(value))));
      }));
      panel.append(element("table", {class: "stage-check-comparison"}, element("thead", {}, header), body));
    }
  }
  for (const [label, result] of [["Standard slotted plate", baseline?.plate], ["Checked slotted plate", plate?.result?.plate]]) {
    if (result) panel.append(element("h4", {}, label), metricList(stageProjectMeasurements(result)));
  }
  if (widthStudy?.result && Array.isArray(widthStudy.result.cases)) {
    const {width_um, cases} = widthStudy.result;
    panel.append(element("h4", {}, "Neck width check · ±" + number(width_um, "µm")),
      ...cases.map(test => element("p", {}, number(test?.bias_um, "µm") + " · " +
        (stageProjectMeasurements(test?.check?.plate).map(([label, value]) => label + " " + value).join(" · ") ||
          String(test?.error ?? "No saved measurements")))));
  }
}
