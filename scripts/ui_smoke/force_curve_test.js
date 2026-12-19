// Run with node --test scripts/ui_smoke/force_curve_test.js.
// Plot and CSV helpers of the FORCE · DISPLACEMENT section of the Freeform result card (issue #26).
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
  for (let i = html.indexOf("{", start); i < html.length; i++) {
    if (html[i] === "{") depth++;
    else if (html[i] === "}" && --depth === 0) return html.slice(start, i + 1);
  }
  throw new Error(`unbalanced braces in ${name}`);
}

const context = {};
vm.runInNewContext(
  extract("_fcurveSvg") + extract("_fcurveCsv") +
    "\nthis.svg = _fcurveSvg; this.csv = _fcurveCsv;",
  context, {filename: htmlPath},
);

// A snap: force rises, falls below zero and comes back.
const snap = [
  {input_mm: 0, force_n: 0, output_mm: 0},
  {input_mm: 1, force_n: 30, output_mm: 0.5},
  {input_mm: 4, force_n: 5, output_mm: 2},
  {input_mm: 6, force_n: -5, output_mm: 3},
  {input_mm: 8, force_n: 2, output_mm: null},
];

test("no plot for fewer than two points", () => {
  assert.equal(context.svg([]), "");
  assert.equal(context.svg([{input_mm: 0, force_n: 0}]), "");
  assert.equal(context.svg(null), "");
});

test("one polyline vertex per point, negative force drawn below the zero line", () => {
  const svg = context.svg(snap);
  const pts = /<polyline points="([^"]+)"/.exec(svg)[1].split(" ").map(p => p.split(",").map(Number));
  assert.equal(pts.length, snap.length);
  const zeroY = Number(/<line x1="[^"]+" y1="([^"]+)"/.exec(svg)[1]);
  assert.ok(pts[3][1] > zeroY, "the negative force sits below the zero line");
  assert.ok(pts[1][1] < zeroY, "the peak sits above it");
  // x grows with input displacement
  for (let i = 1; i < pts.length; i++) assert.ok(pts[i][0] > pts[i - 1][0]);
  assert.match(svg, /input along drive \(mm\)/);
  assert.match(svg, /force \(N\)/);
});

test("CSV has a header and one row per point; a missing output is empty", () => {
  const lines = context.csv({points: snap}).trimEnd().split("\n");
  assert.equal(lines[0], "input_mm,force_n,output_mm");
  assert.equal(lines.length, snap.length + 1);
  assert.equal(lines[4], "6,-5,3");
  assert.equal(lines[5], "8,2,");
  assert.equal(context.csv(null), "input_mm,force_n,output_mm\n");
});
