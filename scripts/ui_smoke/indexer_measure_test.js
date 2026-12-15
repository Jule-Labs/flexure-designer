// Run with node --test scripts/ui_smoke/indexer_measure_test.js.
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const modulePath = path.resolve(__dirname, "../../src/flexure_designer_gen3/static/indexer-measure.js");
const {parse, compare} = vm.runInThisContext(readFileSync(modulePath, "utf8") + "\nindexerMeasure;", {
  filename: modulePath,
});
const csv = body => "travel_mm,force_n\n" + body;
const beam = {resolved: true, curve: [[-2, -4, 17], [0, 0, 22], [2, 4, 33]]};
const refined = [[0, 0], [1, 2], [2, 4], [0, 0], [-1, -3], [-2, -6]];
const plate = {resolved: true, levels: [{curve: [[0, 0], [2, 9], [0, 0], [-2, -9]]}, {curve: refined}]};

test("parses signed decimal and exponent values with CRLF and a BOM", () => {
  const text = "\uFEFFtravel_mm,force_n\r\n-1,-3.0\r\n 0 , +.25 \r\n2,1.3e1\r\n";
  assert.deepEqual(parse(text), [[-1, -3], [0, .25], [2, 13]]);
});

test("requires the exact header and nonblank finite numeric pairs", () => {
  assert.throws(() => parse("force_n,travel_mm\n-1,-2\n1,2"), /header/);
  assert.throws(() => parse("travel_mm,force_n \n-1,-2\n1,2"), /header/);
  for (const bad of [",1", "1,", "1,  ", "1,Infinity", "1,1e999", "1,NaN", "1,0x1", "1,2,3", ""]) {
    assert.throws(() => parse(csv(`-1,-2\n${bad}\n2,3`)), /Line 3 needs a finite travel and force/);
  }
  assert.throws(() => parse("x".repeat(2_000_001)), /2 MB/);
  assert.throws(() => parse("é".repeat(1_000_001)), /2 MB/);
});

test("requires one increasing sweep that crosses zero", () => {
  assert.throws(() => parse(csv("-2,-1\n-2,3\n2,1")), /repeat or reversal/);
  assert.throws(() => parse(csv("-2,-1\n1,3\n0,4\n2,1")), /repeat or reversal/);
  assert.throws(() => parse(csv("-2,-1\n-1,3")), /across zero/);
  assert.throws(() => parse(csv("1,1\n2,3")), /across zero/);
  assert.throws(() => parse(csv("-2,-1")), /across zero/);
});

test("prefers the refined plate and interpolates its signed branches independently", () => {
  const points = parse(csv("-1.5,-4.5\n-.25,-.75\n.5,1.5\n1.5,3\n2.5,8"));
  const result = compare(points, {...beam, plate});
  assert.deepEqual(result, {
    source: "plate",
    total: 5,
    matched: 4,
    excluded: 1,
    modelRangeMm: [-2, 2],
    measuredRangeMm: [-1.5, 2.5],
    matchedRangeMm: [-1.5, 1.5],
    maxErrorN: .5,
    rmsErrorN: .25,
    worstTravelMm: .5,
  });
  const withDistinctZero = {...plate, levels: [plate.levels[0], {
    curve: [[0, 0], [1, 2], [0, 0.000002], [-1, -1.999998]],
  }]};
  const centre = compare([[-.5, -.999998], [0, 0], [.5, 1]], {plate: withDistinctZero});
  assert.ok(centre.maxErrorN < 1e-14);
});

test("falls back to the beam trace for missing, incomplete or unresolved plate paths", () => {
  const points = parse(csv("-2,-4\n-1,-2\n.5,1\n2,4"));
  const coarseOnly = {...plate, levels: plate.levels.slice(0, 1)};
  const noReturnBranch = {...plate, levels: [plate.levels[0], {curve: refined.slice(0, 3)}]};
  const reversedBranch = {...plate, levels: [plate.levels[0], {curve: [...refined, [-1.5, -2]]}]};
  for (const unusable of [coarseOnly, noReturnBranch, reversedBranch, {...plate, resolved: false}]) {
    const result = compare(points, {...beam, plate: unusable});
    assert.equal(result.source, "beam");
    assert.equal(result.matched, 4);
    assert.equal(result.maxErrorN, 0);
    assert.equal(result.rmsErrorN, 0);
  }
});

test("reports no errors when there is no overlap or complete model", () => {
  const points = parse(csv("-3,-5\n3,5"));
  for (const model of [beam, undefined, {resolved: false, curve: beam.curve},
    {curve: [[0, 0], [0, 1], [1, 1]]}]) {
    const result = compare(points, model);
    assert.equal(result.matched, 0);
    assert.equal(result.excluded, 2);
    assert.equal(result.maxErrorN, null);
    assert.equal(result.rmsErrorN, null);
    assert.equal(result.worstTravelMm, null);
    assert.equal(result.source, model === beam ? "beam" : null);
  }
});

test("computes RMS without squaring very large finite force errors", () => {
  const points = parse(csv("-2,1e300\n2,-1e300"));
  const result = compare(points, beam);
  assert.equal(result.maxErrorN, 1e300);
  assert.equal(result.rmsErrorN, 1e300);
});
