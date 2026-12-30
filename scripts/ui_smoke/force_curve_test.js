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

const helper = readFileSync(path.join(path.dirname(htmlPath), "curve-crossings.js"), "utf8");
vm.runInNewContext(helper + "\nlet _fcPinned; const _escHtml = String;\n" +
  ["_fcSummary", "_fcComparison", "_fcInspect"].map(extract).join("\n") +
  "\nthis.compare = (a,b) => { _fcPinned = b; return _fcComparison(a); };", context);
const at = (points, x) => Array.from(context.curveCrossings(points, x), p => [p.force_n, p.output_mm]);
const pt = (input_mm, force_n, output_mm) => ({input_mm, force_n, output_mm});

const {curveStep} = context;
const sample = (input_mm, force_n = 1) => ({input_mm, force_n});

test("folds and holds step by distinct input across both traces", () => {
  const current = [sample(0), sample(4), sample(2), sample(2, -3), sample(1)];
  const pinned = [sample(0), sample(2), sample(3)];
  assert.equal(curveStep(current, pinned, 1.5, 1), 2);
  assert.equal(curveStep(current, pinned, 2, 1), 3);
  assert.equal(curveStep(current, pinned, 2, -1), 1);
  assert.equal(curveStep(current, pinned, 3, 1), 4);
  assert.equal(curveStep(current, pinned, 4, -1), 3);
});

test("retracing at twice the resolution skips rounding noise in either direction", () => {
  const a = 0.0007070846023077384, b = 0.0007070846025798055;
  const current = [sample(0), sample(a), sample(0.1)];
  const pinned = [sample(0), sample(b), sample(0.01), sample(0.1)];
  assert.equal(curveStep(current, pinned, 0, 1), a);
  assert.equal(curveStep(current, pinned, a, 1), 0.01);
  assert.equal(curveStep(pinned, current, 0.01, -1), a);
  // A small absolute displacement can still be significant on a tiny trace.
  assert.equal(curveStep([sample(0.00065), sample(a), sample(b), sample(0.0008)], [], a, 1), b);
});

test("ends, folds, holds and gaps stay exact even within the rounding band", () => {
  const end = 1 + Number.EPSILON;
  const current = [sample(2, -4), sample(1, -2), sample(0, 0)];
  for (const path of [[0, end], [0, end, 0], [0, end, end, 2], [0, end, null, 2]]) {
    const pinned = path.map(v => v === null ? null : sample(v));
    assert.equal(curveStep(current, pinned, 0, 1), end);
    assert.equal(curveStep(current, pinned, 2, -1), end);
  }
  const folded = [sample(0), sample(1), sample(0)];
  assert.equal(curveStep(folded, [sample(end)], 1, 1), end);
  assert.equal(curveStep(folded, [sample(end)], end, -1), 1);
});

test("invalid readings are skipped and the cursor never wraps", () => {
  const points = [sample(-1), null, sample(NaN), sample(Infinity), sample(0, null), sample(1, NaN), sample(2)];
  assert.equal(curveStep(points, [], -1, 1), 2);
  assert.equal(curveStep([], points, 2, -1), -1);
  assert.equal(curveStep(points, [], 2, 1), null);
  assert.equal(curveStep([], points, -1, -1), null);
  assert.equal(curveStep([], [], 0, 1), null);
  assert.equal(curveStep(points, [], NaN, 1), null);
  assert.equal(curveStep(points, [], Infinity, -1), null);
});

test("folds keep all crossings in path order, with shared vertices counted once", () => {
  const path = [pt(0,0,1), pt(2,4,3), pt(0,10,5), pt(2,14,7)];
  assert.deepEqual(at(path, 1), [[2,2], [7,4], [12,6]]);
  assert.deepEqual(at(path, 0), [[0,1], [10,5]]);
  assert.deepEqual(at([pt(1,2,3), pt(1,4,5)], 1), [[2,3], [4,5]]);
  assert.deepEqual(at([pt(1,2,3), pt(2,4,5), pt(1,2,3)], 1), [[2,3], [2,3]]);
});

