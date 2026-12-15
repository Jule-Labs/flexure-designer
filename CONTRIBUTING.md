# Contributing to Flexure Designer

A useful contribution can be a measurement, a design that exposes a limitation, a clearer example, or a code change. Read the [user guide](docs/guide.md) and [validation notes](docs/validation.md) first.

## Local development

Use Python 3.12 or 3.13 and uv. From the repository root run

```sh
uv sync --locked --extra dev
uv run flexure-designer serve
```

Open [the design guide](http://127.0.0.1:8078/studio#start). No API key is needed. The three main workspaces share a local server.

| Area | Start here |
|---|---|
| Application, routes and data paths | `src/flexure_designer_gen3/server.py`, `studio_routes.py`, `indexer_routes.py` |
| Geometry, search and verification | `src/flexure_designer_gen3/builder/` |
| Nonlinear mechanics and modal analysis | `src/flexure_designer_gen3/nonlinear*.py`, `modal.py` |
| Workspaces and project files | `src/flexure_designer_gen3/static/` |
| Earlier solvers used by current code | `src/flexure_designer/`, `src/flexure_designer_next/` |
| Integration tests and worked examples | `tests/flexure_designer_gen3/`, `examples/`, `scripts/ui_smoke/` |

Keep the package boundaries intact when refactoring. Check the installed wheel as well as a source checkout.

## Test a change

Run the tests for your change first. These commands exercise the plate controls, the broader builder suite and the distribution.

```sh
uv run pytest -q tests/flexure_designer_gen3/builder/test_indexer_study.py
uv run flexure-designer check
uv build --wheel
```

The builder suite can take a long time. Use `uv run pytest -m slow` for explicitly marked studies. Some historical archive tests require solver runs that are outside this preview. A missing historical run is not evidence that a design works.

For a browser check, keep the local server running, install Chrome and run the following in a second terminal. The browser scripts require Playwright. The CSV tests require Node.js.

```sh
STUDIO_BASE=http://127.0.0.1:8078 uv run --with playwright python scripts/ui_smoke/start_guide_smoke.py
STUDIO_BASE=http://127.0.0.1:8078 uv run --with playwright python scripts/ui_smoke/force_indexer_smoke.py
node --test scripts/ui_smoke/indexer_measure_test.js
```

## Submit a change

- State the design goal, the input values with units, and how to reproduce the result. For a UI change include a screenshot made with a public example.
- For a mechanics change supply an independent check such as a hand calculation, a mesh comparison or a measured curve. Include a case that should fail. Record changes to assumptions and unexplained disagreement.
- Keep generated runs, machine paths, credentials, private CAD files and copyrighted reference material out of commits. Use small, redistributable fixtures.
- For measurements describe the material, process, fixture, sensor, direction, preload and uncertainty. Distinguish predicted data from observations.
- See [Security](SECURITY.md) for private reporting guidance.

Contributions must be yours to share under the [project license](LICENSE).
