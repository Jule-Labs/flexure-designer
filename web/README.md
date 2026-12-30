# Flexure Designer in the browser (preview)

This folder builds a static version of Flexure Designer that runs entirely in the
visitor's browser. The Python package runs in [Pyodide](https://pyodide.org)
(CPython compiled to WebAssembly) inside a Web Worker, and the existing studio,
builder and stage pages talk to it instead of to the local server. Nothing is
uploaded and there is no server to run. Proposal and discussion: issue #59.

The desktop install is unchanged. gmsh, the process pool and the child-process
solves stay as they are. The only changes under `src/` are in the page scripts (and a
style for them): they show a plate result marked `provisional` as provisional and keep
its verified downloads locked. The desktop server never sets that field.

## Build and run

Needs [uv](https://docs.astral.sh/uv/) and network access to PyPI.

```sh
web/build.sh                       # writes web/dist/ (static files only)
python3 -m http.server -d web/dist # then open http://localhost:8000/studio
```

Any static host serves `web/dist/` as it is. `web/dist/_headers` holds the cache rules and
the header policies (next section) for Cloudflare Pages. Pyodide itself (version pinned in
`web/build.sh`) loads from the jsDelivr CDN.

## Content-Security-Policy

* **Pages.** `build_dist.py` calls the desktop's `page_policy()` on each finished page and
  writes the result as a `<meta>` tag before the first script, so it works on any static
  host. A browser ignores `frame-ancestors` in a `<meta>` policy, so `_headers` sends that
  directive. `tests/web/test_web_policy.py` fails if the two together differ from
  `page_policy()` of the built page.
* **Worker.** A worker takes its policy from its own response. `_headers` allows
  `fd-worker.mjs` to load scripts and data from this site and from the pinned Pyodide folder
  on jsDelivr, and to compile WebAssembly. JavaScript `eval` stays blocked. Pyodide's files
  have no integrity hash.
* **Other hosts.** A host that ignores `_headers`, such as `python3 -m http.server`, sends
  neither the worker policy nor `frame-ancestors`. Set both there by hand.
* The raw page files are not copied to `/static/`, where they would have no policy.

First visit: about 35 MB (Pyodide 12 MB, numpy/scipy/shapely/pydantic and friends
23 MB, this package 2 MB). The browser caches it. Start-up then takes a few seconds.
Features that need matplotlib, Pillow, ezdxf or trimesh load them on first use.

## How it works

| Piece | File |
|---|---|
| `fetch("/api/...")` on the page goes to the worker; same request and response shapes, streamed NDJSON included | `src/static/fd-shim.js` |
| Web Worker: boots Pyodide, installs the wheels, runs one request at a time | `src/static/fd-worker.mjs`, `src/static/fd-runtime.mjs` |
| The unchanged FastAPI app (`flexure_designer_gen3.server:app`) called in-process through ASGI | `py/flexure_web/bridge.py` |
| Browser-only replacements, applied at runtime | `py/flexure_web/patches.py` |
| Pure-Python mesher used instead of gmsh | `py/flexure_web/mesher.py` |
| Page assembly: the policy, the shim and a GPL notice with a source link are added to each page | `tools/build_dist.py` |

The build adds a policy, a stylesheet, two script tags and a footer to each page. Workspace frames share
the top window's worker, so all open workspaces see one Python session, as they
share one server on the desktop.

Replacements (`patches.py`). Each keeps the replaced function's signature and result:

* **gmsh**: `analysis._mesh_polygon_with_gmsh` (uniform CST mesh) and
  `realized_mesh._graded_mesh_once` (thickness-graded T3/T6 mesh) use
  `flexure_web.mesher`. The functions are replaced in memory, not edited in place:
  the indexer plate signature hashes the bytes of `plane_motion.py` and `realized_mesh.py`.
* **Child processes**: the indexer plate solve, the stage plate check and the studio
  full check (`bounded_evaluate`) run in the worker. There is no hard timeout. When the
  page cancels a running request, the shim restarts the worker if that request has not
  ended (or failed) half a second after the cancel and 5.5 s after its start.
  Freeform's plate solves, which the server sends to a child process with
  `anyio.to_process`, run in the worker too.
* **Thread pools**: `anyio.to_thread.run_sync` and `asyncio.to_thread` run inline, so the
  work is serial.
* **Files**: the server's folders live in the worker's in-memory file system for the
  session. Projects already save and load as `.flexure.json` downloads, and exports
  (SVG, DXF, ZIP, CSV) already download from the page.

## What works and what does not

Works (checked headless, see below): loading the pages and the library, opening a
project, the indexer beam check and its two-mesh plate check, the studio and stage
start-up requests. Other routes run the same Python code as on the desktop; they
were not all exercised in the browser.

Not available in the browser:

* verified plate files: the Point design SVG/DXF and the tuned stage DXF answer 409, and
  the indexer workshop ZIP needs a recorded desktop proof (see "Browser and desktop
  plate results" below);
* research runs (`POST /api/runs`) and the AI proposer (`POST /api/generate/start`):
  both start separate programs. They answer 501 with a short explanation. On page
  load `fd-shim.js` disables the buttons that call them, labelled "Available in the
  desktop app" with the reason as tooltip (#59). The routes, buttons and labels are one
  table, `DESKTOP_ONLY` in
  `web/py/flexure_web/bridge.py`; `build_dist.py` writes it into each page and fails
  the build if a page calls one of the routes without a listed button;
* the legacy research-run viewer (`/viewer`) is not built;
* gen-1 tools that need deap or mapbox-earcut (no pure-Python wheels).

Slower: everything runs on one core. The indexer plate check (two meshes, 46
nonlinear solves each) took 58 s in Node's WebAssembly against 33 s natively.

## The mesher against gmsh

`mesher.py` is a conforming Delaunay refinement (after Ruppert and Shewchuk's
Triangle) on `scipy.spatial.Delaunay`. It splits the outline to the local size,
seeds the interior with size-graded hexagonal lattices, splits outline segments
until the triangulation conforms, and inserts circumcentres of triangles that are
too large or have a minimum angle below about 20.7 degrees. It uses gmsh's size
inputs: the target size, `Mesh.MeshSizeMin`/`MeshSizeMax`, and for the graded mesh
the same size raster (`realized_mesh._size_map`). Quadratic elements get mid-edge
nodes in gmsh's order.

Same solver, same inputs, desktop install, only the mesher swapped. Reproduce with
`web/compare/keystone.py`, `web/compare/realized.py` and `web/compare/indexer_plate.py`.
Difference = browser / gmsh − 1.

**Keystone double blade** (`analysis._mesh_polygon_with_gmsh`, CST; L 40, w 1,
spacing 30, depth 5 mm, E 2 GPa). Beam formula C_x = 3.200 mm/N.

| Target size (mm) | Nodes gmsh / browser | C_x gmsh (mm/N) | C_x browser (mm/N) | Difference | gmsh vs formula |
|---:|---|---:|---:|---:|---:|
| 0.5  | 3268 / 3524   | 2.1780 | 2.3307 | +7.01 % | −31.9 % |
| 0.3  | 8950 / 9076   | 2.9333 | 2.9676 | +1.17 % | −8.3 % |
| 0.25 | 12675 / 12997 | 3.0519 | 3.0609 | +0.29 % | −4.6 % |

At 0.5 mm the 1 mm blade is two elements across and both meshes are far from
converged; the difference closes as the meshes converge.

**Realized-plate FEA** (`realized_mesh._graded_mesh_once`; the cases pinned in
`tests/flexure_designer_gen3/builder/test_realized_mesh.py`).

| Case | gmsh | browser | Difference |
|---|---:|---:|---:|
| Cantilever T6, tip compliance / Timoshenko | 0.99795 | 0.9978 | −0.02 % |
| Cantilever CST, tip compliance / Timoshenko | 0.76131 | 0.78084 | +2.57 % |
| Lever 10:1 signed ratio, 2 across | −10.172 | −10.189 | +0.17 % |
| Lever 10:1 signed ratio, 8 across (default) | −10.176 | −10.195 | +0.18 % |
| Lever 10:1 signed ratio, legacy CST 0.6 mm | −10.439 | −10.42 | −0.18 % |
| Compound parallelogram k_in (N/mm), 2 across | 14.718 | 14.731 | +0.08 % |
| Compound parallelogram k_in (N/mm), 4 across | 14.683 | 14.688 | +0.03 % |
| Compact reducer signed ratio, 4 across | 200.98 | 209.42 | +4.20 % |
| Compact reducer signed ratio, 8 across | 206.87 | 208.54 | +0.81 % |
| Parallel guide signed ratio, default | 1.0001 | 1.0001 | −0.00 % |

The reducer's ratio is sensitive to its thinnest hinge; at 4 elements across the two
meshes resolve it differently, at 8 across they agree within 1 %.

**Indexer plate check** (`indexer_plate.compute`, both meshes, built-in families;
the largest difference over the down and up positions). Centre stiffness is the
first sample's tangent.

| Indexer | Mesh | Nodes gmsh / browser | Centre stiffness | Step | Push force | Hold force | Stress (95th pct) | Peak stress | Verdict gmsh / browser |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| wave | 1 | 12819 / 12920 | −0.5 % | +0.1 % | −0.4 % | +0.6 % | −2.3 % | +3.6 % | pass / fail |
| wave | 2 | 28971 / 32263 | −0.8 % | +0.1 % | −1.1 % | −1.9 % | +0.7 % | +26.0 % |  |
| soft | 1 | 12426 / 12256 | −0.3 % | +0.1 % | −0.3 % | +1.1 % | −7.1 % | +2.6 % | fail / fail |
| soft | 2 | 26899 / 29250 | −0.5 % | +0.2 % | −0.6 % | +1.0 % | −0.2 % | +26.0 % |  |
| arch | 1 | 12242 / 11734 | −0.4 % | +0.1 % | −0.4 % | +0.8 % | −5.4 % | −1.0 % | pass / fail |
| arch | 2 | 25611 / 27549 | −0.6 % | +0.1 % | −0.6 % | −0.7 % | +0.9 % | +30.4 % |  |
| open | 1 | 12382 / 12034 | −0.4 % | +0.1 % | −0.4 % | −0.6 % | −2.6 % | +3.5 % | fail / fail |
| open | 2 | 28561 / 31408 | −0.7 % | +0.1 % | −1.0 % | −1.7 % | +0.6 % | +29.0 % |  |
| wide | 1 | 14101 / 15727 | −0.3 % | +0.1 % | −0.2 % | +0.2 % | +0.7 % | +4.6 % | pass / fail |
| wide | 2 | 30813 / 35083 | −0.5 % | +0.1 % | −0.2 % | +1.7 % | +0.9 % | +40.7 % |  |

"soft" fails on both (the up position releases below the requested load) and "open"
is unresolved on both (no outer rest in the up sweep), for the same reasons. Run
times are about the same natively (gmsh 30 to 34 s, browser mesher 32 to 44 s for both
meshes).

**Peak stress.** The indexer plate check's `peak_stress_mpa` is the largest
Gauss-point stress anywhere on the plate. On these plates it sits in bulk-size
elements near the ends of the clamped edges, where the plane-stress solution is
singular, so its value follows the local element layout. Gmsh happens to lay out
that region alike at both levels. This mesher does not, and on the second mesh it
reads 26 to 41 % higher. That turns the check's stress verdict ("sampled local
plate stress exceeds the limit", "refinement changed a plate stress estimate by
over 10 %") from pass to fail for wave, arch and wide, which pass on the desktop.
Stiffness, step and forces agree within 2 %, and the 95th-percentile stress within
1 % on the second mesh (7 % on the first). On these five fixtures the browser was
only ever stricter than the desktop, but that is an observation, not a guarantee. Until
these differences are resolved, the browser's plate verdict is provisional (below).

## Browser and desktop plate results

The indexer plate check keeps the two kinds of evidence apart (`patches._indexer_plate`):

* **Signature and cache.** The desktop plate signature hashes the gmsh mesher's source
  file, which the browser replaces in memory only. A browser solve is therefore keyed by
  that signature combined with `flexure_web/mesher.py`. A recorded desktop proof is
  found and checked by its own desktop signature. Neither is ever served for the other.
* **Proof metadata.** Every plate result carries `mesher` (`gmsh` or
  `flexure_web.mesher`), `evidence` (`desktop` or `browser`), `provisional` and a
  `label`: "Recorded desktop result (gmsh mesh)" or "Fresh browser solve (browser
  mesher), provisional". A browser result also gives `desktop_signature`. A recorded
  result passed to the browser as a fresh one is refused.
* **Verdict.** A browser plate pass shows as "Provisional (browser)", and its text asks
  for a desktop check before cutting.
* **Workshop files.** `/api/builder/indexer/pack` answers 409 unless the nominal plate
  and every width case come from a desktop (gmsh) result. A design with a recorded
  desktop proof keeps its workshop files until a browser solve of the same cut
  replaces that result in the session.
* **Unverified outline.** `/api/builder/indexer/unverified` and its button follow the
  desktop rule (#86), with one addition for a provisional pass:

  | Plate check in the browser | Workshop ZIP | Unverified outline |
  |---|---|---|
  | Provisional pass | Locked | Not offered (409); the page points to the desktop app |
  | Not run, or did not finish | Locked | Available, labelled unverified |
  | Finished and missed the brief | Locked | Not offered (409) |

The other workspaces follow the same rule. No recorded desktop proof exists for them,
so nothing in the browser releases their verified files:

| Result | In the browser | Files |
|---|---|---|
| Point design, full check | Status `provisional`, never `pass`; shown as "Provisional (browser)" | `/api/studio/export/svg` and `/dxf` answer 409 |
| Stage plate checks, slotted plates included | Labelled provisional next to the verdict | No verified file |
| Freeform, tuned stage plate | Titled provisional, DXF button hidden | `/api/builder/tune/dxf` answers 409 |
| Freeform, beam vs plate ratio | Marked provisional in the panel and in `notes` | none |
| FACT synthesis | `verified` is false; the tier names the browser mesher | none |

Nominal outline exports, which never claimed a plate check, stay available.

`tests/web/test_web_provisional.py` runs the Point design sequence (verify a passing
design, then export it) through the bridge and checks these labels.
`tests/web/test_web_plate_evidence.py` switches between a recorded desktop design and a
fresh browser solve and checks the labels, the signatures, the workshop lock and the
unverified outline. `scripts/ui_smoke/indexer_downloads_test.js` checks the two download
buttons on the page for the same cases.

## Checks

```sh
uv run pytest -q tests/web                      # mesher vs gmsh and theory; the bridge and plate evidence on CPython; the page policies
node --test scripts/ui_smoke/indexer_downloads_test.js  # which indexer downloads the page offers
node --test web/check/shim_test.mjs             # when a cancelled request restarts the worker
npm ci --prefix web/check && node web/check/smoke.mjs web/dist
uv run --no-project --with playwright python web/check/browser_check.py web/dist
```

`smoke.mjs` runs the worker's runtime in Node (no browser). It loads the indexer
example, runs its beam check and plate check (since #86 its outline fits the plate
limits, so both meshes are solved), then runs the full two-mesh plate check on the
built-in "wave" indexer. `browser_check.py` does the same
through the pages in headless Chromium, downloads the unverified outline, and also opens the
studio and stage. It serves `web/dist` with `_headers` applied (`check/static_host.py`) and
fails if a policy blocks anything. `--part example`, `--part indexer` and `--part workspaces`
run one part each, so they can run side by side.

## Licence

GPL-3.0-only, like the rest of the project. Every page links to the licence
(`/LICENSE.txt`) and to the source code.
