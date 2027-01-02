# Contributing to Flexure Designer

A useful contribution can be a measurement, a design that exposes a limitation, a clearer example, or a code change. Read the [user guide](docs/guide.md) and [validation notes](docs/validation.md) first.

## Pick a task

The [roadmap](docs/roadmap.md) describes the engineering goals. [Milestones](https://github.com/Jule-Labs/flexure-designer/milestones) group the work, issues describe the decisions and acceptance tests, and pull requests deliver changes.

1. Search [open issues](https://github.com/Jule-Labs/flexure-designer/issues) and [pull requests](https://github.com/Jule-Labs/flexure-designer/pulls) first. Leave a short comment on the issue describing the part you plan to tackle. Anyone can contribute.
2. For a substantial new change, [open an issue](https://github.com/Jule-Labs/flexure-designer/issues/new/choose) with the problem, scope, acceptance criteria and validation plan. A small correction can go straight to a PR.
3. Discuss changes to solver assumptions, verification rules, file formats or major interfaces before committing to an approach. Record the decision on the issue so others can follow it.

Maintainers use `bug`, `enhancement`, `documentation` and `research` to describe the work. Add `validation` for evidence, `physical testing` for workshop work and `discussion` for an open decision. Use `help wanted` to invite contributions and `in progress` while work is active. Revisit these labels when a PR lands.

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

### Check a live Evolve simulation

With Chrome installed and the [desktop server](README.md) running, use this
opt-in check when changing the Evolve verification route or results panel.

```sh
STUDIO_BASE=http://127.0.0.1:8078 uv run --locked --with playwright==1.60.0 python scripts/ui_smoke/evolve_live_verification.py
```

The check pins Compound #0 in the default seed 17 run and starts verification.
It selects Direct #6 while the solver runs, then checks that the result stays
with Compound #0. It reads the live full scorecard, including both plate mesh
ratios, and compares the displayed force with the server response.

Allow five minutes for the response. The solver alone has a four-minute
budget. Keep this opt-in script outside the short `evolve_*_smoke.py` suite. Passing
confirms the simulated fixture and UI handoff. Review any frame or trapped
island warnings separately before considering fabrication.

### Other browser checks

For a browser check, keep the local server running, install Chrome and run the following in a second terminal. The browser scripts require Playwright. The CSV tests require Node.js.

```sh
STUDIO_BASE=http://127.0.0.1:8078 uv run --with playwright python scripts/ui_smoke/start_guide_smoke.py
STUDIO_BASE=http://127.0.0.1:8078 uv run --with playwright python scripts/ui_smoke/force_indexer_smoke.py
node --test scripts/ui_smoke/indexer_measure_test.js
```

## Submit a change

Branch from the latest shared `main`. For example, with the shared repository configured as `origin`, start the comparison task with

```sh
git fetch origin main
git switch -c feature/70-compare-briefs origin/main --no-track
```

If you work from a fork, fetch the shared branch from your upstream remote and push the feature branch to your fork. Open a PR against `Jule-Labs/flexure-designer:main`. Use a draft for early feedback on larger changes. Keep each PR small enough to test independently.

Link the issue with `Refs #70` for partial work or `Closes #70` when the acceptance criteria are met. Include the relevant checks below.

- State the design goal, the input values with units, and how to reproduce the result. For a UI change include a screenshot made with a public example.
- For a mechanics change supply an independent check such as a hand calculation, a mesh comparison or a measured curve. Include a case that should fail. Record changes to assumptions and unexplained disagreement.
- Keep generated runs, machine paths, credentials, private CAD files and copyrighted reference material out of commits. Use small, redistributable fixtures.
- For measurements describe the material, process, fixture, sensor, direction, preload and uncertainty. Distinguish predicted data from observations.
- See [Security](SECURITY.md) for private reporting guidance.

### Describe the evidence

State the capability, load case, material, geometry range and tolerance that the evidence covers. More than one comparison can apply. Passing CI alone establishes no new engineering validation.

| Classification | Evidence to include |
|---|---|
| Experimental | Known assumptions, unsupported cases and checks still needed |
| Analytically validated | Reference equation, assumptions, units and error over the stated range |
| Numerically validated | Independent numerical reference, convergence check and discrepancy |
| Physically validated | Specimen, setup, measured data, repeatability and prediction error |

### Review and merge

Mark the PR ready when the change and its evidence can be reviewed. Review the diff, reproduce the key case, resolve feedback and wait for CI to pass before merging. Treat cancelled checks as unfinished. Recheck interacting changes against current `main`. After merging, confirm the linked issue reflects remaining work and update the roadmap if the scope changed.

Contributions must be yours to share under the [project license](LICENSE).
