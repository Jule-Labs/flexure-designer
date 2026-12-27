# Open the S6 reference in Freeform

For the [Evolve reducer challenge](https://github.com/Jule-Labs/flexure-designer/issues/88),
choose a plate depth from 3 to 20 mm. Run from the repository root with a
new project filename.

```sh
uv run python -m flexure_designer_gen3.builder.reducer_project s6.flexure.json --depth-mm 8
```

1. In Freeform, choose **Project → Open project** and select `s6.flexure.json`.
2. Inspect the two levers, couplers, compound guide and mounts. The project
   uses **Slot plate — wire EDM**. Pay particular attention to the interior
   mount `in_mB`. The simulation assumes grounding there. The automatic frame
   cannot route a tab to it.
3. Choose **Duplicate** before editing. Save the branch under a new filename
   so the generated reference remains available.

The project sets the input stroke limit to the S6 benchmark’s 1 mm drive
instead of the library lever’s 0.05 mm default. The beam brief carries the
same-direction 100:1 target, 30% ratio tolerance, 1% drift limit and 750 MPa
stress limit. The analysis fields include the 0.32 kg payload and 150 Hz
minimum resonance.

This opens the fixed reference at the requested depth. It does not import
a search result or any previous verification. Freeform checks do not reproduce
the full S6 payload model, mesh convergence gates or platform requirements.
Recheck edited geometry independently before relying on its performance.
