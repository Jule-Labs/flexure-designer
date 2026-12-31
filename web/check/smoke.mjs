// Headless check of web/dist without a browser: Node runs the same runtime as the
// Web Worker, loads the indexer example and runs one plate verification.
//
//   npm ci --prefix web/check && node web/check/smoke.mjs web/dist
//
// web/dist is served on a local port, as a static host would serve it.
// Copyright (C) the Flexure Designer contributors. GPL-3.0-only.
import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const dist = path.resolve(process.argv[2] ?? path.join(here, "..", "dist"));
const example = path.resolve(here, "..", "..", "examples", "indexer-2-3mm-6061.flexure.json");
const verify = !process.argv.includes("--beam-only");
const TYPES = { ".json": "application/json", ".mjs": "text/javascript", ".js": "text/javascript",
  ".zip": "application/zip", ".whl": "application/zip", ".html": "text/html" };

function serve() {
  const server = createServer(async (req, res) => {
    const file = path.join(dist, decodeURIComponent(new URL(req.url, "http://x").pathname));
    if (!file.startsWith(dist) || !(await stat(file).catch(() => null))?.isFile()) {
      res.writeHead(404).end();
      return;
    }
    res.writeHead(200, { "content-type": TYPES[path.extname(file)] ?? "application/octet-stream" });
    res.end(await readFile(file));
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve(server)));
}

async function call(runtime, method, url, payload) {
  let status = 0;
  const chunks = [];
  const t0 = performance.now();
  const body = payload === undefined ? null : new TextEncoder().encode(JSON.stringify(payload));
  await runtime.request({ method, url, body: body?.buffer,
    headers: [["content-type", "application/json"]] }, (kind, value) => {
    if (kind === "start") status = value.status;
    else if (kind === "chunk") {
      chunks.push(Buffer.from(value));
      const line = Buffer.from(value).toString().trim();
      if (line.startsWith('{"status"')) console.log("   ", JSON.parse(line).status);
    } else if (kind === "log") console.error(value);
  });
  const text = Buffer.concat(chunks).toString();
  console.log(`${method} ${url} -> ${status} in ${((performance.now() - t0) / 1000).toFixed(1)} s`);
  return { status, text };
}

async function plateCheck(runtime, payload) {
  const plate = await call(runtime, "POST", "/api/builder/indexer/plate", payload);
  if (plate.status !== 200) fail("plate check " + plate.text.slice(0, 300));
  const last = JSON.parse(plate.text.trim().split("\n").at(-1));
  if (last.error) fail("plate check: " + last.error);
  const p = last.plate;
  if (p.source !== "fresh") fail("the plate check did not run in the worker");
  console.log("plate:", { resolved: p.resolved, passed: p.passed, reason: p.reason });
  for (const [i, level] of (p.levels ?? []).entries()) {
    const fmt = (d) => d && Object.fromEntries(["pitch_mm", "effort_n", "hold_n"]
      .map((k) => [k, +d[k].toFixed(4)]));
    console.log(`  mesh ${i + 1}: ${level.nodes} nodes, peak ${level.peak_stress_mpa.toFixed(0)} MPa;`,
      "down", fmt(level.down), "up", fmt(level.up));
  }
  return p;
}

function fail(message) {
  console.error("FAIL:", message);
  process.exit(1);
}

const server = await serve();
const base = `http://127.0.0.1:${server.address().port}/`;
try {
  const manifest = JSON.parse(await readFile(path.join(dist, "static", "fd-manifest.json"), "utf8"));
  const require = createRequire(path.join(here, "package.json"));
  const pyodideDir = process.env.PYODIDE_NODE_DIR
    ?? path.dirname(require.resolve("pyodide/package.json"));
  const pkg = JSON.parse(await readFile(path.join(pyodideDir, "package.json"), "utf8"));
  if (pkg.version !== manifest.pyodide) fail(`pyodide ${pkg.version} != ${manifest.pyodide}`);
  const { loadPyodide } = await import(pathToFileURL(path.join(pyodideDir, "pyodide.mjs")).href);
  const { boot } = await import(pathToFileURL(path.join(dist, "static", "fd-runtime.mjs")).href);
  const t0 = performance.now();
  const runtime = await boot(
    (opts) => loadPyodide({ ...opts, indexURL: pyodideDir + path.sep,
      packageBaseUrl: manifest.indexURL,
      // Without this, Node caches the CDN packages under the current directory.
      packageCacheDir: path.join(here, ".pyodide-cache") }),
    { indexURL: manifest.indexURL, baseURL: base, manifest,
      status: (s) => s && console.log("boot:", s) });
  console.log(`booted in ${((performance.now() - t0) / 1000).toFixed(1)} s`);

  const library = await call(runtime, "GET", "/api/library");
  if (library.status !== 200) fail("GET /api/library " + library.text.slice(0, 300));

  const project = JSON.parse(await readFile(example, "utf8"));
  const study = project.designs[project.active].data.forceStudy.indexer;
  const payload = { brief: study.brief, geometry: study.geometry, family: study.family };
  const beam = await call(runtime, "POST", "/api/builder/indexer", payload);
  if (beam.status !== 200) fail("beam check " + beam.text.slice(0, 300));
  const report = JSON.parse(beam.text);
  console.log("beam:", { resolved: report.resolved, passed: report.passed,
    plate: report.plate && { source: report.plate.source, passed: report.plate.passed } });
  if (!report.resolved || !report.passed) fail("the example's beam check does not pass");

  if (verify) {
    // The example fits the outline limits since #86. On a slow machine a mesh can still
    // stop at the time limit, which is an incomplete check and not a failure here.
    const example = await plateCheck(runtime, payload);
    if (!example.finished && !/time limit/.test(example.reason)) {
      fail("example plate: " + example.reason);
    }
    // The built-in "wave" indexer: two meshes, 46 solves each.
    const wave = await plateCheck(runtime, { family: "wave" });
    if (!wave.resolved) fail("the browser plate check did not resolve: " + wave.reason);
  }
  console.log("OK");
} catch (error) {
  // Print the message only: Node's default dump repeats a minified source line.
  fail(String(error?.message ?? error).slice(-6000));
} finally {
  server.close();
}
process.exit(0);
