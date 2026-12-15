# 2026-12-14 — Rotating folded arms and paired piezo stacks

Experimental · Stage generator, nonlinear beams, plane stress

## Hypothesis

A change in resting orientation could change the force and stiffness of an existing reducer. A pair of independently loaded seats inclined toward one another could also produce amplification on a common translating face. The industrial reference suggested the second experiment. Neither the dimensions nor the internal mechanism of that reference are assumed.

## Reproduce

Open [Explore arm angles](http://127.0.0.1:8078/stage?example=angledArms) or [Explore paired piezos](http://127.0.0.1:8078/stage?example=inclinedPair). Generate designs and use **Compare** and **Run plate cross-check**. **Set angles** pins the input and return inclinations of folded arms. For **Paired piezos**, **Use stack angle** pins the angle measured from the direction of output travel. **Automatic** with a piezo and **Explore angles** allows competition with single-stack layouts when guidance permits.

Search uses seed 87 and the same bounded selection and screening as [stage evolution](2026-12-14-stage-evolution.md). Folded stages try independent and joint angle perturbations on two selected parents and then refine the best with 1° steps. The manual range is ±12°. Positive angles move the outer tips toward the moving rail. Arms remain mirrored across branches and repeat across banks. Vertical webs meet flat landings on the inclined arms. Collision and web length checks can rule out a requested angle. The paired search samples 0° through 75°, the requested seed and an ideal projection estimate, then varies angle and guide dimensions. An angle change by itself does not count as a new topology.

## Folded reducer

Use a 130 × 52 × 4 mm spring steel plate with a 1 mm imposed input, 15:1 target and 25 µm/N maximum loaded spread. Keep the end guides, pivots, guide dimensions and web widths fixed. The following are the fine linear plate estimates for the same pattern with different arm inclinations. Both passed refinement and the configured limits.

| Input / return | Ratio | Mean travel (µm) | Force (N) | Cross stiffness ratio | Bow (µm) | Loaded spread (µm/N) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0° / 0° | 14.773 | 67.69 | 2.722 | 6.67 | 0.146 | 21.88 |
| +4° / 0° | 14.852 | 67.33 | 1.727 | 7.73 | 0.126 | 22.07 |

The plate force fell by 36.6% and loaded spread rose by about 0.9%. Nonlinear beam force also fell, from 3.16 to 1.88 N. The beam stress proxy went from 512 to 296 MPa. The plate check does not verify local stress. In the opposite direction, −4° / +4° exceeded the 5 N and 750 MPa beam limits. The matched pattern is in `test_stage_angles.py`.

## Paired actuator test

Use 130 × 60 × 4 mm stock, two 30 × 6 mm stacks, each with 20 µm free expansion, 40,000 N/mm stiffness and an assumed 20 N preload. The 2× example limits loaded spread to 25 µm/N and incremental force to 100 N per stack. For the controlled comparison use `Pattern("inclined", 29.789, 0.588, stack_angle=angle)` with `stage_check.isolated_check`. These are the winning guide dimensions, with rows at 46 and 52 mm from the base. The moving seat height and base seat position change to fit the same actuators. Both meshes agreed for all five cases. The 0° and 45° controls miss the 2× target.

| Angle from travel | B stroke loss | Mean travel (µm) | Force change A / B (N) | Maximum transverse seat motion (µm) | Tilt (µrad) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0° | 0% | 20.00 | 0.236 / 0.236 | 0.001 | ≈0 |
| 45° | 0% | 28.26 | 0.472 / 0.472 | 19.98 | ≈0 |
| 60° | 0% | 39.89 | 0.943 / 0.943 | 34.52 | ≈0 |
| 60.85° | 0% | 40.94 | 0.993 / 0.993 | 35.72 | ≈0 |
| 60.85° | 5% | 39.91 | 1.391 / 0.546 | 35.28 | 26.76 |

The two forces are solved together. Each free stroke equals its projected seat extension plus its force change divided by stack stiffness. Gain uses mean achieved extension. Reversing the stroke checks residual compression on each stack. An optional limit on the magnitude of transverse seat motion applies to both actuators. A 10 µm limit excludes the high-gain examples above. The displayed signed transverse directions are perpendicular to each local actuator axis.

## Checks and limitations

- An early comparison moved the lower guide with the actuator seat, changing the rail restraint. Both guide elevations are now fixed for the two-row comparison. A second issue at steep angles left part of the modeled seat stem outside the material. The revised backing continues the stem into the plate. Tests cover the centerlines through 75°.
- Independent left and right meshes introduced enough numerical asymmetry to fail the separate central load spread check in some symmetric plates. The paired solver now reflects a half mesh on symmetric outlines, welds centerline nodes and solves the whole plate with independent loads. The same refinement tolerances apply. The 5% case exercises asymmetric response.
- High gain comes with large motion across the stack axis even when opposing lateral forces balance. These axial spring models assume fixed load directions, balanced preload and continuous contact. They omit transverse stack stiffness, preload stress, friction, seat articulation and contact loss during travel. The reported displacement is a demand on the seat system. Physical viability requires a way to accommodate it and further verification.
- The plate model uses linear plane stress. The three 1 N payload probes have the actuators unloaded. The geometry is a simulation concept. Wire access, corner radii, actual stack mounting and full-travel clearance remain open.
- Regression coverage lives in `tests/flexure_designer_gen3/builder/test_stage*.py` and `scripts/ui_smoke/stage_angles_smoke.py`. The two browser examples expose the same choices and reported values through project and results JSON.
