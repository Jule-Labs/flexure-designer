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

This Python and command-line model assumes a rigid frictionless stop, small
in-plane motion and static loads. The stop is a boundary condition supplied
for this calculation. It adds no geometry to the drawing or export and
leaves the builder audit unchanged. It does not evaluate contact stress,
impact, friction, snap-through or clearance elsewhere. The example is a
calculation without physical measurements.
