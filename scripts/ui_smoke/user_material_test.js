// Run with node --test scripts/ui_smoke/user_material_test.js.
// Material choice and user-supplied materials in Freeform (issue #45).
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const file = path.resolve(__dirname, "../../src/flexure_designer_gen3/static/freeform-material.js");
const context = {};
vm.runInNewContext(readFileSync(file, "utf8") + "\nthis.api = freeformMaterial;", context, {filename: file});
const api = context.api;
api.setCompliant(["fixed_guided_blade", "notch_hinge"]);
const plain = value => JSON.parse(JSON.stringify(value));

const design = () => [
  {module_id: "fixed_guided_blade", parameters: {thickness_mm: 0.5}},
  {module_id: "notch_hinge", parameters: {material: "spring_steel"}},
  {module_id: "rigid_island", parameters: {width_mm: 10}},
];

test("one material goes to every flexure and to no rigid body", () => {
  const modules = design();
  assert.deepEqual(plain(api.used(modules)), ["spring_steel"]);
  assert.equal(api.assign(modules, "user-x-1"), true);
  assert.deepEqual(plain(api.used(modules)), ["user-x-1"]);
  assert.equal(modules[2].parameters.material, undefined);
  assert.equal(modules[0].parameters.thickness_mm, 0.5);
  assert.equal(api.assign(modules, "user-x-1"), false);
});

test("a new flexure takes the material in use; mixed and steel designs add nothing", () => {
  const modules = design();
  assert.deepEqual(plain(api.inherit("notch_hinge", {}, modules)), {});
  modules[0].parameters.material = "user-x-1";
  assert.deepEqual(plain(api.inherit("notch_hinge", {}, modules)), {});
  api.assign(modules, "user-x-1");
  assert.deepEqual(plain(api.inherit("notch_hinge", {}, modules)), {material: "user-x-1"});
  assert.deepEqual(plain(api.inherit("rigid_island", {}, modules)), {});
});

test("definitions follow the loaded design, and others are dropped", () => {
  const target = {user_materials: [{id: "old"}]};
  api.adopt(target, {user_materials: [{id: "new"}]});
  assert.deepEqual(plain(target), {user_materials: [{id: "new"}]});
  api.adopt(target, {});
  assert.deepEqual(plain(target), {});
});

const blank = {value: "", status: "published", source: "", conditions: ""};
const form = changes => ({
  name: " Sheet ", stock: "", note: "", thickness_low: "", thickness_high: "",
  E_mpa: {...blank, value: "10000", source: " p. 1 "}, nu: blank,
  strength: {...blank, kind: "strain_limit_percent"}, density_kg_m3: blank, fatigue_mpa: blank,
  ...changes,
});

test("an empty value is left out, never sent as zero", () => {
  assert.deepEqual(plain(api.definition(form())), {
    name: "Sheet", E_mpa: {value: 10000, status: "published", source: "p. 1", conditions: ""},
  });
});

test("strength type and a single thickness", () => {
  const body = plain(api.definition(form({
    thickness_low: "4", strength: {value: "0.5", status: "measured", source: "s", conditions: "", kind: "strain_limit_percent"},
  })));
  assert.deepEqual(body.thickness_mm, [4, 4]);
  assert.equal(body.strain_limit_percent.value, 0.5);
  assert.equal(body.yield_mpa, undefined);
  assert.equal(body.strength, undefined);
});

test("results show sources and gaps, and escape user text", () => {
  const html = api.resultHtml([{
    name: "<img src=x onerror=alert(1)>", stock: "3-ply", thickness_mm: [4, 4], note: "",
    properties: {
      E_mpa: {value: 10000, status: "published", source: "<b>book</b>", conditions: "23 °C"},
      nu: {value: null, status: "unknown"},
    },
    stress_limit_mpa: null, stress_limit_basis: "unavailable", unavailable: ["No strength."],
    model_note: "Isotropic.",
  }]);
  assert.doesNotMatch(html, /<img|<b>/);
  assert.match(html, /&lt;b&gt;book&lt;\/b&gt;\. 23 °C/);
  assert.match(html, /published/);
  assert.match(html, /4 mm sheet/);
  assert.match(html, /No strength\./);
  assert.match(html, /Isotropic\./);
  assert.equal(api.resultHtml([]), "");
  assert.equal(api.resultHtml(undefined), "");
});

