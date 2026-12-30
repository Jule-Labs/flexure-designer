# A one-sided stop at a Freeform output

Use this linear study when a fixed stop limits travel along one output axis.
The stop can push the mechanism back. It releases when the load falls,
so it never pulls the output toward the stop.

## Try a cantilever

Run from the repository root with a 0.045 mm gap at the midpoint and a
sequence of signed loads at the free tip.

```sh
uv run python -m flexure_designer_gen3.builder.output_stop examples/cantilever-stop.json --gap-mm 0.045 --forces-n 0 0.1 0.2 0.05
```

| Tip force (N) | State | Tip travel (mm) | Midpoint travel (mm) | Stop force on beam (N) |
|---:|---|---:|---:|---:|
| 0 | open | 0 | 0 | 0 |
| 0.10 | touching | 0.1440 | 0.0450 | 0 |
| 0.20 | loaded | 0.1755 | 0.0450 | −0.25 |
| 0.05 | open | 0.0720 | 0.0225 | 0 |

Without contact, the 0.20 N load would move the midpoint 0.090 mm and
the tip 0.288 mm. The reaction changes both displacements. The tip can
still move while the midpoint rests against the stop.

## Allow the stop to compress

The default stop is rigid. To model a spring behind the contact face,
supply a finite positive normal stiffness in N/mm. For example, try an
illustrative 3.125 N/mm with the same cantilever.

```sh
uv run python -m flexure_designer_gen3.builder.output_stop examples/cantilever-stop.json --gap-mm 0.045 --stop-stiffness-n-mm 3.125 --forces-n 0 0.1 0.2 0.05
```

In Python, pass `stop_stiffness_n_mm=3.125` to `stop_sweep`. The report
records this stiffness and adds `compression_mm` to each load point.
Compression is a nonnegative distance for either stop direction.
`remaining_gap_mm` measures separation from the moving contact face and
stays zero during compression.

First touch still occurs at 0.10 N. At 0.20 N the free midpoint
travel would exceed the gap by 0.045 mm. The beam and spring share that
displacement. Adding the spring compliance to the midpoint compliance
gives a reaction of −0.045 / (0.18 + 1/3.125) = −0.090 N. The spring
compresses by 0.0288 mm, so the midpoint moves 0.0738 mm and the tip
moves 0.2475 mm. At 0.05 N the spring releases completely and the gap
reopens to 0.0225 mm.

## Use another design

Supply a Freeform composition JSON file with one input, one output and
mounts that restrain the frame even when the stop is open. The gap is
measured from the unloaded output. Use `--direction -1` for a stop on the
negative side of its motion axis. Forces always follow the input axis.
A negative input force reverses the drive. Signed scientific notation such as
`-1e-3` is supported. The two axes can differ.

From Python, call `stop_sweep(comp, forces_n=[0, 0.1, 0.2, 0.05], gap_mm=0.045)`
from `flexure_designer_gen3.builder.output_stop`. The report retains load
order, displacement without the stop, actual travel, signed reaction and
remaining gap. First touch uses a relative tolerance of 10⁻⁸ to allow for roundoff in the
assembled frame solve.
A zero gap permits motion away from the stop.

## Reproduce the calculation

The frame solve gives displacement per unit force at the input and output.
For this cantilever, L = 30 mm, midpoint a = 15 mm and EI = 6250 N·mm².
The corresponding Euler–Bernoulli compliances are

- Tip under tip load, L³/(3EI) = 1.44 mm/N.
- Midpoint under midpoint load, a³/(3EI) = 0.18 mm/N.
- Either point under load at the other, a²(3L − a)/(6EI) = 0.45 mm/N.

At 0.20 N the stop force is (0.045 − 0.090)/0.18 = −0.25 N.
The tip then moves 1.44 × 0.20 − 0.45 × 0.25 = 0.1755 mm.
Run `uv run pytest -q tests/flexure_designer_gen3/builder/test_output_stop.py`
to check these predictions and the opposite stop direction.

This Python and command-line model assumes frictionless contact, small
in-plane motion and static loads. The stop is a boundary condition supplied
for this calculation. It adds no geometry to the drawing or export and
leaves the builder audit unchanged. It does not evaluate contact stress,
impact, friction, snap-through or clearance elsewhere. The example is a
calculation without physical measurements.

## Holding a printed flexure under load

For PLA or PETG flexures, the JSON report includes a `warnings` list.
If every point stays open but a load moves the output toward the stop,
creep under sustained load may reduce the reported gap. If any point
touches or loads the stop, the warning flags possible changes in contact
force during a hold. This applies to rigid and spring stops.

The list of forces has no time axis. Repeating a force does not specify
a dwell time. The sweep cannot predict when a gap will close or how much
holding force will remain. The warnings leave the static results unchanged.
