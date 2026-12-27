# A shared starting population for the S6 search

Run once from the repository root and keep the JSON for all three
[Evolve strategies](https://github.com/Jule-Labs/flexure-designer/issues/88).

```sh
uv run python -m flexure_designer_gen3.builder.reducer_starts > starts.json
```

The four entries in `starts` form generation zero. Give each strategy all
four in the same order, including the two that miss payload checks. Count
four evaluations against each strategy’s budget. No seed or selection step
is involved yet. The file records the frozen brief and checksum, each
Builder composition and its fast scorecard. To inspect one starting design,
extract its composition with `jq '.starts[0].composition' starts.json`.

Each layout uses the same 8 mm plate, 1 mm input limit and 0.32 kg payload.
The second coupler is 20 mm long and drives the output platform in the
reference. The comparison layout uses the pilot's 10 mm coupler to drive
the intermediate bar. Since both the length and attachment change, the
comparison cannot isolate the effect of attachment alone. Within each
layout only the four guide widths change.

| Drive | Guide width (mm) | Signed reduction | In-plane (Hz) | Out-of-plane (Hz) |
|---|---:|---:|---:|---:|
| Platform | 0.35 | 99.447 | 1024.5 | 161.6 |
| Platform | 0.38 | 99.465 | 1039.0 | 167.3 |
| Intermediate | 0.35 | 102.406 | 71.6 | 130.6 |
| Intermediate | 0.38 | 102.410 | 80.9 | 135.9 |

All four signed ratios are within 70–130. Both intermediate designs miss
the 150 Hz floor in both directions. Read `G2.realized_ratio_in_over_out`,
`G5.payload_f1_hz` and `G5.oop_f1_hz` under `scorecard.gate_inputs`.
Each worker has a five-minute timeout. A solver error stays in its row.
Inspect the verdict and diagnostics before using measurements.

Fast evaluations use a single plate mesh and cannot verify a pass.
A completed screen can carry an `unjudgeable` verdict. Run full verification
on finalists. Rigid lever arms can overstate out-of-plane frequencies.

Only the platform-drive starts report a blocked tab at the interior mount
`in_mB`. The automatic frame cannot reach it. The model assumes a separate
attachment to the base, such as a bolted mount. The value 1 under
`G1.cheap_geometry_failures` counts this warning even though it does
not fail the check. Both intermediate-drive rows report 0. Physical
behavior remains unverified.
