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
