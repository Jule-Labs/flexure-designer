# Drive two Freeform ports with an internal actuator

A piezo stack between two moving parts changes their separation. Use the
linear paired load case to estimate the force at each end and the signed
output motion for a specified change in that gap. Both ends can move.

## Try it in Freeform

1. Open [Freeform](http://127.0.0.1:8078/builder), choose **Load** and select
   [paired-actuator.json](../examples/paired-actuator.json).
2. In the **Design** panel, choose **Paired actuator**. This button appears
   when a drawing has exactly two input anchors. Use two distinct ports on
   the same X or Y line with matching force axes and one output anchor.
3. Choose **Loaded stroke (mm)**, enter `0.1` and click **Calculate**.
   Compare the two force and travel readings with the example below.
4. Switch to **Force (N)** and enter `-0.1` to pull the tips together.
   Calculate again. The gap change should be about −0.07031 mm.

The calculation uses the current drawing and ignores the individual input
slider settings. Changing the command clears the previous result. The canvas
and validation keep their existing single-input behavior. The paired result
is a linear estimate and does not check stress or travel limits.

![Paired response for the opposed cantilever example](images/paired-response.png)

## Prescribe loaded stroke from the command line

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

## Drive the pair with a known force

When you know the axial load, use `paired_response(comp, force_n=0.1)`
or run the following command.

```sh
uv run python -m flexure_designer_gen3.builder.paired_actuator examples/paired-actuator.json --force-n 0.1
```

The example applies +0.1 N at the high tip and −0.1 N at the low tip.
Each tip moves 0.03515625 mm away from the other, opening the gap by
0.0703125 mm. Use a negative force to pull the tips together. A closing
load must leave a positive gap. The command requires a finite nonzero
force because displacement gain is undefined at zero travel.

For negative scientific notation, attach the value with an equals sign,
for example `--force-n=-1e-3` or `--stroke-mm=-1e-3`.

Use this mode to predict travel at a specified load. To check how much of
a requested stroke is attainable under a force cap, use the
[force limit command](#check-a-force-limit) instead.

## Estimate motion from unloaded stroke

If you know the actuator’s free stroke and axial stiffness, supply both
values in place of `--stroke-mm`. For example, try an illustrative 2 N/mm
spring stiffness with the same leaves.

```sh
uv run python -m flexure_designer_gen3.builder.paired_actuator examples/paired-actuator.json --free-stroke-mm 0.1 --actuator-stiffness-n-mm 2
```

In Python use `paired_response(comp, free_stroke_mm=0.1, actuator_stiffness_n_mm=2)`.
The stroke must be finite and nonzero, and stiffness must be finite and positive.
A negative stroke commands closing and must leave a positive unloaded gap.

For frame compliance C (mm/N) and actuator stiffness k (N/mm), the free
stroke equals the loaded gap change plus spring deflection. The opening
force is F = free stroke / (C + 1/k), and the loaded gap change is C × F.
Here the opposing forces have magnitude 0.083117 N. The gap increases by
0.058442 mm and the high tip moves 0.029221 mm. The same output gives two gains.

- `signed_displacement_gain` divides output by `relative_stroke_mm`, the loaded gap change (gain 0.5).
- `signed_free_stroke_gain` divides output by the unloaded command (gain 0.292208).

## Use your own design

Pass a Freeform composition JSON file with two input anchors and one output.
Both inputs must snap to distinct ports on a common X or Y line with the
same force axis. An offset pair would introduce a moment. The mounts must
restrain rigid-body motion while leaving the drive and readout axes free.
The actuator uses the supplied command independently of the
individual anchors’ force and maximum stroke fields. Check travel limits
separately. The existing builder audit still analyzes one input against ground.

From Python, call `paired_response(comp, stroke_mm=0.1)` from
`flexure_designer_gen3.builder.paired_actuator`. The inputs are ordered
by their original coordinate along the force axis. For a unit opening load
the solver applies −1 N to the lower coordinate and +1 N to the higher one.
In prescribed mode it divides the requested stroke by the resulting difference in travel and
scales both loads and the output by that factor. Gain is signed output
travel divided by signed relative stroke.

## Check a force limit

To estimate travel when the actuator cannot supply the requested load,
give a maximum axial force in newtons. Use the force at one end. The
other end carries an equal and opposite force.

```sh
uv run python -m flexure_designer_gen3.builder.paired_force_limit examples/paired-actuator.json --stroke-mm 0.1 --max-force-n 0.1
```

The example requires 0.142222 N for the requested 0.1 mm gap change.
With a 0.1 N cap, the gap increases by 0.0703125 mm and the output
moves 0.03515625 mm. In Python, call
`limited_response(comp, stroke_mm=0.1, max_force_n=0.1)` from
`flexure_designer_gen3.builder.paired_force_limit`.

Compare `requested` and `achieved` in the report. When `force_limited`
is true, the linear model scales each displacement by the ratio of
available to required force. Extra force capacity never increases the
requested stroke. A zero limit gives zero motion and an undefined
gain (`null`). The requested stroke must leave a positive gap even
before limiting.

This ideal limit assumes the same capacity in tension and compression.
For a closing stroke, check that the actuator can transmit tension.
The prescribed-gap case uses the loaded gap change. It does not determine
which free command produces that change. Both modes exclude
preload and travel stops.

### Reduce a free-stroke command to stay within the force limit

If the actuator has a known stiffness and you can adjust its command,
replace the loaded stroke with the free stroke and stiffness together.

```sh
uv run python -m flexure_designer_gen3.builder.paired_force_limit examples/paired-actuator.json \
  --free-stroke-mm 0.1 --actuator-stiffness-n-mm 2 --max-force-n 0.05
```

In Python, call `limited_response(comp, free_stroke_mm=0.1,
actuator_stiffness_n_mm=2, max_force_n=0.05)`.

The original command needs 0.083117 N. To stay at 0.05 N, reduce the
command to the 0.06015625 mm shown in `achieved.free_stroke_mm`. Of this,
0.025 mm goes into spring deflection (0.05 N divided by 2 N/mm), leaving
0.03515625 mm of gap change. The high tip moves 0.017578125 mm.

The model scales the free command and loaded travel together. It does
not predict hardware saturation at an unchanged command. Each report
uses its own stroke values for the gains. Both achieved gains are
undefined (`null`) at zero available force.

## Check the result

For each example leaf, E = 200,000 N/mm², L = 30 mm, width = 0.8 mm and
depth = 3 mm. Cantilever stiffness 3EI/L³ gives 2.84444 N/mm, with
I = depth × width³ / 12. The two compliances add along the actuator.
Doubling the upper width makes that leaf eight times stiffer. The test
then recovers −0.08 and +0.01 mm for a 0.09 mm extension.

Run `uv run pytest -q tests/flexure_designer_gen3/builder/test_paired_actuator.py`.
This small-displacement, in-plane beam model assumes bidirectional loading
with a prescribed force, a prescribed gap change or a linear actuator spring. It excludes
preload, buckling, contact, stress limits and manufacturing checks. The
example stiffness is illustrative. No physical measurements are implied.
