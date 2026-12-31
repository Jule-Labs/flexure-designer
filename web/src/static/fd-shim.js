// Flexure Designer browser build: route the pages' API calls to a Python worker.
// Copyright (C) the Flexure Designer contributors. GPL-3.0-only; see /LICENSE.txt.
//
// The pages call fetch("/api/..."). This script replaces window.fetch for those
// same-origin paths only: the request goes to the FastAPI app running in a Web
// Worker (Pyodide) and comes back as a normal Response, streamed when the route
// streams. Every other URL uses the browser's fetch.
(() => {
  "use strict";
  // Static hosts serve /studio/index.html at "/studio/"; the workspace code
  // routes on the server's paths ("/studio"), so drop the slash before it runs.
  const page = location.pathname.match(/^\/(studio|stage|builder)\/(index\.html)?$/);
  if (page) {
    history.replaceState(history.state, "", "/" + page[1] + location.search + location.hash);
  } else if (location.pathname === "/index.html") {
    history.replaceState(history.state, "", "/" + location.search + location.hash);
  }

  const nativeFetch = window.fetch.bind(window);
  const ROUTES = /^\/(api\/|healthz$)/;
  // An aborted request that is still running after this long restarts the worker,
  // because a running Python call cannot be interrupted.
  const RESTART_AFTER_MS = 5000;
  // A page also aborts a request once it has read the last line. The worker's "end"
  // is then on its way, and a restart would lose the session's results.
  const END_GRACE_MS = 500;

  let worker = null;
  let ready = null;
  let nextId = 1;
  const pending = new Map();
  const queue = [];
  let running = null;

  function status(text) {
    let bar = document.getElementById("fd-web-status");
    if (!bar && document.body) {
      bar = document.createElement("div");
      bar.id = "fd-web-status";
      bar.setAttribute("role", "status");
      document.body.append(bar);
    }
    if (bar) {
      bar.textContent = text || "";
      bar.hidden = !text;
    }
  }

  function start() {
    worker = new Worker("/static/fd-worker.mjs", { type: "module" });
    ready = new Promise((resolve, reject) => {
      worker.onmessage = ({ data }) => {
        if (data.type === "boot") {
          status(data.status);
          if (data.done) resolve();
          if (data.error) {
            status("Python failed to start: " + data.error);
            reject(new Error(data.error));
          }
          return;
        }
        onReply(data);
      };
      worker.onerror = (event) => {
        status("The Python worker stopped: " + (event.message || "unknown error"));
        reject(new Error(event.message));
      };
    });
    ready.then(pump, () => {});
  }

  function restart() {
    worker.terminate();
    if (running) {
      fail(running, new DOMException("The request was cancelled.", "AbortError"));
      running = null;
    }
    start();
  }

  function fail(job, error) {
    pending.delete(job.id);
    if (job.controller) {
      try { job.controller.error(error); } catch (_) { /* already closed */ }
    } else {
      job.reject(error);
    }
  }

  function pump() {
    if (running || !queue.length) return;
    running = queue.shift();
    running.started = performance.now();
    const { id, method, url, headers, body } = running;
    worker.postMessage({ type: "request", id, method, url, headers, body }, body ? [body] : []);
  }

  // The worker is done with request `id`: start the next one. A late message of an
  // older request must not release the one that runs now.
  function release(id) {
    if (running?.id !== id) return;
    running = null;
    status("");
    pump();
  }

  function onReply({ id, kind, value }) {
    const job = pending.get(id);
    if (kind === "log") { console.warn("[python]", value); return; }
    if (kind === "status") { status(value); return; }
    if (!job) { // cancelled by the page, but the worker was still busy with it
      if (kind === "end" || kind === "error") release(id);
      return;
    }
    if (kind === "start") {
      const stream = new ReadableStream({ start: (c) => { job.controller = c; } });
      job.resolve(new Response(stream, { status: value.status, headers: value.headers }));
    } else if (kind === "chunk") {
      job.controller.enqueue(value);
    } else if (kind === "end" || kind === "error") {
      pending.delete(id);
      if (kind === "error") {
        console.error("[python]", value);
        const error = new TypeError("The Python worker failed: " + value);
        if (job.controller) job.controller.error(error); else job.reject(error);
      } else if (job.controller) {
        job.controller.close();
      } else {
        job.resolve(new Response(null, { status: 204 }));
      }
      release(id);
    }
  }

  async function toJob(input, init) {
    const request = new Request(input, init);
    const url = new URL(request.url);
    const body = ["GET", "HEAD"].includes(request.method) ? null : await request.arrayBuffer();
    return {
      id: nextId++,
      method: request.method,
      url: url.pathname + url.search,
      headers: [...request.headers.entries()],
      body: body && body.byteLength ? body : null,
      signal: init?.signal ?? (input instanceof Request ? input.signal : null),
    };
  }

  function workerFetch(input, init) {
    return toJob(input, init).then((job) => new Promise((resolve, reject) => {
      job.resolve = resolve;
      job.reject = reject;
      if (job.signal?.aborted) {
        reject(new DOMException("The request was cancelled.", "AbortError"));
        return;
      }
      job.signal?.addEventListener("abort", () => {
        const error = new DOMException("The request was cancelled.", "AbortError");
        const queued = queue.indexOf(job);
        if (queued >= 0) {
          queue.splice(queued, 1);
          fail(job, error);
        } else if (pending.has(job.id)) {
          fail(job, error);
          if (running === job) {
            const left = Math.max(0, RESTART_AFTER_MS - (performance.now() - job.started));
            setTimeout(() => { if (running === job) restart(); }, left + END_GRACE_MS);
          }
        }
      }, { once: true });
      pending.set(job.id, job);
      queue.push(job);
      if (!worker) start();
      ready.then(pump, (e) => fail(job, new TypeError(e.message)));
    }));
  }

  // Workspaces open pages in same-origin frames. The desktop pages share one
  // server, so every frame uses the top window's worker: one Python, one state.
  const host = (() => {
    try {
      return window.top !== window && window.top.__flexureWorkerFetch ? window.top : null;
    } catch (_) {
      return null; // a cross-origin parent: run our own worker
    }
  })();

  window.fetch = function fetch(input, init) {
    const url = new URL(input instanceof Request ? input.url : String(input), location.href);
    if (url.origin === location.origin && ROUTES.test(url.pathname)) {
      if (host) {
        return host.__flexureWorkerFetch(input instanceof Request ? input : url.href, init);
      }
      return workerFetch(input, init);
    }
    return nativeFetch(input, init);
  };

  // Mark the browser build, and disable the controls of desktop-only routes
  // (DESKTOP_ONLY in web/py/flexure_web/bridge.py, written into the page by
  // build_dist.py). The page's own code sets .disabled = false after a run; the
  // instance property below ignores that, so the controls stay disabled.
  window.FD_WEB = true;
  document.documentElement.dataset.fdWeb = "";
  function disableDesktopOnly() {
    for (const entry of window.FD_DESKTOP_ONLY || []) {
      for (const el of document.querySelectorAll(entry.controls)) {
        if (el.dataset.fdDesktopOnly != null) continue;
        el.dataset.fdDesktopOnly = entry.path;
        el.disabled = true;
        Object.defineProperty(el, "disabled", { get: () => true, set: () => {}, configurable: true });
        el.textContent = entry.label;
        el.title = entry.reason;
        el.setAttribute("aria-label", entry.label + ". " + entry.reason);
      }
    }
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", disableDesktopOnly);
  } else {
    disableDesktopOnly();
  }

  if (host) {
    document.documentElement.classList.add("fd-web-framed"); // the top page shows the footer
  } else {
    window.__flexureWorkerFetch = workerFetch;
    // Start Python as soon as the page loads, so the first action does not wait.
    window.addEventListener("DOMContentLoaded", () => { if (!worker) start(); });
  }
})();
