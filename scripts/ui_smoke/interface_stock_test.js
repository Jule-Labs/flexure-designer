// Run with node --test scripts/ui_smoke/interface_stock_test.js.
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const file = path.resolve(__dirname, "../../src/flexure_designer_gen3/static/interface-editor.js");
const editor = vm.runInNewContext(readFileSync(file, "utf8") + "\ninterfaceEditor;", {structuredClone});

test("folded reducer keeps locked and automatic couplers through interface placement", () => {
  const points = {a: {x: 109, y: 13}, b: {x: 69, y: 38}, input: {x: 39, y: 19}, output: {x: 13, y: 34}};
  for (const coupler_mm of [0.5, null]) {
    const settings = {material_id: "petg", process: "fdm", stock_depth_mm: 3, max_stress: 23, coupler_mm};
    editor.restore({ratio: 15, points, ...settings});
    const saved = editor.save();
    for (const [key, value] of Object.entries(settings)) assert.equal(saved[key], value, key);
  }
});
