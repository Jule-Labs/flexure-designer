# How much wire EDM margin do the S6 guides need?

Compare the four guide blades at a common nominal width. Both couplers
stay at a nominal 0.40 mm and the plate stays at a nominal 8 mm. Run from
the repository root and keep the frame diagnostics alongside the JSON.

```sh
uv run python -m flexure_designer_gen3.builder.reducer_yield 0.35 0.36 0.38 --samples 200 --seed 0 > yield.json 2> frame.log
```

The same seed restarts at each width. The tolerance model draws independent
width offsets for blades and couplers and one shared depth offset per part.
The normal draws are clipped at three standard deviations (±0.02 mm in
plane and ±0.05 mm in depth). The screen uses the wire EDM gate, a 0.35 mm
minimum feature, a reduction magnitude of 70–130, at most 1% lateral drift
and a 750 MPa bending stress limit at 1 mm input.

| Guide width (mm) | Nominal reduction magnitude | Below minimum | Simulated passes |
|---:|---:|---:|---:|
| 0.35 | 90.818 | 190 | 10/200 |
| 0.36 | 90.820 | 40 | 160/200 |
| 0.38 | 90.824 | 0 | 200/200 |

At 0.38 mm even the largest modeled negative width offset leaves 0.36 mm.
The observed 200 passes apply only to this bounded simulation. Inspect
each row’s `analysis.fail_breakdown` for overlapping counts. Unsolved
samples count against yield. Exit status 1 means at least one width could
not be assessed. A completed study can still have zero passing samples.

The linear screen leaves motion direction, full-stroke behavior and payload
modes unchecked. Verify those independently for each modified design.
The frame generator also warns about the interior mount `in_mB` and trapped
islands. Inspect grounding and cuts before using any exported geometry.
