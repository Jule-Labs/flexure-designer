# Choosing a slotted stage under working loads

14 December 2026 · Implemented and evaluated in simulation

## Hypotheses

1. A finalist that passes at rest can violate a clearance or actuator limit during motion. Exercise a crossing between clear endpoints, an unsupported input, unequal stack strokes, a dead load and a missing solve. Keep the existing separate rail compliance tests as independent measurements.
2. Giving more layouts an early plate evaluation may yield better feasible alternatives than spending most of the same budget on one layout.

## Comparison protocol

Use the first beam candidate (seed 87), 0.25 mm kerf, the existing 2× and 3× paired-stack briefs and the 20:1 external input. Minimize force for 2× and 20:1, maximize rotational stiffness for 3×. Compare the existing layout competition with the new search under the same maximum screening and refined-check counts. Log actual counts and times separately. A refined check may need an additional mesh. Require refined agreement, clean drawing and passing enabled plate limits. A low force at the expense of excess rail variation fails when the spread limit is tightened from 25 to 15 µm/N.

Keep the current default if the alternative loses a feasible control or cannot improve a feasible result. Report failures, unknowns and costs as well as improvements. These are in-plane numerical experiments. Hardware validation is open.

## Results

The standard plate remains selectable. The comparison below pits the previous **Compare layouts** winner against the new **Explore dimensions across layouts** winner on each unchanged brief. All six winners met the enabled checks in the slotted plate model.

| Brief and method | Mean travel (µm) | Force (N) | Rotational stiffness (N·m/rad) | Spread (µm/N) | Neck stress (MPa) | Sampled gap (mm) |
|---|---:|---:|---:|---:|---:|---:|
| 2× control | 40.962 | 3.033 | 8,294 | 20.23 | 78.1 | 0.298 |
| 2× exploration | 39.339 | 2.957 | 8,384 | 19.27 | 77.4 | 0.676 |
| 3× control | 58.844 | 16.542 | 5,976 | 6.91 | 176.8 | 0.440 |
| 3× exploration | 56.176 | 14.419 | 6,814 | 8.87 | 182.8 | 0.526 |
| 20:1 control | 55.531 | 0.724 | 696 | 10.59 | 216.4 | 0.458 |
| 20:1 exploration | 51.723 | 0.706 | 674 | 10.91 | 216.2 | 0.458 |

**2×.** The first experimental schedule spent too many trials on stiff contours. Its best force was 3.448 N, worse than 3.033 N. The revised force search gives each layout a common compliant contour early, with long flexible ends and a narrow centre. This recovered the folded layout and saved a further 2.5% in drive force. In the control run, the 15 µm/N preview rejects the folded 3.033 N design and retains the 3.486 N two-row design. In the revised run the corresponding two-row option costs 3.345 N and reaches 11.37 µm/N.

**3×.** The old single-row candidate at 6,254 N·m/rad still fails mesh agreement. The new single-row candidate moves the stacks from 60° to 62°, increases the guide span from 45 to 48.15 mm and shortens the output arm from 20.61 to 19.78 mm. Refined stiffness improves by 14.0% and force falls by 12.8%. It gives up 2.67 µm of travel and spread increases by 28%. The previous two-row winner is still available in the new comparison. The target gain uses actual mean stack extension. The free expansion of each stack is 20 µm.

**20:1.** Both searches start at 54.503 µm of travel on the same standard plate as the [misleading beam proposal](2026-12-14-freeform-tuning.md). The previous low-force winner comes close to the lower bound on reduction ratio. A nominal 20:1 ±10% ratio accepts 18:1, or 55.56 µm from a 1 mm drive. The new option reaches 51.723 µm and requires 2.5% less force, with slightly lower rotational stiffness and more spread. A still cheaper folded variant at 0.685 N misses both ratio and cross-axis stiffness. The [single-web input](2026-12-14-input-guide.md) remains rejected by the stage assembly check before solving.

## What was searched

The broader search uses a deterministic set of dimension changes inside the supported families. It starts with the existing shortlisted patterns and structural alternatives, tests distinct contours early, then sizes up to three promising layouts. The requested objective and an alternative that improves another measure influence refinement. Variations can change guide length and width, arm reach, output attachment and web size, and unlocked angles. The original mechanism and contact coordinates are rechecked when constructing each candidate. The selected recipe can be reconstructed after restarting the server.

