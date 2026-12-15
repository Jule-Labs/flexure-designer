# 2026-12-14 — Carrying a design from a generated stage to an edited plate

**Status** · Landed

**Tags** · Studio, Freeform, persistence, plate FEA

**Related** · [Plate checks](2026-12-14-stage-decisions.md), [linked sizing](2026-12-14-freeform-tuning.md), [interfaces](2026-12-14-interface-design.md)

## Hypothesis

A saved slotted stage should remain comparable to an editable copy after a restart. The primitive conversion approximates parts of the contour. A comparison can still use the original plate solver if every changed dimension maps unambiguously to a physical flexure on the source plate.

## Setup

Use the [3× slotted example](http://127.0.0.1:8078/stage?example=marginRail) in Chrome. It uses a 130 × 60 mm plate with two internal stacks, a 0.020 mm command and a 0.200 mm minimum web. The second control uses the 2× outward crank example with both drive and reaction points locked to the selected candidate. The Point control uses a folded 15:1 reducer.

## Method

1. Transfer the selected slotted plate to Freeform. Save the original brief, generator recipe, full-precision polygon rings, actuator footprints, source primitives and current composition.
2. Change both ends of web 1 and its mirrored partner, web 7, from 0.210 to 0.215 mm. Compare the rebuilt plates on the same brief. Increase the thickness again to 0.217 mm, switch to Point design, edit its draft and return to Freeform.
3. Save, close Chrome, restart it and open the file in another project. Compare again, then visit the other two editors. Check for exact equality of the source rings, pockets, settings, edited geometry and selected stage.
4. Repeat the restart with a fixed drive and open a separate copy of the original primitives. Independently change a stored Point result to a passing verdict and verify that the reopened candidate still requires simulation.

## Results

The 3× plate's modeled rail stiffness changed from 6818.04 to 6818.11 N·m/rad after the first edit. The second edit made the report historical. After restart the source measurements reproduced and the new geometry gave a different stiffness. The reopened Point draft retained its 17:1 target. The pre-existing project retained its 13:1 target.

The fixed 2× interfaces survived a separate restart exactly. Rounded to three decimals, the left drive and reaction were (27.357, 22.682) and (54.973, 10.960) mm. The right pair was (102.643, 22.682) and (75.027, 10.960) mm. All four folded Point variants reopened with their original outlines and selected index. The altered stored verdict remained historical.

## Analysis

The small stiffness change does not establish a physical improvement. It checks that an edited dimension reaches the plate model. The same geometry and brief may reuse a cached solve. A saved verdict is never an input to the solver. A moved mount, one mismatched neck, changed stroke or unrelated contour prevents a linked comparison. Beam estimates have narrower scope. They do not establish plate clearance, contact or wire-cut suitability.

## Outcome

The workspace owns a versioned millimetre JSON file. Each editor restores its own design and settings on first visit. Saved finalist measurements remain historical. Previously previewed contours can be selected again after geometry verification. Unpreviewed finalists require another search. The source copy, current geometry and the geometry used for the last comparison are stored separately. Saving is explicit. Undo stacks and active calculations are session-only.

To repeat, start the app and set `STUDIO_BASE` to its local origin. Run each script using the project Python environment with Playwright and Chrome installed.

```sh
python scripts/ui_smoke/project_smoke.py
python scripts/ui_smoke/project_interfaces_smoke.py
python scripts/ui_smoke/project_points_smoke.py
python -m pytest -q tests/flexure_designer_gen3/builder/test_project_check.py
```

## Lessons

Keep source geometry and analysis settings available independently of a passing status. Future latch studies will also need to preserve the loading path and the constraints that determine which equilibria are reachable.