const materialResult = changes => ({
  name: "Ply", experimental: true, properties: {}, stress_limit_mpa: null,
  stress_limit_basis: "unavailable", unavailable: [], model_note: "", ...changes,
});

test("experimental grain offsets render an escaped table in degrees", () => {
  const html = api.resultHtml([materialResult({grain_offsets_deg: {
    aligned_blade: 0, tilted_blade: 42.5, near_limit: 1.000000002, "<img src=x onerror=alert(1)>": 1.25,
  }})]);
  assert.match(html, /<caption>Maximum offset from face grain<\/caption>/);
  assert.match(html, /<tr><td>aligned_blade<\/td><td>0°<\/td><\/tr>/);
  assert.match(html, /<tr><td>tilted_blade<\/td><td>42\.5°<\/td><\/tr>/);
  assert.match(html, /&lt;img src=x onerror=alert\(1\)&gt;/);
  assert.match(html, /1\.25°/);
  assert.match(html, /1\.000000002°/);
  assert.doesNotMatch(html, /<img/);
});

test("grain offset table is omitted without experimental nonempty offsets", () => {
  for (const result of [
    materialResult({grain_offsets_deg: null}),
    materialResult({}),
    materialResult({grain_offsets_deg: {}}),
    materialResult({experimental: false, grain_offsets_deg: {blade: 42.5}}),
  ]) {
    assert.doesNotMatch(api.resultHtml([result]), /<caption>Maximum offset from face grain<\/caption>/);
  }
});

const plywood = {id: "user-ply-1", name: "Ply", thickness_mm: [4, 4], plies: 3, sheet_plies: 3,
  E_mpa: {value: 10000, status: "estimated", source: "Test value"}};

test("plywood ply counts are sent as numbers, and left out when empty", () => {
  const body = plain(api.definition(form({thickness_low: "4", plies: "3", sheet_plies: "5"})));
  assert.equal(body.plies, 3);
  assert.equal(body.sheet_plies, 5);
  assert.equal("plies" in plain(api.definition(form({plies: "", sheet_plies: ""}))), false);
});

test("a plywood result shows its status, mismatch and limits", () => {
  const entry = {name: "<b>Ply</b>", experimental: true, limitations: ["Face grain: assumed.", "Shear: left out."],
    stock_problems: ["Outside the source stock: 3 mm."], grain_direction: ""};
  const html = api.plywoodHtml([entry]);
  for (const text of [/EXPERIMENTAL/, /Face grain: assumed/, /Shear: left out/, /Outside the source stock: 3 mm/,
    /Strength is not checked/]) assert.match(html, text);
  assert.doesNotMatch(html, /<b>/);
  assert.doesNotMatch(api.plywoodHtml([{...entry, stock_problems: []}]), /not checked/);
  assert.equal(api.plywoodHtml([{name: "Sheet"}]), "");
  assert.equal(api.plywoodHtml(undefined), "");
});

