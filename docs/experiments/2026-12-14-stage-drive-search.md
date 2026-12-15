# Search for rotational stiffness with paired drives

14 December 2026 · Investigation

## Hypothesis

The [reflected crank study](2026-12-14-stage-rotation.md) predicted better moment resistance with outward-facing stacks. Test whether a search for minimum rotational stiffness can select the drive direction and adjust connection spacing with the existing gain, load spread and seat limits. Compare both models on matched reversals at 2× and 3×. A candidate missing any available requirement or failing mesh convergence remains provisional.

## Setup

Start with the paired crank study's 130 × 60 × 4 mm spring steel plate, 30 × 6 mm stacks, 20 µm free stroke, 40,000 N/mm stack stiffness and 20 N assumed balanced preload. Add a 1,500 N·m/rad minimum in-plane rotational stiffness. Keep the 10% gain tolerance, 1 µm bow, 25 µm/N peak-to-peak loaded spread, 1 µm seat gap variation, 2 µm transverse seat motion and 100 N incremental force limits. These are exploratory targets. Search uses seed 87 and four generations for these examples.

Both solvers apply equal and opposite vertical unit loads at 1/8 and 7/8 of the rail span in the local frame. The beam uses nodal forces and the plate uses 1.6 mm wide patches. With load separation d and differential displacement Δ in mm, stiffness is 0.001 d²/Δ in N·m/rad. Measure Δ with the same weights that distribute the loads. Both solvers use the unloaded linear stiffness about the undeformed state. External drives are free. For internal piezos, hold the command constant and include finite axial spring stiffness by superposition. Loaded spread remains a separate free-drive check. The new stiffness minimum defaults to zero and the plate convergence test includes stiffness even when this minimum is disabled.

The generator can choose a shared center spine or outer walls. An outward design replaces the two outer wall beams with a common 10 mm spine and transverse connections. Its nominal outline matches the previously reflected plate. Search can reverse both branches, swap guided straight links and pivoted levers, change lever lengths and translate the actuator pockets and pivot supports. The last step samples offsets of −2, −0.5, 0.5 and 1.5 mm on up to three leaders per direction. Geometry checks reject infeasible offsets. Existing projects default to inward cranks. The best crank can retain a matched opposite-direction result even when the latter fails a limit.

## Results

Use **Generate designs**, then **Run plate cross-check**. The first two examples select the transmission, angle, seat type and drive direction automatically. The next two require guided pivoted levers while allowing either direction. All four leading designs used outward drives. They passed the nonlinear beam motion checks, stiffness screen and available linear plate limits on agreeing meshes.

| Search | Tried | Angle | Link spacing (mm) | Beam stiffness (N·m/rad) | Plate stiffness (N·m/rad) | Plate travel (µm) | Bow (µm) | Spread (µm/N) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Automatic 2×](http://127.0.0.1:8078/stage?example=autoRail) | 505 | 69° | 126.3 | 2,480 | 3,211 | 40.45 | 0.546 | 15.90 |
| [Automatic 3×](http://127.0.0.1:8078/stage?example=autoRail3) | 598 | 60° | 126.2 | 1,722 | 2,253 | 60.50 | 0.351 | 20.10 |
| [Cranks 2×](http://127.0.0.1:8078/stage?example=railStiffness) | 74 | 67° fixed | 124.9 | 2,567 | 3,403 | 40.45 | 0.506 | 15.56 |
| [Cranks 3×](http://127.0.0.1:8078/stage?example=railStiffness3) | 263 | 60° | 126.2 | 1,724 | 2,253 | 60.45 | 0.350 | 20.10 |

For the last two rows choose **View inward drive** and check the same arm lengths. The matched inward plates converged at 322 and 286 N·m/rad, respectively, and missed the minimum. The outward change increases rotational stiffness by 10.6× and 7.9× in these two matched comparisons. It also changes the load path into the base. The previous [rotation experiment](2026-12-14-stage-rotation.md) describes the separate stroke mismatch tradeoff.

## Limitations and reproduction

The beam screen underestimated the four leaders' rotational stiffness by about 23–25% of the plate estimate. A tighter requirement could exclude promising designs before plate verification. Search is bounded by the implemented families, symmetry, sampling and shortlist size. Preload stress, contact, off-axis piezo forces, buckling, fatigue and cut access remain unverified. A reference sent to Freeform is a visual tracing aid only. Freeform evaluates its editable primitives independently.

Run the stage tests in `tests/flexure_designer_gen3/builder/test_stage*.py`. The analytical column test checks units and individual spring contributions. The 2× plate regression reproduces the earlier inward result and tests rejection when only rotational stiffness disagrees. With the local server running, `scripts/ui_smoke/stage_rotation_smoke.py` checks the matched comparison, Freeform reference, restored result and plate estimate.
