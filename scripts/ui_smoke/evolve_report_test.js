const test = require("node:test");
const assert = require("node:assert/strict");
const report = require("../../src/flexure_designer_gen3/static/evolve_report.js");

function run() {
  const parent = {
    id: 0, generation: 0, family: "direct", widths: {bA: 1, bB: 1},
    status: "promising", metrics: {force: 1.2, failed: []},
    data: {source: {}}, preview: {rest: []},
  };
  const child = {
    id: 1, generation: 1, parent: 0, family: "direct", widths: {bA: 1, bB: 1.1},
    status: "inconclusive", reason: "Solver failed at /local/example.py",
  };
  return {
    params: {seed: 7, generations: 3},
    steps: [{generation: 0, survivors: [0]}, {generation: 1, survivors: [0]}],
    rows: new Map([[0, parent], [1, child]]),
  };
}

test("a stopped run preserves survivor order and every attempt exactly once", () => {
  const search = run();
  const out = report(search);
  assert.equal(out.format, "flexure-designer-evolve-report");
  assert.equal(out.version, 1);
  assert.deepEqual(out.params, search.params);
  assert.deepEqual(out.generations, search.steps);
  assert.deepEqual(out.trials.map(t => t.id), [0, 1]);
  assert.equal(out.trials[1].parent, 0);
  assert.equal(out.trials[1].verification, null);
  assert.deepEqual(out.trials[1].screen, {
    status: "inconclusive", metrics: null, reason: "Screening inconclusive",
  });
});

test("a failed retry keeps the last simulation alongside the screen without raw errors", () => {
  const search = run();
  const row = search.rows.get(0);
  row.verification = {status: "failed", checks: [{key: "stress", ok: false}]};
  row.verifyError = "private request details";
  const out = report(search);
  assert.equal(out.trials[0].request_failed, true);
  assert.deepEqual(out.trials[0].verification, row.verification);
  assert.deepEqual(out.trials[0].screen.metrics, row.metrics);
  assert.doesNotMatch(JSON.stringify(out), /private request details|preview|"data"/);
});

test("verification report omits local diagnostic paths and preserves public check values", () => {
  const search = run();
  const row = search.rows.get(0);
  const check = {key: "stress", ok: true, value: 12.5, unit: "MPa"};
  row.verification = {
    status: "inconclusive",
    checks: [check],
    notes: ["Child exited at /local/solver.py"],
    scorecard: {diagnostics: [{hint: "File /local/model.py"}]},
  };
  const out = report(search);
  assert.equal(out.trials[0].request_failed, false);
  assert.deepEqual(out.trials[0].verification, {status: "inconclusive", checks: [check]});
  assert.doesNotMatch(JSON.stringify(out), /\/local\//);
  assert.equal(out.units.drift, "%");
  assert.equal(out.units.tilt, "µrad");
});
