// Run with node --test scripts/ui_smoke/imported_ids_test.js.
// Ids and other text from a design file or a stored run never become page markup (issue #94).
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const folder = path.resolve(__dirname, "../../src/flexure_designer_gen3/static");
// A Windows checkout can have CRLF line endings; the extractor below only knows "\n".
const read = name => readFileSync(path.join(folder, name), "utf8").replace(/\r\n?/g, "\n");
const builder = read("builder.html");
const viewer = read("index.html");

// One id that breaks out of text, of a quoted attribute and of a quoted script string.
const EVIL = `x"'><img src=x onerror=alert(1)>`;
const MARKUP = /<img src=x/;

// Copy one top-level function out of a page, so the test runs the shipped code.
function extract(source, name) {
  const start = source.indexOf(`\nfunction ${name}(`);
  if (start < 0) throw new Error(`function ${name} not found`);
  const end = source.indexOf("\n}\n", start);
  if (end < 0) throw new Error(`the end of function ${name} was not found`);
  return source.slice(start, end + 3);
}

// Just enough of a page: it records the markup that the code writes.
function fakePage() {
  const markup = [];
  const element = () => {
    const el = {
      style: {}, dataset: {}, options: [],
      classList: {add() {}, remove() {}, toggle() {}, contains: () => false},
      setAttribute() {}, removeAttribute() {}, addEventListener() {}, append() {}, appendChild() {},
      replaceWith() {}, querySelector: () => element(), querySelectorAll: () => [],
    };
    Object.defineProperty(el, "innerHTML", {get: () => "", set: value => { markup.push(String(value)); }});
    return el;
  };
  return {markup, element, document: {
    createElement: element, createElementNS: element, getElementById: element,
    querySelector: element, querySelectorAll: () => [],
  }};
}

function run(source, names, globals, call) {
  const page = fakePage();
  const context = {
    document: page.document, element: page.element, localStorage: {getItem: () => null, setItem() {}},
    console, CSS: {escape: String}, ...globals,
  };
  vm.runInNewContext(names.map(name => extract(source, name)).join("\n") + `\n;(${call})(this);`, context);
  return page.markup.join("\n");
}

// The text must still be there, as text.
function assertInert(html) {
  assert.match(html, /onerror=alert\(1\)/, "the id was not drawn at all");
  assert.doesNotMatch(html, MARKUP);
}

const ESCAPE = ["_escHtml", "_escAttr"];
const design = () => ({
  modules: [{instance_id: EVIL, module_id: "blade", x_mm: 0, y_mm: 0, parameters: {},
    extra_snap_points: [{id: EVIL, local_x_mm: EVIL, local_y_mm: 0}]}],
  anchors: [{id: EVIL, role: EVIL, x_mm: 0, y_mm: 0, force_axis: EVIL}],
  groups: [{id: EVIL, instance_ids: [EVIL]}],
});
const builderState = () => ({
  composition: design(), selectedInstanceIds: new Set(), inputStrokes: {}, addSnapMode: null,
});
const parameter = {name: "length_mm", label: "Length", min: 1, max: 9, units: "mm", default: 4,
  validated_band: [2, 8], seed_ticks: []};

test("the list of placed parts", () => {
  assertInert(run(builder, [...ESCAPE, "_instDisplayName", "_renderPlacedList"],
    {state: builderState(), renderConnections() {}}, "() => _renderPlacedList()"));
  const ungrouped = builderState();
  ungrouped.composition.groups = [];
  assertInert(run(builder, [...ESCAPE, "_instDisplayName", "_renderPlacedList"],
    {state: ungrouped, renderConnections() {}}, "() => _renderPlacedList()"));
});

test("the parameter rows and the module dialog", () => {
  const names = [...ESCAPE, "_instDisplayName", "_buildParamRow", "_renderDialogBody"];
  for (const extra of ["_bindRotationRow", "_buildSnapPointItem"]) {
    if (builder.includes(`\nfunction ${extra}(`)) names.push(extra);
  }
  assertInert(run(builder, names,
    {state: builderState(), hasAttachableRegions: () => true, parameter},
    "page => _renderDialogBody(page.element(), page.state.composition.modules[0], {parameters: [page.parameter]})"));
});

