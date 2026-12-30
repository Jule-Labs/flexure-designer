# Matched first-generation S6 mutations

Generate the first proposed children for the three [Evolve strategies](https://github.com/Jule-Labs/flexure-designer/issues/88).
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
