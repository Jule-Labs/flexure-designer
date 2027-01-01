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

## Compare the first generation under matching offsets

Use `--search-seed` in place of nominal widths to regenerate the four S6
parents and five [children](reducer-mutations.md). The separate `--seed`
controls the manufacturing draws. For example, keep search 17 fixed and
repeat the study with two independent sets of offsets.

```sh
for draw in 0 7; do
  uv run python -m flexure_designer_gen3.builder.reducer_yield --search-seed 17 --samples 20 --seed "$draw" > "variation-$draw.json" 2> "frame-$draw.log"
done
```

Each trial restarts the same random stream. Corresponding guide blades,
couplers and lever hinges get matching width offsets across designs. A
single depth offset applies to the whole plate in each draw. The comparison
stops if module IDs or types differ in order. Each row keeps the nominal
composition, trial ID, parent, family and analysis. Check `analysis.ok`
before reading `yield_frac`. Unsolved draws remain in the denominator.

| Trial IDs | Passes with seed 0 | Passes with seed 7 |
|---|---:|---:|
| p0, p2 | 3/20 each | 0/20 each |
| c0, c2 | 6/20 each | 4/20 each |
| p1, p3, c1, c3, c3-switch | 20/20 each | 20/20 each |

All misses in this small example were minimum-feature failures. The
linear model excludes payload modes and motion direction. For example,
both `c3` and `c3-switch` cleared all 40 draws, yet the nominal full S6
simulation of `c3` missed both payload frequency floors. The platform
layout assumes a grounded interior mount. Inspect the fallback frame and
trapped-island warnings before using these geometries. These fractions
are simulation estimates with no physical yield data.

### Interpreting matched draws

The ±0.02 mm width and ±0.05 mm depth spreads are three-standard-deviation
assumptions from `_PROCESS_TOLERANCE_MM` in
[`tolerance.py`](../../src/flexure_designer_gen3/builder/tolerance.py).
They have no machine-specific calibration here. Width offsets are independent
within a design. Only depth is shared. Matching reuses each feature’s draw
across designs. A wire offset that shifts all finished widths together needs
a separate [systematic bias study](https://github.com/Jule-Labs/flexure-designer/issues/72).

The five 20/20 designs tied in both sets. Identical counts for designs with
the same widths and draws give no independent confirmation. Pooling the two
seeds for each design gives 3/40 for p0 and 10/40 for c0. Approximate 95%
Wilson intervals are 3–20% and 14–40% respectively. These intervals describe
sampling uncertainty under the assumed model only. The [full sibling
comparison](https://github.com/Jule-Labs/flexure-designer/pull/266) shows
why the payload checks still matter.
