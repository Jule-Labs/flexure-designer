// Run with node --test scripts/ui_smoke/indexer_check_message_test.js.
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const modulePath = path.resolve(__dirname, "../../src/flexure_designer_gen3/static/force-indexer.js");
const source = readFileSync(modulePath, "utf8") + "\nforceIndexer;";
const stopped = "Plate check stopped. No new result was applied.";

// Just enough of an element for the panel to mount, select a layout and show a plate result.
function element() {
  const found = new Map();
  const child = () => element();
  return {
    textContent: "", value: "", hidden: false, disabled: false, dataset: {},
    elements: {namedItem: () => ({oninput() {}})},
    querySelector(selector) {
      if (!found.has(selector)) found.set(selector, element());
      return found.get(selector);
    },
    querySelectorAll: () => [element(), element()],
    createTHead: child, createTBody: child, insertRow: child, insertCell: child,
    append() {}, replaceChildren() {}, setAttribute() {},
  };
}

// An unresolved row is selected without drawing it, but still carries what a plate result redraws.
const gap = {min_gap_mm: 1, pair: "leaves", at_mm: 0, samples: 3};
const row = {
  family: "wide", resolved: false, passed: false, issues: [],
  geometry: {rise_mm: 1, camber: 0, blade_t_mm: .5},
  metrics: {pitch_mm: 2, effort_n: 8, hold_n: 1, stress_mpa: 100, rotation_nmm_rad: 1, gap,
    barrier_mj: 1, return_barrier_mj: 1},
  coarse: {gap, stress_mpa: 100},
  curve: [[-2, 0, 0], [0, 0, 0], [2, 0, 0]],
  frames: [{point: [0, 0, 0, 0]}],
};
const tick = () => new Promise(setImmediate);

// Mounts the panel, loads one layout and starts a plate check whose events the test sends.
async function startCheck() {
  let events;
  const context = vm.createContext({
    document: {createElement: element, createElementNS: element},
    Node: class {}, structuredClone, AbortController, TextDecoderStream, cancelAnimationFrame() {},
    async fetch(url, {signal}) {
      if (!url.endsWith("/plate")) return Response.json(row);
      return new Response(new ReadableStream({start(controller) {
        events = controller;
        signal.addEventListener("abort", () => controller.error(signal.reason));
      }}));
    },
  });
  const indexer = vm.runInContext(source, context, {filename: modulePath});
  const panel = element();
  indexer.mount(panel);
  const query = name => panel.querySelector("#fi-" + name);
  query("wide").onclick();
  await tick();
  const finished = query("verify").onclick();
  await tick();
  const send = event => events.enqueue(new TextEncoder().encode(JSON.stringify(event) + "\n"));
  return {indexer, query, finished, send, close: () => events.close()};
}

test("a finished check keeps its completion message", async () => {
  const {indexer, query, finished, send} = await startCheck();
  send({plate: {passed: false, resolved: false, reason: "No verdict."}});
  assert.equal(await finished, true);
  assert.equal(query("job").textContent, "New plate comparison complete.");
  assert.equal(query("verify").disabled, false);
  assert.equal(query("cancel").hidden, true);
  indexer.stop();
  assert.equal(query("job").textContent, "New plate comparison complete.");
});

for (const button of ["cancel", "stop"]) {
  test(`the ${button} button reports a stopped check`, async () => {
    const {query, finished, send} = await startCheck();
    send({status: "Solving"});
    await tick();
    assert.equal(query("job").textContent, "Solving");
    query(button).onclick();
    assert.equal(await finished, undefined);
    assert.equal(query("job").textContent, stopped);
    assert.equal(query("status").textContent, "Stopped. Completed results remain available.");
  });
}

for (const [name, fail] of [
  ["solver error", check => check.send({error: "The solver failed."})],
  ["stream with no result", check => check.close()],
]) {
  test(`a ${name} still reports a stopped check`, async () => {
    const check = await startCheck();
    fail(check);
    assert.equal(await check.finished, undefined);
    assert.equal(check.query("job").textContent, stopped);
    assert.equal(check.query("status").textContent, "No new plate comparison was received.");
  });
}
