# Matched first-generation S6 mutations

Generate the first proposed children for the three [Evolve strategies](https://github.com/Jule-Labs/flexure-designer/issues/88).
To check how these designs respond to a systematic machining offset, run the [shared width study](reducer-bias.md).
Run from the repository root and keep each file for replay.

```sh
for seed in 4 17 42 73; do
  uv run python -m flexure_designer_gen3.builder.reducer_mutations --seed "$seed" > "children-$seed.json"
done
```

The four parents match the [shared starts](https://github.com/Jule-Labs/flexure-designer/pull/218).
Each drive layout starts with 0.35 and 0.38 mm guides at 8 mm depth and
a 1 mm drive limit. The command rebuilds them from the pilot recipes.
It needs no saved solver results.

For each parent, change both blades in either the inner or outer pair.
The seed selects the pair and draws four distinct widths from 0.36 through
0.50 mm in 0.01 mm steps, excluding the starting width of 0.38 mm.
The sampled widths increase the 0.35 mm blades and can move the 0.38 mm
blades either way. For example, seed 4 gives child c1 an outer-pair width of
0.37 mm from 0.38 mm. Each pair stays symmetric. These choices define the
experiment only.

Read the child IDs under `strategies` in parent order. Each list has four
entries. The file stores five children because one parent has two alternatives.

- **Dimensions** keeps every parent's drive layout.
- **Structural** substitutes one child with the same width edit on the other
  layout. Switching also changes the second coupler between 20 mm for the
  platform drive and 10 mm for the intermediate drive.
- **Protected** gets the same children as structural. Family protection
  applies later when selecting survivors.

| Seed | Parent | Switched drive | Edited pair | New width (mm) |
|---:|---|---|---|---:|
| 4 | p1 | Intermediate | Outer | 0.37 |
| 17 | p3 | Platform | Outer | 0.50 |
| 42 | p0 | Intermediate | Outer | 0.36 |
| 73 | p2 | Platform | Inner | 0.44 |

Each child records its parent ID, resulting family, changed blade IDs,
old and new widths, and complete Builder composition. The brief checksum
identifies the S6 target. For a fair comparison, count four proposed
children per strategy even when reusing identical evaluations. This step
does not score designs, select survivors or establish a verified pass.

## Screen the proposed children

To score the same children, run the following command with the same seed.
It regenerates the designs and includes their full compositions in the report.

```sh
uv run python -m flexure_designer_gen3.builder.reducer_children --seed 17 > screened-17.json
jq '.children[] | .scorecard.gate_inputs as $g |
    [.id, .family, .scorecard.verdict, $g["G2.realized_ratio_in_over_out"].value,
     $g["G5.payload_f1_hz"].value, $g["G5.oop_f1_hz"].value]' screened-17.json
```

Each of the five children gets one fast S6 scorecard with the same 300-second
timeout as the [starting designs](reducer-starts.md). Follow each list in
`strategies` by child ID to recover its four results in parent order.
For seed 17, compare `c3` with `c3-switch` to see what changed when the
same width edit was applied to the other drive layout.

`attempts_per_strategy` includes errors and unresolved checks. Together with
the four starts, each strategy has spent eight evaluations. Structural and
protected still share every result at this stage. These screens cannot
establish a verified pass or show whether protecting families helps.

In a seed 17 simulation all five fast verdicts were `unjudgeable`.
Both layouts meet the S6 plate reduction requirement. The payload
frequencies distinguish the two designs.

| Design | Plate reduction (input/output) | In-plane (Hz) | Out-of-plane (Hz) |
|---|---:|---:|---:|
| S6 limits | 70–130 | ≥150 | ≥150 |
| `c3` (intermediate) | 102.69 | 81.0 | 143.5 |
| `c3-switch` (platform) | 99.52 | 1053.9 | 174.9 |

With a 0.32 kg payload, `c3` misses both frequency limits and `c3-switch`
clears both in the fast screen. The frequency estimates use a beam model.
The switch changes both coupler length and attachment, so this comparison
cannot isolate either effect.
