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
    setTimeout: (run) => timers.push(run),
    console,
  });
  return { window, workers, timers, clock };
}

const settle = () => new Promise((resolve) => setImmediate(resolve));

/** A streamed request that has sent its last line after 60 s, and that the page then aborts. */
async function abortAfterLastLine() {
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
  page.clock.now = 60000;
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
