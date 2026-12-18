# A one-piece three-position indexer

15 December 2026 · Implemented and checked in simulation · Hardware untested

## Hypothesis

Two opposing, bistable, self-guided cells connected in series can produce three distinct output levels without installing a spring or a midpoint drive. The intermediate frame is a physical link. The load, available gap and stability of that frame matter. An extra internal equilibrium may share the centre output position, so count configurations and output positions separately.

## Controls

Compare an open moving frame, an internal instability, a blocked stroke and opposite controlled moves. Check the contoured blank under finite motion independently of the reduced beam prediction. Track sheet size, effort in both directions and exposed machining uncertainties.

## Outline

The fixed rectangular frame seats the four A leaves on shoulders across the side clearance. The A shuttle and its crossbar carry the B mounts on two moving rails. A lower tie closes that moving frame to carry the transverse leaf forces. The output ends in a square drive land with its center 10.50 mm below the midpoint of the nominal B tip rows.

The reference 32-segment wave profile yields one 101.54 × 85.64 mm blank with eight cut windows. The minimum gap across 293 reduced-model poses is 1.57 mm between the moving crossbar and the B output shuttle at −2.00 mm output travel. The clearance check includes each leaf and nearby rail or shuttle with an allowance at its welded seats. Overshooting the stroke in the synthetic controls produces contact with the lower tie, outer frame or crossbar as expected.

The thickness-graded gmsh smoke check generated 13,370 triangles from the nominal outline at two elements across the leaves. The triangle areas sum to the profile area within 5 × 10⁻¹² mm².

## Plate solver controls with the smaller drive patch

The planar continuum model uses quadratic triangles on the nominal cut blank, with geometrically nonlinear St Venant–Kirchhoff plane stress. Both outside edges are clamped. A 0.75 mm radius output land is driven vertically and can translate horizontally. The 3 mm sheet uses a 200 GPa modulus and Poisson ratio of 0.3. Each direction starts at the same undeformed equilibrium. The continuation checks the free tangent for positive stiffness and reduces the increment when the new equilibrium departs from its branch predictor.

The 101.54 × 85.64 mm default blank reached ±2.2 mm at both mesh resolutions. The coarse mesh had 13,003 nodes and 5,290 elements, and the finer one had 29,207 nodes and 12,490 elements. The two sweeps took about 25 and 68 seconds respectively when run concurrently. At 0.2 mm sample spacing, downward effort peaked at 7.782 and 7.785 N, and upward effort peaked at 7.300 and 7.308 N. The maximum difference between sampled forces was 0.017 N. On both meshes, the outer zero-force states with positive output tangent fell between 1.8 and 2.0 mm travel magnitude in each direction. The maximum free-node force residual was 2.1 µN.

The energy-weighted 95th percentile of sampled Cauchy von Mises stress peaked at 493.6 and 494.7 MPa. The raw sampled maximum rose from 531.4 to 572.8 MPa with refinement. The corner and land stress concentrations still depend on the mesh and the as-cut contour. These sweeps assess the in-plane, displacement-controlled path under elastic material behavior. Physical contact, out-of-plane stability and machining effects remain unverified.

Element controls recover zero stress under rigid motion, reproduce a uniform uniaxial plane-stress state, match the existing linear T6 tangent at rest and match an independent finite difference away from rest. The small-deflection clamped-strip force matches beam theory within 0.1% for the tested mesh. Its force then rises above the linear prediction as travel stretches the strip.

## Finished leaf width sensitivity

The 16-segment reduced model was re-solved after applying the same total finished-width change to every leaf. The stock, centreline geometry and material inputs were held fixed. Each case repeats the step, effort, hold, stress, stability and clearance checks.

At −0.015 mm, the default 0.30573 mm leaves became 0.29073 mm wide. The model gave a 2.015 mm step, 7.05 N effort, 2.05 N hold and 568.5 MPa peak beam stress. The case met the brief. At +0.015 mm, the result was a 1.983 mm step, 9.06 N effort, 2.34 N hold and 612.9 MPa peak beam stress. The thicker case exceeded the 600 MPa stress limit. These deterministic cases capture sensitivity to a common width bias. The actual width distribution depends on the cut.

## Workshop handoff

The nominal workshop ZIP rebuilds the exact cut profile from the report geometry and records the model evidence included in the export. The A4 drawing marks the outside clamp edges, moving fork, fragile leaves and vertical drive at the output land. Each cut window has an illustrative threading centre in its waste with the distance to the nearest cut edge. The DXF contains the outer and inner cut contours only.

DXF re-import matched the original rings in millimetres for both fork variants. The checklist and two-column force template describe two displacement-controlled legs that each start in the unloaded as-cut configuration. The template runs from negative to positive model pitch, with downward travel and downward force recorded as positive.

## Model and interpretation

Howell, *Compliant Mechanisms* (2001), chapter 11, especially p. 359, motivates checking equilibrium and stability through the force and energy landscape. Lobontiu, *Compliant Mechanisms: Design of Flexure Hinges*, 2nd edition, §3.1.1.1, p. 74, gives a useful series-compliance reference. The following finite-motion arrangement and results come from this project.

Take down as positive. Call the frame drop a and the output rise relative to that frame z. The drive sees y = a − z. At fixed y, the derivative of the sum of the two cell energies along the internal motion is f(a) + f(z). Balance requires this sum to vanish. The internal tangent must stay positive. At the unloaded centre the output stiffness is half the cell stiffness. At an outer rest the two different local compliances add. The tests compare the solved force to independently differentiated energy, and the relaxed rotational tangent to an independent potential-energy perturbation.

