# Generating a flexure from plate and motion constraints

## Question

Can Studio select both ports, both pivots, a topology, the internal lever split and the stock section without loading an example or requiring support coordinates? Can the same search preserve user-placed motion ports?

## Setup

Start from an empty 130 × 52 mm plate. Use positive Y input at 1 mm, spring steel and wire EDM. Target either 15:1 or 10:1 with 10% tolerance, 5 N input limit, maximum lateral drift 5%, stress limit 750 MPa and cross-axis and Z stiffness floors of 5× and 0.5× travel stiffness. Use default corner holes. The request to **Design for me** contains no points, arm sizes or topology. Keep the first beam candidate and require both the finite-stroke beam and the two-mesh slotted plate checks to pass. Separately test automatic support selection with both ports and holes fixed.

## Results

| Target | Layouts tried | Sizes tried | First output arm | Beam at stroke | Plate ratio | Input force | Drift | Z / travel |
|---|---|---|---|---|---|---|---|---|
| 15:1 | 18 | 173 | 3.216 mm | 14.8299 | 15.1279 | 0.961 N | 4.06% | 0.629 |
| 10:1 | 18 | 199 | 5.164 mm | 9.9403 | 10.0824 | 1.278 N | 4.47% | 0.648 |

Both winners were folded two-lever reducers with 0.5 mm hinges and 3 mm stock. The first 15:1 solution used input (101.4, 19), output (117, 34), A (26.255, 13) and B (58.7824, 38). Its active mechanism bounding rectangle was 2,354 mm². The stock still covers 6,760 mm². Both cases passed full verification, including geometry. The Z direction remains softer than the travel direction. The result is a model prediction under no external output load. It has no physical calibration or fatigue qualification.

The fixed-port browser trial placed the two motion ports by clicking the plate in either order. The results preserved the clicked coordinates and displayed different support arrangements. Selecting an alternative, saving, reloading and transferring the selected geometry to Builder retained the same anchors. An initial handoff exposed a missing reflection flag in Builder's outline request. The final test checked that the mirrored first arm ends at the actual input coordinate.

## Rejected trial

An initial search also shortened the second pivot from 4 to 3 mm. At 15:1 that candidate had a beam estimate of 14.66 and a plate ratio of 57.09. The corresponding 10:1 trial gave 9.88 and 47.66 respectively. The 4 mm wide arm then came within 1 mm of the support center, inside the 1.5 mm clamp patch used in the plate solver. This boundary condition can restrain the moving arm. The search now refines supports laterally, retaining the original hinge lengths, and the point resolver rejects offsets of 3.5 mm or less before sizing. The full acceptance thresholds are unchanged.

## Reproduction and limits

Run the Studio route test `test_automatic_folds_require_only_targets_and_can_verify_and_export` for the blank 15:1 case. The tests in `test_synthesis.py` exercise constrained inputs, stock holes and alternative selection. This is a bounded numerical search over supported families. The active footprint helps compare feasible layouts on the same stock. A poor shortlist does not rule out a better unsampled layout.
