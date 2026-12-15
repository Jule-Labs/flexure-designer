# Design for force and travel

14 December 2026 · Experimental beam studies in Freeform

## Hypothesis

A pair of inclined blades can provide two unloaded positions when a carriage prevents lateral translation and rotation at the apex. A shallower pair can provide a declining drive reaction. A parallel spring can offset that decline over a working interval. Both cases depend on what the drive constrains.

## Setup and method

[Open Force & travel](http://127.0.0.1:8078/builder#force-design). In each tab choose **Search dimensions** with the defaults. The material model uses a 200 GPa elastic modulus, 3 mm out-of-plane depth and two clamped mounts. Positive travel is downward. The carriage is an ideal external constraint. The spring, where present, is external and relaxed at zero travel.

The solver prescribes vertical apex displacement. It uses a tangent predictor and Newton corrections with the existing corotational beam elements. A large correction triggers smaller steps. Failure to resolve the local branch prevents a pass. At each sampled position the held internal tangent must be positive definite for position-controlled stability. Releasing vertical travel also requires positive incremental reaction stiffness, calculated by eliminating the internal degrees of freedom from the tangent.

- For the latch, locate the first force limit using the zero of the reaction slope. Check the force-controlled approach, then follow the equilibrium curve for the second rising zero crossing. Check both unloaded positions with vertical travel released. The connecting line includes unstable equilibria. There is no simulation of a jump between them.
- For the clamp, check the held branch from rest. Minimize the maximum absolute force error on the working grid by fitting a nonnegative spring rate. Recheck both the total reaction and bare toggle at the interval boundaries, grid points and bracketed stationary points found by solving for zero slope. A position drive holds the apex even on portions with negative reaction slope.

Search uses three initial rise-to-width ratios and at most two dimension corrections per ratio. In-plane scaling and an approximate inverse-cube span rule propose dimensions. Each verdict uses a nonlinear solve. Span ranges from 25 to 200 mm, rise from 0.25 to 12 mm, in-plane blade width from 0.15 to 3 mm and spring rate from 0 to 5000 N/mm. The search further limits rise to one sixth of span. A missed brief only describes this bounded search.

The initial solve uses 16 elements per blade and 108 steps out to 1.8 times the rise for a latch, or 40 steps to the start and 80 across the clamp interval. A passing finalist must also pass with 32 elements per blade and twice as many displacement steps, keeping geometry and spring rate fixed. The plot and overlay use the initial mesh. The panel reports the refined prediction separately.

## Results

| Study | Latch | Clamp |
|---|---:|---:|
| Target | 6 ± 0.3 mm spacing, 100 ± 5 N | 100 ± 5 N from 1 to 2 mm |
| Geometries solved | 6 | 9 |
| Mount span (mm) | 120.8002479 | 60.4247951 |
| Rise (mm) | 4.4304134 | 2.1126761 |
| In-plane width (mm) | 1.2480038 | 0.7545272 |
| Spring rate (N/mm) | 0 | 41.081269 |
| 16 elements per blade | 6.0000 mm, 99.993 N | 98.631 to 101.370 N |
| 32 elements per blade | 5.9801 mm, 99.638 N | 98.391 to 101.073 N |

On the coarse mesh, the clamp's largest absolute error fell from **82.98 N** for the same toggle alone to **1.37 N** with the parallel spring. The endpoint forces were 99.58 and 99.18 N. A ±1 N requirement fails at 1.2305 mm despite both endpoints passing. A ±1.5 N requirement passes on the initial mesh and fails at 1.8317 mm on the refined mesh with 1.61 N error. The reported reaction is at the drive. A separate jaw linkage or compliant load would need another model.

## Controls and correction

The [earlier unguided example](2026-12-14-bistable-equilibria.md) has 60 mm span, 0.5 mm wide blades and 4 mm rise. Its second zero at 6.118 mm is **unstable**. Refining the crossing at zero load and testing the tangent with apex rotation free reveals a negative eigenvalue. Constraining rotation removes that instability. The 7 mm rise remains unresolved in the original 240-step arc-length trace. For compatibility, the old API retains its displacement key `second_stable_u_mm`. Consult `second_state_stability` for the classification.

Under **Reference toggles** the guided solver can resolve the second unloaded position for both rises. Both lose internal stability before their traced peak. Neither earns a switching verdict. For another counterexample, request 29 mm latch spacing. The current search misses it. A clamp interval beginning at zero cannot deliver 100 ± 5 N because the unloaded system has zero reaction there.

## Reproduction and limits

Close the dialog and save with **Project**. Reopen, select **Force & travel** and choose **Recheck saved dimensions**. The browser test reproduces both curves after restarting Chrome. At the API, POST a `goal` to `/api/builder/force-design` to search. Posting that same goal with the returned `geometry` replays the dimensions without retuning. The Freeform copy contains the toggle alone and edits to it do not feed back into the study.

```sh
uv run pytest -q -o addopts="" tests/flexure_designer_gen3/builder/test_force_design.py tests/flexure_designer_gen3/builder/test_bistable_toggle.py tests/flexure_designer_gen3/test_builder_synthesize_endpoint.py
STUDIO_BASE=http://127.0.0.1:8078 uv run python scripts/ui_smoke/force_design_smoke.py
```

Sampling and mesh agreement give limited evidence. They can miss a narrow instability. An ideal force-control limit cannot establish dynamic capture, release under reversed drive or cycle loss. The model omits material yielding, fatigue, guide compliance, out-of-plane modes, contact and plate clearance. These examples need physical validation before fabrication. The next comparison needs a specified actuator stiffness and a full loading and unloading cycle.