test("the module tree, with its input and mount rows", () => {
  assertInert(run(builder, [...ESCAPE, "_buildTreeSection"],
    {_buildTreeRow: () => ({})}, `() => _buildTreeSection(${JSON.stringify(EVIL)}, [])`));
  assertInert(run(builder, [...ESCAPE, "_wrapInputAnchorRow"],
    {state: builderState()},
    "page => _wrapInputAnchorRow(page.element(), page.state.composition.anchors[0])"));
  const bolted = {id: EVIL, role: "mount", ground: "bolted",
    bolt_holes: [{x_mm: EVIL, y_mm: EVIL, diameter_mm: EVIL}]};
  assertInert(run(builder, [...ESCAPE, "_wrapMountAnchorRow"],
    {state: {}, bolted, _mountGateFindings: () => ({}), BOLT_HOLE_DEFAULT_MM: 3.2, BOLT_EDGE_DEFAULT_MM: 2.4},
    "page => _wrapMountAnchorRow(page.element(), page.bolted)"));
});

test("stored generate runs", () => {
  assertInert(run(builder, [...ESCAPE, "_makeRunRow"],
    {run: {run_id: EVIL, goal: EVIL, state: "failed"}}, "page => _makeRunRow(page.run)"));
  assertInert(run(builder, [...ESCAPE, "_makeGenCard"],
    {id: EVIL, card: {tier: EVIL, warnings: [EVIL]}}, "page => _makeGenCard(page.id, 0, page.card)"));
});

test("the run viewer", () => {
  const names = viewer.includes("\nfunction _esc(") ? ["_esc"] : [];
  const helpers = {shortVerdict: String, verdictClass: () => "", fmt: String};
  assertInert(run(viewer, [...names, "renderSummaryCard"], {id: EVIL},
    "page => renderSummaryCard(page.id, page.id, {entries: []}, {seed: page.id})"));
  assertInert(run(viewer, [...names, "_buildCandCard"], {...helpers, card: {candidate_id: EVIL, family_id: EVIL, verdict: EVIL}},
    "page => _buildCandCard(page.card)"));
});

// No page code may paste a value into an inline handler: escaping does not help there.
for (const [name, source] of [["builder.html", builder], ["index.html", viewer]]) {
  test(`${name} puts no text value into an inline handler`, () => {
    const found = source.match(/\son[a-z]+="[^"\n]*\$\{[^"\n]*"/g) ?? [];
    assert.deepEqual(found, []);
  });
}

// --- import -----------------------------------------------------------------------------
function project() {
  const context = {state: {composition: {envelope: {width_mm: 200, height_mm: 200}}}};
  vm.runInNewContext(read("freeform-project.js") + "\nthis.api = freeformProject;", context);
  return context.api;
}
const importable = () => ({
  modules: [{instance_id: "bA", module_id: "fixed_guided_blade", x_mm: 0, y_mm: 0, parameters: {length_mm: 20},
    extra_snap_points: [{id: "user_1", local_x_mm: 0, local_y_mm: 0}]}],
  anchors: [{id: "mount_1", role: "mount", x_mm: 0, y_mm: 0}],
  groups: [{id: "g1", label: "<b>free text</b>", instance_ids: ["bA"]}],
});

test("a design with plain ids imports, also without an envelope", () => {
  project().checkImport(importable());
  project().checkImport({modules: []});
});

test("the file from issue #94 is refused, and the message names the id", () => {
  const file = {modules: [], anchors: [{id: "<img src=x onerror=alert(1)>", role: "mount", x_mm: 0, y_mm: 0}]};
  assert.throws(() => project().checkImport(file), /anchor id.*<img src=x/);
});

test("markup is refused in every id of a design", () => {
  const places = {
    "module id": comp => { comp.modules[0].instance_id = EVIL; },
    "module type": comp => { comp.modules[0].module_id = EVIL; },
    "snap point id": comp => { comp.modules[0].extra_snap_points[0].id = EVIL; },
    "group id": comp => { comp.groups[0].id = EVIL; },
    "long id": comp => { comp.anchors[0].id = "a".repeat(129); },
    "anchor role": comp => { comp.anchors[0].role = EVIL; },
    "coordinate": comp => { comp.anchors[0].x_mm = EVIL; },
    "force axis": comp => { comp.anchors[0].force_axis = EVIL; },
  };
  for (const [name, spoil] of Object.entries(places)) {
    const comp = importable();
    spoil(comp);
    assert.throws(() => project().checkImport(comp), /is not allowed|invalid/, name);
  }
});

test("a file is checked before anything is drawn", () => {
  const body = extract(builder, "loadFreeformDocument");
  const check = body.indexOf("freeformProject.checkImport(comp)");
  assert.ok(check >= 0, "loadFreeformDocument does not check the design");
  assert.ok(check < body.indexOf("_loadCompositionIntoState("));
});
