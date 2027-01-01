# Width sensitivity in Point design

Run the beam and clearance checks on a saved Studio guide or reducer from the repository root.

```sh
uv run python -m flexure_designer_gen3.builder.width_study \
  examples/guide-6061-laser.flexure.json examples/guide-width-plan.json > study.json
```

The example screens four blades at a 1 mm input stroke. With the illustrative ±0.05 mm band, the 11 simulated cases give 0.882–1.449 N input force and 62.0–73.1 MPa peak stress. The nominal force is 1.143 N. A 0.55 mm blade is below the project's 0.60 mm laser minimum even when the beam solution converges.

## Find clearance losses

Check `cases[].audit_warnings` before comparing results. A beam solve can converge even when a hinge lies outside its validated parameter range. Each case lists the composition audit warnings for its finished dimensions. An empty list means the audit returned no warnings. A null value means no audit result was available. A warning may describe a failure already recorded in `solve_error` or `failures`. Count that event once. Warnings alone leave the solve count and process checks unchanged.

Read `clearance_summary` separately for `motion_clearance` (collisions during travel) and `slot_clearance` (slots wide enough for the process). Compare `nominal_passed` with `reference_passed` to see the effect of the shared bias. Thin webs between cuts appear under `process_limits_passed` and `failures` as `min_web`, outside the clearance summary. The reference is the bias-only case when bias is nonzero and the nominal case otherwise.

For each check, `passed_cases`, `failed_cases` and `unavailable_cases` cover only the independent variations. Follow the names into `cases` for widths and solver messages. A failure appears in `lost_cases` only if the reference passed. An empty loss list can therefore mean the reference already failed or lacked evidence. With no independent variation all four lists are empty.

For a deliberately extreme software test, set `variation_mm` to 2.5 in a copy of the example bounds plan. The `all_high` case loses motion clearance while still passing slot clearance. The `all_low` case has nonpositive widths, so neither clearance check is available. This range is only for testing the report.

## See what changes when one width varies

For a nonzero bounds study, read `feature_effects.by_feature`. Each low and high entry gives the case name, finished width, changes in force, signed ratio and peak stress, and the clearance, geometry and process checks. Compare those checks with `reference_checks`. A delta is the case value minus the reference value. The reference is the bias-only case when the plan has a shared bias, otherwise nominal. All other widths stay at their reference values.

For example, reducing only bB to 0.55 mm lowers the predicted force by 0.127 N. Motion and slot clearance still pass, but the laser process check fails. Increasing only bB to 0.65 mm raises force by 0.149 N and peak stress by 5.25 MPa. These are separate simulated changes. Adding them across blades would ignore interactions.

A missing prediction on either side leaves its delta null. Follow the named case and `reference_case` in `cases` for the underlying evidence. The entire section is null for zero variation or uniform draws, which do not isolate individual widths.

## When all widths change together

For a bounds study, compare `feature_effects.combined.high.metrics` and
`feature_effects.combined.low.metrics`. For each metric, `combined_delta`
is the simulated change when every width moves to the same end of its band.
`sum_of_deltas` adds the changes from moving one feature at a time.
Both use the same reference, so a shared bias is counted only once.
`residual` is the combined change minus the sum. A missing individual
prediction leaves the sum and residual null. The combined prediction can
still be available, and vice versa.

In the guide example, widening every blade by 0.05 mm raises peak stress by
5.52 MPa. Adding the individual changes would predict a 10.64 MPa increase.
Peak stress can occur at different locations across cases. Use the combined
solve for that set of widths. The difference compares model predictions only. Check the named case for process
and clearance failures before interpreting the result.

## Choose the assumptions

Each finished width equals the selected nominal width plus a shared `bias_mm` plus an independent offset. Use a positive bias for wider finished features. If using a [coupon](experiments/2026-12-17-guide-stock.md), use measured minus drawn width in mm for comparable stock and cutting conditions. A single measurement cannot establish a distribution.

The study varies fixed-guided blades (including the reducer coupler) and lever hinge widths. A locked coupler sets its nominal width. Its manufactured width can still vary. The study keeps the selected layout, rigid parts, material, sheet thickness, mounts and stroke fixed. It does not rerun sizing or model kerf along every edge.

- `bounds` runs all features low, all high and one at a time at each extreme of ±`variation_mm`. The report includes nominal and any separate bias-only case. A zero band skips redundant variations.
- `uniform` draws independently within the same band in sorted feature ID order. Supply a positive sample count and an integer seed. For example, save this plan as JSON.

```json
{"unit":"mm","bias_mm":-0.01,"variation_mm":0.02,"distribution":"uniform","samples":20,"seed":7}
```

## Separate the bias shift from independent variation

Read `response_changes.metrics` for force, signed input/output ratio and peak stress. Each `bias_delta` subtracts the nominal prediction from the bias-only prediction. With zero bias, the reference is nominal and the shift is zero wherever a nominal prediction exists.

Each `variation_delta_range` gives the lowest and highest available changes from that same reference across the bounds cases or uniform draws. It excludes the reference itself. Both ends can therefore have the same sign. Missing predictions leave the affected differences null. With no independent cases the range is null.

For the 6061 guide and the 20-draw plan above, the shared −0.01 mm bias lowers the simulated input force by 0.0556 N, from 1.1427 to 1.0871 N. The independent offsets change it by another −0.0767 to +0.0705 N relative to 1.0871 N. These values include predictions below the laser width floor. Check the named cases in `variation_ranges` before using them.

## Read and replay the report

`observed_ranges` includes every available prediction across the listed cases, including nominal and cases with geometry or process failures. These are sampled extrema. They provide no worst-case guarantee or production yield estimate. Ratio is signed input travel divided by output travel.

For the bounds or uniform cases alone, read `variation_ranges`. Its `case_count` excludes nominal and bias-only references. The shared bias still applies to every varied width. Under `metrics`, each `range` includes all available predictions, even when a process check fails. Look up `minimum_cases`, `maximum_cases` and `unavailable_cases` by name in `cases` to see the offsets and checks. Tied extrema list every matching case. A null range means no predictions were available for that metric. A zero case count means the plan applied no independent variation.

In the guide example, ten variation cases contribute to the force range. The lowest and highest forces occur at `all_low` and `all_high`. The signed ratio reaches its extremes at `bB_low` and `bB_high`, when only blade bB changes.

Inspect `motion_clearance` for collisions at the sampled stroke positions and `slot_clearance` for gaps below the project's process limit. A null result means the check was unavailable or inconclusive, including when plate construction fails. The process limits flag also includes Studio’s minimum web between cuts (including mounting holes) for both supported processes. It is null if the plate cannot be checked and no process failure is established. Inspect `failures` and `gate_error` alongside the process and geometry flags. The failed solve count includes nonpositive widths rejected before solving. Missing predictions remain null. These simulations supply no physical validation or export approval.

To repeat the study with the same software version, use the original project and save the report's `plan` object as the plan file. The report also stores the full selection for Python replay.

```python
import json
from pathlib import Path
from flexure_designer_gen3.builder.width_study import Selection, WidthPlan, study

saved = json.loads(Path("study.json").read_text())
repeat = study(Selection.model_validate(saved["selection"]), WidthPlan(**saved["plan"]))
```
