// Run with node --test scripts/ui_smoke/gain_direction_test.js.
// The GAIN row of the Freeform result card for each coupled_sign_ok state (issue #20).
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
  extract("_vcMetric") + extract("_gainDirectionJudge") +
    "\nthis.row = (amp, ok) => _vcMetric('GAIN', '', _gainDirectionJudge(amp, ok), '');",
  context, {filename: htmlPath},
);
const text = rowHtml => rowHtml.replace(/<[^>]+>/g, "").replace(/^GAIN/, "");

test("a direction confirmed against a declared transform gets the green check", () => {
  const row = context.row(-2.72, true);
  assert.match(row, /class="vj-ok">✓ inverting</);
  assert.equal(text(row), "✓ inverting");
  assert.equal(text(context.row(1.5, true)), "✓ same dir");
});

test("a contradicted direction gets the red cross", () => {
  const row = context.row(-1.31, false);
  assert.match(row, /class="vj-err">✕ inverting</);
  assert.doesNotMatch(row, /✓/);
});

test("an unchecked direction is neutral, never a check mark", () => {
  for (const unchecked of [null, undefined]) {
    const row = context.row(-2.72, unchecked);
    assert.match(row, /class="vj-neutral">inverting · direction unchecked</);
    assert.doesNotMatch(row, /✓|✕|vj-ok|vj-err/);
  }
});
