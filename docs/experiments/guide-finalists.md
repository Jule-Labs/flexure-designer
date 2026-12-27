# Do guide finalists still pass after verification?

The [example](../../examples/guide-finalists.json) contains the protected strategy
from the [Evolve control](https://github.com/Jule-Labs/flexure-designer/pull/117)
at commit `81dfb4ea`. Seed 17, three generations and a 0.6 mm lock on bA produced
12 screens. The example retains the IDs, widths, scores and survivor history
needed to repeat the checks. No previous verdict is required.

From the repository root, choose a new report filename and run

```sh
uv run python -m flexure_designer_gen3.builder.guide_finalists \
  examples/guide-finalists.json verified-17.json --mode protected
```

You can also supply the original Evolve `run.json`. Choose one strategy with
`--mode dimensions`, `--mode structural` or `--mode protected`. Each finalist
can take several minutes. The command keeps the source file intact and refuses
to overwrite the report.

## Compare families

In the JSON report, `passing_family_count` counts distinct guide layouts with
at least one full nominal Studio pass. Under `families`, compare `compound`
and `direct`. Each entry gives the number of `finalists`, how many were
`verified`, and the lowest verified input force (`best_force_n`) with its
trial ID (`best_id`). Equal forces favor the lower ID.

A family with zero finalists was absent from the final pool. A family with
finalists but zero passes has no verified result. Both have null best fields.
Inspect individual checks and notes to distinguish failures from incomplete
solves. Earlier generations and width variations do not count toward this summary.

For the seed 17 example below, three passing finalists represent two families.
Trial 0 leads the compound guides and trial 2 leads the direct guides.

## Reading the report

The control uses a 3 mm 6061-T6 laser-cut plate, same-direction 1 mm travel and
a 138 MPa stress limit. The command checks the brief, process, web floor and
locked widths against the bundled control. It reconstructs the direct or
folded layout and replays the final screens before starting any plate solves.
Changed scores or inconsistent finalist order stop the comparison. This checks
the supplied finalists only. It does not replay the ancestry or selection history.

Each row retains its strategy-local ID, family and individual widths. The
`control_selection` records the starting dimensions. Read the actual dimensions
from each finalist’s `widths`. The original `rank` lists the number of missed
checks, force in N and absolute travel error in mm. The replayed `screen`
includes the names of the missed checks.

`verification` records the Studio checks and, when available, the full scorecard.
Studio combines stroke-matched beam analysis with linear plate verification.
Stress is a corrected beam estimate. The force check uses the more demanding of
the beam prediction and its plate stiffness correction. Neither number is a
physical measurement. The control has no payload requirement.

Compare `screen_position` with `verified_position`. Only full passes receive
a verified position, ordered by increasing input force with ID breaking ties.
Failed and inconclusive rows remain in screen order with a null verified
position. If no design passes, inspect the missed checks and notes. An empty
final pool produces an empty list. This report does not authorize export.

## Seed 17 results

These are simulation outputs for the protected strategy at 1 mm input travel.
The original folded guide stayed first. Both direct guides missed the 138 MPa
stress limit in the screen. On recheck, one met it and one still exceeded it.

| Trial | Family | Screen force (N) | Studio force (N) | Screen stress (MPa) | Studio stress (MPa) | Studio result |
|---|---|---:|---:|---:|---:|---|
| 0 | Folded | 1.028 | 1.145 | 62.91 | 67.58 | Pass, first |
| 8 | Folded | 1.034 | 1.153 | 63.29 | 68.04 | Pass, second |
| 2 | Direct | 4.070 | 3.191 | 159.22 | 135.45 | Pass, third |
| 6 | Direct | 4.243 | 3.324 | 163.59 | 139.05 | Failed stress |

Trial 2 has two 0.6 mm blades. Trial 6 changes bB to 0.6165 mm. The small
margins warrant a check against manufacturing variation. This single control
does not determine whether family protection helps on the reducer challenge.

Plate construction reported one trapped island removed from each folded layout
and none from either direct layout. Neither folded guide triggered a dropped
functional piece failure. Review the loose cutout with the shop before cutting.
