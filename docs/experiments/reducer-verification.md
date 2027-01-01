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
When the only negative margins are `realized_not_mesh_converged` or
`realized_parasitic_not_mesh_converged`, the report shows `inconclusive`.
The mesh spread is too large to decide whether the ratio or drift meets
its limit. This can happen even when both estimates fall inside the band.
The evaluator uses fixed meshes with 8 and 16 elements across a flexure.
Try a different geometry with more margin to the limit and compare both
readings again. The evaluator checks each quantity independently. For example, a clearly
reversed output fails the ratio check even if drift is unresolved.

An untrusted displacement reading (`realized_readout_untrusted`) also
leaves the status inconclusive when there is no independent miss.
Check the output anchor and the rigidity of its supporting body before
relying on the reported ratio. A flag on either mesh prevents the evaluator
from judging ratio or drift and from correcting beam stress with plate
stiffness. The report lists the skipped correction under `not_checked`.
The original beam stress limit still applies.
The raw `scorecard.verdict` stays `fail` so you can inspect the evidence.
A separate missed limit, such as a payload frequency below the minimum,
still gives `failed`. The [guide-width check](reducer-width-verification.md)
uses the same rule.

A timeout, solver error or unjudgeable verdict gives `inconclusive`, even
when another check already measured a miss. Inspect `scorecard.diagnostics`,
`scorecard.notes` and `scorecard.gate_inputs` alongside the requirements
and spec checksum.

## Example at 8 mm

For the 1 mm drive and 0.32 kg payload, the two plate meshes gave signed
input/output ratios of 99.447 and 99.405. The corrected stress estimate was
436.3 MPa against a 750 MPa limit. The out-of-plane payload estimate was
161.6 Hz against a 150 Hz minimum. The full simulation passed.

During geometry construction at 8 mm, the frame boundary fell back to the
mechanism bounding box plus a margin, and the plate builder removed three
trapped islands. These geometry warnings may be absent from the full worker’s
terminal output and JSON. Review the resulting outline.

The scorecard also warns that the generated frame cannot route a tab to
the interior mount `in_mB`. The simulation assumes that mount is grounded.
Its physical attachment remains unresolved. This result gives no physical
validation or fabrication approval.

## Inspect the outline

The verification JSON contains no drawing. From the repository root, run
this example after choosing an unused PNG filename.
Set the same depth as the report. The code applies the rated 1 mm drive
stroke before constructing the wire EDM plate.

```sh
uv run python - <<'PY'
from dataclasses import replace
from flexure_designer_gen3.builder.design_bench.pilot_baselines import s6_reference_two_lever_guided
from flexure_designer_gen3.design_agent.render import render_composition_png

comp = s6_reference_two_lever_guided(8)
anchors = tuple(replace(a, max_stroke_mm=1.0) if a.role == "input" else a for a in comp.anchors)
render_composition_png(replace(comp, anchors=anchors), "s6-outline.png",
                       process="wire_edm", view="plate", deformed=False)
PY
```

Open `s6-outline.png` and check for fallback banners. If the plate is unavailable,
the renderer may show the member layout instead. This preview is for inspection
only and carries no manufacturing clearance.

## Check selected parents and children

Use the seed and trial IDs from the [first-generation experiment](reducer-mutations.md).
For example, compare the switched child with its same-width sibling and
their parent. Choose a new output filename.

```sh
uv run python -m flexure_designer_gen3.builder.reducer_trial_verify --seed 17 --output trials-17.json c3-switch c3 p3
jq '.trials[] | .scorecard.gate_inputs as $g |
    [.id, .family, $g["G2.realized_ratio_in_over_out_n8"].value,
     $g["G2.realized_ratio_in_over_out_n16"].value,
     $g["G5.payload_f1_hz"].value, $g["G5.oop_f1_hz"].value, .status]' trials-17.json
```

The command regenerates each design from the seed using the current recipes.
Keep the software revision with the report. Compare the returned compositions
and S6 spec checksum with your screen before drawing conclusions. A switch
changes both the drive attachment and the second coupler length.

The command checks all IDs before running the first solver. Supply each ID
once. The switched child ID depends on the seed. Each requested design gets
one full simulation, in argument order, with a five-minute timeout per design.
Use `--output` to avoid overwriting an existing file. Without it the command
prints JSON to standard output. The report is written after all simulations
finish. For long runs, use one command and a separate filename per trial
to preserve earlier results if interrupted.

- `pass` means the full S6 simulation passed.
- `fail` can indicate a missed requirement or a solver failure such as an
  under-resolved mesh, unresolved anchor patch or divergent solve. Inspect
  the scorecard diagnostics before drawing conclusions about the design.
- `inconclusive` includes worker errors, timeouts and mesh disagreement or
  untrusted readings without another failure. The original verdict is retained.

This checks nominal designs. Review mount access and the generated outline
before planning a build. Physical performance and manufacturing yield remain
unverified.

### Seed 17 sibling comparison

Both children of `p3` changed `in_bA` and `in_bB` from 0.38 to 0.50 mm.
The two full runs used the same S6 requirements and matched the screened
compositions exactly. Neither scorecard listed skipped checks.

| Trial | Drive | Ratio (8 across) | Ratio (16 across) | In-plane (Hz) | Out-of-plane (Hz) | Simulation |
|---|---|---:|---:|---:|---:|---|
| c3-switch | Platform | 99.518 | 99.477 | 1053.9 | 174.9 | Pass |
| c3 | Intermediate | 102.690 | 102.646 | 81.0 | 143.5 | Fail |

Both signed ratios stayed in the 70–130 band. Only the intermediate drive
missed the two 150 Hz payload frequency floors. The platform drive still
reported a blocked mount tab at `in_mB`. Its simulation assumes that the
mount is grounded, and the build needs a separate attachment. This pair
alone cannot tell us whether family protection helps across seeds.
