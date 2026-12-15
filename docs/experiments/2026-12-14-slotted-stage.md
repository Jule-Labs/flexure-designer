# Slotted plate and editable stage primitives

14 December 2026 · Implemented and checked in simulation

## Hypothesis

The local reference photograph IMG_3890.jpg shows narrow slots and short rounded necks in an otherwise solid plate. Try concentrating bending near the ends of wider links and retaining stock around the stationary frame. Compare the final continuum model against the original [outward stage examples](2026-12-14-stage-drive-search.md) before offering nominal cut contours. Preserve a separate editable Freeform representation for mechanism exploration.

![Open and slotted profiles for the same 2× mechanism](assets/slotted-comparison.svg)

## Method

Generate the [2× rail stiffness](http://127.0.0.1:8078/stage?example=railStiffness) and [3× rail stiffness](http://127.0.0.1:8078/stage?example=railStiffness3) examples. Select the first design, choose **Slotted plate & DXF** and **Compare plates**. Both have a 130 × 60 × 4 mm spring steel envelope, a fixed bottom face and a translating top face. The equal 30 × 6 mm piezo stacks each have 20 µm free stroke, 40,000 N/mm axial stiffness and 20 N assumed preload. The leading designs were `bef3712e376e47290a1b` at 67° and `0ca6592b4098ea73510e` at 60°.

The conversion preserves drive and web endpoints and the original waist widths. Each link gets a thicker middle where space permits, with nominal end lengths of 15% of the original length or 0.8 mm, whichever is larger. Leave a uniform web where a wider link does not fit. Keep extra material connected to ground outside a clearance region around moving bodies, links and stack pockets. The clearance allowance is the greater of 0.65 mm or 1.5 times the larger of free stroke and ideal output travel. This is a geometric heuristic. A morphological opening removes thin fins before joining the retained stock. A 0.16 mm closing radius rounds internal corners.

The exact same construction feeds the preview, nominal contours and independent full-plate linear plane stress solver. A force couple across 75% of the moving rail measures rotational stiffness with finite stack stiffness and fixed drive commands. All four plate solves met the mesh agreement criteria and configured in-plane limits. The open-frame beam model has no representation of the retained stock, so its stress, contraction, sensitivity and out-of-plane results do not carry over. The slotted reverse force estimate assumes linearity and uninterrupted contact.

## Results

| Measure | 2× open | 2× slotted | 3× open | 3× slotted |
|---|---:|---:|---:|---:|
| Retained area | 44.3% | 87.8% | 46.2% | 87.0% |
| Mean travel (µm) | 40.446 | 40.440 | 60.446 | 60.406 |
| Rotation stiffness (N·m/rad) | 3,403 | 8,973 | 2,253 | 4,901 |
| Force per stack (N) | 3.009 | 4.725 | 4.103 | 6.319 |
| Residual compression on reversal (N) | 16.99 | 15.28 | 15.90 | 13.68 |
| Rail bow (µm) | 0.506 | 0.612 | 0.350 | 0.349 |
| Loaded spread (µm/N) | 15.56 | 8.82 | 20.10 | 12.38 |
| Gap variation at seat (µm) | 0.316 | 0.144 | 0.272 | 0.094 |
| Fine mesh triangles | 83,864 | 56,322 | 211,036 | 65,884 |

Stiffness rose by 2.64× and 2.18×. Both examples need more force, and the 2× rail bows more. The first 2× prototype retained 88.8% of the plate but left thin fins along the outside. Removing those fins cost about 1 percentage point of area. A trial with thicker 0.40 mm necks needed 11.65 N and 14.72 N respectively. Those exploratory variants also raised a contraction warning on the open beam model. The selected designs keep the original widths, down to 0.22 and 0.20 mm. Local stress near the short flexing ends remains an open question.

## Drawings and editing

- The 2× and 3× DXF and SVG exports each contain one perimeter and nine internal profiles. Both passed the planar screen at 0.25 mm kerf with no radius warnings. DXF readback reproduced the closed CUT polylines vertex for vertex. Arc segments are polygonal. Export these nominal outlines from **Slotted plate & DXF** after running the comparison.
- Changing kerf checks the accessible wire centers and swept area. It leaves the nominal contour unchanged. The screen blocks vanishing or split channels and deeply inaccessible recesses. Check corner radii, lead-ins, starting hole diameter, slug removal and workholding in CAM. Motion, fatigue, preload fixtures and actual stack fit require separate engineering review.
- Both links and bodies become named Freeform parts. Each profiled link is a group of two flexible ends and a rigid center. The 2× example has 72 original or 100 profiled parts. The exact outline can be toggled as a reference. Chamfers become stepped rectangles, the extra stationary stock and root fillets remain reference geometry, and the mounts and output are discrete points. Two inclined piezos become named seat locations with no equivalent input pair in Freeform. Saved Freeform edits are independent of the source project and its drawing.
- All 19 example winners converted to Freeform and passed the nominal 0.25 mm access screen in a local sweep. The table covers only the two plate comparisons above. The generator still ranks original mechanisms before conversion.

## Reproduction

Run the stage and export tests, then run the browser checks against a running Studio server.

```sh
uv run pytest -q tests/flexure_designer_gen3/builder/test_stage*.py tests/flexure_designer_gen3/builder/test_export.py
uv run python scripts/ui_smoke/stage_edit_smoke.py
uv run python scripts/ui_smoke/stage_stock_smoke.py
```