| Brief | Control screens + refined | Exploration screens + refined | Control / exploration time (s) |
|---|---:|---:|---:|
| 2× | 18 + 6 | 18 + 6 | 152 / 120 |
| 3× | 15 + 6 | 18 + 6 | 133 / 176 |
| 20:1 | 24 + 6 | 24 + 6 | 139 / 114 |

Both strategies have the same maximum number of screening and refined calls per brief. Each refined call uses two or three meshes. Geometry rejection, duplicates and failed solves change actual effort. One 3× control screen could not resolve the seat edges. The 3× control returned 27 mesh results versus 32 for exploration. Times exclude initial beam generation and include competing processes. These figures do not establish a speed advantage. The original comparison records aggregate geometry rejections and the solve records include each plate call. Exploration also logs individual pre-solve rejections. The force strategy was developed on the 2× case, so these results need independent examples.

## Service loads, clearance and tolerances

[Open the saved plate with a width allowance](http://127.0.0.1:8078/stage?example=marginRail) · [Project](../../src/flexure_designer_gen3/static/stage-margin.project.json)

The 3× search winner has a 0.200 mm minimum neck, equal to the brief's minimum. A −10 µm perturbation would violate that requirement. Raising the profile floor to 0.210 mm after search gives the following results. This is a separate engineering adjustment. The optimizer did not choose the extra allowance.

| Common finished-width error | Travel (µm) | Force (N) | Rotational stiffness (N·m/rad) | Residual compression on reversal (N) |
|---|---:|---:|---:|---:|
| −10 µm | 56.196 | 13.95 | 6,754 | 6.05 |
| Nominal | 56.170 | 14.59 | 6,818 | 5.41 |
| +10 µm | 56.138 | 15.22 | 6,877 | 4.78 |

Both endpoints pass. This applies a common width bias to every finished web and regenerates the profiles. It does not model independent fabrication errors or establish a production yield. The 10 N preload preview loses compression on reversal. Changing the preview leaves the nominal 20 N setting intact.

A separate run on this same 0.210 mm contour with 0.1 N at the rail centre, 0.2% stroke loss on B and a 0.1 mrad seat tilt limit gave +56.018 and −56.209 µm endpoint travel. The largest relative seat tilt was 0.01341 mrad and minimum estimated compression was 5.55 N. Both meshes met the active limits. The central load keeps its sign when the drive reverses. Each piezo has finite axial stiffness. An external input holds the prescribed stroke. Local neck stress includes the incremental payload and command in these cases. Balanced preload is assumed and preload stress is excluded. A new search with different settings can change the selected geometry.

Clearance uses 33 signed command fractions on the final in-plane mesh. Each includes the displacement from any constant payload with actuator commands held at zero. Quadratic boundary edges are subdivided to a chord tolerance of 0.25 µm. Tests cover an intermediate collision despite clear endpoints, an actuator entering reserved space, self-contact and missing displacements. The seat-following actuator footprint excludes intentional contact at its ends. The gap metric uses opposing nonlocal plate faces and obstacle distances. Gaps within the approximation uncertainty remain unresolved. Motion between samples, local contact and slip, buckling, fatigue and out-of-plane motion are outside this calculation. A passing result is a simulation screen for review.

## Reproduce

Run from the repository root with the Studio server available for the browser checks. Set STUDIO_BASE for a non-default port. The first command runs all six plate searches.

```sh
uv run python scripts/compare_stage_search.py /tmp/stage-comparison
uv run pytest -q tests/flexure_designer_gen3/builder/test_stage_*.py tests/flexure_designer_gen3/builder/test_freeform_tune.py
uv run python scripts/ui_smoke/stage_layouts_smoke.py
STAGE_SCOPE=explore uv run python scripts/ui_smoke/stage_layouts_smoke.py
uv run python scripts/ui_smoke/stage_decisions_smoke.py
```

## Verification

271 targeted stage and Freeform tuning tests passed. Chrome exercised both comparison modes, the 25 to 15 µm/N preview, project reload, the saved width-allowance case, preload warning, ±10 µm study, SVG/DXF download and the Freeform handoff. The linked 20:1 plate-guided tuning smoke also passed with a locked guide. These checks cover the Studio workflows above. The entire historical repository suite was outside this run.
