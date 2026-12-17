# Editable examples and Freeform revisions

Open the [mechanism library](http://127.0.0.1:8078/studio#library) from the workspace bar. Filter by motion, fabrication or evidence. The preview interpolates between two solved poses. It cannot establish intermediate clearances, loads or stability.

## Reproduce the guide comparison

1. Choose **Parallel guide**. Open it in Point design to inspect the saved size, or choose **Edit in Freeform** to work on a copy. Both use the same 3 mm aluminum geometry and 1 mm imposed input.
2. Open **Project** and choose **Recheck against source**. At the original size the linear model predicts +0.999885 mm output, 1.028 N drive force and 62.91 MPa peak stress. The [plate study](2026-12-17-guide-stock.md) uses a different model.
3. Lock blade bA at 0.6 mm. Set bB to 0.62 mm, apply the thickness and recheck. Drive force increases. In **Tune flexures**, choose the force objective. The 0.6 mm laser floor leaves room to reduce bB. With both blades at the floor there may be no improving proposal.
4. Choose **Attach or revise a brief**. Set direction to **Opposite** and create a revision. The parent stays available. Recheck to see the contradiction. Save the project and reopen it. The comparison stays historical until recalculated.
5. For a manually drawn design, start with at least three anchors. Assign a drive and readout with their axes. All remaining anchors become fixed mounts on the new revision. Unspecified direction leaves the sign unchecked. If an anchor disappears, review the assignments before checking again.

## Scope of the checks

- The comparison uses one positive imposed stroke. The source and current geometry use the same linear beam solver. Force, ratio, stress, drift, tilt and stiffness limits apply when supplied. Freeform tuning currently accepts 0.001–2 mm stroke and ratios of 0.05–100. A changed topology can still be checked if the model is solvable. A stored Point recipe does not regenerate edited geometry.
- Guide and folded reducer support Point design. The double parallelogram, Watt and Roberts linkages, PETG guide, serpentine spring and crossed pivot open directly in Freeform. The printed designs have experimental material or geometry assumptions.
- The indexer opens its own two-size project. Both sizes pass the beam study. The plate perimeter exceeds the solver limit, so the plate result remains unresolved. The preview shows one step of the first size.
- Recheck material, fabrication limits, final plate, reverse motion and clearance separately. No catalogue result authorizes export or represents a physical measurement.

The API tests in `test_library_revisions.py` cover geometry, sign, force, tuning and indexer outcomes. Run `scripts/ui_smoke/library_smoke.py` and `scripts/ui_smoke/library_entries_smoke.py` against a running studio with `STUDIO_BASE` set to its URL. The entry-loading test skips unrelated background analyses.
