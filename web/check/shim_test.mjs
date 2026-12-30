// When fd-shim.js restarts the Python worker after an aborted request.
//
//   node --test web/check/shim_test.mjs
//
// Copyright (C) the Flexure Designer contributors. GPL-3.0-only.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../src/static/fd-shim.js", import.meta.url), "utf8");

/** Load the shim with a stand-in worker, a clock and timers that the test controls. */
function load() {
  const workers = [];
  const timers = [];
  const delays = [];
  const clock = { now: 0 };
  class Worker {
    constructor() { this.sent = []; this.terminated = false; workers.push(this); }
    postMessage(message) { this.sent.push(message); }
    terminate() { this.terminated = true; }
    reply(data) { this.onmessage({ data }); }
  }
  const window = { addEventListener() {}, fetch: () => assert.fail("not an API call") };
  window.top = window;
  const location = new URL("http://localhost/builder");
  // Node's Request needs an absolute URL; a browser resolves it against the page.
  class PageRequest extends Request {
    constructor(input, init) { super(new URL(input, location), init); }
  }
  vm.runInNewContext(source, {
    window, location, Worker, URL, Request: PageRequest, Response, ReadableStream, DOMException,
    history: { replaceState() {} },
    document: { readyState: "complete", body: null, getElementById: () => null,
      querySelectorAll: () => [], documentElement: { dataset: {} } },
    performance: { now: () => clock.now },
    setTimeout: (run, delay) => { timers.push(run); delays.push(delay); },
    console,
  });
  return { window, workers, timers, delays, clock };
}

const settle = () => new Promise((resolve) => setImmediate(resolve));

/** A streamed request that has sent a line, and that the page then aborts (by default after 60 s). */
async function abortAfterLastLine(abortAt = 60000) {
  const page = load();
  const controller = new AbortController();
  const answer = page.window.fetch("/api/plate", { method: "POST", signal: controller.signal });
  await settle();
  const [worker] = page.workers;
  worker.reply({ type: "boot", status: "", done: true });
  await settle();
  const { id } = worker.sent[0];
  worker.reply({ id, kind: "start", value: { status: 200, headers: [] } });
  worker.reply({ id, kind: "chunk", value: new Uint8Array([123]) });
  await (await answer).body.getReader().read();
  page.clock.now = abortAt;
  controller.abort();
  return { ...page, worker, id };
}

test("a request that the page aborts after its last line keeps the worker", async () => {
  const { workers, timers, worker, id, window } = await abortAfterLastLine();
  worker.reply({ id, kind: "end" });
  timers.forEach((run) => run());
  assert.equal(workers.length, 1);
  assert.equal(worker.terminated, false);
  window.fetch("/api/next"); // and the worker takes the next request
  await settle();
  assert.equal(worker.sent.length, 2);
});

test("a cancelled solve that does not end restarts the worker", async () => {
  const { workers, timers, worker } = await abortAfterLastLine();
  timers.forEach((run) => run());
  assert.equal(worker.terminated, true);
  assert.equal(workers.length, 2);
});

for (const abortAt of [1000, 60000]) {
  test(`a request cancelled after ${abortAt} ms that ends with an error starts the next one`, async () => {
    const { workers, timers, worker, id, window } = await abortAfterLastLine(abortAt);
    window.fetch("/api/next");
    await settle();
    assert.equal(worker.sent.length, 1); // it waits for the cancelled one
    worker.reply({ id, kind: "error", value: "solver error" });
    assert.equal(worker.sent.length, 2);
    timers.forEach((run) => run()); // the watchdog leaves the next request alone
    assert.equal(workers.length, 1);
    assert.equal(worker.terminated, false);
  });
}

test("a request cancelled early that never ends restarts the worker for the next one", async () => {
  const { workers, timers, delays, worker, window } = await abortAfterLastLine(1000);
  window.fetch("/api/next");
  await settle();
  assert.deepEqual(delays, [4500]); // 4 s to the restart threshold, then the grace period
  timers.forEach((run) => run());
  assert.equal(worker.terminated, true);
  assert.equal(workers.length, 2);
  workers[1].reply({ type: "boot", status: "", done: true });
  await settle();
  assert.deepEqual(workers[1].sent.map((job) => job.url), ["/api/next"]);
});

test("a request cancelled early that ends in time keeps the worker", async () => {
  const { workers, timers, delays, worker, id, window } = await abortAfterLastLine(1000);
  worker.reply({ id, kind: "end" });
  window.fetch("/api/next");
  await settle();
  assert.equal(worker.sent.length, 2);
  assert.equal(delays.length, 1);
  timers.forEach((run) => run()); // while the next request runs
  assert.equal(workers.length, 1);
  assert.equal(worker.terminated, false);
});

for (const kind of ["end", "error"]) {
  test(`a late "${kind}" of an old request does not release a newer one`, async () => {
    const { worker, id, window } = await abortAfterLastLine(1000);
    window.fetch("/api/next");
    window.fetch("/api/last");
    await settle();
    worker.reply({ id, kind: "end" });
    assert.equal(worker.sent.length, 2);
    worker.reply({ id, kind, value: "late" });
    assert.equal(worker.sent.length, 2); // "/api/last" still waits for "/api/next"
    worker.reply({ id: worker.sent[1].id, kind: "end" });
    assert.equal(worker.sent.length, 3);
  });

  test(`a late "${kind}" from a replaced worker does not release a newer request`, async () => {
    const { workers, timers, worker, id, window } = await abortAfterLastLine();
    window.fetch("/api/next");
    window.fetch("/api/last");
    await settle();
    timers.forEach((run) => run());
    assert.equal(workers.length, 2);
    workers[1].reply({ type: "boot", status: "", done: true });
    await settle();
    assert.equal(workers[1].sent.length, 1);
    worker.reply({ id, kind, value: "late" });
    assert.equal(workers[1].sent.length, 1);
  });
}
