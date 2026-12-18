// Flexure Designer browser build: the Web Worker that runs Python.
// Copyright (C) the Flexure Designer contributors. GPL-3.0-only; see /LICENSE.txt.
import { boot } from "./fd-runtime.mjs";

const send = (message, transfer) => self.postMessage(message, transfer ?? []);
const queue = [];
let runtime = null;

async function main() {
  try {
    const base = new URL("/", self.location.href);
    const manifest = await (await fetch(new URL("static/fd-manifest.json", base))).json();
    const { loadPyodide } = await import(manifest.indexURL + "pyodide.mjs");
    runtime = await boot(loadPyodide, {
      indexURL: manifest.indexURL,
      baseURL: base.href,
      manifest,
      status: (text) => send({ type: "boot", status: text }),
    });
    send({ type: "boot", status: "", done: true });
  } catch (error) {
    send({ type: "boot", error: String(error?.message ?? error) });
    return;
  }
  for (const job of queue.splice(0)) await run(job);
}

async function run({ id, method, url, headers, body }) {
  try {
    await runtime.request({ method, url, headers, body }, (kind, value) => {
      if (kind === "chunk") {
        // Copy: the transferred buffer must belong to this chunk alone.
        const bytes = value instanceof Uint8Array
          ? new Uint8Array(value) : new TextEncoder().encode(String(value));
        send({ id, kind, value: bytes }, [bytes.buffer]);
      } else {
        send({ id, kind, value });
      }
    });
  } catch (error) {
    send({ id, kind: "error", value: String(error?.message ?? error) });
  }
}

let chain = Promise.resolve();
self.onmessage = ({ data }) => {
  if (data.type !== "request") return;
  if (!runtime) { queue.push(data); return; }
  chain = chain.then(() => run(data));
};

main();
