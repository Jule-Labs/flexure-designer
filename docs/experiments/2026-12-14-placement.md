# Placement guidance near the frame

## Question

The sketch showed an 11 mm frame. Automatic placement also required a 6 mm hinge behind the input, so an input inside the dashed boundary could still trigger a first-pivot error. Can we retain an input 16 mm from the edge and show the available room before the next click?

## Method

Keep the [automatic layout experiment](2026-12-13-automatic-layouts.md) settings for 15:1, including 1 mm Y drive, default holes and 130 × 52 mm stock. Fix the input at (39, 16) and output at (13, 34). Use the usual 6 mm first hinge where possible and allow it to shorten to 4 mm near the frame, retaining clearance beyond the 3.5 mm clamp threshold. Keep the second hinge at 4 mm. Evaluate the top automatic candidate with the existing beam and slotted plate checks.

For live guidance, project the straight, folded and guide support constraints onto the point being placed. Check both placement orders, axis rotations and reflections. A 1:1 guide needs a line after the first click. For a reducer the travel coordinates must differ by more than 5 mm. Use the canvas step of 0.01 mm for strict inequalities.

## Results

The old proposal failed before sizing. The new proposal preserved both ports and placed A at (105.5, 11) and B at (69, 38). Four beam candidates met the limits. The top folded candidate passed verification with 14.56:1 beam reduction, 14.89:1 plate reduction, 0.974 N input force and 4.64% drift. The Z stiffness estimate was 0.67 times travel stiffness. The reducer retained the guide articulation warning. At Y = 15 mm four candidates passed the beam screen. That second case did not undergo plate verification.

The browser trial checked invalid first and second clicks, reversed placement order, accepted and rejected drags, explicit correction of an existing point, and guide snapping. It exposed whole-pixel click rounding that disagreed with the hover readout. Using the pointer release coordinates made both agree. A separate boundary sweep exposed floating-point comparisons on decimal stock sizes and a first-port projection that assumed a sub-grid partner. The regression tests in `test_placement.py` exercise the corrected bounds.

## Limits

The shaded regions estimate support geometry for the sampled families. Detailed outlines, custom holes, stroke and performance can still rule out a placement. A position outside the shading might work for a different mechanism. The simulation has no physical calibration.

## Reproduce the interaction

With Studio running on port 8078, Playwright installed in the virtual environment and Chrome available, run `uv run python scripts/ui_smoke/studio_placement_smoke.py`. The script places the 15:1 example, checks the correction hints and drags, then places the output first for a 1:1 guide. To reproduce the plate result, enter the two 15:1 points above in a new sketch and run verification on the first candidate.
