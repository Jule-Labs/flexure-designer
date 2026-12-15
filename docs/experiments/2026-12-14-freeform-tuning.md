# Tuning a locked Freeform design against stage requirements

14 December 2026 · Implemented and evaluated in simulation

## Hypothesis

Freezing the layout and varying individual blade and hinge thicknesses should preserve a designer's manual work while improving a chosen objective. A slotted stage may respond differently from a frame of straight beams because the plate retains ground stock, tapered links and fillets. Compare actual plate solutions before accepting a plate-guided improvement.

## Reproduce the comparison

[Open the linked Freeform example](http://127.0.0.1:8078/builder#tune-example). The first guide is locked. Its two gold necks remain at 0.411 mm. Choose **Run tuning**. The project is the [20:1 external input case](2026-12-14-input-guide.md) converted to a slotted plate. With a 1 mm drive stroke, the desired mean rail travel is 50 µm.

| Two-mesh simulation | Original | Beam proposal checked on plate | Plate-guided proposal |
|---|---:|---:|---:|
| Mean rail travel, µm | 54.503 | 55.294 | 52.453 |
| Absolute travel error, µm | 4.503 | 5.294 | 2.453 |
| Drive force, N | 1.057 | 1.029 | 1.932 |
| Lateral motion at input, µm | 5.37 | 5.38 | 4.96 |
| Worst rail drift, % | 0.374 | 0.310 | 0.537 |
| Rotational stiffness, N·m/rad | 968 | 895 | 1,041 |
| Sampled neck stress, MPa | 309 | 309 | 377 |

The quick frame estimate predicted an improvement from 47.47 to 49.71 µm. In the plate model this proposal increased the error. Checking that proposal in the dialog blocks application. Plate-guided search used the measured baseline to reverse the direction of the search. It evaluated 42 sizes and verified an alternative with 45.5% less travel error. It required 83% more drive force and increased the estimated neck stress by 22%. These are considerable costs for the improvement. The ratio remained inside the 10% tolerance.

The simplified profiled frame misses ratio, cross stiffness, rail drift and face tilt on the plate-guided proposal. Both plate meshes agreed and met the checked limits. The interface displays this discrepancy. Plane stress excludes out-of-plane stiffness, finite travel and contact. Review the model choice, actuator fit and motion, machining details, fatigue and stress concentrations separately.

Save the tuned Freeform design in the project and use the plate check to export a nominal DXF for review. [Starting Freeform file](../../src/flexure_designer_gen3/static/tuning-example.json)

## Search and modeling choices

Each run starts at the current thicknesses. The default ±25% range is relative to that starting point. The search tries coordinated changes, changes to one independent variable at a time and smaller steps near the leading proposal. It stops after at most 64 trials. A quick search can return a partial improvement when a starting limit is already missed. It cannot introduce a new failure or increase the worst violation. Check all reported limits.

**Linked stage.** The server looks up the original recipe by its settings and stable design ID, replaying the search after a cache miss. It checks all physical modules, anchors, attachments and dimensions against the generated reference before allowing blade thickness overrides. The assembly regenerates all web sections and the actual contour. The two necks of a slotted link share one width. Paired drives keep mirror symmetry. Locking any member freezes the entire coupled set. Changes to the center link or neck length are excluded. Open stages use a linear screen followed by up to five nonlinear beam checks. Slotted stages use piecewise beam sections for the narrow ends, tapered transitions and thicker centers.

**Plate guidance.** The screen estimates relative changes from the baseline plate for candidate ranking. Only the finite-element solutions appear in the plate table. The search checks the baseline and up to two alternatives, stopping at the first converged improvement within the plate limits and eligible for drawing export. The out-of-plane check remains a beam estimate. An open stage must also pass its nonlinear beam checks. Open plates lack a local stress measurement, so stress-guided plate search is restricted to slotted plates. The default wire access screen uses 0.25 mm kerf unless the slotted workflow supplied another value.

**Freeform beams.** A separate single-drive mode uses the actual edited primitives, fixed axes on the mounts and a prescribed displacement at the input. It measures the selected output point and preserves its motion sign. The linear solve estimates axial and bending stress in compliant beams. Thickness changes are rejected for additional interference outside the licensed contact regions above the existing area tolerance. The search does not repair initial overlaps. With the native precision reducer example, 0.1 mm input, 100:1 target, 0.1 mm minimum and guide gB locked, minimizing stress reduced the estimate from 19.61 to 14.87 MPa. This model cannot establish paired piezo or full-rail performance.

## Validation

The automated tests cover analytical beam cases, rest overlaps, disconnected anchors, geometry edits, lock preservation, coupled necks, blade thickness limits, replay after tuning, plate disagreement and exact DXF contour coordinates. The browser test exercises Apply, Undo, Redo, file reload and the manual example. Run `scripts/ui_smoke/freeform_tune_smoke.py` with `CHECK_PLATE=1` for the two-mesh path. Set `TUNE_ARTIFACTS` to an output directory to reproduce the saved comparison.
