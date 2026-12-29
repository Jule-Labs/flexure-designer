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
The terminal and JSON show separate `failed` and `inconclusive` counts. Earlier generations and width variations do not count toward this summary.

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

When no finalist passes Studio, look at `fewest_misses`. The command lists
each tied trial ID and its missed check keys in screening order. For example,
a trial missing only stress and another missing only drift tie, regardless of
the size of either miss. Inspect each trial’s `verification.checks` for values,
limits and units before deciding what to change.

The count covers only nominal `verification.checks` rows. Additional scorecard
diagnostics, such as a failure to establish mesh convergence, can break a tie
in engineering terms without changing this count. Inspect the scorecard and notes.
The comparison excludes inconclusive results,
failures with unresolved checks and failures without a named missed check.
An empty list can mean a design passed or no comparable failures were available.
Check the individual verdicts and notes. No failed trial receives a rank.

Compare `screen_position` with `verified_position`. Only full passes receive
a verified position, ordered by increasing input force with ID breaking ties.
Failed and inconclusive rows remain in screen order with a null verified
position. If no design passes, inspect the missed checks and notes. An empty
final pool produces an empty list. This report does not authorize export.

## Did verification change the ranking?

The command prints three lists of trial IDs. The JSON report stores them under
`ranking`. Start with `screen_order` for all finalists. The list
`passing_screen_order` keeps only full passes in their original order.
Compare it with `verified_order` to see how those same designs rank by force.

- `leader_changed` compares the first screened finalist with the first full
  pass by force. It is null when no finalist passed.
- `reordered` compares the relative order of the full passes. It is null
  when fewer than two passed.
- `failed_ids` and `inconclusive_ids` explain which trials dropped out.
  An inconclusive trial could still affect the ranking if resolved.

For example, if the screen ranks trials 0, 8 and 2, trial 0 fails, and
the verified order is 8 then 2, the leader changed but the two passing
trials kept their order. A verified order of 2 then 8 would also indicate
a reversal.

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

## Recheck the same width changes on every finalist

Choose a finished-width change in millimetres and a new output file. For example,

```sh
uv run python -m flexure_designer_gen3.builder.guide_finalists \
  examples/guide-finalists.json widths-17.json --mode protected --variation-mm 0.01
```

Each finalist gets two additional `width_cases`. The first subtracts 0.01 mm
from every blade and the second adds 0.01 mm to every nominal blade width.
A lock fixes the design dimension during search. It cannot prevent manufacturing
variation. For seed 17 the locked bA starts at the 0.60 mm laser minimum, so
all four low cases fail the width check at 0.59 mm before the plate solve.

Inspect each case’s signed `offset_mm`, finished `widths` and `verification`.
Cases at or above the minimum use the same Studio checks as the nominal design.
An inconclusive solve stays inconclusive. The ranking still uses nominal results.
The terminal and JSON `width_summary` group the trial IDs across all three widths.

- `passing_ids` lists finalists that passed all three checks, in nominal force order.
- `failed_ids` lists finalists with at least one case marked `failed`, even if
  another width was inconclusive.
- `inconclusive_ids` lists finalists with an unresolved case and none marked
  `failed`. A timeout can leave individual checks marked `ok: false` even
  though the case is inconclusive. Inspect those misses before retrying. The
  terminal names measured nominal misses for both failed and inconclusive
  finalists, including when another finalist passes. When a nonverified nominal
  case has no measured misses, the terminal shows its first note instead.

The last two lists follow screen order. For the seed 17 example above,
`failed_ids` contains 0, 8, 2 and 6 because of the low-width case. A design
can still appear in the nominal ranking. Omitting the option or choosing
zero runs only the nominal checks and omits `width_summary`.

These two simulated cases test a shared width shift. They do not cover
independent blade errors, establish a manufacturing tolerance or predict yield.
