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

## Run and inspect

From the repository root, choose a new output directory per run.

```sh
uv run python -m flexure_designer_gen3.builder.guide_evolution guide-17 --seed 17 --generations 3 --lock-ba
```

Open `guide-17/index.html` in a browser. Each generation shows the ranked survivors for all three strategies. The same candidate ID in successive generations of one strategy identifies a retained parent. IDs are local to a strategy. For each new child, follow its parent ID back to an earlier generation. The full record in `run.json` includes rejected trials, blade widths in mm, brief, checks and any solver errors.

Expand **New trials** under any strategy to see only the candidates first screened in that generation. Starting designs list all blade widths. Children show the parent ID, any family switch and the blades added, removed or resized. **Retained** describes selection for that generation. A failed trial can still be retained. Read the missed requirements or the reason for an inconclusive screen, even if the search stopped without a survivor. Downloads contain only survivors.

1. Choose **Download generation** under **Protected** in generation 1, or use `protected-1.flexure.json` directly.
2. In Flexure Designer, choose **Project → Open project** and select that file. Open any survivor in the design list.
3. Choose **Duplicate** before editing. In **Tune flexures**, check the lock on bA and add any other width locks. Save the branched project to a new file. The run directory remains a snapshot.

To replay, use the same software version, seed, generation count and lock option with a different output directory. Compare the trial widths, parent IDs and ranked `survivors` arrays. Omit `--lock-ba` to let the search resize all blades. The lock fixes bA's width at 0.6 mm. Its length can change between recipes.

## Compare two survivors offline

Choose **Pin** on a survivor, then **Compare** on another survivor in any generation or strategy. The first column of results stays pinned when you close the dialog. **Clear pin** or reloading the page removes the selection. The comparison runs in the browser and leaves the saved run and projects unchanged.

For the seed 17 run above, pin **Dimensions** generation 0, #0 and compare **Protected** generation 2, #2. The direct guide needs about 3.043 N more drive force in the linear screen and misses the stress check. The two inner blades of the compound guide have no direct counterparts. A dash indicates missing values, never a zero width. Changes use the unrounded screen values. A retained survivor may still have failed checks.

To repeat this interaction with Playwright and Chrome, run `python scripts/ui_smoke/evolve_pin_smoke.py guide-17/index.html`.

## What changes between strategies

The direct guide has two blades connected to a crossbar. The compound guide has four blades and a folded return. Each family starts with nominal widths and a second design with 0.2 mm added to each unlocked blade. All strategies use the same four starts, mounts, input and output, stock, positive 1 mm drive and 1:1 target. Each subsequent generation adds four distinct children to the surviving parents.

- **Dimensions** changes one unlocked blade width per child within ±0.15 mm, bounded by the 0.6 mm laser floor and 2 mm guide search maximum.
- **Structural** also switches one child per generation to the other recipe. Shared widths transfer and new blades start at nominal width before mutation.
- **Protected** makes the same kinds of changes and reserves up to two places per family among the four survivors. The best remaining candidates fill any vacancies.

Selection minimizes missed checks first, then input force and absolute travel error. Earlier IDs break ties. **Promising** means no missed screening checks. **Failed** designs retain their misses, including `z` for the out-of-plane stiffness ratio. **Inconclusive** trials cannot become parents. If all starting solves are inconclusive, that strategy stops and records why.

## Results on the control

Three generations with bA locked gave 12 evaluations per strategy per seed. The table counts promising trials over all generations, including the shared starts.

| Seed | Dimensions | Structural | Protected |
|---|---:|---:|---:|
| 17 | 4 | 4 | 5 |
| 42 | 3 | 2 | 2 |
| 73 | 4 | 5 | 4 |

In all nine searches the original compound guide ranked first at 1.028 N and 62.9 MPa in the linear beam screen. Its blades were already at the width floor. Ordinary selection lost the direct family by the final generation. Protection retained two direct designs each time, both with missed checks. This easy control gives no reason to enable family protection by default.

These are beam estimates and geometry checks. No independent plate verification, payload assessment or physical test was performed. The harder reducer comparison, verification-driven ranking and interactive evolution workspace remain open.
