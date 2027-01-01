# How sensitive are S6 candidates to a shared width error?

For [Evolve #88](https://github.com/Jule-Labs/flexure-designer/issues/88),
replay the [first generation](reducer-mutations.md) with one signed change
to the finished widths of four guide blades, two couplers and two lever hinges.
Rigid outlines stay fixed. The ±0.01 mm example is illustrative and does
not come from a measured machining tolerance. The offset is
in millimetres across the whole feature. A machine's per-edge compensation
setting may have a different sign or magnitude.

```sh
for bias in -0.01 0.01; do
  uv run python -m flexure_designer_gen3.builder.reducer_bias --seed 17 --bias-mm "$bias" > "s6-bias-$bias.json"
done
```

Each row preserves the nominal composition and trial ID. Compare the nominal
and shifted cases in `analysis.cases`. Zero bias runs only the nominal case.
Check `process_limits_passed` separately from solve status. Failed solves
remain in the report and cause exit code 1.

## Seed 17

At the 1 mm rated stroke and fixed 8 mm plate depth, all nine designs solved
at all three widths. All passed the wire EDM process checks at nominal and
+0.01 mm. At −0.01 mm, p0, p2, c0 and c2 missed the limits as their 0.35 mm
blades narrowed to 0.34 mm. In all nine designs, both 0.40 mm hinges also
narrowed to 0.39 mm, below the lever model’s validated 0.40–1.50 mm range.
The audit warns about that extrapolation even when the solve succeeds.

| Trial | Width change (mm) | Signed input/output ratio | Force (N) | Peak stress (MPa) |
| --- | ---: | ---: | ---: | ---: |
| c3-switch | −0.01 | 96.18 | 5.62 | 486.1 |
| c3-switch | 0 | 96.82 | 6.05 | 497.1 |
| c3-switch | +0.01 | 97.49 | 6.49 | 508.0 |
| c3 | −0.01 | 99.32 | 5.68 | 484.1 |
| c3 | 0 | 100.16 | 6.11 | 495.1 |
| c3 | +0.01 | 101.04 | 6.55 | 505.9 |

Use this table to compare width changes within a design. The beam model puts
c3 closer to 100 at all three widths. The [nominal plate screen](reducer-mutations.md#screen-the-proposed-children)
reverses that order, with c3-switch at 99.52 and c3 at 102.69.

These deterministic beam simulations provide no measured yield or physical
validation. Frame fallback and interior grounding warnings still need review
before fabrication. See the [sampling study](reducer-yield.md) for random
variation and [full verification](reducer-verification.md) for payload checks.
