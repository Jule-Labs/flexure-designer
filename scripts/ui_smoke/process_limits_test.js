// Run with node --test scripts/ui_smoke/process_limits_test.js.
// Process limits and the MANUFACTURING row of the Freeform result card (issue #40).
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const htmlPath = path.resolve(__dirname, "../../src/flexure_designer_gen3/static/builder.html");
const html = readFileSync(htmlPath, "utf8");

// Copy one top-level function out of builder.html, so the test runs the shipped code.
function extract(name) {
  const start = html.indexOf(`\nfunction ${name}(`);
  assert.ok(start >= 0, `${name} not found in builder.html`);
  let depth = 0;
  // Start at the body: a default argument or a destructured one can hold braces too.
  for (let i = html.indexOf(") {\n", start) + 2; i < html.length; i++) {
    if (html[i] === "{") depth++;
    else if (html[i] === "}" && --depth === 0) return html.slice(start, i + 1);
  }
  throw new Error(`unbalanced braces in ${name}`);
}
const constant = name => new RegExp(`\\nconst ${name} = .*;`).exec(html)[0];

const context = {URLSearchParams, state: {processLimits: {}}};
vm.runInNewContext(
  constant("PROCESS_LIMIT_DEFAULTS") + constant("PROCESS_NAMES") +
    ["processLimits", "processQuery", "cleanProcessLimits", "_limitMisses", "_manufacturabilityHtml"].map(extract).join("") +
    "\nfunction _escHtml(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;'); }" +
    "\nObject.assign(this, {processLimits, processQuery, cleanProcessLimits, row: _manufacturabilityHtml});",
  context, {filename: htmlPath},
);
const plain = value => JSON.parse(JSON.stringify(value));
const thin = {check_id: "min_feature_thickness", severity: "fail", offending_ids: ["b1"], measured_mm: 0.5, limit_mm: 0.8};
const gate = (failures, passed = false) => ({process: "fdm", passed, failures});

test("user limits override one value and leave the other built-in", () => {
  assert.deepEqual(plain(context.processLimits("fdm")), {min_feature_mm: 0.8, min_slot_mm: 0.8});
  context.state.processLimits = {fdm: {min_feature_mm: 0.45}};
  assert.equal(context.processQuery("fdm"), "process=fdm&min_feature_mm=0.45&min_slot_mm=0.8");
  assert.equal(context.processQuery("laser"), "process=laser&min_feature_mm=0.6&min_slot_mm=0.6");
});

test("a saved project cannot bring in unusable limits", () => {
  assert.deepEqual(plain(context.cleanProcessLimits({
    fdm: {min_feature_mm: 0.4, min_slot_mm: -1, extra: 2}, laser: {min_feature_mm: "1"},
    wire_edm: {min_slot_mm: 0.35}, mill: {min_feature_mm: 1},
  })), {fdm: {min_feature_mm: 0.4}});
  for (const junk of [null, undefined, 3, "x", []]) assert.deepEqual(plain(context.cleanProcessLimits(junk)), {});
});

test("a thin blade shows its name, width and limit, and never reads as ready", () => {
  const row = context.row({manufacturing_ready: false, manufacturability_gate: gate([thin])}, () => "left <blade>");
  assert.match(row, /MANUFACTURING · FDM/);
  assert.match(row, /mfg-bad">✕ below the limits</);
  assert.match(row, /left &lt;blade>: flexure 0.5 mm, minimum 0.8 mm/);
  assert.match(row, /mechanical result is for the part as drawn/);
  assert.doesNotMatch(row, /✓/);
});

test("a geometry failure is not presented as a limit that can be edited away", () => {
  const overlap = {check_id: "overlap", severity: "fail", offending_ids: ["a", "b"], measured_mm: null, limit_mm: null};
  const row = context.row({manufacturing_ready: false, manufacturability_gate: gate([overlap, thin])}, id => id);
  assert.match(row, /✕ not manufacturable/);
  assert.match(row, /overlap/);
  assert.doesNotMatch(row, /mechanical result is for the part as drawn/);
});

test("manufacturing-ready needs the mechanical result too", () => {
  assert.match(context.row({manufacturing_ready: true, manufacturability_gate: gate([], true)}, id => id),
    /mfg-ok">✓ manufacturing-ready</);
  const row = context.row({manufacturing_ready: false, manufacturability_gate: gate([], true)}, id => id);
  assert.match(row, /✓ meets the limits/);
  assert.doesNotMatch(row, /manufacturing-ready/);
});
