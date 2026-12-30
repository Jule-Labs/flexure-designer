# Check the S6 reducer after widening its guides

The [Evolve experiment](https://github.com/Jule-Labs/flexure-designer/issues/88)
uses four guide blades on an 8 mm plate. Widening them adds margin above
the wire EDM minimum. To see how that changes the motion and payload modes,
run the full simulation for one nominal guide width in millimetres.

```sh
uv run python -m flexure_designer_gen3.builder.reducer_width_verify 0.38 > s6-038.json
```

The command rebuilds the two-lever reference and changes only the four
guide widths. Both couplers remain 0.40 mm wide. The frozen S6 brief
specifies a 1 mm drive and a 0.32 kg payload. The evaluator overrides the
library input limit for the stroke checks. It runs in a separate process
with a five-minute timeout.

Read `status` alongside `scorecard.diagnostics`, `scorecard.notes` and
`scorecard.gate_inputs`. The report includes the brief checksum.
Exit 0 means the full S6 simulation passed. Exit 1 means a failed scorecard.
Check for mesh convergence diagnostics before attributing a failure to
the geometry. Exit 2 with a report means the result was inconclusive,
including a timeout, solver error or a failure caused solely by
mesh uncertainty or an untrusted displacement reading.
At 2.381 mm the ratios of 130.169 and 129.981 straddle the
130 limit. The raw scorecard retains its fail verdict, while the command
reports inconclusive. An independent failed check still gives exit 1. Invalid arguments also exit 2 and
print a usage error to stderr.

## Nominal results

| Guide width (mm) | Signed ratio, coarse mesh | Signed ratio, fine mesh | Corrected stress (MPa) | Lowest out-of-plane mode (Hz) | Verdict |
|---:|---:|---:|---:|---:|---|
| 0.35 | 99.447 | 99.405 | 436.3 | 161.6 | pass |
| 0.36 | 99.452 | 99.411 | 436.3 | 163.5 | pass |
| 0.38 | 99.465 | 99.425 | 436.3 | 167.3 | pass |

The signed ratio target is +100 with an allowed band of 70 to 130. The
stress limit is 750 MPa and the minimum payload frequency is 150 Hz.
The model treats lever arms as rigid out of plane. This can overestimate
frequency, so the roughly 8% margin at 0.35 mm is not conservative.
The table uses `G5.oop_f1_hz` for the out-of-plane mode.

Each row describes one nominal geometry. The separate
[manufacturing study](https://github.com/Jule-Labs/flexure-designer/pull/215)
samples width and depth variation with a linear screen. These full simulations
do not establish how many perturbed parts would pass all the checks.

The model assumes a grounded interior mount at `in_mB`. The automatic frame
cannot route a tab to that mount. Resolve the attachment and inspect the
plate outline for trapped islands before fabrication. Physical performance
remains unverified.
