# Four fixed points and a compact lever return

## Question

Can a 180° fold reduce the stock envelope of both Studio reducers while keeping the 1 mm drive and the same performance limits? Earlier compact cascades used shorter strokes, sometimes with a 0.2 mm coupler.

## Method

Compare against the [straight presets](2026-12-13-fixed-interfaces.md) at the same targets, process and material. Use a 0.4 mm coupler, 6 and 4 mm pivots, 15 mm between the two lever centerlines and a uniform spring-steel plate. Require positive transfer within 10%, drive force at most 5 N, lateral drift at most 5% of output travel, stress at most 750 MPa, cross/travel stiffness at least 5 and Z/travel at least 0.5. Reject frame expansion, unavailable checks and geometry failures. Check both the nonlinear beam model at stroke and the small-displacement, in-plane slotted plate with two mesh densities.

Both new examples use a 130 × 52 mm plate. From the lower-left corner, A is (109, 13), B is (69, 38), input is (39, 19) and output is (13, 34) in mm. The levers overlap in X on different Y levels. The vertical coupler is on the right, and both motion ports are on the left. The two examples share all four points. Moving from the straight references to the new presets changes mounting and port locations.

## Results

| Target | Hinge / depth (mm) | First output arm (mm) | Beam ratio | Plate, coarse | Plate, fine | Input (N) | Drift | Stress (MPa) | Z / travel |
|---|---|---|---|---|---|---|---|---|---|
| 15:1 | 0.50 / 3 | 3.82 | 14.8117 | 15.0823 | 15.0792 | 1.105 | 4.20% | 353 | 0.701 |
| 10:1 | 0.40 / 3 | 6.00 | 9.8938 | 9.9978 | 9.9963 | 0.997 | 4.04% | 352 | 0.547 |

Both passed the model checks. Stock area changes from 17,500 to 6,760 mm², a 61.4% reduction. This compares two complete layouts including frame margins and changed arm lengths. It does not isolate the effect of folding. The plate ratio is linear and describes small motions. Both examples are softer in Z than along travel. A 1× Z floor would reject these specific selections.

## What limited the footprint

Shortening the second lever can increase lateral drift even if the transfer ratio remains close to target. One 1 mm trial with a 27 mm output arm, 55 mm first input, 50 mm pivot offset, 8.25 mm first output and 0.5 × 4 mm hinges reached 14.94:1 in the beam model but drifted 9.47%. The presets keep a 56 mm final arm. The discrete search is bounded and gives no global optimality guarantee.

Use the folded example selector or run the two parameterized cases in `test_folded_presets_verify_meshes_and_export_exact_plate`. Results are simulation predictions with clamped supports and no output load. Bolt preload, fixture compliance and fatigue life remain unverified. Measure an actual part before relying on predicted performance.

## Saved 15:1 example

Open the [folded 15:1 preset](http://127.0.0.1:8078/studio?example=folded15) to repeat the sizing and verification. After the model passes, use Studio to export the nominal SVG outline or millimetre DXF.
