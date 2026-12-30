# Evolve · Parallel guide control

Does preserving a second family change which guide wins? This first [Evolve experiment](https://github.com/Jule-Labs/flexure-designer/issues/88) starts from the bundled 3 mm 6061-T6 laser guide. It uses the two existing guide recipes and runs locally.

## Measure the first verified pass

Run one strategy with a new JSON output path. Each full Studio check can take
several minutes. In the worst case every generated design needs a check.

```sh
uv run python -m flexure_designer_gen3.builder.guide_first_pass first-17.json \
  --mode protected --seed 17 --generations 3 --lock-ba
```

The seeded search finishes before verification starts. `screen_budget` allows
four trials per generation. `screens_completed` can be smaller if no parents
survive. Studio then checks the exact blade widths in creation order, including
discarded trials and those with failed or inconclusive screens. Each entry in
`attempts` pairs the original trial with its independent Studio result.

`first_verified_at` counts Studio attempts from one, including any earlier
inconclusive solves. A null value means no observed pass. Check the notes for
unresolved evidence before drawing conclusions. Verification stops at the
first pass, so this report cannot identify the best design.

In the example, 12 screens completed and trial 0 passed on the first Studio
attempt. The `dimensions`, `structural` and `protected` strategies share this
nominal compound guide with four 0.6 mm blades for every seed and lock setting.
While it passes Studio, the default first-pass count is always one.

Add `--children-only` to skip generation zero during verification. The search
still screens all starts. The first child has trial ID 4 and Studio position 1.
Two generations produce one batch of children. To compare `structural` with
`protected`, use at least three generations. The first four children (trial
IDs 4–7) are identical under both strategies for matching seeds and locks.
If any of them passes, both strategies report the same first-pass position.
If no children are generated, the attempts list is empty. Compare runs with the same seed, generation budget and lock setting.
Choose an existing output directory and a fresh filename for each simulation.

### Limit Studio checks

Add `--max-attempts 2` to spend at most two Studio checks per run. With
`--children-only`, this checks trial 4 and then trial 5 if needed and available.
Inconclusive checks count toward the limit. The seeded search is unchanged.
Use the same positive limit across strategies, or omit it for no cap.

The report records `max_attempts` (null when unlimited) and `eligible_trials`
after filtering. Read `stop_reason` alongside `first_verified_at`:

- `verified` means a check passed, even if it used the last allowed attempt.
- `budget_reached` means no pass was observed and eligible designs remain
  unchecked. Subtract the length of `attempts` from `eligible_trials` to count them.
- `exhausted` means no pass was observed and no eligible designs remain.
  This includes runs with zero eligible designs.

## Run and inspect

From the repository root, choose a new output directory per run.

```sh
uv run python -m flexure_designer_gen3.builder.guide_evolution guide-17 --seed 17 --generations 3 --lock-ba
```

Open `guide-17/index.html` in a browser. Each generation shows the ranked survivors for all three strategies. The same candidate ID in successive generations of one strategy identifies a retained parent. IDs are local to a strategy. For each new child, follow its parent ID back to an earlier generation. The full record in `run.json` includes rejected trials, blade widths in mm, brief, checks and any solver errors.

### Browse generations

In `index.html`, use **Survivors by generation** to see when a family disappears
or returns. Each strategy counts its retained direct and compound guides,
including parents that survived another round. **Promising** counts the subset
that missed no screening checks, regardless of family. A row with **No survivors**
records an empty pool. **Stopped** means the strategy ran no further trials.

Choose a generation to inspect its designs and new trials. **Back to generation
index** returns to the table without clearing a pinned survivor.

Follow a survivor’s **from** link to highlight its parent in the same strategy.
For example, in the seed 17 run, pin Protected #6 in generation 2 and follow
**from #2 · G0**. Trial 6 first appeared in generation 1, so the link takes
you to the pool that supplied its parent. Choose **Compare** on the highlighted
parent to inspect the changes. Browser Back returns to the previous view.

Expand **New trials** under any strategy to see only the candidates first screened in that generation. Starting designs list all blade widths. Children show the parent ID, any family switch and the blades added, removed or resized. **Retained** describes selection for that generation. A failed trial can still be retained. Read the missed requirements or the reason for an inconclusive screen, even if the search stopped without a survivor. Downloads contain only survivors.

1. Choose **Download generation** under **Protected** in generation 1, or use `protected-1.flexure.json` directly.
2. In Flexure Designer, choose **Project → Open project** and select that file. Open any survivor in the design list.
3. Choose **Duplicate** before editing. In **Tune flexures**, check the lock on bA and add any other width locks. Save the branched project to a new file. The run directory remains a snapshot.

To replay, use the same software version, seed, generation count and lock option with a different output directory. Compare the trial widths, parent IDs and ranked `survivors` arrays. Omit `--lock-ba` to let the search resize all blades. The lock fixes bA's width at 0.6 mm. Its length can change between recipes.

## Replay a saved search

Run the following command in the same software environment that generated
the record. It reads the saved file and prints a summary without updating
the gallery, projects or run directory.

```sh
uv run python -m flexure_designer_gen3.builder.guide_replay guide-17/run.json
```

Replay rebuilds all three strategies from the fixed control, seed, budget
and bA lock. It checks every trial, including rejected children, parent IDs,
widths, metrics and reasons for inconclusive screens. It compares survivor
IDs in rank order at every generation. A search that stopped without parents
must stop again at the same generation.

A successful command prints completed screen counts and final survivor IDs.
The comparison is exact, so even small numerical differences between solver
builds can cause a mismatch. A mismatch exits with a nonzero status. New runs
record the package version. Older records report `recorded_version` as
`null` and still undergo the full comparison. A matching version does not
identify a particular source commit or dependency set. Replay checks beam
screen reproducibility only. Plate verification remains a separate step.

## Branch from a saved survivor

Use the software environment that produced `run.json`. Branching requires
an [exact replay](#replay-a-saved-search), even if the original gallery and
project files are gone. For the seed 17 run above, select trial 4 from generation 1
of the protected strategy and lock the inner blade `in_cA` as well as `bA`.

```sh
uv run python -m flexure_designer_gen3.builder.guide_branch guide-17/run.json \
  branch-4.flexure.json --mode protected --generation 1 --trial 4 --lock in_cA
```

The terminal reports the reproduced beam screen status and any missed
checks. For example, trial 2 in protected generation 2 misses the stress
check. You can still open that survivor to revise it. A successful command
means the project was written.

Choose **Project → Open project** and open the new file. Use the trial ID
shown in the gallery. Generation numbers start at zero.
Repeat `--lock` for additional blades or omit it to keep the original locks.
The command checks the whole replay before writing a new file. It rejects
a trial outside the selected survivor pool, an absent blade or an existing
output path. The branch carries the original brief and beam screening
label. Validate the geometry in Freeform before relying on its performance.
For this example the plate preview reported a fallback frame boundary and
a removed trapped island. Inspect the outline and grounding before use.

## Compare two survivors offline

Choose **Pin** on a survivor, then **Compare** on another survivor in any generation or strategy. The first column of results stays pinned when you close the dialog. **Clear pin** or reloading the page removes the selection. The comparison runs in the browser and leaves the saved run and projects unchanged.

For the seed 17 run above, pin **Dimensions** generation 0, #0 and compare **Protected** generation 2, #2. The direct guide needs about 3.043 N more drive force in the linear screen and misses the stress check. The two inner blades of the compound guide have no direct counterparts. A dash indicates missing values, never a zero width. Changes use the unrounded screen values. A retained survivor may still have failed checks.

The same comparison shows absolute travel error increasing from 0.115 to
0.988 µm. The displayed change is 0.872 µm because the gallery subtracts
before rounding. The error measures how far signed output travel falls
from the 1 mm target. Output rotation is shown as a magnitude in microradians. Each stiffness
ratio divides the cross-axis or Z stiffness by travel-axis stiffness.
A lower ratio means less stiffness in that direction relative to travel.
These values come from the original beam screen. A dash means a value
or change is unavailable.

The model gives nominally rigid links finite stiffness. Small differences
in travel error or rotation can depend on that assumption. The displayed
decimal places aid comparison and do not establish physical accuracy.

To repeat this interaction with Playwright and Chrome, run `python scripts/ui_smoke/evolve_pin_smoke.py guide-17/index.html`.

For the separate 100:1 challenge, see the [reducer depth screen](evolve-reducer.md).

## What changes between strategies

The direct guide has two blades connected to a crossbar. The compound guide has four blades and a folded return. Each family starts with nominal widths and a second design with 0.2 mm added to each unlocked blade. All strategies use the same four starts, mounts, input and output, stock, positive 1 mm drive and 1:1 target. Each subsequent generation adds four distinct children to the surviving parents.

- **Dimensions** changes one unlocked blade width per child within ±0.15 mm, bounded by the 0.6 mm laser floor and 2 mm guide search maximum.
- **Structural** also switches one child per generation to the other recipe. Shared widths transfer and new blades start at nominal width before mutation.
- **Protected** makes the same kinds of changes and reserves up to two places per family among the four survivors. The best remaining candidates fill any vacancies.

Selection minimizes missed checks first, then input force and absolute travel error. Earlier IDs break ties. **Promising** means no missed screening checks. **Failed** designs retain their missed checks in `run.json`. The gallery, pinned comparison and branch command explain abbreviated codes alongside each warning. For example, `z` compares out-of-plane stiffness to travel-axis stiffness, while `k_z` measures out-of-plane stiffness in N/mm. **Inconclusive** trials cannot become parents. If all starting solves are inconclusive, that strategy stops and records why.

## Compare matched seeds

Run all three strategies on each distinct seed and print one JSON report to standard output.

```sh
uv run python -m flexure_designer_gen3.builder.guide_batch --seeds 17 42 73 --generations 3 --lock-ba
```

Each row covers one seed and strategy. Compare `evaluated` with `budget_per_mode` to spot early stops. The first four evaluations are shared starts. Only later trials count toward `promising_children`. First-hit evaluation numbers start at 1, while `best_promising_id` starts at 0 to match the single-seed gallery. A missing hit or best candidate appears as JSON `null`. Rerun the single-seed command with the same options to inspect that candidate.

`promising_families` covers the entire search. `survivor_families` includes the final retained designs even when they missed checks. A failed trial can miss multiple checks. Solver errors appear separately under `inconclusive_reasons`.

### Which designs did family protection keep?

Each protected row includes `selection_changes`. For each generation the
report applies ordinary selection to the same retained parents and new
trials. It lists only generations where the two selections differ. An empty
list means protection never changed the pool. Generation 0 is the shared start.

- `added_ids` lists the trials kept only by protection, in protected rank order.
- `displaced_ids` lists the trials ordinary selection would have kept instead,
  in ordinary rank order.
- `promising_delta` is the protected count of promising survivors minus the
  ordinary count. It cannot be positive because ordinary selection ranks
  promising trials first. Zero means the count stayed the same even though
  different trials survived.

Look up each ID in the protected run for the same seed. The next comparison
uses the actual protected parents again. A parent can appear in several
generations, so adding the counts across generations can count it more
than once. The comparison does not simulate descendants of displaced trials.

## Results on the control

Three generations with bA locked gave 12 evaluations per strategy per seed. The table counts promising trials over all generations, including the shared starts.

| Seed | Dimensions | Structural | Protected |
|---|---:|---:|---:|
| 17 | 4 | 4 | 5 |
| 42 | 3 | 2 | 2 |
| 73 | 4 | 5 | 4 |

Each strategy produced 8 promising children across 24 child evaluations. Only the compound family produced promising trials. In all nine searches the original compound guide ranked first at 1.028 N and 62.9 MPa in the linear beam screen. Its blades were already at the width floor. Ordinary selection lost the direct family by the final generation. Protection retained two direct designs each time, both with missed checks. This easy control gives no reason to enable family protection by default.

For seed 17 at generation 2, protection kept direct guides 2 and 6 instead
of compound guides 4 and 9. Both direct guides missed checks. Both displaced
guides were promising, giving `promising_delta` of −2. At generation 1
the same direct guides took the places of two other failed trials, so the
count of promising survivors was unchanged.

These are beam estimates and geometry checks. No independent plate verification, payload assessment or physical test was performed. The harder reducer comparison, verification-driven ranking and interactive evolution workspace remain open.
