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