The upper and lower cells can each have two unloaded equilibria. There are four combinations but three distinct vertical readouts. Both cells switched gives the second centre in the idealised calculation. Its accessibility, plate equilibrium and capture are unknown. Only the two paths starting in the cut configuration are checked on the actual outline. An outer stop is a force equilibrium, not a hard end stop. An ideal position-controlled drive must also brake. No hysteresis loss is inferred from the energy barrier.

The reduced calculation uses 16 and 32 corotational elements per leaf and identical mirrored cells. It checks the passive root, held internal modes, translations, free rotations including the signed drive load and frame offset, stress, a column estimate and sampled gaps. Removing the small designed crown on the S-curve destabilises an internal mode. Reducing the row spacing can lose rotational stiffness. The free tangent, force extrema and stable outer roots matter even when the shape looks plausible.

## Whole-outline comparison used in the app

Here the driven radius is 1.5 mm for the example pad. Each mesh resolves 23 requested positions per direction, from rest through 2.2 mm in 0.1 mm increments. The two legs restart at zero. Cubic Hermite interpolation uses force and the condensed tangent. Direct force observations on both sides of the barrier and past the outer root are required. Both meshes must meet each target. Mesh differences relative to the fine result are limited to 5% for step and forces and 10% for both stress measures. These are screening thresholds. Raw peak stress at a sharp transition can keep changing with refinement.

The shared brief uses 2 ± 0.1 mm per side, 8 ± 1.2 N peak push, at least 1 N return effort, a 125 × 110 × 3 mm blank, a 0.25 mm minimum leaf, a 0.5 mm sampled clearance and an illustrative 600 MPa stress limit. The table gives refined plate values in up / down order.

| Layout | Step (mm) | Push (N) | Return (N) | Nominal outcome |
|---|---|---|---|---|
| S-curve | 1.948 / 1.992 | 7.31 / 7.80 | 1.56 / 2.04 | Meets brief |
| Gentle bend | 1.923 / 1.989 | 7.22 / 7.79 | 0.81 / 1.34 | Upper stop releases too easily |
| High shoulder | 1.924 / 1.988 | 7.10 / 7.76 | 1.14 / 1.83 | Meets brief |
| Wider leaves | 1.957 / 1.987 | 7.64 / 7.97 | 1.46 / 1.79 | Meets brief |
| Open frame | Upper rest missing | — | — | Both meshes fail to recover the upper rest in the sweep |

The open frame retains the same beams as the S-curve. Its rails can spread when the transverse tie is absent. The beam calculation cannot detect this. That is a useful reason to keep the independent continuum test in the export path.

## Designing around the cut

The first wider case used 11 mm rails, 12 mm row pitch and 69.2386 mm span. At a uniform +0.015 mm width error its reduced calculation passed, but the fine plate returned only 0.944 N at the upper stop and stepped 1.892 mm. At −0.015 mm the upper push was 6.618 N. A 15 mm rail trial with 9 mm row spacing lost free rotational stiffness at the thinner limit in the reduced model and exceeded the finer mesh budget. The selected design uses 14 mm rails, 10 mm row spacing and 68.66 mm span. The stiffer moving frame reduces the directional difference. The 121.660 × 97.744 mm blank uses more material than the compact design.

| Leaf (mm) | Fine nodes | Step ↑ / ↓ (mm) | Push ↑ / ↓ (N) | Return ↑ / ↓ (N) | Sampled peak (MPa) |
|---|---:|---|---|---|---:|
| 0.347 | 33,513 | 1.985 / 2.009 | 6.99 / 7.26 | 1.55 / 1.80 | 445.6 |
| 0.362 | 30,813 | 1.957 / 1.987 | 7.64 / 7.97 | 1.46 / 1.79 | 453.1 |
| 0.377 | 27,983 | 1.925 / 1.962 | 8.27 / 8.70 | 1.30 / 1.72 | 461.4 |

When a width allowance is part of the brief, the server requires the two reduced endpoint checks and whole-plate evidence at all three widths before download. This samples a common finished-width bias. It does not bound every intermediate value, independent errors, surface damage or crown variation. The wide example's crown is only about 17 µm. A process that cannot preserve that shape needs separate study. Each finished part needs its own material, stock, fixture, corner and motion review.

## Reproduction

From the repository root, use `uv run python scripts/benchmark_indexer.py wave`. Replace `wave` with `soft`, `arch`, `open` or `wide`. For the two additional width cases use `wide --bias -0.015` and `wide --bias 0.015`. Add `--save` only to replace the bundled traces. The server verifies the exact design dimensions, normalized outline (point for point within 1.5e-8 mm), drive, stock, material, sweep, the solver source and the mesher code it uses, and re-evaluates the thresholds. A fresh unresolved solver verdict overrides an earlier recorded pass for the server session.

Use `uv run pytest tests/flexure_designer_gen3/builder/test_indexer*.py tests/flexure_designer_gen3/builder/test_plane_motion.py` and `node --test scripts/ui_smoke/indexer_measure_test.js`. With a server running, set `STUDIO_BASE` to its origin for the Chrome scripts `force_indexer_smoke.py` and `start_guide_smoke.py` in `scripts/ui_smoke/`. Set `CHECK_PLATE=1` for live recomputation in the indexer smoke.
