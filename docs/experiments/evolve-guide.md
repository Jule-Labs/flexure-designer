# Evolve · Parallel guide control

Does preserving a second family change which guide wins? This first [Evolve experiment](https://github.com/Jule-Labs/flexure-designer/issues/88) starts from the bundled 3 mm 6061-T6 laser guide. It uses the two existing guide recipes and runs locally.

## Run and inspect

From the repository root, choose a new output directory per run.

```sh
uv run python -m flexure_designer_gen3.builder.guide_evolution guide-17 --seed 17 --generations 3 --lock-ba
```

Open `guide-17/index.html` in a browser. Each generation shows the ranked survivors for all three strategies. The same candidate ID in successive generations of one strategy identifies a retained parent. IDs are local to a strategy. For each new child, follow its parent ID back to an earlier generation. The full record in `run.json` includes rejected trials, blade widths in mm, brief, checks and any solver errors.

1. Choose **Download generation** under **Protected** in generation 1, or use `protected-1.flexure.json` directly.
2. In Flexure Designer, choose **Project → Open project** and select that file. Open any survivor in the design list.
3. Choose **Duplicate** before editing. In **Tune flexures**, check the lock on bA and add any other width locks. Save the branched project to a new file. The run directory remains a snapshot.

To replay, use the same software version, seed, generation count and lock option with a different output directory. Compare the trial widths, parent IDs and ranked `survivors` arrays. Omit `--lock-ba` to let the search resize all blades. The lock fixes bA's width at 0.6 mm. Its length can change between recipes.

## What changes between strategies

The direct guide has two blades connected to a crossbar. The compound guide has four blades and a folded return. Each family starts with nominal widths and a second design with 0.2 mm added to each unlocked blade. All strategies use the same four starts, mounts, input and output, stock, positive 1 mm drive and 1:1 target. Each subsequent generation adds four distinct children to the surviving parents.

- **Dimensions** changes one unlocked blade width per child within ±0.15 mm, bounded by the 0.6 mm laser floor and 2 mm guide search maximum.
- **Structural** also switches one child per generation to the other recipe. Shared widths transfer and new blades start at nominal width before mutation.
- **Protected** makes the same kinds of changes and reserves up to two places per family among the four survivors. The best remaining candidates fill any vacancies.

Selection minimizes missed checks first, then input force and absolute travel error. Earlier IDs break ties. **Promising** means no missed screening checks. **Failed** designs retain their misses, including `z` for the out-of-plane stiffness ratio. **Inconclusive** trials cannot become parents. If all starting solves are inconclusive, that strategy stops and records why.

## Compare matched seeds

Run all three strategies on each distinct seed and print one JSON report to standard output.

```sh
uv run python -m flexure_designer_gen3.builder.guide_batch --seeds 17 42 73 --generations 3 --lock-ba
```

Each row covers one seed and strategy. Compare `evaluated` with `budget_per_mode` to spot early stops. The first four evaluations are shared starts. Only later trials count toward `promising_children`. First-hit evaluation numbers start at 1, while `best_promising_id` starts at 0 to match the single-seed gallery. A missing hit or best candidate appears as JSON `null`. Rerun the single-seed command with the same options to inspect that candidate.

`promising_families` covers the entire search. `survivor_families` includes the final retained designs even when they missed checks. A failed trial can miss multiple checks. Solver errors appear separately under `inconclusive_reasons`.

## Results on the control

Three generations with bA locked gave 12 evaluations per strategy per seed. The table counts promising trials over all generations, including the shared starts.

| Seed | Dimensions | Structural | Protected |
|---|---:|---:|---:|
| 17 | 4 | 4 | 5 |
| 42 | 3 | 2 | 2 |
| 73 | 4 | 5 | 4 |

Each strategy produced 8 promising children across 24 child evaluations. Only the compound family produced promising trials. In all nine searches the original compound guide ranked first at 1.028 N and 62.9 MPa in the linear beam screen. Its blades were already at the width floor. Ordinary selection lost the direct family by the final generation. Protection retained two direct designs each time, both with missed checks. This easy control gives no reason to enable family protection by default.

These are beam estimates and geometry checks. No independent plate verification, payload assessment or physical test was performed. The harder reducer comparison, verification-driven ranking and interactive evolution workspace remain open.
