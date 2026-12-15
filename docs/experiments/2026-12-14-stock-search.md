# Direct search on slotted stages

14 December 2026 · Implemented and evaluated in simulation

## Hypothesis

The [first slotted conversion](2026-12-14-slotted-stage.md) retained the original web thicknesses and used one fillet radius, clearance and link profile. The plate results changed substantially even with the same lever geometry. Searching on actual slotted contours should improve rotational stiffness or reduce drive force and loaded spread while preserving the motion limits. Screen candidates using a single mesh, then verify finalists on independently refined meshes including the unchanged slotted baseline. Track local incremental stress in the flexible regions to expose the cost of short necks.

## Procedure

Use the [2×](http://127.0.0.1:8078/stage?example=railStiffness) or [3×](http://127.0.0.1:8078/stage?example=railStiffness3) example. Choose **Generate designs**, keep the first candidate and open **Slotted plate & DXF**. Use **Optimize plate** with a 0.25 mm kerf. Both use a 130 × 60 × 4 mm spring steel plate with two 30 × 6 mm piezo stacks. Each stack has 20 µm free stroke, 40,000 N/mm axial stiffness and 20 N assumed preload. The top rail moves and the bottom is fixed.

The search starts from one selected mechanism. It checks the standard slotted plate, screens five alternative profiles, then proposes four more based on the best available result. Each variant specifies a minimum neck width, nominal flexible length fraction at each end, link width cap, root closing radius and a clearance target around the stationary frame. The actual center width and gap depend on space and stroke. Original web widths are lower bounds. Orientation exploration permits ±2° changes to a paired stack or a folded input arm. The fixed 67° example keeps its angle. The 3× search tried changing the angle and retained 60°.

An inexpensive single mesh screens each distinct, accessible shape. The search retries a failed mesh once at the usual coarse resolution. A failed geometry or analysis never supplies a score. A screen alone cannot qualify a plate. The two finalists are evaluated with the same mesh agreement checks as the standard profile. When possible, the second finalist trades at least 20% lower estimated force for some of the first design’s stiffness or loaded spread performance. For a force objective, the alternative targets at least 5% more stiffness. These are selection heuristics on the screening results, not guaranteed improvements after refinement.

The selected objective ranks qualifying finalists and the standard slotted plate. Reversing the assumed free stroke must leave positive compression for each piezo. The search also excludes profiles with a planar kerf error or radius warning. Nominal downloads with a radius warning remain available for CAM review. The solver caches results by specification, pattern, profile and mesh mode independently of kerf. Changing kerf checks the same nominal contours again.

## Results

| Design | Travel (µm) | Rotation stiffness (N·m/rad) | Force per stack (N) | Reverse compression (N) | Loaded spread (µm/N) | Neck stress (MPa) |
|---|---:|---:|---:|---:|---:|---:|
| 2× standard | 40.440 | 8,973 | 4.72 | 15.28 | 8.82 | 105 |
| 2× stiffness | 39.559 | 11,029 | 18.92 | 1.08 | 3.30 | 202 |
| 2× lower-force alternative | 39.90 | 10,757 | 14.77 | 5.23 | 4.03 | 184 |
| 2× minimum force | 40.61 | 8,373 | 3.49 | 16.51 | 11.57 | 78 |
| 3× standard | 60.406 | 4,901 | 6.32 | 13.68 | 12.38 | 116 |
| 3× stiffness | 58.84 | 5,976 | 16.54 | 3.46 | 6.91 | 177 |
| 3× lower-force alternative | 59.25 | 5,697 | 12.77 | 7.23 | 8.20 | 147 |

For 2×, minimizing loaded spread selected the same shape as maximizing rotational stiffness. The latter increased the narrowest nominal web from 0.22 to 0.46 mm. It also came close to losing compression. The 0.425 mm alternative kept 97.5% of the leading stiffness at 78% of its force. The low-force search instead kept 0.22 mm webs and lengthened the flexible ends. In the 3× search, one trial did not fit and one failed to resolve a piezo seat. The leading 3× profile doubled the minimum web width from 0.20 to 0.40 mm.

## Inspection and limitations

After a plate solve, the preview marks the highest sampled neck stress and shows an 8 mm detail of its location. For each straight-sided six-node triangle in a flexible region, the solver evaluates the displacement gradients at three interior Gauss points and the three edge midpoints. The reported value is the largest unsmoothed plane-stress von Mises sample in the necks and shoulder ramps, including 0.22 mm of padding to capture the rounded transitions. For an unprofiled web this includes its entire free length. A missing web sample invalidates the solve.

Both final mesh estimates must meet the specified stress limit. Their difference must be at most 10% of the finer estimate, an engineering screen chosen for this experiment. Cranks can use a third mesh if the first two disagree on motion or sampled stress. The calculation includes the incremental axial drive with the specified stack stiffness and mismatch. It excludes preload stress, finite motion, contact, fatigue, fixture effects, out-of-plane behavior, and the independent rail probe cases. A maximum sampled in the neck regions does not bound the stress everywhere in the part.

If the screening leader fails refinement, the runner-up takes the second slot. The search is bounded and local. Another architecture, unsampled profile or unrefined candidate could be better. The first 2× and 3× stiffness runs took about 50 seconds each on the development machine. Stop cancels further work once the running plate solve completes.

## Reopen or inspect a design

Use **Save project** to keep a selected contour. Reopen it in Moving stage and repeat **Compare plates** to update the check. Export the selected nominal contours from **Slotted plate & DXF**.

## Verification

Run the stage tests and exercise the browser workflow with the local server running.

```sh
uv run pytest -q tests/flexure_designer_gen3/builder/test_stage*.py tests/flexure_designer_gen3/builder/test_export.py
uv run python scripts/ui_smoke/stage_optimize_smoke.py
uv run python scripts/ui_smoke/stage_stock_smoke.py
```
