# Competing slotted stage layouts

14 December 2026 · Implemented and evaluated in simulation

## Hypothesis

The [local contour search](2026-12-14-stock-search.md) optimizes one open-frame winner at a time. Changing the actuator arrangement, pivot or rail guidance can change the ranking under the same stroke and preload. Give structurally distinct arrangements a chance on actual slotted plate meshes, retain the previous local optimum as a control, then compare refined finalists under the same limits.

## Setup

Start from [2× with 67° stacks](http://127.0.0.1:8078/stage?example=railStiffness) for lower drive force, [3× with angle search](http://127.0.0.1:8078/stage?example=railStiffness3) for higher rotational stiffness or [automatic 2×](http://127.0.0.1:8078/stage?example=autoRail) for the broader stiffness search. Generate, keep the first candidate, open **Slotted plate & DXF**, select **Compare layouts**, set the objective and start the comparison.

These examples use 130 × 60 × 4 mm spring steel, 30 × 6 mm stacks with 20 µm free stroke, 40,000 N/mm axial stiffness and 20 N assumed preload per stack. Limits include 1,500 N·m/rad rail stiffness, 25 µm/N loaded spread and 10% ratio tolerance. The drawing check uses 0.25 mm kerf.

For a new requirement set, [New design](http://127.0.0.1:8078/stage?new=1) takes input and output motion directly. The travel step asks the same family selector used by generation which mechanisms it will try. This filters some incompatible inputs before the search. Geometry, travel and load limits still need evaluation. Suggested limits are editable assumptions.

## Method

The comparison retains the standard slotted plate and the best local result from ten profile trials. It considers up to five other topologies from the beam shortlist and structural edits. For example, a crank can drive the opposite end of the rail, support it on one stronger guide row, or use floating return blocks. In the folded case each pair of lower guides runs from a fixed wall to a floating block. Two shorter guides return from that block to the rail. The slotted plate has 18 links and 11 internal cuts, up from 14 and 9.

Each rival gets three profile trials, including the control profile when distinct. Up to three rival layouts reach refinement. The count shown in the panel includes layouts rejected for geometry, drawing access or solver problems. A single mesh can guide selection. A recommendation needs agreement on refined meshes, a clean drawing check and no failed plate limits. A failed standard contour can still lead to a usable competitor.

## Results

Each pair of rows compares the optimized source and a different mechanism under the same objective. Force is the largest absolute incremental force on either stack. Spread is the worst rail travel difference under separate 1 N test loads.

| Example and layout | Travel µm | Force N | Rotation N·m/rad | Spread µm/N | Neck MPa | Reverse compression N |
|---|---:|---:|---:|---:|---:|---:|
| 2× force, straight | 40.61 | 3.49 | 8,373 | 11.57 | 78 | 16.51 |
| 2× force, folded | 40.96 | 3.03 | 8,294 | 20.23 | 78 | 16.97 |
| 3× stiffness, straight | 58.84 | 16.54 | 5,976 | 6.91 | 177 | 3.46 |
| 3× stiffness, folded | 58.67 | 16.16 | 5,929 | 9.44 | 177 | 3.84 |
| Automatic 2× stiffness, straight | 39.59 | 18.62 | 10,986 | 3.35 | 203 | 1.38 |
| Automatic 2× stiffness, folded | 40.3 | 17.43 | 10,427 | 4.11 | 202 | 2.57 |

The first 2× folded trial used 40 mm guides with 0.90 mm webs. At 3.60 N it lost to the optimized straight design. Extending those guides to 45 mm and using 0.86 mm webs reduced force by 13% relative to the straight control. Loaded spread increased by 75%. A tighter spread limit could reverse the decision.

At 3× the single-row plate appeared stiffer at 6,254 N·m/rad, but mesh agreement failed. The two-row straight plate retained the recommendation. In the automatic 2× search, direct links behind guided seats reached only 1,288 N·m/rad. The single-row crank passed at 10,180 N·m/rad and retained 6.36 N compression on reversal, a useful alternative to the straight winner's narrow 1.38 N margin.

## Examples and limits

Select a finalist in **Slotted plate & DXF**. Save the project in Moving stage or export the nominal DXF and SVG from the plate panel. Reopen the saved project and use **Compare plates** to update the check. The main canvas continues to show the original open mechanism.

Both DXFs reopened with millimetre units and closed CUT polylines matching the simulated contours. The linear plane-stress model omits out-of-plane stiffness, finite travel, friction, contact, preload stress and fatigue. Neck stress samples cover incremental actuation only. The drawings require manufacturing review and CAM compensation. The search budget favors the local control and samples one representative per rival topology. Future work should vary guide dimensions and output links together within each architecture.
