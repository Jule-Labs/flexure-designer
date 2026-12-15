# Rejecting dangling inputs in stage generation

14 December 2026 · Implemented and tested in simulation

## Reproduction

Open the [external 20:1 example](http://127.0.0.1:8078/stage?example=inputSupport) and choose **Generate designs**. The plate is 130 × 80 × 12 mm. The lower edge is fixed and the entire upper edge moves. A 1 mm actuator stroke should produce 50 µm of travel.

The earlier search returned 19.309:1 on a single folded branch. Removing one half of a mirrored transmission left its central input pad hanging from one 0.2 mm web, 4 mm off the load axis. The nonlinear beam model predicted 301.2 µm of transverse motion at that point. The output rail met the specified limits, which did not include input motion.

## Design rules

Adding a local guide was the first idea. That would have left other ways for the search to create the same failure. The generator now checks every driven body before evaluating performance.

- Treat rigid bodies as nodes and physical flexures as edges. Remove one edge at a time and require every drive body to remain connected to the base. This catches a shared downstream hinge even if two flexures meet the input. The actuator provides no structural support. This conservative rule can exclude intentional cantilevers.
- When the search creates a single external branch, it applies the force directly to the lever near the pivot height. The branch has a path through its own pivot and a second through the coupler and return pivot. Mirroring restores the two input links. The original dangling geometry fails validation even if supplied separately.
- Screen external drive motion separately from rail drift. The default allows 5% of the commanded stroke. Setting it to zero disables only the motion limit. Both beam ranking and the open and slotted plate checks use the limit. The plate solver averages displacement over the loaded area. Mesh refinement must agree within 0.1% of the commanded stroke and, when enabled, 5% of the lateral allowance. Using the predicted side motion as the denominator gave unstable percentages for a symmetric input near zero.
- The slotted view marks the drive used by the selected plate. Freeform receives the corresponding anchor. The structural rule applies to generated stages. Subsequent manual edits in Freeform require separate verification.

## Result on the same requirements

The new search chose a direct load at (69, 7.5) mm. The old point was (65, 21.3) mm. The actuator location was free in this search.

| Model | Ratio | Rail travel | Input lateral motion | Drive force |
|---|---:|---:|---:|---:|
| Nonlinear beam | 19.177:1 | 52.15 µm | 15.82 µm | 0.533 N |
| Open plate, linear | 18.872:1 | 52.99 µm | 5.69 µm | 0.517 N |
| Slotted plate, linear | 18.348:1 | 54.50 µm | 5.37 µm | 1.057 N |

Both plate solves passed mesh refinement and the specified limits. The slotted result is near the edge of the 10% ratio tolerance. Beam rail drift is 4.98% against a 5% limit. The beam predicts about 20 mrad of lever rotation at the new drive. An actuator that requires a parallel seat needs a separate angular constraint. The connectivity test alone cannot establish stiffness. Linear plate analysis omits finite rotation, actuator fit and contact.

The regression cases in `test_stage_input_support.py` cover the old pattern, shared hinges, branch changes, angled tips, Freeform anchors, stroke limits and a fresh search through slotted plate verification. `stage_wizard_smoke.py` exercises the same requirements in the browser.
