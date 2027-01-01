# Choose a guide under manufacturing variation

The 0.60 mm blades of the [6061 guide](../examples/guide-6061-laser.flexure.json) give a lower nominal force than 0.65 mm blades. They also sit exactly at the example laser process minimum. A small negative width error can therefore change which design you prefer.

## Reproduce the decision

Run from the repository root. The [included numerical reports](../examples/robustness) let you compare the designs without running a solver.

```sh
uv run python -m flexure_designer_gen3.builder.width_ranking \
  examples/robustness/guide-60-17.json examples/robustness/guide-65-17.json \
  --objective nominal > nominal.json

uv run python -m flexure_designer_gen3.builder.width_ranking \
  examples/robustness/guide-60-17.json examples/robustness/guide-65-17.json \
  --objective robust --recheck examples/robustness/guide-65-42.json > robust.json
```

Read `selected`, `nominal_order` and `robust_order`. The two candidates share the same 1 mm drive, 3 mm stock, brief and laser process. Each blade has an independent uniform offset of ±0.04 mm with no shared bias. This is an illustrative assumption. The short fixtures deliberately use just two draws each.

| Blade width | Nominal input force | Seed 17 screens passed | Seed 42 recheck |
|---|---:|---:|---:|
| 0.60 mm | 1.143 N | 0/2 | — |
| 0.65 mm | 1.449 N | 2/2 | 2/2 |

The nominal objective selects the thinner design. The robust objective selects the thicker design because it clears more of the same scenarios. Each case in `candidates` includes the checks it missed. The recheck uses the selected geometry and a separate seed. Its results are reported separately and never used to choose the winner.

## Read the independent recheck

Check `recheck.comparison.fresh_nominal_status` first. If it is `fail` or `unresolved`, investigate `recheck.cases.nominal` before relying on the result. The original selection stays visible even when the new nominal screen disagrees.

`change_percentage_points` subtracts the selected design’s ranking pass fraction from its fresh pass fraction. In the example both runs pass 2 of 2 draws, so the change is zero. Each run uses its own sample count, including unresolved draws. A sample name in one run has no relationship to the same name in the other.

`possible_change_percentage_points` shows how resolving missing results could change the difference. The minimum gives every unresolved ranking draw a pass and every unresolved fresh draw a failure. The maximum reverses those assumptions. These bounds describe only the simulated draws. They cannot establish sampling uncertainty or production yield.

## See which scenarios change the decision

Read `paired_scenarios` under either objective. The baseline is the eligible candidate with the lowest nominal force magnitude. Each other nominally eligible design lists its extra nominal force in N and the names of the matched variations in five groups. A case goes into `unresolved` if either screen lacks evidence. Otherwise both designs pass, both fail, or only one passes.

In the example, `guide-65-17.json` costs about 0.306 N more at nominal dimensions. Both `sample_1` and `sample_2` appear in `alternative_only_pass`. Look up those names in the thinner design’s `cases` to see the minimum web failures, and in `offsets_mm` to see the blade changes. Two simulated draws cannot establish production yield.

The groups cover the same variations used for ranking. They exclude the independent recheck and any separate bias reference unless bias is the only variation. With no variation the groups are empty. With no eligible baseline the comparison is null.

## Compare other reports

Use one distinct filename per candidate. Input follows the Studio JSON report from [width study #112](https://github.com/Jule-Labs/flexure-designer/pull/112). The bundled files were generated with commit `43a33fd0`, changing only `size.thickness` in the example project and using the plan saved in each report. To reproduce them in a checkout with the study module, save the plan object as JSON and run

```sh
uv run python -m flexure_designer_gen3.builder.width_study guide.flexure.json plan.json > study.json
```

- The comparison checks the saved selection, including stock depth and any coupler lock. A lock fixes nominal size. Finished widths can still vary. Each report must agree on brief, process limits, scenario names, bias and per-feature offsets. Row order is immaterial.
- The screen covers input force magnitude, signed ratio, peak stress, motion and slot clearance, geometry and process flags. Nominal failures and incomplete results remain visible but are excluded from both rankings.
- Robust ranking counts passed variations, breaking ties by lower nominal force and then filename. A bias-only study counts the biased case. With zero bias and zero variation both orders agree. If no eligible candidate passes any requested variation, robust selection is empty.
- Uniform studies report a simulated fraction with all draws in the denominator, including unresolved draws. A separate bias-only reference is excluded from that fraction. Bounds studies report counts without assigning probabilities. An independent recheck requires a different seed, no reused draws and the same uncertainty assumptions.
- The reader compares reported evidence. It does not certify the solver results or establish measured production yield. Recheck drift, stiffness, rotation and the realized plate separately before relying on a choice.

## Could missing results change the choice?

Read `robust_sensitivity` alongside the case details. In the example above the
0.65 mm guide has two confirmed passes and the 0.60 mm guide has two confirmed
failures. There are no unresolved draws, so `challengers` is empty.

If both thin-guide draws were unresolved instead, its pass count could range
from zero to two. At two passes it would tie the wider guide and win on lower
nominal force. The thin guide would appear in `challengers`, while
`confirmed_choice` would still name the wide guide. Inspect the unresolved
cases before relying on that choice.

- `pass_count_bounds` includes only nominally eligible candidates. The upper
  count treats every unresolved variation as a potential pass for that candidate
  and holds the other counts fixed. This conservative bound can include cases
  with other reported failures. It makes no probability estimate.
- `could_change` is true if a challenger can overtake the current choice under
  those assumptions, including by winning a tie on force and then filename.
  If no variation passed, the choice stays null and the list identifies designs
  that could gain a first pass. With variation disabled the nominal order applies.
- This analysis always describes the robust objective. It leaves `selected`,
  the independent recheck and both ranking orders unchanged.

## Check the saved draws

For a uniform study with a nonzero band, the comparison regenerates each sample from the saved seed in sorted feature ID order. It checks the offsets for each named sample in every candidate and in the independent recheck. This catches altered draws even when both candidates agree. It does not rerun the mechanical solver.

Keep the original JSON precision. You can reorder rows and keys. If an offset differs, regenerate the study from the intended plan before comparing it. Different seeds can produce identical draws, so the recheck also rejects samples shared with the ranking run.

## Inspect warnings before accepting a result

Each candidate and the independent recheck list `cases_with_warnings` and
`cases_without_audit_data`. Both include nominal and perturbed cases where
applicable. Cases with an empty warning list appear in neither group.

Read `candidates.<design>.cases.<scenario>.audit_warnings` and compare it with
`recheck.cases.<scenario>.audit_warnings` for the independent sample. A passing
case can still use a hinge outside the model’s validated range. Warnings
provide context and leave eligibility, pass fractions and ordering unchanged.

An empty list means the audit reported no warnings. A null value means the
audit was unavailable or the saved study predates warning capture. Ranking
reads the saved reports and cannot reconstruct missing warnings.
