# Distinguishing a load peak from a second equilibrium

14 December 2026 · Reproduced and fixed in Freeform

**Subsequent stability correction.** The [guided design study](2026-12-14-force-design.md) checked the second equilibrium with the apex free to rotate. The 4 mm case has a negative tangent mode there. Its second position is **unstable** and synthesis now returns `verified=false`. The table records the earlier equilibrium trace. Its peak and work do not establish a switching threshold or a retention barrier.

## Hypothesis

An over-center toggle can exhibit a limit point before the solver reaches a second unloaded equilibrium. A finite continuation trace may therefore contain a force peak without enough information to display a second state.

## Setup and method

[Open the bistable switch](http://127.0.0.1:8078/builder#bistable) for the default Freeform example. The two straight blades form a shallow V with a common apex. The mounts are 60 mm apart. Each blade is 0.5 mm wide in the plane and 3 mm deep. The nonlinear beam solver traces up to 240 arc-length steps under a downward reference load at the apex. It interpolates the second zero-load crossing on the recovering branch.

Repeat with 7 mm rise using **Generate**, **Synthesize from a goal**, **Bistable**. The regression test exercises synthesis and the second-state viewer with the same geometry.

## Results

| Rise | Peak force | Second unloaded position relative to rest | Barrier magnitude |
|---|---:|---:|---:|
| 4 mm | 101.66 N | −6.118 mm | 154.07 mJ |
| 7 mm | 206.66 N | Unresolved in this trace | — |

The default trace recovered the second equilibrium between steps 181 and 182. At 7 mm the solver completed the requested steps, but the second displacement was absent. The old endpoint tried to format that missing value as a number. The viewer could also classify an incomplete trace as monostable.

## Outcome and limits

A positive synthesis verdict now requires a converged trace, a load peak and a second unloaded equilibrium. An incomplete trace returns the composition with a diagnostic. The plot describes its beam model explicitly. Clearance throughout snap-through, full-plate nonlinear response and stability against other modes remain unverified.

The plot follows one equilibrium path. Its energy barrier measures work to the first zero-load crossing beyond the force peak. A hysteresis measurement requires a loading and unloading cycle with a defined drive and readout. A future benchmark should compare the two switching thresholds and the work over the cycle with experimental measurements, separating actuator behavior from flexure behavior.

## Reproduce

```sh
uv run python -m pytest -q tests/flexure_designer_gen3/builder/test_bistable_toggle.py tests/flexure_designer_gen3/test_builder_synthesize_endpoint.py
uv run python scripts/ui_smoke/workspaces_smoke.py
```
