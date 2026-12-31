// Flexure Designer browser runtime: Pyodide + the unchanged FastAPI app.
// Copyright (C) the Flexure Designer contributors. GPL-3.0-only; see /LICENSE.txt.
//
// Shared by the Web Worker (fd-worker.mjs) and the Node smoke test. It boots
// Pyodide, installs the package wheel and its dependencies, and dispatches one
// HTTP-shaped request at a time to the ASGI app.

// Packages that the Pyodide distribution provides. They are loaded at start.
const PYODIDE_PACKAGES = [
  "micropip", "numpy", "scipy", "shapely", "pydantic", "pyyaml", "fastapi",
];
// Pure-Python wheels shipped in wheels/ (pinned to uv.lock by build.sh).
const START_WHEELS = ["python_multipart", "typing_inspection"];

export async function boot(loadPyodide, { indexURL, baseURL, manifest, status = () => {} }) {
  status("Starting Python (WebAssembly)…");
  const pyodide = await loadPyodide({ indexURL });
  status("Loading numpy, scipy, shapely, pydantic…");
  await pyodide.loadPackage(PYODIDE_PACKAGES, { messageCallback: () => {} });
  const wheelURL = (name) => new URL(`wheels/${manifest.wheels[name]}`, baseURL).href;
  const micropip = pyodide.pyimport("micropip");
  status("Installing Flexure Designer…");
  // deps=False: the wheel's own requirements name desktop-only packages (gmsh, uvicorn).
  await micropip.install.callKwargs(
    [...START_WHEELS.map(wheelURL), wheelURL("flexure_designer")],
    { deps: false },
  );
  const zip = await (await fetch(new URL(`py/${manifest.runtime}`, baseURL))).arrayBuffer();
  pyodide.unpackArchive(zip, "zip", { extractDir: "/home/pyodide" });
  // A package missing at import time: a shipped wheel, else a Pyodide package.
  async function install(name) {
    if (manifest.wheels[name]) {
      // Their requirements (pyparsing, fonttools, ...) resolve from the Pyodide lock.
      await micropip.install(wheelURL(name));
    } else {
      await pyodide.loadPackage(name, { messageCallback: () => {} });
    }
  }

  status("Loading the design server…");
  const bridge = pyodide.pyimport("flexure_web.bridge");
  bridge.app();
  status("");

  async function request({ method, url, headers, body }, emit) {
    const send = (kind, value) => {
      if (value && typeof value === "object" && typeof value.toJs === "function") {
        const js = value.toJs({ dict_converter: Object.fromEntries, create_pyproxies: false });
        value.destroy();
        value = js;
      }
      emit(kind, value);
    };
    const bytes = new Uint8Array(body ?? new ArrayBuffer(0));
    await bridge.handle(method, url, JSON.stringify(headers ?? []), bytes, send, install);
  }

  return { pyodide, request, install };
}
