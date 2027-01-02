// Run with node --test scripts/ui_smoke/process_limits_test.js.
// Process limits and the MANUFACTURING row of the Freeform result card (issue #40).
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const htmlPath = path.resolve(__dirname, "../../src/flexure_designer_gen3/static/builder.html");
// A Windows checkout can have CRLF line endings; the extractor below only knows "\n".
const toLf = text => text.replace(/\r\n?/g, "\n");
const html = toLf(readFileSync(htmlPath, "utf8"));

// Copy one top-level function out of the page source, so the test runs the shipped code.
function extract(source, name) {
  source = toLf(source);
  const start = source.indexOf(`\nfunction ${name}(`);
  if (start < 0) throw new Error(`function ${name} not found in builder.html`);
  // Start at the body: a default argument or a destructured one can hold braces too.
  const body = source.indexOf(") {\n", start);
  const next = source.indexOf("\nfunction ", start + 1);
  if (body < 0 || (next >= 0 && body > next)) {
    throw new Error(`the body of function ${name} was not found: expected ") {" at the end of its first line`);
  }
  let depth = 0;
  for (let i = body + 2; i < source.length; i++) {
    if (source[i] === "{") depth++;
    else if (source[i] === "}" && --depth === 0) return source.slice(start, i + 1);
  }
  throw new Error(`unbalanced braces in function ${name}`);
}
function constant(source, name) {
  const match = new RegExp(`\\nconst ${name} = .*;`).exec(toLf(source));
  if (!match) throw new Error(`const ${name} not found in builder.html`);
  return match[0];
}

const NAMES = ["processLimits", "processQuery", "cleanProcessLimits", "_limitMisses", "_manufacturabilityHtml"];
function shippedCode(source) {
  return constant(source, "PROCESS_LIMIT_DEFAULTS") + constant(source, "PROCESS_NAMES") +
    NAMES.map(name => extract(source, name)).join("");
}
function load(source) {
  const context = {URLSearchParams, state: {processLimits: {}}};
  vm.runInNewContext(
    shippedCode(source) +
      "\nfunction _escHtml(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;'); }" +
      "\nObject.assign(this, {processLimits, processQuery, cleanProcessLimits, row: _manufacturabilityHtml});",
    context, {filename: htmlPath},
  );
  return context;
}
const context = load(html);

test("the extractor reads LF and CRLF copies of builder.html alike", () => {
  const crlf = html.replace(/\n/g, "\r\n");
  assert.ok(crlf.includes("\r\n") && !html.includes("\r"));
  assert.equal(shippedCode(crlf), shippedCode(html));
  for (const source of [html, crlf]) {
    const loaded = load(source);
    assert.equal(typeof loaded.processLimits, "function");
    assert.equal(loaded.processQuery("fdm"), "process=fdm&min_feature_mm=0.8&min_slot_mm=0.8");
  }
});

test("the extractor handles a small LF and CRLF source, with braces in the arguments", () => {
  const lf = "\nfunction f({a} = {a: 1}) {\n  if (a) { return a; }\n}\nfunction g() {\n}\n";
  const expected = "\nfunction f({a} = {a: 1}) {\n  if (a) { return a; }\n}";
  assert.equal(extract(lf, "f"), expected);
  assert.equal(extract(lf.replace(/\n/g, "\r\n"), "f"), expected);
});

test("the extractor fails loudly when a function or its body is missing", () => {
  assert.throws(() => extract(html, "noSuchFunction"), /function noSuchFunction not found/);
  // A brace on the next line must not send the scan to the start of the file.
  assert.throws(() => extract("\nfunction f()\n{\n}\nfunction g() {\n}\n", "f"),
    /the body of function f was not found/);
  assert.throws(() => extract("\nfunction f()\n{\n}\n", "f"), /the body of function f was not found/);
  assert.throws(() => constant(html, "NO_SUCH_CONSTANT"), /const NO_SUCH_CONSTANT not found/);
});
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

test("omitted mounting holes and process warnings appear together after export", () => {
  const calls = [];
  const ctx = {showEditWarning: (...args) => calls.push(args)};
  vm.runInNewContext(extract(html, "_showExportLimits"), ctx);
  const headers = new Map();
  ctx._showExportLimits({headers});
  assert.equal(calls.length, 0);
  headers.set("X-Flexure-Omitted-Holes", "1");
  ctx._showExportLimits({headers});
  assert.match(calls[0][0], /omitted 1 mounting hole\./);
  assert.equal(calls[0][1], false);
  headers.set("X-Flexure-Omitted-Holes", "4");
  headers.set("X-Flexure-Limit-Warning", "Slot too narrow.");
  ctx._showExportLimits({headers});
  assert.match(calls[1][0], /omitted 4 mounting holes\./);
  assert.match(calls[1][0], /Slot too narrow/);
});
