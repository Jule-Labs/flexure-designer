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

## Read the separate checks

The winner gets one extra trace outside the budget, doubling the continuation
resolution from 10 to 20. Compare the peak change, selected branch index and
branch count, eligibility, and both traces. Matching branch indices and counts
cannot prove that the two paths coincide.

The independent small-displacement estimate sums two fixed-guided stiffnesses
of 12 EI/L³. The stage covers the last 5 mm of each 20 mm blade, leaving
15 mm exposed. For the selected guide the finer trace reaches about 7.647 N.
The linear estimate gives 7.680 N, outside the example band. Check
`verification.linear_reference.within_band` separately from search eligibility.
A null band result means no tolerance was supplied.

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
