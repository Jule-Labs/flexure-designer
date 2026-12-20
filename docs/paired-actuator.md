# Drive two Freeform ports with an internal actuator

A piezo stack between two moving parts changes their separation. Use the
linear paired load case to estimate the force at each end and the signed
output motion for a specified change in that gap. Both ends can move.

From the repository root, run

```sh
uv run python -m flexure_designer_gen3.builder.paired_actuator examples/paired-actuator.json --stroke-mm 0.1
```

The example has two horizontal leaves clamped at their left ends. The stack
acts vertically between their free tips, initially 20 mm apart. A 0.1 mm
extension increases the gap to 20.1 mm.

| Port | Y force (N) | Y travel (mm) |
|---|---:|---:|
| low | −0.142222 | −0.050 |
| high | +0.142222 | +0.050 |

The output measures the high tip. Its displacement gain is 0.05 / 0.1 = 0.5.
The actuator carries 0.142222 N. Adding the two force magnitudes would count
the same load twice. Try `--stroke-mm -0.1` to close the gap and reverse
the forces and displacements.

## Use your own design

Pass a Freeform composition JSON file with two input anchors and one output.
Both inputs must snap to distinct ports on a common X or Y line with the
same force axis. An offset pair would introduce a moment. The mounts must
restrain rigid-body motion while leaving the drive and readout axes free.
The actuator uses the specified relative stroke independently of the
individual anchors’ force and maximum stroke fields. Check travel limits
separately. The existing builder audit still analyzes one input against ground.

From Python, call `paired_response(comp, stroke_mm=0.1)` from
`flexure_designer_gen3.builder.paired_actuator`. The inputs are ordered
by their original coordinate along the force axis. For a unit opening load
the solver applies −1 N to the lower coordinate and +1 N to the higher one.
It divides the requested stroke by the resulting difference in travel and
scales both loads and the output by that factor. Gain is signed output
travel divided by signed relative stroke.

## Check the result

For each example leaf, E = 200,000 N/mm², L = 30 mm, width = 0.8 mm and
depth = 3 mm. Cantilever stiffness 3EI/L³ gives 2.84444 N/mm, with
I = depth × width³ / 12. The two compliances add along the actuator.
Doubling the upper width makes that leaf eight times stiffer. The test
then recovers −0.08 and +0.01 mm for a 0.09 mm extension.

Run `uv run pytest -q tests/flexure_designer_gen3/builder/test_paired_actuator.py`.
This is a small-displacement, in-plane beam calculation with a prescribed
loaded stroke. It excludes actuator stiffness, preload, buckling, contact,
stress limits and manufacturing checks. No physical measurements are implied.