test("crossing labels follow input along the drive, even for a reverse drive", () => {
  const points = [pt(0,0,1), pt(2,4,3), pt(0,10,5), pt(2,14,7)];
  const current = {...full, direction:-1, points};
  const card = context.compare(current, {...current, points:points.slice(0,2)});
  assert.match(card, /#1 · 2 N · 2 mm · input increasing/);
  assert.match(card, /#2 · 7 N · 4 mm · input decreasing/);
  assert.match(card, /#3 · 12 N · 6 mm · input increasing/);
  assert.match(context._fcInspect(current, current, 2), /4 N · 3 mm · input maximum/);
  assert.match(context._fcInspect(current, current, 0), /10 N · 5 mm · input minimum/);
});

test("exact crossings distinguish holds and gaps from input reversals", () => {
  const points = [pt(0,1), pt(1,2), pt(1,3), pt(0,4), null, pt(1,5)];
  assert.deepEqual(Array.from(context.curveCrossings(points, 1), p => p.input_motion),
    ["repeated input", "repeated input", "isolated sample"]);
});

test("no extrapolation, interpolation across gaps or invented output", () => {
  const path = [pt(0,1,null), pt(2,3,4), null, pt(0,5,8)];
  assert.deepEqual(at(path, 1), [[2,null]]);
  assert.deepEqual(at(path, 2), [[3,4]]);
  assert.deepEqual(at(path, 3), []);
});

const full = {input_anchor_id:"drive", input_axis:"x", output_axis:"y", direction:1,
  points:snap, reached_stroke:true, step_check:{status:"ok"}};
test("force difference uses signed forces along the drive at the shared input", () => {
  const current = {...full, direction:-1, points:[pt(0,0,null), pt(2,-4,null)]};
  const pinned = {...current, points:[pt(0,0,0), pt(1,1,1), pt(2,2,2)]};
  assert.match(context.compare(current, pinned), /Force .current − pinned. · -3 N/);
  assert.match(context.compare(pinned, current), /Force .current − pinned. · \+3 N/);
  assert.match(context.compare(current, {...current}), /Force .current − pinned. · 0 N/);
});

test("output difference requires matching output identity and one readable crossing", () => {
  const trace = (id, axis, points) => ({...full, output_anchor_id:id, output_axis:axis, points});
  const current = trace("out", "y", [pt(0,0,0), pt(4,8,4)]);
  const pinned = trace("out", "y", [pt(0,2,-1), pt(4,6,1)]);
  const inspect = (a, b, x) => context._fcInspect(a, b, x);

  assert.match(inspect(current, pinned, 2), /Output \(current − pinned\) · \+2 mm/);
  assert.match(inspect(pinned, current, 2), /Output \(current − pinned\) · -2 mm/);
  assert.match(inspect(current, current, 2), /Output \(current − pinned\) · 0 mm/);

  const mismatch = inspect(current, trace("other", "y", pinned.points), 2);
  assert.match(mismatch, /Force \(current − pinned\) · 0 N/);
  assert.match(mismatch, /requires the same output anchor and linear axis/);
  assert.match(inspect(full, full, 2), /requires the same output anchor and linear axis/);

  const cases = [
    [trace("other", "y", pinned.points), 2],
    [trace("out", "x", pinned.points), 2],
    [trace(null, "y", pinned.points), 2],
    [trace("out", null, pinned.points), 2],
    [trace("out", "y", [pt(0,2,null), pt(4,6,5)]), 2],
    [trace("out", "y", [pt(3,2,3), pt(4,6,5)]), 2],
    [trace("out", "y", [...pinned.points, pt(0,10,7)]), 2],
  ];
  for (const [other, x] of cases) {
    const card = inspect(current, other, x);
    assert.doesNotMatch(card, /Output \(current − pinned\) · [+-]?\d/);
    assert.match(card, /Force \(current − pinned\)/);
    assert.match(card, /Current · output y/);
    assert.match(card, /Pinned · output/);
  }
});

test("no branch pairing or extrapolation for the force difference", () => {
  const line = {...full, points:[pt(0,0,0), pt(2,2,1)]};
  const folded = {...line, points:[...line.points, pt(0,4,0)]};
  for (const card of [context.compare(line, folded), context.compare(folded, line)]) {
    assert.match(card, /multiple crossings, no unique pair/);
    assert.match(card, /#2/);
  }
  const short = {...line, points:[pt(0,0,0), pt(0.5,1,1)], reached_stroke:false, ended:"step_budget"};
  assert.match(context.compare(short, line), /Input 0\.25 mm/);
  assert.match(context._fcInspect(short, line, 1), /unavailable outside the shared trace/);
});

test("an early stop keeps its own step check, without extending the short trace", () => {
  const short = {...full, points:snap.slice(0,2), reached_stroke:false, ended:"step_budget",
    step_check:{status:"inconclusive"}};
  const card = context.compare(full, short);
  assert.equal(card.match(/<polyline/g).length, 2);
  assert.match(card, /step budget/);
  assert.match(card, /step check inconclusive/);
  assert.match(card, /step check ok/);
  assert.match(card, /Shared range · 0 to 1 mm/);
  assert.match(card, /Input 0\.5 mm/);
  for (const id of ["fc-exact", "fc-range"]) {
    const field = card.match(new RegExp('<input id="' + id + '"[^>]*>'))[0];
    assert.match(field, /min="0" max="8"/);
    assert.match(field, /value="0\.5"/);
  }
  assert.doesNotMatch(card, /outside trace/);
  assert.match(context._fcInspect(full, short, 4), /outside trace/);
  assert.doesNotMatch(card, /NaN|undefined/);
});

test("the shared range includes interior turning points on a reverse drive", () => {
  const folded = {...full, direction:-1, points:[pt(0,0,0), pt(4,4,2), pt(0.5,8,4)]};
  const line = {...full, direction:-1, points:[pt(1,1,1), pt(6,6,3)]};
  for (const card of [context.compare(folded, line), context.compare(line, folded)]) {
    assert.match(card, /Shared range · 1 to 4 mm/);
    assert.match(card, /Input 2\.5 mm/);
    assert.match(card, /multiple crossings, no unique pair/);
    assert.match(card, /#2/);
  }
});

test("touching traces compare at the only shared input", () => {
  const left = {...full, points:[pt(0,0,0), pt(1,3,1)]};
  const right = {...full, points:[pt(1,1,0), pt(4,2,1)]};
  const card = context.compare(left, right);
  assert.match(card, /Only shared input · 1 mm/);
  assert.match(card, /Input 1 mm/);
  assert.match(card, /Force .current − pinned. · \+2 N/);
});

test("disjoint traces start on the current trace without inventing a comparison", () => {
  const current = {...full, points:[pt(4,2,1), pt(3,1,0)]};
  const pinned = {...full, points:[pt(0,0,0), pt(1,3,1)]};
  const card = context.compare(current, pinned);
  assert.match(card, /No shared input/);
  assert.match(card, /Input 4 mm/);
  assert.match(card, /unavailable outside the shared trace/);
});

test("different input, axis or drive sense prevents overlay", () => {
  for (const change of [{input_anchor_id:"second"}, {input_axis:"y"}, {direction:-1}]) {
    const card = context.compare(full, {...full, ...change});
    assert.match(card, /same input anchor/);
    assert.doesNotMatch(card, /type="range"/);
    assert.equal(card.match(/<polyline/g).length, 1);
  }
});

test("exact input and end controls follow the last sample, including after a fold", () => {
  const ref = {...full, points:[pt(0,0,0), pt(2,4,1), pt(0.125,7,3)]};
  const fields = {
    "fc-inspect": {}, "fc-prev": {}, "fc-next": {},
    "fc-range": {id:"fc-range", min:"0", max:"8"},
    "fc-exact": {id:"fc-exact", min:"0", max:"8"},
  };
  for (const id of ["fc-exact", "fc-range"]) {
    Object.defineProperty(fields[id], "valueAsNumber", {get() { return Number(this.value); }});
  }
  context.document = {getElementById: id => fields[id]};
  context._fcurve = {res:full};
  vm.runInNewContext(extract("_fcSlide") + extract("_fcEnd") + extract("_fcStep"), context);
  assert.match(context.compare(full, ref), /Pinned end/);
  context._fcEnd(ref);
  assert.equal(fields["fc-range"].value, 0.125);
  assert.match(fields["fc-inspect"].innerHTML, /#2 · 7 N · 3 mm/);
  context._fcEnd(full);
  assert.equal(fields["fc-exact"].value, 8);
  assert.match(fields["fc-inspect"].innerHTML, /outside trace/);
  assert.equal(fields["fc-next"].disabled, true);
  context._fcStep(-1);
  assert.equal(fields["fc-exact"].value, 6);
  assert.equal(fields["fc-next"].disabled, false);
  fields["fc-range"].value = 1.25;
  context._fcSlide(fields["fc-range"]);
  assert.equal(fields["fc-exact"].value, 1.25);
  context._fcStep(1);
  assert.equal(fields["fc-range"].value, 2);
  assert.match(fields["fc-inspect"].innerHTML, /input maximum/);
  context._fcStep(-1);
  context._fcStep(-1);
  assert.equal(fields["fc-exact"].value, 0.125);
  context._fcStep(-1);
  assert.equal(fields["fc-prev"].disabled, true);
  assert.equal(fields["fc-range"].value, 0);
  for (const value of [NaN, -1, 9]) {
    fields["fc-exact"].value = value;
    context._fcSlide(fields["fc-exact"]);
    assert.match(fields["fc-inspect"].textContent, /0 to 8 mm/);
    assert.equal(fields["fc-next"].disabled, true);
    assert.equal(fields["fc-prev"].disabled, true);
    assert.equal(fields["fc-range"].value, 0);
  }
});
