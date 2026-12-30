# Evolve · 100:1 reducer depth screen

This first [reducer benchmark for #88](https://github.com/Jule-Labs/flexure-designer/issues/88)
holds the two-lever compound platform layout fixed and changes plate depth
on every flexure. It uses the frozen S6 wire EDM brief, including a 1 mm drive,
same-direction reduction, 0.32 kg payload and 150 Hz minimum resonance.
It establishes a baseline for later searches. It does not compare strategies.

From the repository root, choose a new output file in an existing directory.

```sh
uv run python -m flexure_designer_gen3.builder.reducer_screen reducer.json --depth-mm 3 8 12
```

Supply distinct depths within the S6 range of 3 to 20 mm. The report keeps
the input order, requirements, spec checksum and individual fast scorecards.
Inspect `missed` for diagnostics with negative margins. A missing frequency
is null. An empty list of misses cannot establish a pass. Inspect the verdict,
notes and diagnostics for unavailable checks.

Read the signed `ratio_in_over_out` and `ratio_in_band` separately. The fast
model records the ratio as information, so a value outside the inclusive
70 to 130 band can coexist with an empty `missed` list. A missing ratio gives
null for both fields. The single-mesh estimate does not establish convergence.

If the terminal says `readout flagged`, inspect `realized_readout_flags`
in the scorecard diagnostics before relying on the ratio. The warning can
appear even when the ratio is inside the band or unavailable. It adds no
negative margin by itself.

## Example simulation

| Plate depth | In-plane payload mode | Out-of-plane payload mode |
|---|---:|---:|
| 3 mm | 657.6 Hz | 47.9 Hz |
| 8 mm | 1024.5 Hz | 161.6 Hz |
| 12 mm | 1210.8 Hz | 247.3 Hz |

The 3 mm trial misses the out-of-plane limit. All three verdicts are
`unjudgeable` because fast screening uses beam payload estimates and a
single plate mesh for the ratio. It cannot establish mesh convergence or
full compliance. These frequencies are simulated with the drive held.

During this example the geometry tools reported a fallback frame boundary,
three removed trapped islands and a mount tab cut back around the mechanism
at `in_mB`. Review the plate outline and grounding before using this geometry.
No physical measurements or fabrication approval are implied.