// A small stand-in for the page, with a name and E filled in.
function page(reply) {
  const nodes = {};
  const node = id => nodes[id] ??= {
    id, value: "", textContent: "", hidden: false, open: true, listeners: {},
    addEventListener(type, run) { this.listeners[type] = run; },
    replaceChildren() {},
    close() { this.open = false; },
  };
  const state = {composition: {modules: design()}};
  const calls = {history: 0, requests: []};
  const property = (key, value, kind) => ({dataset: {key}, querySelectorAll: () =>
    Object.entries({value, status: "estimated", source: "Test value", conditions: "", ...kind})
      .map(([part, text]) => ({dataset: {part}, value: text}))});
  const target = {
    elements: {name: {value: "Sheet"}, stock: {value: ""}, note: {value: ""},
      thickness_low: {value: ""}, thickness_high: {value: ""},
      plies: {value: ""}, sheet_plies: {value: ""}, face_grain_angle_deg: {value: ""}},
    querySelectorAll: () => [property("E_mpa", "10000"), property("nu", ""),
      property("strength", "", {kind: "yield_mpa"}), property("density_kg_m3", ""),
      property("fatigue_mpa", "")],
  };
  const registry = {materials: [{id: "spring_steel", E_mpa: 200000, yield_mpa: 1500}],
    compliant_module_ids: ["fixed_guided_blade", "notch_hinge"], plywood_stocks: [plywood]};
  const sandbox = {
    state, console, document: {getElementById: node}, Option: class {},
    pushHistory: () => calls.history++, _afterHistoryRestore: () => {},
    fetch: async (url, options) => {
      if (!options) return {ok: true, json: async () => registry};
      calls.requests.push(JSON.parse(options.body));
      return reply;
    },
  };
  vm.runInNewContext(readFileSync(file, "utf8") + "\nthis.api = freeformMaterial;", sandbox);
  const submit = () => node("user-material-form").listeners.submit({preventDefault() {}, target});
  return {api: sandbox.api, state, calls, node, submit};
}

test("an accepted definition is stored with the design and used by every flexure", async () => {
  const saved = {id: "user-sheet-1", name: "Sheet", E_mpa: {value: 10000, status: "estimated"}};
  const {api, state, calls, node, submit} = page({ok: true, json: async () => ({definition: saved})});
  await api.init();
  assert.equal(node("material-edit").hidden, true);
  await submit();
  assert.deepEqual(calls.requests, [{name: "Sheet", E_mpa: {
    value: 10000, status: "estimated", source: "Test value", conditions: ""}}]);
  assert.deepEqual(plain(state.composition.user_materials), [saved]);
  assert.deepEqual(plain(api.used(state.composition.modules)), ["user-sheet-1"]);
  assert.equal(node("user-material-dialog").open, false);
  assert.equal(node("material-select").value, "user-sheet-1");
  assert.match(node("material-summary").textContent, /User-supplied.*estimated/);
  assert.equal(node("material-edit").hidden, false);
  // The same definition again adds no copy and no undo step.
  await submit();
  assert.equal(state.composition.user_materials.length, 1);
  assert.equal(calls.history, 1);
});

test("choosing a built-in plywood stock stores its definition with the design", async () => {
  const {api, state, calls, node} = page();
  await api.init();
  node("material-select").onchange({target: {value: plywood.id}});
  assert.deepEqual(plain(state.composition.user_materials), [plywood]);
  assert.deepEqual(plain(api.used(state.composition.modules)), [plywood.id]);
  assert.equal(calls.history, 1);
  api.refresh();
  assert.match(node("material-summary").textContent, /^Experimental\..*3-ply sheet of 4 mm/);
});

test("a refused definition changes nothing and says why", async () => {
  const {api, state, calls, node, submit} = page(
    {ok: false, json: async () => ({detail: "E_mpa.source: too short"})});
  await api.init();
  await submit();
  assert.equal(node("user-material-error").textContent, "E_mpa.source: too short");
  assert.equal(node("user-material-dialog").open, true);
  assert.equal(state.composition.user_materials, undefined);
  assert.deepEqual(plain(api.used(state.composition.modules)), ["spring_steel"]);
  assert.equal(calls.history, 0);
});

test("the page has each element once and its inline scripts parse", () => {
  const html = readFileSync(path.resolve(path.dirname(file), "builder.html"), "utf8");
  for (const [, id] of readFileSync(file, "utf8").matchAll(/\bel\("([^"]+)"\)/g)) {
    assert.equal(html.split(`id="${id}"`).length, 2, id);
  }
  const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
  assert.ok(scripts.length);
  for (const [, code] of scripts) new vm.Script(code);
});

test("plywood grain keeps zero and signed angles, and stays optional", () => {
  for (const angle of ["0", "-90", "42.5"]) {
    assert.equal(api.definition(form({face_grain_angle_deg: angle})).face_grain_angle_deg, Number(angle));
  }
  assert.equal("face_grain_angle_deg" in api.definition(form({face_grain_angle_deg: ""})), false);
});
