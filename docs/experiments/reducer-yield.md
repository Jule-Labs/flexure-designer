# How much wire EDM margin do the S6 guides need?

Compare the four guide blades at a common nominal width. Both couplers
stay at a nominal 0.40 mm and the plate stays at a nominal 8 mm. Run from
the repository root and keep the frame diagnostics alongside the JSON.

```sh
uv run python -m flexure_designer_gen3.builder.reducer_yield 0.35 0.36 0.38 --samples 200 --seed 0 > yield.json 2> frame.log
```

The same seed restarts at each width. The baseline model (main at `79e0474d`)
draws independent width offsets for the guides and couplers and applies
one shared depth offset to those six members. Lever hinges stay at their
nominal 0.40 mm width and 8 mm depth.
The normal draws are clipped at three standard deviations (±0.02 mm in
plane and ±0.05 mm in depth). The screen uses the wire EDM gate, a 0.35 mm
minimum feature, a reduction magnitude of 70–130, at most 1% lateral drift
and a 750 MPa bending stress limit at 1 mm input.

| Guide width (mm) | Nominal reduction magnitude | Baseline below minimum | Baseline passes |
|---:|---:|---:|---:|
| 0.35 | 90.818 | 190 | 10/200 |
| 0.36 | 90.820 | 40 | 160/200 |
| 0.38 | 90.824 | 0 | 200/200 |

At 0.36 mm, changing only the seed to 7 gave 151/200 passes. The seed 0
result is a sample estimate. Each guide has 1.5 standard deviations of
margin, so the probability that all four independent widths clear the
minimum is about 0.9332⁴, or 76%.

The expanded model in [#202](https://github.com/Jule-Labs/flexure-designer/pull/202)
at `b6186172` also samples the lever hinges and applies the shared depth
offset to the levers. The extra draws change the sequence for the same
seed. Running the command above with that model gave 13, 146 and 200
passes respectively, with 187, 54 and 0 samples below the minimum.

At 0.38 mm even the largest modeled negative width offset leaves 0.36 mm.
The observed 200 passes apply only to this bounded simulation. Inspect
each row’s `analysis.fail_breakdown` for overlapping counts. Unsolved
samples count against yield. Exit status 1 means at least one width could
not be assessed. A completed study can still have zero passing samples.

The linear screen leaves motion direction, full-stroke behavior and payload
modes unchecked. Verify those independently for each modified design.
The frame generator also warns about the interior mount `in_mB` and trapped
islands. Inspect grounding and cuts before using any exported geometry.
