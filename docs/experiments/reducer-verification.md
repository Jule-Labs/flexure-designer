# Full simulation of the S6 reducer reference

For the [Evolve reducer challenge](https://github.com/Jule-Labs/flexure-designer/issues/88),
choose a plate depth from 3 to 20 mm. Run from the repository root with a
new output filename in an existing directory.

```sh
uv run python -m flexure_designer_gen3.builder.reducer_verify s6-8mm.json --depth-mm 8
```

The command rebuilds the two-lever compound platform from the pilot reference
and loads the frozen S6 requirements. It accepts no prior screening verdict or
edited geometry. Only the depth varies. The worker has a five-minute timeout.

Read `status` in the JSON file. A successful command means the report was
written. Only a full S6 scorecard with a passing verdict gives `verified`.
A measured failure gives `failed`. A timeout, worker error or unjudgeable
result gives `inconclusive`. Inspect `scorecard.diagnostics`, `scorecard.notes`
and `scorecard.gate_inputs` with the recorded requirements and spec checksum.

## Example at 8 mm

For the 1 mm drive and 0.32 kg payload, the two plate meshes gave signed
input/output ratios of 99.447 and 99.405. The corrected stress estimate was
436.3 MPa against a 750 MPa limit. The out-of-plane payload estimate was
161.6 Hz against a 150 Hz minimum. The full simulation passed.

The scorecard also warns that the generated frame cannot route a tab to
the interior mount `in_mB`. The simulation assumes that mount is grounded.
Its physical attachment remains unresolved. This result gives no physical
validation or fabrication approval.
