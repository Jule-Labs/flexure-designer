# Generating a flexure around the interfaces

14 December 2026 · Implemented and checked in simulation

## Hypothesis

A designer who knows where the machine attaches and how it should move can specify those interfaces before choosing any internal flexures. A small allowance on one contact may resolve a conflict with surrounding hardware while preserving every other fixed location.

## Setup

Start Studio and open [/builder#interfaces](http://127.0.0.1:8078/builder#interfaces). Use the 130 × 52 mm example, Y travel, 1 mm drive and 15:1 target. Compare the four fixed points with a sketch in which all four are free and initially coincide at (65, 26) mm.

For a second case, open [Move around a keep-out](http://127.0.0.1:8078/stage?example=boundedInput) in Moving stage, or choose a single folded stage at the same plate size and ratio. Set the input to (69, 8) and reserve a 1 × 1 mm rectangle with its lower-left corner at that position. Compare Fixed with Bounded using ±8 mm in X and zero in Y.

## Method

The Freeform search tries the sketch, proposed supports, ratio-based lever dimensions and deterministic samples within the bounds. It screens compound guides and folded or straight two-lever reducers. It checks the rendered members, crossings, grounding, mounting-hole reservations and keep-outs before ranking beam estimates. It tries up to 28 layouts and 144 beam solves. Closest fits report missed performance limits. A geometrically incompatible design cannot qualify as a closest fit.

The stage search retains the full fixed face and opposite output rail. It can resize and reflect the external lever input, vary a center pad height, and reconstruct selected piezo poses from the physical end faces. Both ends of every stack must fit the specified X and Y allowances. The angle limit also applies to the directed stack axis. Paired stacks can be listed in either order. The common assembly check also runs when a competing layout, a slotted stage or a linked Freeform edit is rebuilt.

## Results

| Point case | Layouts tried | Input/output ratio | Output at 1 mm input | Drive force | Lateral drift |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fixed example | 1 | 15.051 | 66.44 µm | 1.16 N | 2.24% |
| All four free | 15 | 15.037 | 66.50 µm | 1.15 N | 4.81% |

Both leading Freeform designs met the example beam limits. The free case chose ground points (111, 12.5) and (45.4, 37.5), an input at (39, 18.5) and output at (13, 33.5) mm. Its lateral drift came close to the 5% limit.

For the single folded stage, the keep-out blocked the fixed input. With the allowance the leading design drove the other arm orientation at (61, 8) mm and reached 14.53:1 within the example limits. A separate regression recreates two outward 67° piezos from a previously evolved placement with a −0.5 mm inset. Reversing the supplied stack order preserves the design. Shifting the seats back to zero inset violates the lock.

## Analysis and limitations

A solver node can sit inside the seat backing. Using it as the stack contact would offset the actuator. The search now measures the end-face midpoints of the actual pockets. Retained stock can also fill a previously empty region. Slotted construction excludes the reserved areas during filling and rechecks the final contour.

The search covers supported families and a finite set of dimensions. An empty result only describes this search. Keep-outs apply at rest. Verify the swept volume, loaded geometry and manufacturing clearance separately. Freeform results are editable beam mechanisms. Independent manual changes require rechecking. A generated Freeform result carries its original rectangular reservations into native thickness tuning.

## Reproduce the checks

Run the two interface test files and, against a running Studio, the Chrome smoke test.

```sh
uv run python -m pytest -q tests/flexure_designer_gen3/builder/test_interface_points.py tests/flexure_designer_gen3/builder/test_stage_interfaces.py
uv run python scripts/ui_smoke/interface_smoke.py
```
