# Guided inclined actuators

14 December 2026 · Investigation

## Hypothesis

A pair of parallel flexure blades can guide each moving seat along its own stack axis. A third blade can transmit axial load while bending to accommodate transverse motion at the rail. Compare the direct and guided layouts on the same stock at the same target, including an unequal stroke case. Check whether a pivoted link gives additional leverage. Require agreement of the two plate meshes before drawing conclusions. Record motion at the contact faces, gap variation, force and distortion of the moving face as well as mean gain.

## Setup and method

[Compare piezo seats](http://127.0.0.1:8078/stage?example=guidedPair) uses the [paired actuator experiment](2026-12-14-lever-directions.md) stock and actuators. The plate measures 130 × 60 × 4 mm. Both 30 × 6 mm stacks have 20 µm of free expansion, 40,000 N/mm stiffness and 20 N assumed balanced preload. The example uses a 2× gain target with 10% tolerance, a 2 µm transverse limit, a 1 µm seat gap variation limit and a 25 µm/N limit on spread under separate 1 N loads. These are exploratory example settings. Set the two seat limits for the application.

Choose **Generate designs**. In the preview the two moving seats are gold. The two blades from each grounded post resist motion across its stack. The blade between the seat and the central rail tongue takes up the lateral offset. The beam and outline use the same oblique blade endpoints, full-width landings and free lengths. Ground is continuous with the base. The nominal outline mirrors the left half to avoid a 0.0000001 mm grid rounding difference between sides. The full plate solve still permits asymmetric motion. The thickness perturbation adds 0.01 mm to a single seat guide and preserves the asymmetry.

The deterministic search uses seed 87. It tries five combinations of seat guide thickness, axial link length, link thickness and rail guide thickness over feasible inclinations, then varies angle and rail guides. **Paired stack seats** can require either type or compare them. For the paired transmission, comparison retains a direct control for a shortlisted guided design, including when that control fails the motion limit. The earlier paired example and projects without this setting default to direct seats.

The transverse limit now measures the relative motion at the centers of the two actual contact faces. The beam calculation accounts for seat rotation between a node and its contact point. The plate calculation interpolates quadratic boundary motion. Results JSON keeps the earlier pad value in `side_um` and adds `face_side_um`. Both values must agree between meshes within the existing relative or absolute tolerance. The axial load model still uses distributed pads behind the faces.

## Matched comparison

Select **View direct seats** or **View guided seats** to switch in place. Run a plate cross-check on each. Both designs have stacks at 62.1° from travel, two rail guide rows of length 42.672 mm and thickness 0.837 mm. Adding 8.5 mm seats with 8 × 0.25 mm guide blades and 6 × 0.2 mm axial links moves the stack pockets outward and changes the crosshead. Plate dimensions, actuator properties, angle and rail guide dimensions stay fixed. These are the converged linear plate estimates.

| Layout | Mean rail travel (µm) | Larger absolute force change (N) | Max transverse motion (µm) | Max gap variation (µm) | Cross stiffness ratio | Loaded spread (µm/N) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Direct | 42.60 | 1.05 | 37.61 | 0.002 | 77.63 | 15.51 |
| Guided | 41.89 | 3.90 | 0.040 | 0.090 | 20.93 | 14.97 |
| Guided, B stroke reduced by 5% | 40.84 | 4.48 | 0.047 | 0.108 | 20.93 | 14.97 |

For the third row, keep the pattern fixed and pass the same specification with `mismatch_pct=5` to `stage_check.isolated_check`. In the plate model, tilt rises from essentially zero to 24.8 µrad. A and B have force increments of 4.48 and 3.11 N. In the UI **Unequal stroke sensitivity** is a separate nonlinear beam comparison on the current design. It compares the requested stroke loss to equal strokes, or to 5% if the request uses equal strokes. This diagnostic does not change ranking.

The guided beam estimate is 40.33 µm travel and 0.377 µm transverse motion, compared with 42.28 and 37.21 µm for direct seats. Both models support a large improvement and both put guided motion below 2 µm. Their disagreement on the residual is too large to specify it to nanometer precision. The improved isolation also costs drive force and cross stiffness. The axial spring and linear plate assumptions leave preload stress, side forces, contact, fatigue, buckling, assembly and wire-cut access unresolved.

## Other trials and limits

A 3× request with the same envelope and seat limits had no passing beam candidate. A 1.5× trial gave a beam match but its first plate check failed refinement. Retain the mesh check and inspect the next candidates. No general gain or tolerance guarantee follows from the 2× case.

A separate scratch experiment used a pivoted crank on each side. The stack acted tangentially below a pivot and a vertical output link joined the crank to the rail. With a 10 mm input radius, 20 mm output arm and 68° stack, direct mounting produced approximately 11.9 µm gap variation. Bracing a guided seat improved this. A 68.75° trial with a 10.21 mm input radius, 18.80 mm output arm and 6.37 mm rail gave 37.12 µm plate travel. Gap variation was 1.003 µm nominal and 1.091 µm at 10% mismatch. The beam cross stiffness ratio was only 4.31 against a minimum of 5. This near miss remains outside the generator. The next lever experiment should decouple crank rotation from the actuator and test the rail support stiffness together.

The matched design, seat face measurement, geometry, perturbation and mesh checks are exercised in `tests/flexure_designer_gen3/builder/test_stage_guided_pair.py`, `test_stage_oblique_web.py` and both `test_stage_pair_*.py` modules. The browser test is `scripts/ui_smoke/stage_angles_smoke.py`.
