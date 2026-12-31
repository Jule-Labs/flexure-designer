// Run with node --test scripts/ui_smoke/indexer_downloads_test.js.
// Which indexer downloads the page offers after each plate result, on the desktop and in
// the browser build (#59, #62), where the server marks plate results `provisional`.
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const file = path.resolve(__dirname, "../../src/flexure_designer_gen3/static/force-indexer.js");
const source = readFileSync(file, "utf8") + "\nthis.api = forceIndexer;";

// A small stand-in for the DOM: every lookup returns the same element for the same key.
function element() {
  const found = {};
  const get = key => found[key] ??= element();
  return {
    hidden: false, disabled: false, textContent: "", value: "", dataset: {}, style: {},
    append() {}, replaceChildren() {}, setAttribute() {}, setCustomValidity() {},
    scrollIntoView() {}, oninput() {}, closest: () => null, reportValidity: () => true,
    createTHead: element, createTBody: element, insertRow: element, insertCell: element,
    elements: {namedItem: get},
    querySelector: get,
    querySelectorAll: key => [get(key + "0"), get(key + "1")],
  };
}

const point = [0, 0, 0, 0];
const geometry = {closed: true, span_mm: 50, rise_mm: 1, blade_t_mm: .3, spacing_mm: 5, shuttle_mm: 5,
  gap_mm: 3, rail_mm: 5, frame_mm: 5, shoulder: .9, camber: .02};
const metrics = {pitch_mm: 2, effort_n: 8, hold_n: 2, stress_mpa: 300, barrier_mj: 1, return_barrier_mj: 1,
  rotation_nmm_rad: 1000, gap: {min_gap_mm: 1, pair: "a and b", at_mm: 1, samples: 9}};
const report = plate => ({
  family: "wave", resolved: true, passed: true, issues: [], geometry, metrics, coarse: metrics,
  layout: {width_mm: 100, height_mm: 60, drive_xy: [0, 0]}, alternate_centre_gap: {min_gap_mm: 1},
  curve: [[-2, 0, 1], [0, 0, 0], [2, 0, 1]], parts: [],
  frames: [-2, 0, 2].map(y => ({point: [y, ...point.slice(1)], leaves: [[[0, 0]], [[0, 0]]]})), plate,
});

// Open the page on `first`, optionally run a plate check that returns `next`, and read
// the two buttons. `during` sees them while the check is running. The buttons are set in
// two places, the busy-state reset and the result rendering, and both are read.
async function downloads(first, next, during) {
  const panel = element(), created = [];
  const id = name => panel.querySelector("#fi-" + name);
  let current = first;
  const create = () => {
    const el = element();
    created.push(el);
    return el;
  };
  const sandbox = {
    console, AbortController, TextDecoderStream, structuredClone, Node: class {},
    cancelAnimationFrame() {}, requestAnimationFrame: () => 1,
    document: {createElement: create, createElementNS: element},
    fetch: async url => {
      if (!url.endsWith("/plate")) return {ok: true, json: async () => report(current)};
      during?.(id);
      current = next;
      return new Response(JSON.stringify({plate: next}) + "\n");
    },
  };
  vm.runInNewContext(source, sandbox, {filename: file});
  sandbox.api.mount(panel);
  sandbox.api.show();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(id("result").hidden, false, id("status").textContent);
  if (next) assert.equal(await id("verify").onclick(), true, id("job").textContent);
  const read = () => ({
    pack: !id("pack").disabled,
    outline: !id("unverified").hidden && !id("unverified").disabled,
    note: id("pack-note").textContent,
  });
  const settled = read();  // the job has ended, so this is the busy-state reset
  // Compare the layouts, then select one. Nothing is busy, so this is the rendering.
  id("brief").onsubmit({preventDefault() {}});
  for (let i = 0; i < 100 && !id("stop").hidden; i++) await new Promise(resolve => setImmediate(resolve));
  assert.equal(id("stop").hidden, true);
  id("pack").disabled = id("unverified").disabled = undefined;
  created.findLast(el => el.textContent === "S-curve").onclick();
  assert.deepEqual(read(), settled);
  return settled;
}

const plate = changes => ({passed: false, resolved: true, finished: true, reason: "", levels: [], ...changes});
const passed = {passed: true};
const stopped = {resolved: false, finished: false};
const browser = {provisional: true, label: "Fresh browser solve (browser mesher), provisional"};

test("desktop: a pass gives the workshop ZIP, an incomplete check the outline, a miss nothing", async () => {
  for (const [result, pack, outline] of [[passed, true, false], [stopped, false, true], [{}, false, false]]) {
    const shown = await downloads(null, plate(result));
    assert.deepEqual([shown.pack, shown.outline], [pack, outline]);
  }
});

test("browser: a provisional pass gives neither file and points to the desktop app", async () => {
  // Replacing a recorded desktop pass must lock the ZIP again.
  const during = id => assert.ok(id("pack").disabled && id("unverified").disabled);
  for (const first of [null, plate(passed)]) {
    const shown = await downloads(first, plate({...passed, ...browser}), during);
    assert.deepEqual([shown.pack, shown.outline], [false, false]);
    assert.match(shown.note, /need a plate check from the desktop app.*Open this project in the desktop app/);
    assert.doesNotMatch(shown.note, /unverified/);
  }
});

test("browser: an incomplete check gives only the unverified outline", async () => {
  const shown = await downloads(null, plate({...stopped, ...browser}));
  assert.deepEqual([shown.pack, shown.outline], [false, true]);
  assert.match(shown.note, /need a plate check from the desktop app.*only an unverified nominal outline/);
  // No check yet: the server has sent no plate result.
  const unchecked = await downloads(null);
  assert.deepEqual([unchecked.pack, unchecked.outline], [false, true]);
});

test("browser: a completed miss gives neither file", async () => {
  const shown = await downloads(null, plate(browser));
  assert.deepEqual([shown.pack, shown.outline], [false, false]);
  assert.match(shown.note, /need a plate check from the desktop app/);
  assert.doesNotMatch(shown.note, /unverified|Open this project/);
});

test("browser: a recorded desktop pass keeps the workshop ZIP", async () => {
  const shown = await downloads(plate({...passed, provisional: false}));
  assert.deepEqual([shown.pack, shown.outline], [true, false]);
});
