# Connected stages with a full-width moving face

14 December 2026 · Experimental generator and simulation checks. Physical validation remains open.

[Moving stage](http://127.0.0.1:8078/stage) · [Earlier moving-rail probe](2026-12-14-moving-rail.md)

![Generated mirrored stage and moving-face estimates](artifacts/2026-12-14-connected-stage/stage.png)

## Hypothesis

A pair of folded two-lever drives can share a guided moving rail and a continuous support frame. Blades near the ends should reduce deflection under an eccentric load. The [first probe](2026-12-14-moving-rail.md) used separate clamps at the roots and found large stiffness penalties when it extended the output. The new comparison uses one connected plate and clamps only the base edge. The generator chooses the drive pad location. This changes the interfaces from the original point sketch.

## Setup and method

Run **Design a stage** at `/stage`, keep **End-guided reducer · 15:1** and choose **Generate designs**. Spring steel, 130 × 52 × 4 mm, full lower edge fixed, 1 mm drive away from the base. Target 15:1 ±10%, maximum 5 N and 5% drift, minimum cross and Z stiffness ratios 5 and 0.5. The example uses a 0.2 mm minimum web and screens for 750 MPa beam stress, 100 µrad tilt, 1 µm bow and 25 µm/N loaded spread. The last three are exploratory settings.

The linear beam screen uses seed 87 and two generations of offspring. It tried 183 patterns and evaluated four distinct finalists at nonlinear stroke. Two mirrored layouts passed beam limits. Both single-branch finalists missed limits. **Run plate cross-check** on the first result for the continuum comparison below. The face is sampled at nine positions. Each of three separate 1 N loads acts at 12.5%, 50% or 87.5% of the span, with the input free and the stage initially undeformed. Spread is the worst difference between maximum and minimum travel over the face. The two plate meshes must agree on each load spread within 5% or 0.001 µm/N, whichever is larger.

## Results

The selected pattern is `Pattern("mirror", 25.44, 0.45, 2, 7.78, 15.99, 0.22, 0.2, 0.26, 0.32)`. To reproduce the comparison call `stage_check.isolated_check(StageSpec(max_spread=25), pattern)` with that pattern and with `dataclasses.replace(pattern, end_web=0)`. The latter changes the supporting ledge and rail ends while keeping the main guide and lever dimensions fixed.

| Model | Reduction | Force N | Drift % | Cross ratio | Unloaded bow µm | Worst spread µm/N |
|---|---:|---:|---:|---:|---:|---:|
| Beam, inner guides | 15.151 | 3.212 | ≈0 | 8.38 | ≈0 | 31.79 |
| Beam, added end guides | 14.851 | 3.253 | 0.0024 | 8.14 | 0.306 | 22.49 |
| Plate, inner guides | 14.176 | 2.810 | 0.0015 | 5.13 | 0.005 | 27.22 |
| Plate, added end guides | 14.807 | 2.835 | 0.0186 | 6.42 | 0.049 | 22.25 |

Both plates met mesh refinement criteria. End guides reduced the predicted worst spread by 18% and increased unloaded bow. The selected plate averaged 67.54 µm travel. Its center load gave 0.165 µm/N spread. The two offset loads gave 22.247 and 22.249 µm/N. A 20 µm/N requirement would reject this design. A preliminary trial with thicker end blades lowered spread to 17.34 µm/N but exceeded 1 µm bow and failed mesh agreement on the face shape.

The selected beam's peak stress estimate was 524 MPa and Z stiffness ratio was 0.672. Thickening just one input link by 0.01 mm raised predicted beam drift from 0.0024% to 0.151% and produced −5.22 µrad tilt. This is one perturbation. Near-zero drift on the symmetric nominal design gives little information about tolerances.

## Internal stack

The piezo examples assume 10 × 6 mm in-plane stack dimensions, 20 µm free stroke, 40,000 N/mm stiffness and 20 N balanced preload. The reaction seat connects to the base and can deflect. The plate estimated 19.88 µm travel on the direct guide and 1.41 µm on the 15:1 reducer. Both met numerical refinement criteria. On the direct guide the beam predicted 2.62 N incremental force and the plate predicted 4.80 N. With only 4 N preload the beam therefore predicts positive compression during contraction while the linear plate predicts loss of contact. The plate check flags that case. Neither calculation solves unilateral contact or the prestressed assembly.

## Limits and next experiment

This is bounded search within guide and reducer families. The geometry is nominal with square corners. The beam uses a rail centerline and the linear plane-stress plate samples the outer face. Mesh agreement covers the linear calculation only. Plate stress, full-stroke clearance, out-of-plane deformation, preload, actuator side loads and cut radii still need verification. The stage workflow offers project and analysis JSON only. The next comparison should apply a payload with the actuator engaged and include the actual mounting and seat geometry.
