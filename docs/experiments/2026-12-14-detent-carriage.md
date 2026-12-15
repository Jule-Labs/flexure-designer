# A detent with self-guiding carriages

14–15 December 2026 · Experimental beam study and nominal cut geometry

## Hypothesis

Two vertically separated copies of each V on a rigid shuttle can supply lateral and rotational stiffness without an external slide. Halving sheet depth should preserve the original symmetric force law. Check the unconstrained tangent, motion and nominal cut geometry before treating the mechanism as a candidate. The spring and midpoint linkage remain external.

## Setup

Start in [Self-guiding plate](http://127.0.0.1:8078/builder#detent-plate) with the [original detent](2026-12-14-application-studies.md) targets of 1.25 ± 0.05 mm pitch and 20 ± 2 N peak effort. Keep ±25 N drive and braking and ±1.5 mm travel. The new plate has two rigid 6 mm wide shuttles with 7 mm row spacing, 12 mm between facing edges before assembly, 6 mm end margin and 4 mm frame width. Example limits are 0.4 mm gap, 600 MPa nominal beam stress, 140 mm width and 15 mm maximum sheet depth. The stress limit is a study input, independent of the assumed elastic modulus of 200 GPa.

## Method

The reference pair has a 59.008589 mm span, 2.06316 mm rise, 0.825264 mm blade width and 3.321081 mm reference depth. Each row on each shuttle uses half that depth at the original span. For a span multiplier s, try a depth of 3.321081 s³ / 2 mm. This is a starting estimate from bending stiffness. Run both nonlinear meshes with the resulting dimensions, keeping spring rate and bias fixed at 30.996757 N/mm and 110.27027 N. Test s = 1, 1.3, 1.6 and 2 in order and stop at the first qualifying width. If the user specifies stock, invert the depth expression for one span in the 1–3× range. The user can also check an explicit multiplier. Apply stock limits to the actual depth.

## Mode checks

The in-plane beam model condenses each blade to its attachment, then assembles the shuttle tangent with the moment contribution from the preloaded rigid arms. Rotational stiffness allows lateral relaxation. The check covers both carriage travel ranges, including the stroke endpoints. Finite differences of re-equilibrated blade reactions reproduce the assembled tangent and recover the original vertical force and stiffness after depth scaling.

For a blade-only control without a transverse spring load, at the 1.25 mm pitch and 20 N effort target with 8 mm row spacing and 8 mm shuttle width, the 16- and 32-element meshes gave 106 and 175 stroke samples. The minima were 27.60 and 27.54 kN/mm laterally, and 438.8 and 437.5 kN·mm/rad in relaxed rotation. The point-apex control gave −7.49 and −7.58 kN·mm/rad at 1.534 mm of apex travel. At 10 mm shuttle width, increasing row spacing from 1 to 2 mm raised the refined minimum rotational stiffness from −9.44 to +13.50 kN·mm/rad.

## Profile checks

The 1.25 mm pitch and 20 N case at 1.6× span gave a 108.41 × 52.13 mm plate with one exterior and seven closed cut windows. The refined mesh gave a minimum 4.437 mm gap between a shuttle and the horizontal frame rail at 1.248 mm of absolute output travel, across 42 poses including the as-cut pose and both stroke endpoints. At the reference span, reducing the frame margin from 6 to 1.5 mm preserved all seven windows and produced shuttle-to-frame contact at the stroke endpoint. The check interpolates the in-plane blade centrelines and includes their thickness. It covers the plate geometry on the sampled symmetric path with ideal rigid mounts, shuttles and frame.

## Installed spring and stress checks

The plate screen assumes the spring is pinned at the midpoint of each facing edge. At the symmetric equilibrium the pins lie on one vertical line. Lateral offset and rotation reduce stiffness under compression. For spring thrust P, length L and pin distance e from each shuttle centre, subtract the conservative quadratic form 2P/L (dx − e dθ)² + Pe dθ² from each shuttle in its local coordinates. The bound uses the largest sampled thrust and shortest sampled pin spacing, with (a − b)² ≤ 2(a² + b²) for relative lateral pin displacement. A finite difference test uses the actual distance between moving pins. Failing this bound can reject a stable assembly. The linkage applies an ideal vertical drive through the centres.

Across the swept apex ranges, take the largest absolute axial plus extreme bending stress in a single element at a single position. Also compare the maximum compressive stress with π² E d²/(3L²) for leaf length L and sheet depth d, an optimistic fixed-end out-of-plane Euler estimate. Reaching that estimate blocks export. Passing it leaves out-of-plane stability unresolved. The 110 mm span, 0.506465 mm sheet regression in `test_detent_plate.py` stayed below 600 MPa yet exceeded this estimate. Checking the in-plane modes alone had missed it.

## Results

| Span multiplier | Plate width × depth (mm) | Peak stress, 16 / 32 elements (MPa) | 32-element step (mm) | Peak out / return (N) |
| --- | ---: | ---: | ---: | ---: |
| 1 | 73.01 × 1.661 | 1383.7 / 1375.9 | 1.2486 | 19.94 / 19.71 |
| 1.3 | 90.71 × 3.648 | 819.7 / 815.1 | 1.2481 | 20.11 / 19.66 |
| 1.6 | 108.41 × 6.802 | 541.5 / 538.4 | 1.2479 | 20.20 / 19.63 |
| 1.61541, specified sheet | 109.32 × 7.000 | 531.2 / 528.2 | 1.2479 | 20.20 / 19.63 |

The first two widths miss the example stress limit. At 1.6× the refined mesh gave a minimum lateral stiffness bound of 70.54 kN/mm and a relaxed rotation bound of 860.74 N·m/rad. A 64-element check of this same geometry gave 1.24754 mm pitch, 20.091 / 19.700 N, 537.68 MPa and a 4.437 mm minimum gap. The routine meshes disagree on relative energy ranking. The interface retains the warning.

With a 540 MPa limit at 1.6×, the refined mesh alone would pass and the initial mesh blocks export. With 1.2 mm row spacing and 10 mm shuttle width at the original span, the rotation check fails even at a 0.2 mm required gap. The 7 mm stock example retains all three local minima. Reopening its exact multiplier and reference reproduces the same nominal contours.

## Analysis and limitations

Spacing the two attachment rows provides rotational support. Longer leaves reduce curvature for similar stroke and increased depth recovers the required effort. The resulting plate occupies more space. The profile joins each shuttle to the frame with four leaves. The cut geometry does not include spring seats, mounting holes, averaging linkage, machining allowances or threading holes. Only the unloaded outline goes into DXF. Assembly, flexible frame motion, stress concentrations, dynamic capture, fatigue, three-dimensional stability and continuous clearance remain unverified. A physical linkage and spring installation are the next comparison.

## Reproduction

```sh
uv run pytest -q -o addopts="" tests/flexure_designer_gen3/builder/test_detent*.py
STUDIO_BASE=http://127.0.0.1:8078 uv run python scripts/ui_smoke/force_detent_plate_smoke.py
STUDIO_BASE=http://127.0.0.1:8078 uv run python scripts/ui_smoke/force_detent_smoke.py
```

For the extra refinement use `_solve` with span 94.413742 mm, equivalent depth 13.603148 mm and 64 elements, followed by `detent_plate._screen` with the default layout. The equivalent depth combines the two rows. The actual sheet is 6.801574 mm.
