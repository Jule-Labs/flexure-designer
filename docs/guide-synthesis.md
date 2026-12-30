# Find a parallel guide for a force target

Run from the repository root. The first command searches five widths. The second
locks both blades to the original width to reproduce a failed search.

```sh
uv run python -m flexure_designer_gen3.builder.guide_synthesis examples/guide-linear.target.json > run.json
uv run python -m flexure_designer_gen3.builder.guide_synthesis examples/guide-linear.target.json --widths-mm 0.5 > locked.json
```

The example is a synthetic straight line from zero to 7.65 N at 0.1 mm,
with a symmetric 0.02 N tolerance. Use positive displacement along either
drive direction. The stock stroke stays at 0.1 mm. A longer target interval
fails coverage. Omit tolerance on every point to rank by RMS error alone.

## Replay a search

Use `--widths-mm 0.4 0.5 0.6 --seed 75 --budget 2` to sample two of three
widths. The nominal 0.5 mm goes first when present. The seed shuffles the
remaining unique widths from sorted order. Each trial changes both in-plane
blade thicknesses together. All other parameters, anchors and connections
stay as recorded in `baseline`. Widths use the blade module's 0.05–5 mm
input range. Its validated band is narrower at 0.20–2 mm.

Inspect each trial's `gate.failures`, `gate.deferred_checks` and `score.unmet`.
Only candidates passing the wire EDM gate and the target scorer appear in
`ranked_widths_mm`, ordered by increasing RMS error then width. A failed
search describes only the widths tried. The locked example reaches about
4.429 N. The full search selects 0.60 mm and saves its composition in `selected`.

## Diagnose a missed target

When no width qualifies, inspect `closest_miss`. The locked 0.50 mm example
falls about 3.201 N below the lower limit of 7.63 N at 0.1 mm. The report
gives the input, signed force, target, local tolerance and distance outside
the band (`excess_n`). A varying tolerance can put the worst violation
somewhere other than the largest absolute force error.

Only attempts that miss the tolerance and pass every other search check
are considered. The smallest worst violation wins this comparison, with
ties going to the thinner blade. This is a diagnostic only. Selection
and verification stay empty. If a guide qualifies or no attempt meets
these conditions, `closest_miss` is null. Each scored violation remains
available under `score.tolerance_miss` in the corresponding attempt.

## Read the separate checks

The winner gets one extra trace outside the budget, doubling the continuation
resolution from 10 to 20. Compare the peak change, selected branch index and
branch count, eligibility, and both traces. Matching branch indices and counts
cannot prove that the two paths coincide.

In `verification.linear_reference`, `max_error_input_mm` locates the largest
absolute difference from the target. For a varying tolerance, the smallest
remaining allowance can occur elsewhere. Inspect `tightest_margin` for the
input, target force, reference force and local tolerance. Its `margin_n` is
the tolerance minus the absolute force error. The example gives 7.68 N
against 7.65 ± 0.02 N at 0.1 mm, missing the band by 0.01 N.

The check uses target knots and both ends of the requested interval,
interpolating force and tolerance at clipped ends. Tied extrema use the first
input, allowing four times floating-point epsilon times the larger force
scale at the two points (including tolerance for margins). The reported
maximum error and pass check still use the full set of values. The pass check allows 1e-12 N for rounding. Without a tolerance,
`tightest_margin` is null. The existing endpoint comparison uses the end of
the finer trace, which can extend beyond the target interval.

The independent small-displacement estimate sums two fixed-guided stiffnesses
of 12 EI/L³. The stage covers the last 5 mm of each 20 mm blade, leaving
15 mm exposed. For the selected guide the finer trace reaches about 7.647 N.
The linear estimate gives 7.680 N, outside the example band. Check
`verification.linear_reference.within_band` separately from search eligibility.
A null band result means no tolerance was supplied.

### Compare the two models over the requested interval

Read `verification.linear_reference.curve_difference` for the winner or a
rechecked alternative. For the example winner, the finer beam curve and the
linear estimate differ by about 0.0190 N RMS and at most 0.0329 N over
0–0.1 mm. Even when the models agree at the final stroke, they can disagree
at intermediate inputs.

The comparison uses the selected branch of the finer trace, clips it to the
target interval and integrates the squared difference over displacement.
Check `branch`, `covered_mm` and `unmet` before using the numbers. Partial
coverage leaves both errors null. A step-check warning can accompany a
numerical result. If the finer trace stops early, see `reference_unavailable`.

The target tolerance applies to each model’s fit to the requested force.
The difference between models has no pass threshold and leaves the search
ranking unchanged.

Both models share geometry and material assumptions. Neither establishes
stress margins, stability, manufacturing readiness or physical performance.
Review frame fallback warnings on stderr before using any exported geometry.

## Recheck alternatives

Use `--verify-top N` (Python `verify_top=N`) to recheck up to N eligible
widths, including the winner. The default is one. Each recheck adds a finer
trace outside the search budget. A failed trace or a disagreement leaves
the ranking intact and the remaining checks still run.

```sh
uv run python -m flexure_designer_gen3.builder.guide_synthesis examples/guide-linear.target.json \
  --widths-mm 0.5 0.5996 0.5997 0.6 0.6005 --verify-top 4 > shortlist.json
```

The search winner stays in `selected` with its own `verification`. The
`alternatives` list starts at rank 2. Each entry contains the width, search
RMS error, composition and separate verification. The list is empty when
only the winner is checked or no width qualifies.

Here the 0.6000 mm winner has a linear estimate of 7.680 N, outside the
7.63–7.67 N band at 0.1 mm. Rank 2 at 0.5997 mm gives about 7.6685 N,
inside the band. The tiny width increment illustrates sensitivity to the
model. It provides no evidence that a process can hold that increment.
